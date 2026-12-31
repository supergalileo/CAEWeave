# -*- coding: utf-8 -*-
"""Offline tests for the CAEWeave META MCP connector.

No META, no GUI, no network beyond localhost loopback sockets, synthetic data
only. Covers: segmented remote-control acknowledgements, timeout -> outcome
unknown, stale response rejection, PNG decode/blank/truncated/missing checks,
fake-success capture rejection without touching existing images, ledger replay
/ conflict / unknown-outcome rules, STATE_CHANGED on stale revisions, revision
fingerprint rules (animation-generated resultsets do not bump revision), input
sanitisation and session id uniqueness.

Run: python tests/test_meta_mcp.py
"""
from __future__ import annotations

import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ansa_ledger  # noqa: E402
import meta_bridge  # noqa: E402
import meta_session  # noqa: E402
import meta_mcp_server as srv  # noqa: E402

CHECKS = 0
FAILED = 0


def check(name: str, cond: bool, detail=None):
    global CHECKS, FAILED
    CHECKS += 1
    if not cond:
        FAILED += 1
        print("FAIL:", name, "|", repr(detail)[:500])
    else:
        print("ok  :", name)


# ------------------------------------------------------------ fake objects ---
class FakeRemote:
    def __init__(self, behavior):
        self.behavior = behavior
        self.sock = object()
        self.calls = 0

    def send_command(self, command, timeout=30.0):
        self.calls += 1
        return self.behavior(command, timeout)

    def close(self):
        pass


class FakeManager:
    """Minimal stand-in for SessionManager used by meta_* tool functions."""

    def __init__(self, tmp: Path, submit_fn=None, revision: int = 5):
        self.session = {
            "session_id": "t1", "owned": True, "pid": None, "port": 0,
            "window_id": None, "runtime_dir": str(tmp / "runtime"),
            "revision": revision, "listen_scope": "loopback", "version": "25.0.0",
        }
        (tmp / "runtime").mkdir(parents=True, exist_ok=True)
        self.bridge = object()
        self.remote = FakeRemote(lambda c, t: b"")
        self.submit_fn = submit_fn
        self.submits = 0
        self.jobs = {}

    def submit(self, action, params, *, soft_wait=2.0, timeout=30.0):
        self.submits += 1
        if self.submit_fn:
            return self.submit_fn(action, params, self)
        return {"state": "done", "finished": True, "job_id": "j1",
                "result": {"ok": True, "data": {}}, "error": None}

    def request_sync(self, action, params=None, timeout=30.0, soft_wait=30.0):
        self.submits += 1
        return {"ok": True, "data": {"was_active": True}}

    def check_revision(self, expected):
        if expected is not None and int(expected) != int(self.session["revision"]):
            raise meta_session._StateChanged(expected, self.session["revision"],
                                             {"active_window": "MetaPost", "models": []})
        return {"ok": True, "data": {}}

    def _save_state(self):
        pass

    def job_status(self, jid):
        return None


def _srv_with(manager, tmp: Path):
    srv.MANAGER = manager
    srv.LEDGER = ansa_ledger.OperationLedger(tmp / "ledger.json")
    srv.out_root = lambda: (tmp / "out")
    (tmp / "out").mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 1. socket ---
def test_remote_protocol():
    received = []

    def server(sock):
        conn, _ = sock.accept()
        data = conn.recv(4096)
        received.append(data)
        if b"divid" in data:
            # length byte + body delivered in fragments
            conn.sendall(b"\x05")
            time.sleep(0.03)
            conn.sendall(b"he")
            time.sleep(0.03)
            conn.sendall(b"llo")
        elif b"empty" in data:
            conn.sendall(b"\x00")
        else:  # timeout case: send nothing
            time.sleep(0.8)
        conn.close()

    ls = socket.socket()
    ls.bind(("127.0.0.1", 0))
    ls.listen(1)
    port = ls.getsockname()[1]
    t = threading.Thread(target=server, args=(ls,), daemon=True)
    t.start()
    r = meta_bridge.MetaRemote("127.0.0.1", port)
    r.connect(timeout=2.0)
    out = r.send_command("script execute divid", timeout=3.0)
    check("remote segmented ack reassembled", out == b"hello", out)
    check("remote sends newline terminated UTF-8", received[0].endswith(b"\n"), received)
    r.close()

    ls2 = socket.socket()
    ls2.bind(("127.0.0.1", 0))
    ls2.listen(1)
    port2 = ls2.getsockname()[1]
    t2 = threading.Thread(target=server, args=(ls2,), daemon=True)
    t2.start()
    r2 = meta_bridge.MetaRemote("127.0.0.1", port2)
    r2.connect(timeout=2.0)
    out2 = r2.send_command("empty", timeout=2.0)
    check("remote zero-length ack returns empty bytes", out2 == b"")
    r2.close()
    t.join(1)
    t2.join(1)

    # timeout -> OUTCOME_UNKNOWN
    ls3 = socket.socket()
    ls3.bind(("127.0.0.1", 0))
    ls3.listen(1)
    port3 = ls3.getsockname()[1]
    t3 = threading.Thread(target=server, args=(ls3,), daemon=True)
    t3.start()
    r3 = meta_bridge.MetaRemote("127.0.0.1", port3)
    r3.connect(timeout=2.0)
    try:
        r3.send_command("slow", timeout=0.2)
        check("remote timeout raises OUTCOME_UNKNOWN", False, "no exception")
    except meta_bridge.BridgeError as exc:
        check("remote timeout raises OUTCOME_UNKNOWN", exc.code == "OUTCOME_UNKNOWN", exc.code)
    r3.close()
    t3.join(1)


# --------------------------------------------------------------- 2. bridge ---
def test_bridge_exchange():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        # worker source stub
        (tmp / "meta_worker.py").write_text("# stub\n", encoding="utf-8")

        def good(cmd, timeout):
            reqs = sorted((tmp / "runtime" / "requests").iterdir(), key=lambda p: p.stat().st_mtime)
            req = json.loads((reqs[-1] / "request.json").read_text(encoding="utf-8"))
            (reqs[-1] / "response.json").write_text(json.dumps({
                "request_id": req["request_id"], "ok": True, "data": {"echo": req["action"]},
                "state": {}}), encoding="utf-8")
            return b""

        remote = FakeRemote(good)
        br = meta_bridge.MetaBridge(tmp / "runtime", remote)
        resp = br.request("hello", {"a": 1}, timeout=5)
        check("bridge returns matching response", resp.get("ok") and resp["data"]["echo"] == "hello", resp)
        check("bridge writes pointer with request dir",
              (tmp / "runtime" / "worker_current.json").exists())

        # stale response (different request_id) must be rejected
        def stale(cmd, timeout):
            reqs = sorted((tmp / "runtime" / "requests").iterdir(), key=lambda p: p.stat().st_mtime)
            (reqs[-1] / "response.json").write_text(json.dumps({
                "request_id": "req_someone_else", "ok": True, "data": {}}), encoding="utf-8")
            return b""

        br2 = meta_bridge.MetaBridge(tmp / "runtime", FakeRemote(stale))
        try:
            br2.request("status", {}, timeout=2)
            check("bridge rejects stale response id", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("bridge rejects stale response id", exc.code == "STATE_CHANGED", exc.code)

        # missing response -> OUTCOME_UNKNOWN
        br3 = meta_bridge.MetaBridge(tmp / "runtime", FakeRemote(lambda c, t: b""))
        try:
            br3.request("status", {}, timeout=0.3)
            check("bridge missing response raises OUTCOME_UNKNOWN", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("bridge missing response raises OUTCOME_UNKNOWN", exc.code == "OUTCOME_UNKNOWN", exc.code)

        # socket drop -> SESSION_LOST
        def dead(cmd, timeout):
            raise meta_bridge.BridgeError("SESSION_LOST", "closed")

        br4 = meta_bridge.MetaBridge(tmp / "runtime", FakeRemote(dead))
        try:
            br4.request("status", {}, timeout=1)
            check("bridge propagates SESSION_LOST", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("bridge propagates SESSION_LOST", exc.code == "SESSION_LOST", exc.code)


# ------------------------------------------------------------- 3. PNG check ---
def test_png_validation():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        # gradient RGB 200x120 (valid, non-blank)
        w, h = 200, 120
        rows = bytearray()
        for y in range(h):
            rows.append(0)
            for x in range(w):
                rows.extend(((x * 255) // w, (y * 255) // h, ((x + y) * 127) // (w + h)))
        good = tmp / "good.png"
        meta_bridge._write_png_rgb(good, w, h, bytes(rows))
        info = meta_bridge.validate_png(good)
        check("PNG valid gradient decodes", info["width"] == w and info["height"] == h and info["blank"] is False)
        check("PNG sha256 recorded", len(info["sha256"]) == 64)

        black_rows = b"".join(b"\x00" + b"\x00" * (w * 3) for _ in range(h))
        black = tmp / "black.png"
        meta_bridge._write_png_rgb(black, w, h, black_rows)
        try:
            meta_bridge.validate_png(black)
            check("PNG black frame rejected", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("PNG black frame rejected", exc.code == "CAPTURE_FAILED" and "blank" in exc.message, exc.message)

        trunc = tmp / "trunc.png"
        data = good.read_bytes()
        trunc.write_bytes(data[: len(data) // 2])
        try:
            meta_bridge.validate_png(trunc)
            check("PNG truncated rejected", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("PNG truncated rejected", exc.code == "CAPTURE_FAILED", exc.message)

        wrong = tmp / "wrong.png"
        wrong.write_bytes(b"not a png at all" * 10)
        try:
            meta_bridge.validate_png(wrong)
            check("PNG non-image rejected", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("PNG non-image rejected", exc.code == "CAPTURE_FAILED", exc.message)

        try:
            meta_bridge.validate_png(tmp / "missing.png")
            check("PNG missing rejected", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("PNG missing rejected", exc.code == "CAPTURE_FAILED", exc.message)

        small = tmp / "small.png"
        meta_bridge._write_png_rgb(small, 20, 20, b"".join(b"\x00" + bytes([x * 5, 0, 0]) * 20 for x in range(20)))
        try:
            meta_bridge.validate_png(small)
            check("PNG tiny rejected", False, "no exception")
        except meta_bridge.BridgeError as exc:
            check("PNG tiny rejected", exc.code == "CAPTURE_FAILED", exc.message)


# ------------------------------------------------------------- 4. ledger -----
def test_ledger_rules():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        led = ansa_ledger.OperationLedger(tmp / "l.json")
        fp1 = ansa_ledger.fingerprint("meta_view", {"a": 1})
        fp2 = ansa_ledger.fingerprint("meta_view", {"a": 2})
        check("ledger new op reserves", led.reserve("op1", "meta_view", fp1) is None)
        try:
            led.reserve("op1", "meta_view", fp2)
            check("ledger id conflict rejected", False, "no exception")
        except ansa_ledger.OperationConflict:
            check("ledger id conflict rejected", True)
        try:
            led.reserve("op1", "meta_view", fp1)
            check("ledger pending replay refused", False, "no exception")
        except ansa_ledger.OperationOutcomeUnknown:
            check("ledger pending replay refused", True)
        led.finish("op1", ansa_ledger.SUCCESS, summary="done", extra={"x": 1})
        rec = led.reserve("op1", "meta_view", fp1)
        check("ledger success replay returns record", rec is not None and rec["status"] == "success", rec)
        led.reserve("op2", "meta_view", fp1)
        led.finish("op2", ansa_ledger.UNKNOWN, error="lost")
        try:
            led.reserve("op2", "meta_view", fp1)
            check("ledger unknown replay refused", False, "no exception")
        except ansa_ledger.OperationOutcomeUnknown:
            check("ledger unknown replay refused", True)


# ------------------------------------------------------------- 5. server -----
def test_capture_fake_success_and_history():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        def fake_submit(action, params, mgr):
            if action == "status":
                return {"state": "done", "finished": True, "job_id": "js",
                        "result": {"ok": True, "data": {}}, "error": None}
            if action == "capture":
                # worker claims success but writes no PNG
                return {"state": "done", "finished": True, "job_id": "jc",
                        "result": {"ok": True, "data": {
                            "path": str(tmp / "never_written.png"), "scene": {},
                            "source": {"resultset_kind": "original",
                                       "animation_pose_allowed": False},
                            "display_evidence": {"verified": True,
                                                 "inferred_display": "on"},
                            "scene_unchanged": True,
                            "window": "MetaPost", "bytes": 12345}}, "error": None}
            return {"state": "done", "finished": True, "job_id": "jx",
                    "result": {"ok": True, "data": {}}, "error": None}

        mgr = FakeManager(tmp, submit_fn=fake_submit)
        _srv_with(mgr, tmp)
        hist = tmp / "out" / "captures" / "t1" / "history.png"
        hist.parent.mkdir(parents=True, exist_ok=True)
        hist.write_bytes(b"ORIGINAL-HISTORY")
        out = json.loads(srv.meta_capture(target="viewport", name="history"))
        check("fake-success capture (no file) fails CAPTURE_FAILED",
              out.get("status") == "error" and out["error"]["code"] == "CAPTURE_FAILED", out.get("error"))
        check("failed capture preserves existing history image",
              hist.read_bytes() == b"ORIGINAL-HISTORY")

        # worker error, no fallback allowed -> CAPTURE_FAILED
        def err_submit(action, params, mgr):
            if action == "capture":
                return {"state": "error", "finished": True, "job_id": "jc", "error": {
                    "code": "CAPTURE_FAILED", "message": "META produced no file"}, "result": None}
            return {"state": "done", "finished": True, "job_id": "jx",
                    "result": {"ok": True, "data": {}}, "error": None}

        mgr2 = FakeManager(tmp, submit_fn=err_submit)
        _srv_with(mgr2, tmp)
        out2 = json.loads(srv.meta_capture(target="viewport", name="x", allow_window_fallback=False))
        check("capture failure without fallback returns CAPTURE_FAILED",
              out2.get("status") == "error" and out2["error"]["code"] == "CAPTURE_FAILED", out2.get("error"))

        # scene changed during capture -> discarded
        def changed_submit(action, params, mgr):
            if action == "capture":
                return {"state": "done", "finished": True, "job_id": "jc",
                        "result": {"ok": True, "data": {"path": "", "scene": {},
                                                        "scene_unchanged": False}},
                        "error": None}
            return {"state": "done", "finished": True, "job_id": "jx",
                    "result": {"ok": True, "data": {}}, "error": None}

        mgr3 = FakeManager(tmp, submit_fn=changed_submit)
        _srv_with(mgr3, tmp)
        out3 = json.loads(srv.meta_capture(target="viewport", name="y"))
        check("scene change during capture -> CAPTURE_FAILED",
              out3.get("status") == "error" and out3["error"]["code"] == "CAPTURE_FAILED", out3.get("error"))


def test_state_changed_and_replay():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        calls = {"view": 0}

        def ok_submit(action, params, mgr):
            if action == "view":
                calls["view"] += 1
            return {"state": "done", "finished": True, "job_id": "j",
                    "result": {"ok": True, "data": {"applied": {"fit": True}}}, "error": None}

        mgr = FakeManager(tmp, submit_fn=ok_submit)
        _srv_with(mgr, tmp)
        # STATE_CHANGED on stale expected_revision
        out = json.loads(srv.meta_select("m0", "107", expected_revision=1))
        check("stale expected_revision -> STATE_CHANGED",
              out.get("status") == "error" and out["error"]["code"] == "STATE_CHANGED", out.get("error"))
        check("stale select did not touch META", mgr.submits == 0, mgr.submits)

        # ledger replay does not touch META a second time
        r1 = json.loads(srv.meta_view("", fit=True, operation_id="op-view-1"))
        n_after_first = mgr.submits
        r2 = json.loads(srv.meta_view("", fit=True, operation_id="op-view-1"))
        check("first view executes", r1.get("status") == "ok" and calls["view"] == 1, r1.get("status"))
        check("same operation_id + params replays from ledger",
              r2.get("replayed") is True and "still_current" in r2, r2.get("replayed"))
        check("replay does not call META again", mgr.submits == n_after_first,
              (mgr.submits, n_after_first))
        r3 = json.loads(srv.meta_view("", fit=False, operation_id="op-view-1"))
        check("same operation_id with different params -> ID_CONFLICT",
              r3.get("status") == "error" and r3["error"]["code"] == "ID_CONFLICT", r3.get("error"))


def test_revision_signature():
    base = {"active_window": "A", "models": [{"id": 0, "name": "x",
            "current": {"resultset_id": 5, "subcase": 107, "mode": 0,
                        "function_label": "U", "nodal_label": "D"}}],
            "scalar_limits": [0.0, 1.0], "deformation_scale": 1.0,
            "fringe_style": "onelement", "annotations": []}
    a = meta_session._state_signature(base)
    generated = json.loads(json.dumps(base))
    generated["models"][0]["current"].update({"resultset_id": 999,
                                              "generate_sequence": 6,
                                              "resultset_kind": "animation_generated"})
    b = meta_session._state_signature(generated)
    check("generated animation resultset changes revision (distinguishes base vs generated)", a != b)
    g2 = json.loads(json.dumps(generated))
    g2["models"][0]["current"]["resultset_id"] = 1000  # another animation phase
    check("different generated animation phase changes revision",
          b != meta_session._state_signature(g2))
    iso = json.loads(json.dumps(base))
    iso["models"][0]["visible_parts"] = [5]
    check("visible part set changes revision", a != meta_session._state_signature(iso))
    rng = json.loads(json.dumps(base))
    rng["fringe_settings"] = {"srange_set": "0,2"}
    check("scalar range state changes revision", a != meta_session._state_signature(rng))
    gd = json.loads(json.dumps(base))
    gd["deform_display"] = "off"
    check("global deform display toggle changes revision", a != meta_session._state_signature(gd))
    other= json.loads(json.dumps(base))
    other["active_window"] = "B"
    check("active window switch alone does not bump revision",
          a == meta_session._state_signature(other))
    moved = json.loads(json.dumps(base))
    moved["models"][0]["current"]["subcase"] = 101
    check("case switch changes revision signature", a != meta_session._state_signature(moved))
    scaled = json.loads(json.dumps(base))
    scaled["deformation_scale"] = 20.0
    check("deformation scale change changes signature", a != meta_session._state_signature(scaled))


def test_sanitise_and_ids():
    check("capture name sanitised", srv._safe_capture_name("demo/01 模型/a.png") == "demo/01_模型/a")
    check("capture path traversal removed",
          ".." not in srv._safe_capture_name("../../evil.png").split("/"))
    vis = srv._parse_visibility("isolate(1,2)")
    check("visibility isolate parsed", vis == {"action": "isolate", "part_ids": [1, 2]}, vis)
    check("visibility restore parsed", srv._parse_visibility("restore") == {"action": "restore"})
    mgr = meta_session.SessionManager()
    mgr.state = {"session_counter": 0}
    ids = [mgr._new_session_id() for _ in range(3)]
    check("session ids unique/incrementing", ids == ["s1", "s2", "s3"], ids)


def test_install_selection():
    with tempfile.TemporaryDirectory() as td:
        homes = [Path(td) / ("meta_post_v" + v) for v in ("25.0.0", "24.1.2")]
        for home in homes:
            home.mkdir()
            (home / meta_session.BAT_NAME).touch()
        installs = [{"version": p.name.split("_v")[-1], "home": str(p.resolve())}
                    for p in homes]
        with patch.object(meta_session, "discover_meta_installs", return_value=installs), \
                patch.dict(os.environ, {"META_POST_HOME": str(homes[1])}):
            resolve = meta_session.resolve_meta_home
            check("configured home overrides newest install", resolve()[0] == homes[1].resolve())
            check("explicit version overrides environment", resolve("25.0.0")[0] == homes[0].resolve())
            check("missing requested version never launches another release", resolve("99.0.0")[0] is None)
        if os.name == "nt":
            drive = Path(td).drive[0]
            root = str(Path(td).relative_to(Path(td).anchor))
            with patch.object(meta_session, "_DRIVES", drive), \
                    patch.object(meta_session, "_INSTALL_TEMPLATES", (root,)), \
                    patch.dict(os.environ, {"META_POST_HOME": "", "META_HOME": ""}):
                check("search starts at drive root", meta_session.resolve_meta_home()[0] == homes[0].resolve())


def main() -> int:
    test_install_selection()
    test_remote_protocol()
    test_bridge_exchange()
    test_png_validation()
    test_ledger_rules()
    test_capture_fake_success_and_history()
    test_state_changed_and_replay()
    test_revision_signature()
    test_sanitise_and_ids()
    print("\n%d checks, %d failed" % (CHECKS, FAILED))
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
