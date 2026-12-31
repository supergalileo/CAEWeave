# -*- coding: utf-8 -*-
"""Offline regression tests for the META MCP P0 rework (no META required).

Covers the defects found by the independent review with fake ``meta`` modules
and fake MCP managers:
  * stress / displacement / focus module aliases (no NameError)
  * default query follows the displayed contour component and stress face,
    explicit mismatches are rejected
  * face-resolved stress arrays for Top-and-Bottom and single-face labels
  * focus performs a verified camera read-back
  * capture is bound to the owning window, refuses wrong target/state
  * meta_query without model_id resolves the active window's model or errors
  * unverifiable deformation-scale read-back is reported as unverified
  * asynchronous capture jobs still validate/publish/finish the ledger
  * animation drift is detected and stopped
  * demo failure aggregation treats any failed step as failure

Run: python tests/test_meta_rework.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import ansa_ledger  # noqa: E402
import meta_bridge  # noqa: E402
import meta_mcp_server as srv  # noqa: E402
import meta_session  # noqa: E402

CHECKS = 0
FAILED = 0


def check(name, cond, detail=None):
    global CHECKS, FAILED
    CHECKS += 1
    if cond:
        print("ok  :", name)
    else:
        FAILED += 1
        print("FAIL:", name, "|", repr(detail)[:600])


# ---------------------------------------------------------------- fakes ------
class FakeRS:
    def __init__(self, rid=7, sub=107, mode=0, func="NONE", nodal="Displacements,Translational",
                 layers=None, scalar_labels=None, deform_labels=None, freq=0.0,
                 generate_sequence=0):
        self._id = rid
        self.generate_sequence = generate_sequence
        self.subcase = sub
        self.mode = mode
        self.function_data_label = func
        self.nodal_data_label = nodal
        self.frequency = freq
        self.step = 0
        self.time = 0.0
        self.name = "state"
        self._layers = layers or ["one"]
        self._scalars = scalar_labels if scalar_labels is not None else (
            [func] if func != "NONE" else [])
        self._deforms = deform_labels if deform_labels is not None else ["Displacements,Translational"]
        self.layers_arg = None

    def get_id(self):
        return self._id

    def get_layers(self):
        return list(self._layers)

    def get_string_scalar_labels(self):
        return list(self._scalars)

    def get_string_vector_labels(self):
        return []

    def get_string_deformation_labels(self):
        return list(self._deforms)

    def get_deformation_read_options(self):
        return {"Scale Factor Auto": "specify", "Scale Factor Value": 1.0}


class FakeWindow:
    def __init__(self, name, models, env):
        self.name = name
        self.models = models
        self.env = env
        self.active = 0
        self.saved = None
        self.view = {"camera": [0.0, 0.0, 100.0], "ref": [0.0, 0.0, 0.0],
                     "up": [0.0, 1.0, 0.0], "front": 1.0, "back": 1000.0,
                     "angle": 30.0, "persp": 0}

    def activate(self):
        self.env.windows_mod.ActiveWindow = lambda: self
        self.active = 1

    def get_models(self, which="all"):
        return list(self.models)

    def get_size(self):
        return [1280, 720]

    def get_scalar_limit(self, which):
        return 0.0 if which == "min" else 75.0

    def get_fringe_settings(self, kind):
        return {"style": "onelement", "srange_set": "0,1"}

    def get_screen_position(self, x, y, z):
        return [0.5, 0.5]

    def get_fringe_names(self, which="all"):
        return ["scalar"]

    def save_image(self, path):
        with open(path, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\nFAKEPNG-" + self.name.encode())
        self.saved = path

    # camera fake used by _focus_view / _read_view_params
    def get_view_camera_position(self, name):
        return list(self.view["camera"])

    def get_view_reference_position(self, name):
        return list(self.view["ref"])

    def get_view_up_vector(self, name):
        return list(self.view["up"])

    def get_view_front_clipping_distance(self, name):
        return self.view["front"]

    def get_view_back_clipping_distance(self, name):
        return self.view["back"]

    def get_viewing_angle(self, name):
        return self.view["angle"]

    def get_view_perspective_mode(self, name):
        return self.view["persp"]


class FakeModel:
    def __init__(self, mid, window, env):
        self.id = mid
        self.name = "model%d.op2" % mid
        self.deck = "NASTRAN"
        self.label = ""
        self.window = window
        self.env = env
        self.active = 1 if mid == 0 else 0
        self.base = [FakeRS(rid=10 + mid, sub=109 if mid == 1 else 107, mode=1 if mid == 1 else 0,
                            func="NONE", nodal="Eigenvectors,Translational" if mid == 1 else "Displacements,Translational",
                            deform_labels=["Eigenvectors,Translational" if mid == 1 else "Displacements,Translational"],
                            freq=27.608 if mid == 1 else 0.0)]
        self.cur = self.base[0]
        self.deformations = []
        self.centroid = {}      # layer -> list of (eid, typ, value, second)
        self.fail_visible = False

    def activate(self):
        self.active = 1
        for other in self.env.models_mod.Models():
            if other is not self:
                other.active = 0

    def get_resultsets(self, exclude_generated=True):
        return list(self.base)

    def get_current_resultset(self):
        return self.cur

    def set_current_resultset(self, rs):
        self.cur = rs
        return True

    def get_parts(self):
        return []

    def get_deformations(self, rs, spec="all"):
        if self.fail_visible:
            raise RuntimeError("visible filter broken")
        return list(self.deformations)

    def get_centroid_scalar(self, rs, spec="all", layer=None):
        layers = list(rs.get_layers() or [])
        if layer in ("top", "bottom") and layer in layers:
            return list(self.centroid.get(layer, []))
        if layer in ("top", "bottom") and "one" not in layers and layer not in self.centroid:
            return []
        if "one" in layers or layer is None:
            # single-layer resultset: its face map is stored under the rs's face marker
            face = getattr(rs, "fake_face", "top")
            return list(self.centroid.get(face, []))
        return []

    def get_elements(self, which="all", window=None):
        if self.fail_visible:
            raise RuntimeError("visible filter broken")
        return []

    def get_nodes(self, which="all", window=None):
        if self.fail_visible:
            raise RuntimeError("visible filter broken")
        return []


class Cent:
    def __init__(self, eid, typ, value, second=-1):
        self.element_id = eid
        self.type = typ
        self.value = value
        self.second_id = second


class Deform:
    def __init__(self, nid, x, y, z):
        self.node_id = nid
        self.x = x
        self.y = y
        self.z = z
        self.total = (x * x + y * y + z * z) ** 0.5


def _load_worker(tmp: Path, state=None):
    """Import a copy of meta_worker.py against fake ``meta`` submodules."""
    src = ROOT / "meta_worker.py"
    dst = tmp / "meta_worker.py"
    shutil.copyfile(src, dst)
    if state is not None:
        (tmp / "worker_state.json").write_text(json.dumps(state), encoding="utf-8")
    meta = types.ModuleType("meta")
    sys.modules["meta"] = meta
    for name in ("models", "windows", "constants", "utils", "nodes", "elements",
                 "annotations", "results", "session", "parts"):
        mod = types.ModuleType("meta." + name)
        setattr(meta, name, mod)
        sys.modules["meta." + name] = mod
    spec = importlib.util.spec_from_file_location("fake_meta_worker_%d" % id(tmp), dst)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, meta


def _setup_env(tmp: Path, current_func, layers=None, scalar_labels=None, deform_labels=None):
    worker, meta = _load_worker(tmp, state={
        "models": {"0": {"units": {"length": "mm", "stress": "MPa"},
                         "deformation_scale_requested": 1.0}},
        "annotations": [], "annotation_counter": 900000})
    env = types.SimpleNamespace()

    class Constants:
        TRIA3 = 1
        QUAD4 = 3
    meta.constants.TRIA3, meta.constants.QUAD4 = 1, 3

    class Utils:
        @staticmethod
        def MetaCommand(cmd):
            if cmd.startswith("view set "):
                vals = [float(x) for x in cmd[len("view set "):].split(",")]
                # vals layout: cam(3), ref(3), up(3), refdup(3), front, back, angle, persp
                win = env.windows_mod.ActiveWindow()
                win.view = {"camera": vals[0:3], "ref": vals[3:6], "up": vals[6:9],
                            "front": vals[12], "back": vals[13],
                            "angle": vals[14], "persp": int(vals[15])}
            return "0"

        @staticmethod
        def MetaGetVariable(name):
            return env.var_scale if name == "CUR_DEF_SCALE_FACTOR" else ""
    meta.utils = Utils()
    env.windows_mod = meta.windows
    env.var_scale = "2.000000E+01"

    rs = FakeRS(sub=107, mode=0, func=current_func, layers=layers,
                scalar_labels=scalar_labels, deform_labels=deform_labels)
    if current_func.startswith("Stresses,Von Mises,Top"):
        rs.fake_face = "top"
    elif current_func.startswith("Stresses,Von Mises,Bottom"):
        rs.fake_face = "bottom"

    w0 = FakeWindow("MetaPost", [], env)
    m0 = FakeModel(0, w0, env)
    m0.cur = rs
    w0.models = [m0]
    env.windows_mod.WindowByName = lambda name: w0 if name == "MetaPost" else None
    env.windows_mod.Windows = lambda: [w0]
    env.windows_mod.ActiveWindow = lambda: w0
    env.models_mod = meta.models
    env.models_mod.Models = lambda: [m0]
    env.models_mod.ModelById = lambda mid: m0 if int(mid) == 0 else None
    env.main = m0
    env.window = w0
    env.rs = rs
    env.worker = worker
    env.meta = meta
    return env


# ------------------------------------------------------------- worker tests --
def test_worker_field_mapping():
    with tempfile.TemporaryDirectory() as td:
        worker, _ = _load_worker(Path(td))
        check("label parser: von Mises Top and Bottom",
              worker._stress_face_of_label("Stresses,Von Mises,Top and Bottom") == "max_top_bottom")
        check("label parser: von Mises Top",
              worker._stress_face_of_label("Stresses,Von Mises,Top") == "top")
        check("label parser: membrane label rejected",
              worker._stress_face_of_label("Stresses,Von MisesMembrane,Top") is None)
        check("label parser: displacement X",
              worker._disp_component_of_label("Displacements,Translational,Direction-X") == "x")
        spec_top = worker._field_spec("stress", "von_mises", "centroid", "top", "none")
        check("field spec stress top uses dedicated label/expression",
              spec_top["expression"] == "Stresses,VonMises,Top"
              and spec_top["label_expect"] == "Stresses,Von Mises,Top"
              and spec_top["layers"] == ["top"], spec_top)
        check("label match distinguishes stress faces",
              worker._label_matches("Stresses,Von Mises,Top", spec_top)
              and not worker._label_matches("Stresses,Von Mises,Top and Bottom", spec_top))


def test_worker_query_follows_displayed_field():
    with tempfile.TemporaryDirectory() as td:
        env = _setup_env(Path(td), "Displacements,Translational,Direction-X")
        env.main.deformations = [Deform(1, 0.5, 0.0, 0.0), Deform(2, 0.07746039, 0.0, 0.0),
                                 Deform(3, 3.0, 4.0, 0.0)]
        w = env.worker
        out = w.action_query({"model_id": "m0", "kind": "max"})
        check("query default follows displayed X component (not magnitude)",
              out["component"] == "x" and abs(out["value"] - 3.0) < 1e-12, out.get("value"))
        # choose data where X max differs from magnitude max
        env.main.deformations = [Deform(1, 0.5, 0.0, 0.0), Deform(2, 0.25, 10.0, 0.0)]
        out = w.action_query({"model_id": "m0", "kind": "max"})
        check("query X max returns X max (0.5 @1) not magnitude max (10.0 @2)",
              out["component"] == "x" and abs(out["value"] - 0.5) < 1e-12
              and out["entity"]["id"] == 1, out)
        try:
            w.action_query({"model_id": "m0", "kind": "max", "component": "magnitude"})
            check("mismatched component query rejected", False, "no error")
        except w.WorkerError as exc:
            check("mismatched component query rejected", exc.code == "FIELD_MISMATCH", exc.code)


def test_worker_stress_faces():
    with tempfile.TemporaryDirectory() as td:
        env = _setup_env(Path(td), "Stresses,Von Mises,Top and Bottom",
                         layers=["top", "bottom"],
                         scalar_labels=["Stresses,Von Mises,Top and Bottom"])
        env.main.centroid = {
            "top": [Cent(10, 3, 8.408575), Cent(20, 3, 56.579319)],
            "bottom": [Cent(10, 3, 75.054748), Cent(20, 3, 10.0)],
        }
        w = env.worker
        out = w.action_query({"model_id": "m0", "kind": "max"})
        check("stress default max (Top and Bottom) = 75.054748 @10 bottom",
              abs(out["value"] - 75.054748) < 1e-6 and out["layer"] == "bottom"
              and out["entity"]["id"] == 10 and abs(out["top"] - 8.408575) < 1e-6, out)
        probe = w.action_query({"model_id": "m0", "kind": "probe", "entity": "element:10"})
        check("stress probe returns both faces",
              abs(probe["value"] - 75.054748) < 1e-6 and abs(probe["top"] - 8.408575) < 1e-6
              and abs(probe["bottom"] - 75.054748) < 1e-6, probe)
        try:
            w.action_query({"model_id": "m0", "kind": "max", "section": "top"})
            check("section mismatch vs displayed face rejected", False, "no error")
        except w.WorkerError as exc:
            check("section mismatch vs displayed face rejected", exc.code == "FIELD_MISMATCH", exc.code)

        # single-layer Top resultset
        env = _setup_env(Path(td), "Stresses,Von Mises,Top", layers=["one"],
                         scalar_labels=["Stresses,Von Mises,Top"])
        env.main.centroid = {"top": [Cent(10, 3, 8.408575), Cent(20, 3, 56.579319)]}
        out = env.worker.action_query({"model_id": "m0", "kind": "max"})
        check("Top-only label: default query value 56.579319 @20 section top",
              abs(out["value"] - 56.579319) < 1e-6 and out["section"] == "top"
              and out["entity"]["id"] == 20 and out["top"] is not None and out["bottom"] is None, out)


def test_worker_focus_and_capture():
    with tempfile.TemporaryDirectory() as td:
        env = _setup_env(Path(td), "Displacements,Translational,Magnitude",
                         scalar_labels=["Displacements,Translational,Magnitude"])

        class Node:
            def __init__(self, id=None, model_id=0):
                self.id = id
                self.model_id = model_id
            def get_coordinates(self, rs=None):
                return types.SimpleNamespace(x=1.0, y=2.0, z=3.0)
        env.meta.nodes.Node = Node
        out = env.worker.action_view({"model_id": "m0", "focus": "node:39486"})
        fv = out["applied"]["focus"]["view"]
        check("focus node uses mutils and verifies camera reference",
              fv["verified"] is True and fv["reference"] == [1.0, 2.0, 3.0], fv)

        # capture: two windows, active modal window; target m0 must capture m0's window
        env2 = _setup_env(Path(td), "Displacements,Translational,Magnitude")
        w1 = FakeWindow("MetaPost_1", [], env2)
        m1 = FakeModel(1, w1, env2)
        w1.models = [m1]
        env2.models_mod.Models = lambda: [env2.main, m1]
        env2.models_mod.ModelById = lambda mid: {0: env2.main, 1: m1}.get(int(mid))
        env2.windows_mod.Windows = lambda: [env2.window, w1]
        env2.windows_mod.WindowByName = lambda name: {"MetaPost": env2.window, "MetaPost_1": w1}.get(name)
        w1.activate()  # active window is the modal one
        path = Path(td) / "cap.png"
        orig_activate = env2.window.activate
        env2.window.activate = lambda: None  # activation does not take effect
        try:
            env2.worker.action_capture({"path": str(path), "model_id": "m0"})
            check("capture refuses inactive target window", False, "no error")
        except env2.worker.WorkerError as exc:
            check("capture refuses inactive target window", exc.code == "CAPTURE_TARGET_MISMATCH", exc.code)
        env2.window.activate = orig_activate
        env2.window.activate()
        out = env2.worker.action_capture({"path": str(path), "model_id": "m0",
                                          "expected": {"model_id": "m0", "window": "MetaPost",
                                                       "subcase": 107, "mode": 0}})
        check("capture binds to requested model/window and saves that window",
              out["scene"]["model_id"] == "m0" and out["scene"]["window"] == "MetaPost"
              and env2.window.saved == str(path) and w1.saved is None, out.get("scene"))
        try:
            env2.worker.action_capture({"path": str(path), "model_id": "m1",
                                        "expected": {"model_id": "m1", "subcase": 108}})
            check("capture rejects expected-state mismatch", False, "no error")
        except env2.worker.WorkerError as exc:
            check("capture rejects expected-state mismatch", exc.code == "CAPTURE_TARGET_MISMATCH", exc.code)

        env2.var_scale = "Varies"
        scale, raw, source = env2.worker._deformation_scale_readback()
        check("unreadable scale ('Varies') reported as unavailable/None",
              scale is None and raw == "Varies" and source == "unavailable", (scale, raw, source))


# --------------------------------------------------------- server-level tests -
class FakeJobManager:
    def __init__(self, tmp: Path, submit_fn, revision=5):
        self.session = {"session_id": "t1", "owned": True, "pid": None, "port": 0,
                        "window_id": None, "runtime_dir": str(tmp / "runtime"),
                        "revision": revision, "listen_scope": "loopback", "version": "25.0.0"}
        (tmp / "runtime").mkdir(parents=True, exist_ok=True)
        self.bridge = object()
        self.remote = types.SimpleNamespace(sock=object())
        self.submit_fn = submit_fn
        self.jobs = {}
        self.submits = 0
        self.saved_jobs = 0

    def submit(self, action, params, *, soft_wait=2.0, timeout=30.0, context=None):
        self.submits += 1
        return self.submit_fn(action, params, self, soft_wait, timeout)

    def request_sync(self, action, params=None, timeout=30.0, soft_wait=30.0):
        self.submits += 1
        if action == "focus":
            return {"ok": True, "data": {"was_active": True}}
        if action == "status":
            return {"ok": True, "data": self.last_status}
        if action == "animate":
            self.cleanup_actions.append(params)
            return {"ok": True, "data": {"action": params.get("action")}}
        return {"ok": True, "data": {}}

    def check_revision(self, expected):
        if expected is not None and int(expected) != int(self.session["revision"]):
            raise meta_session._StateChanged(expected, self.session["revision"], {"models": []})
        return {"ok": True, "data": {}}

    def _save_state(self):
        pass

    def get_job(self, jid):
        return self.jobs.get(jid)

    def save_job(self, job):
        self.saved_jobs += 1

    def job_status(self, jid):
        job = self.jobs.get(jid)
        if not job:
            return None
        return {"state": job.get("status"), "job_id": jid, "action": job.get("action"),
                "finished": job.get("status") in ("done", "error"),
                "result": job.get("result"), "error": job.get("error"),
                "elapsed": 0.1}


def _srv_install(manager, tmp: Path):
    srv.MANAGER = manager
    srv.LEDGER = ansa_ledger.OperationLedger(tmp / "ledger.json", max_records=4096)
    srv.out_root = lambda: (tmp / "out")
    (tmp / "out").mkdir(parents=True, exist_ok=True)


def test_server_query_resolution_and_view_evidence():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        status = {"active_window": "MetaPost", "models": [
            {"id": 0, "name": "a", "window": "MetaPost", "active": 1,
             "current": {"subcase": 107, "mode": 0, "function_label": "U"}}],
            "scalar_limits": [0, 1], "deformation_scale": None,
            "deformation_scale_raw": "Varies", "deformation_scale_source": "unavailable",
            "deformation_display": "on", "annotations": []}

        def submit(action, params, mgr, soft_wait, timeout):
            if action == "status":
                return {"state": "done", "finished": True, "job_id": "js",
                        "result": {"ok": True, "data": json.loads(json.dumps(status))}}
            if action == "query":
                return {"state": "done", "finished": True, "job_id": "jq",
                        "result": {"ok": True, "data": {"kind": "max", "value": 1.0,
                                                        "entity": {"type": "node", "id": 1}}}}
            if action == "view":
                return {"state": "done", "finished": True, "job_id": "jv",
                        "result": {"ok": True, "data": {"applied": {
                            "deformation_scale": None, "deformation_scale_requested": 20.0,
                            "deformation_scale_source": "unavailable",
                            "deformation_scale_raw": "Varies",
                            "deformation_scale_readback_ok": False,
                            "deformation_state": "deformed",
                            "view_readback": {"reference": [0, 0, 0]}}},
                            "state": {}}}
            return {"state": "done", "finished": True, "job_id": "jx",
                    "result": {"ok": True, "data": {}}}

        mgr = FakeJobManager(tmp, submit)
        mgr.last_status = status
        mgr.cleanup_actions = []
        _srv_install(mgr, tmp)
        r = json.loads(srv.meta_query(kind="max"))
        check("meta_query without model_id resolves active model m0",
              r.get("status") == "ok" and r.get("model_id") == "m0", r.get("error") or r.get("model_id"))
        # ambiguous active window -> structured error
        status["models"][0]["active"] = 0
        status["models"].append({"id": 2, "name": "b", "window": "MetaPost", "active": 0,
                                 "current": {"subcase": 107, "mode": 0, "function_label": "U"}})
        r = json.loads(srv.meta_query(kind="max"))
        check("meta_query without model_id with 2 models in active window -> structured FIELD_MISSING",
              r.get("status") == "error" and r["error"]["code"] == "FIELD_MISSING"
              and "models" in r["error"]["details"], r.get("error"))
        status["models"].pop()
        status["models"][0]["active"] = 1
        r = json.loads(srv.meta_view("m0", deformation_scale=20))
        data = r.get("data") or {}
        ap = data.get("applied") or {}
        check("unreadable deformation scale -> ok but display unverified, no requested echo",
              r.get("status") == "ok" and ap.get("deformation_scale") is None
              and ap.get("deformation_scale_requested") == 20.0
              and r["evidence"]["display"] == "unverified"
              and "deformation_display_unverified" in (data.get("evidence_notes") or []),
              {"applied": ap, "evidence": r.get("evidence"), "notes": data.get("evidence_notes")})


def test_server_capture_async_finalization():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        # make a valid 1300x760 gradient PNG using the bridge writer
        w, h = 1300, 760
        rows = bytearray()
        for y in range(h):
            rows.append(0)
            for x in range(w):
                rows.extend(((x * 255) // w, (y * 255) // h, 128))
        staged = tmp / "staged.png"
        meta_bridge._write_png_rgb(staged, w, h, bytes(rows))
        status = {"active_window": "MetaPost", "models": [
            {"id": 0, "name": "a", "window": "MetaPost", "active": 1,
             "current": {"subcase": 107, "mode": 0, "function_label": "U"}}],
            "scalar_limits": [0, 1], "deformation_scale": 20.0,
            "deformation_scale_source": "meta_variable", "annotations": []}

        def submit(action, params, mgr, soft_wait, timeout):
            if action == "status":
                return {"state": "done", "finished": True, "job_id": "js",
                        "result": {"ok": True, "data": json.loads(json.dumps(status))}}
            if action == "capture":
                job = {"job_id": "jcap", "action": "capture", "status": "running",
                       "started_at": 0, "finished_at": None, "result": None, "error": None,
                       "final_text": None, "context": None}
                mgr.jobs["jcap"] = job
                # stage PNG + mark job done (the worker already wrote the file)
                src = Path(params["path"])
                shutil.copyfile(staged, src)
                job["status"] = "done"
                job["finished_at"] = 1
                job["result"] = {"ok": True, "data": {
                    "path": str(src), "window": "MetaPost",
                    "scene_unchanged": True,
                    "scene": {"window": "MetaPost", "model_id": None, "target": {
                        "subcase": 107, "mode": 0, "function_label": "U"},
                        "models": [], "scalar_limits": [0, 1]},
                    "source": {"resultset_kind": "original",
                               "animation_pose_allowed": False},
                    "display_evidence": {"verified": True, "inferred_display": "on"},
                    "scene_after": {"window": "MetaPost", "model_id": None,
                                    "target": {"subcase": 107, "mode": 0,
                                               "function_label": "U"},
                                    "models": [], "scalar_limits": [0, 1]}}}
                return {"state": "running", "finished": False, "job_id": "jcap",
                        "action": "capture", "result": None, "error": None, "elapsed": 0.1}
            return {"state": "done", "finished": True, "job_id": "jx",
                    "result": {"ok": True, "data": {}}}

        mgr = FakeJobManager(tmp, submit)
        mgr.last_status = status
        mgr.cleanup_actions = []
        _srv_install(mgr, tmp)
        r = json.loads(srv.meta_capture(target="viewport", name="async_cap",
                                        operation_id="op-async-cap"))
        check("slow capture returns running + job_id",
              r.get("status") == "running" and r.get("job_id") == "jcap", r.get("status"))
        job = mgr.jobs["jcap"]
        check("running capture registered finalize context", bool(job.get("capture_ctx")))
        done = json.loads(srv.meta_status(job_id="jcap"))
        d = done.get("data") or {}
        pub = Path(d.get("path") or "")
        check("meta_status(job_id) finalizes capture, validates & publishes PNG + sidecar",
              done.get("status") == "ok" and pub.is_file()
              and pub.with_suffix(".json").is_file()
              and d.get("sha256") == hashlib.sha256(pub.read_bytes()).hexdigest()
              and d.get("width") == w and d.get("height") == h, done.get("error") or done.get("status"))
        rec = srv.LEDGER.reserve("op-async-cap", "meta_capture",
                                 ansa_ledger.fingerprint("meta_capture", {
                                     "target": "viewport", "name": "async_cap",
                                     "allow_window_fallback": False, "model_id": "",
                                     "expected_revision": None}))
        check("async capture ledger record is finished SUCCESS",
              rec is not None and rec.get("status") == "success", rec and rec.get("status"))
        again = json.loads(srv.meta_status(job_id="jcap"))
        check("repeated meta_status(job_id) returns cached final response without re-publishing",
              again.get("status") == "ok" and len(list((tmp / "out").rglob("async_cap*.png"))) == 1)


def test_server_animation_drift_detected():
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        calls = {"play": 0}
        drift_state = {"step": 0}

        def submit(action, params, mgr, soft_wait, timeout):
            if action == "status":
                drift_state["step"] += 1
                mode = 1 if drift_state["step"] == 1 else 6
                st = {"active_window": "MetaPost_1", "models": [
                    {"id": 1, "name": "modal", "window": "MetaPost_1", "active": 1,
                     "current": {"subcase": 109, "mode": mode, "resultset_id": 15}},
                    {"id": 0, "name": "static", "window": "MetaPost", "active": 0,
                     "current": {"subcase": 107, "mode": 0}}],
                    "annotations": [], "deformation_scale": None}
                return {"state": "done", "finished": True, "job_id": "js",
                        "result": {"ok": True, "data": st}}
            if action == "animate":
                calls["play"] += 1
                return {"state": "done", "finished": True, "job_id": "ja",
                        "result": {"ok": True, "data": {
                            "action": "play", "playing": True, "subcase": 109, "mode": 1,
                            "resumed": False, "base_reselected": True, "base_resultset_id": 11}}}
            return {"state": "done", "finished": True, "job_id": "jx",
                    "result": {"ok": True, "data": {}}}

        mgr = FakeJobManager(tmp, submit)
        mgr.cleanup_actions = []
        _srv_install(mgr, tmp)
        r = json.loads(srv.meta_animate("play", model_id="m1", operation_id="op-drift"))
        check("animation drift returns ANIMATION_DRIFT error",
              r.get("status") == "error" and r["error"]["code"] == "ANIMATION_DRIFT"
              and r["evidence"]["state"] == "unverified", r.get("error"))
        check("drift triggers cleanup stop on the model",
              any(a.get("action") == "stop" and a.get("model_id") == "m1"
                  for a in mgr.cleanup_actions), mgr.cleanup_actions)
        samples = r["error"]["details"].get("samples") or []
        check("drift details include the bad sample (mode 6)", any(s.get("mode") == 6 for s in samples), samples)


def test_async_open():
    with tempfile.TemporaryDirectory() as td:
        def submit(action, params, manager, soft_wait, timeout):
            manager.jobs["jopen"] = {"status": "running", "action": action, "params": params}
            return manager.job_status("jopen")

        mgr = FakeJobManager(Path(td), submit)
        _srv_install(mgr, Path(td))
        args = dict(result_path="sample.op2", units="mm,MPa", operation_id="slow-open")
        started = json.loads(srv.meta_open(**args))
        check("open yields pollable job", started.get("job_id") == "jopen"
              and started["status"] == "running")
        data = {"model_id": "m0", "nodes": 123, "elements": 42}
        mgr.jobs["jopen"].update(status="done", result={"ok": True, "data": data})
        done = json.loads(srv.meta_status(job_id="jopen"))
        check("polled open exposes model id and counts", done.get("model_id") == "m0"
              and done.get("data") == data and done.get("operation_id") == "slow-open", done)
        check("completed open can be polled repeatedly", json.loads(srv.meta_status(job_id="jopen")) == done)
        replay = json.loads(srv.meta_open(**args))
        check("completed open replay does not reload", replay.get("model_id") == "m0"
              and replay.get("replayed") and mgr.submits == 1, replay)


def test_demo_failure_aggregation():
    # Other installed distributions can also expose a top-level tools package.
    spec = importlib.util.spec_from_file_location("meta_demo", ROOT / "tools" / "meta_demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    f = demo.collect_failures(
        [{"tool": "meta_capture", "status": "error", "error": {"code": "LEDGER_ERROR"}},
         {"tool": "meta_status", "status": "ok"}],
        [{"check": "x", "ok": True}, {"check": "y", "ok": False, "detail": "bad"}],
        [{"kind": "artifact", "message": "sidecar missing"}])
    check("collect_failures counts failed step regardless of checks",
          any(x.get("kind") == "step" and (x.get("error") or {}).get("code") == "LEDGER_ERROR" for x in f)
          and len(f) == 3, f)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        summary, fails = demo.verify_artifacts(tmp, [], expected_screens=2, do_video=False, ffmpeg=None)
        check("verify_artifacts fails when screenshots are missing",
              any("expected 2 screenshots" in x.get("message", "") for x in fails), fails)


def main() -> int:
    test_worker_field_mapping()
    test_worker_query_follows_displayed_field()
    test_worker_stress_faces()
    test_worker_focus_and_capture()
    test_server_query_resolution_and_view_evidence()
    test_server_capture_async_finalization()
    test_server_animation_drift_detected()
    test_async_open()
    test_demo_failure_aggregation()
    print("\n%d checks, %d failed" % (CHECKS, FAILED))
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
