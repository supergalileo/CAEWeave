# -*- coding: utf-8 -*-
"""End-to-end META MCP demo / live acceptance runner with screen recording.

Drives the *real* MCP stdio server (``caeweave-meta``) through the 5 demo scenes:
  1 model load + isometric/fit
  2 torsion displacement contour (magnitude + X), 1x -> 20x, max node annotation, focus/fit
  3 von Mises stress contour: Top and Bottom, Top-only face, probe 66402, focus, fit
  4 multi-case switching 101..107 (legend/values/annotation clearing)
  5 modal shapes: SUBCASE 108 mode 7 / SUBCASE 109 mode 1, play/pause/resume/stop,
    cross-window playback without re-selecting

Every tool step must return ``status=ok``; any failed step, failed check or
artifact problem makes the run fail (non-zero exit).  The 11 screenshot
groups (PNG + sidecar JSON, hash/decode/model binding) and the encoded MP4
(decoded length/fps/frames) are verified independently at the end of the run.

Run:  python tools/meta_demo.py [--case-root <case>/caseModel/SubFrame/out] [--no-video]
                                  [--inject-capture-failure]
Outputs go to <repo>/out/meta/demo_<timestamp>/ (gitignored) plus MCP capture sidecars.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "meta_mcp_server.py"
DEFAULT_CASE = ROOT / "caseModel" / "SubFrame" / "out"
FFMPEG_RELATIVE = (
    r"Program Files\ShareX\ffmpeg.exe",
    r"bilidown\resources\bin\ffmpeg.exe",
    r"Program Files\AnsysEM\v231\Win64\ffmpeg.exe",
)
EXPECTED_SCREENSHOTS = 11


def _find_ffmpeg():
    """FFMPEG env var, PATH, then drive-letter x relative templates."""
    env = os.environ.get("FFMPEG", "")
    if env and Path(env).is_file():
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        for rel in FFMPEG_RELATIVE:
            cand = Path(drive + ":\\" + rel)
            if cand.is_file():
                return str(cand)
    return None


def _find_ffprobe(ffmpeg: str) -> str | None:
    if ffmpeg:
        sib = Path(ffmpeg).with_name("ffprobe.exe")
        if sib.is_file():
            return str(sib)
    found = shutil.which("ffprobe")
    return found or None


class ScreenRecorder(threading.Thread):
    def __init__(self, frames_dir: Path, interval: float = 0.25, size=(1280, 720)):
        super().__init__(daemon=True)
        self.frames_dir = frames_dir
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        self.interval = interval
        self.size = size
        self._stop_evt = threading.Event()
        self._active = threading.Event()
        self.count = 0
        self.error = None

    def run(self):
        try:
            from PIL import ImageGrab
        except Exception as exc:  # pragma: no cover
            self.error = "PIL unavailable: %s" % exc
            return
        while not self._stop_evt.is_set():
            if self._active.is_set():
                try:
                    im = ImageGrab.grab()
                    im = im.resize(self.size)
                    frame_path = self.frames_dir / ("f_%05d.jpg" % self.count)
                    im.save(str(frame_path), "JPEG", quality=80)
                    self.count += 1
                except Exception as exc:  # pragma: no cover
                    self.error = str(exc)
            self._stop_evt.wait(self.interval)

    def start_record(self):
        self._active.set()
        if not self.is_alive():
            self.start()

    def stop_record(self):
        self._active.clear()
        self._stop_evt.set()
        self.join(timeout=5)


class McpDriver:
    def __init__(self, session, recorder: ScreenRecorder, run_dir: Path):
        self.session = session
        self.rec = recorder
        self.run_dir = run_dir
        self.steps = []
        self.screens = []
        self.checks = []
        self.numeric = {}

    async def call(self, tool: str, args: dict, *, soft_timeout: float = 20.0,
                   note: str = "") -> dict:
        if args.get("operation_id"):
            args = dict(args)
            args["operation_id"] = "%s:%s" % (self.run_dir.name, args["operation_id"])
        t0 = time.time()
        try:
            res = await self.session.call_tool(tool, args)
            text = res.content[0].text if res.content else "{}"
            try:
                data = json.loads(text)
            except Exception:
                data = {"status": "error", "raw": text[:2000],
                        "error": {"code": "NON_JSON_RESPONSE", "message": text[:500]}}
        except Exception as exc:
            data = {"status": "exception", "raw": repr(exc),
                    "error": {"code": "TOOL_EXCEPTION", "message": repr(exc)}}
        if data.get("status") == "running":
            jid = data.get("job_id")
            deadline = time.time() + soft_timeout
            while data.get("status") == "running" and time.time() < deadline:
                await asyncio.sleep(0.4)
                res2 = await self.session.call_tool("meta_status", {"job_id": jid})
                data = json.loads(res2.content[0].text)
        dur = round(time.time() - t0, 2)
        entry = {"tool": tool, "args": args, "status": data.get("status"),
                 "duration_s": dur, "note": note}
        if data.get("status") != "ok":
            entry["error"] = data.get("error") or {"message": data.get("raw", "")[:400]}
        self.steps.append(entry)
        print("  [%5.2fs] %-14s %-22s -> %s%s" % (
            dur, tool, args.get("action") or args.get("kind") or args.get("field_id") or "",
            data.get("status"),
            (" " + str((data.get("error") or {}).get("code"))) if data.get("status") != "ok" else ""))
        return data

    async def step(self, tool: str, args: dict, *, pause: float = 0.0, **kw) -> dict:
        data = await self.call(tool, args, **kw)
        if pause:
            await asyncio.sleep(pause)
        return data

    async def expect_error(self, tool: str, args: dict, expected_code: str) -> dict:
        """Run a deliberate negative probe without counting it as a required step."""
        try:
            res = await self.session.call_tool(tool, args)
            data = json.loads(res.content[0].text if res.content else "{}")
        except Exception as exc:
            data = {"status": "exception", "raw": repr(exc)}
        code = (data.get("error") or {}).get("code")
        self.checks.append({"check": "negative probe %s rejected with %s" % (tool, expected_code),
                            "ok": data.get("status") == "error" and code == expected_code,
                            "detail": {"args": args, "error": data.get("error")}})
        print("  [%s] negative probe %s -> %s" % (
            "PASS" if data.get("status") == "error" and code == expected_code else "FAIL",
            tool, code))
        return data

    async def shot(self, name: str, *, pause: float = 1.3, model_id: str = "") -> dict:
        args = {"target": "viewport", "name": name, "operation_id": "demo-cap-" + name}
        if model_id:
            args["model_id"] = model_id
        data = await self.step("meta_capture", args, pause=pause)
        if data.get("status") == "ok":
            d = data.get("data") or {}
            src = Path(d["path"])
            dst = self.run_dir / "screenshots" / src.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dst)
            side = src.with_suffix(".json")
            if side.exists():
                shutil.copyfile(side, dst.with_suffix(".json"))
            scene = d.get("scene") or {}
            tgt = scene.get("target") or {}
            self.screens.append({"name": name, "path": str(dst).replace("\\", "/"),
                                 "source": d.get("path"),
                                 "sha256": d.get("sha256"),
                                 "width": d.get("width"), "height": d.get("height"),
                                 "bytes": d.get("bytes"), "method": d.get("method"),
                                 "scene_model_id": d.get("model_id"),
                                 "requested_model_id": model_id or None,
                                 "scene_window": d.get("window"),
                                 "scene_subcase": tgt.get("subcase"),
                                 "scene_mode": tgt.get("mode"),
                                 "scene_function_label": tgt.get("function_label"),
                                 "sidecar": str(dst.with_suffix(".json")).replace("\\", "/"),
                                 "sidecar_source": d.get("sidecar")})
        return data

    def check(self, name: str, ok: bool, detail=None):
        self.checks.append({"check": name, "ok": bool(ok), "detail": detail})
        print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                               "" if ok else "  detail=%r" % (detail,)))


def _close(a, b, abs_tol):
    return abs(float(a) - float(b)) <= abs_tol


def _probe_video(ffmpeg: str, video: Path) -> dict:
    """Decode-check the MP4 and measure its real duration/fps/frames."""
    out = {"path": str(video).replace("\\", "/"), "exists": video.is_file(),
           "decoder_ok": False, "duration_s": None, "fps": None, "width": None,
           "height": None, "frames": None, "codec": None, "probe_tool": None,
           "error": None}
    if not video.is_file():
        out["error"] = "missing video"
        return out
    ffprobe = _find_ffprobe(ffmpeg)
    try:
        if ffprobe:
            r = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                                "format=duration:stream=codec_name,width,height,r_frame_rate,nb_frames",
                                "-of", "json", str(video)], capture_output=True, timeout=60)
            if r.returncode == 0:
                info = json.loads(r.stdout.decode("utf-8", "replace"))
                st = (info.get("streams") or [{}])[0]
                fmt = info.get("format") or {}
                out["probe_tool"] = "ffprobe"
                out["duration_s"] = round(float(fmt.get("duration") or 0), 2)
                out["codec"] = st.get("codec_name")
                out["width"] = st.get("width")
                out["height"] = st.get("height")
                if st.get("nb_frames") not in (None, "N/A"):
                    out["frames"] = int(st["nb_frames"])
                rate = st.get("r_frame_rate") or ""
                if "/" in rate:
                    num, den = rate.split("/", 1)
                    out["fps"] = round(float(num) / float(den or 1), 2)
        else:
            r = subprocess.run([ffmpeg, "-i", str(video)], capture_output=True, timeout=60)
            txt = (r.stderr or b"").decode("utf-8", "replace")
            m = re.search(r"Duration:" r"\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
            if m:
                out["duration_s"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60
                                          + float(m.group(3)), 2)
            m = re.search(r"(?<![\d\[])(\d{2,5})x(\d{2,5})", txt)
            if m:
                out["width"], out["height"] = int(m.group(1)), int(m.group(2))
            m = re.search(r"([\d.]+)\s*fps", txt)
            if m:
                out["fps"] = float(m.group(1))
            if out.get("duration_s") and out.get("fps"):
                out["frames"] = int(round(out["duration_s"] * out["fps"]))
                out["frames_source"] = "estimated_from_duration_fps"
            out["probe_tool"] = "ffmpeg -i"
        dec = subprocess.run([ffmpeg, "-v", "error", "-i", str(video), "-f", "null", "-"],
                             capture_output=True, timeout=120)
        out["decoder_ok"] = dec.returncode == 0
        if dec.returncode != 0:
            out["error"] = (dec.stderr or b"").decode("utf-8", "replace")[-400:]
    except Exception as exc:
        out["error"] = "probe failed: %s" % exc
    return out


def collect_failures(steps, checks, artifact_failures=None, exception_text: str = "") -> list:
    """Every non-ok step, failed check and artifact problem counts as failure."""
    failures = []
    for s in steps or []:
        if s.get("status") != "ok":
            failures.append({"kind": "step", "tool": s.get("tool"),
                             "status": s.get("status"), "note": s.get("note"),
                             "error": s.get("error")})
    for c in checks or []:
        if not c.get("ok"):
            failures.append({"kind": "check", "check": c.get("check"),
                             "detail": c.get("detail")})
    for f in artifact_failures or []:
        failures.append(f)
    if exception_text:
        failures.append({"kind": "exception", "detail": exception_text[-1200:]})
    return failures


def verify_artifacts(run_dir: Path, screens: list, *, expected_screens: int,
                     do_video: bool, ffmpeg: str | None) -> tuple[dict, list]:
    """Independently verify PNG + sidecar groups and the encoded recording."""
    sys.path.insert(0, str(ROOT))
    from meta_bridge import validate_png, BridgeError

    summary = {"expected_screens": expected_screens, "screens": [],
               "video": None}
    failures = []
    if len(screens) != expected_screens:
        failures.append({"kind": "artifact",
                         "message": "expected %d screenshots, got %d"
                                    % (expected_screens, len(screens))})
    for s in screens:
        rec = {"name": s.get("name"), "ok": False}
        path = Path(s.get("path") or "")
        side = path.with_suffix(".json")
        try:
            if not path.is_file():
                raise AssertionError("PNG missing")
            info = validate_png(path)
            rec.update({"png_bytes": info["bytes"], "width": info["width"],
                        "height": info["height"], "sha256": info["sha256"]})
            if s.get("sha256") and info["sha256"] != s["sha256"]:
                raise AssertionError("PNG sha256 differs from capture response")
            if not side.is_file():
                raise AssertionError("sidecar JSON missing")
            sc = json.loads(side.read_text(encoding="utf-8"))
            if sc.get("sha256") != info["sha256"]:
                raise AssertionError("sidecar sha256 mismatch")
            if s.get("scene_model_id") and sc.get("model_id") != s["scene_model_id"]:
                raise AssertionError("sidecar model_id mismatch")
            if s.get("requested_model_id") and sc.get("model_id") != s["requested_model_id"]:
                raise AssertionError("sidecar model_id differs from requested model")
            if s.get("requested_model_id") and sc.get("requested_model_id") != s["requested_model_id"]:
                raise AssertionError("sidecar requested_model_id mismatch")
            chk = sc.get("scene_check") or {}
            if not chk.get("matched") or not chk.get("state_unchanged"):
                raise AssertionError("scene check not matched/unchanged")
            if not sc.get("window"):
                raise AssertionError("sidecar has no window binding")
            rec.update({"model_id": sc.get("model_id"), "window": sc.get("window"),
                        "subcase": (chk.get("captured_state") or {}).get("subcase"),
                        "mode": (chk.get("captured_state") or {}).get("mode"),
                        "sidecar_ok": True, "ok": True})
        except (AssertionError, BridgeError, Exception) as exc:
            rec["error"] = str(exc)
            failures.append({"kind": "artifact", "name": s.get("name"),
                             "message": str(exc)})
        summary["screens"].append(rec)
    if do_video:
        video = run_dir / "meta_demo_recording.mp4"
        if not ffmpeg:
            failures.append({"kind": "artifact", "message": "ffmpeg not found; cannot verify recording"})
            summary["video"] = {"error": "ffmpeg not found"}
        else:
            probe = _probe_video(ffmpeg, video)
            summary["video"] = probe
            if not probe.get("exists"):
                failures.append({"kind": "artifact", "message": "recording MP4 missing"})
            else:
                if not probe.get("decoder_ok"):
                    failures.append({"kind": "artifact",
                                     "message": "recording MP4 failed full decode: %s" % probe.get("error")})
                if not probe.get("duration_s") or probe["duration_s"] <= 1.0:
                    failures.append({"kind": "artifact", "message": "recording duration invalid: %r" % probe.get("duration_s")})
                if probe.get("frames") is not None and probe["frames"] <= 1:
                    failures.append({"kind": "artifact", "message": "recording has <=1 frame"})
                if probe.get("width") is None or probe.get("height") is None:
                    failures.append({"kind": "artifact", "message": "recording stream metadata unavailable"})
                elif probe["width"] < 1280 or probe["height"] < 720:
                    failures.append({"kind": "artifact",
                                     "message": "recording resolution too small: %sx%s"
                                                % (probe.get("width"), probe.get("height"))})
    return summary, failures


async def run_demo(case_root: Path, run_dir: Path, do_video: bool = True,
                   server_exe: str = "", inject_capture_failure: bool = False) -> int:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "screenshots").mkdir(parents=True, exist_ok=True)
    rec = ScreenRecorder(run_dir / "recording_frames", interval=0.25)
    static_op2 = case_root / "result" / "class5_static.op2"
    modal_op2 = case_root / "result" / "class5_modal.op2"
    json.loads((case_root / "result" / "results_summary.json").read_text(encoding="utf-8"))
    run_tag = run_dir.name
    run = {"started_at": time.time(), "run_dir": str(run_dir), "case_root": str(case_root),
           "run_tag": run_tag, "mcp_sdk": None, "injected_capture_failure": bool(inject_capture_failure)}
    rc = 0
    drv = None
    try:
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        if server_exe:
            params = StdioServerParameters(command=server_exe, args=[], env=env)
        else:
            params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                run["mcp_sdk"] = getattr(getattr(init, "serverInfo", None), "name", "caeweave-meta")
                tools = await session.list_tools()
                tool_names = sorted(t.name for t in tools.tools)
                run["tools"] = tool_names
                drv = McpDriver(session, rec, run_dir)
                drv.check("10 MCP tools registered",
                          set(tool_names) == {"meta_session", "meta_status", "meta_open", "meta_catalog",
                                              "meta_select", "meta_contour", "meta_view", "meta_query",
                                              "meta_animate", "meta_capture"}, tool_names)

                # --- clean previous session (if any) then launch fresh GUI ---
                prev = await drv.call("meta_session", {"action": "close"}, note="cleanup previous session")
                if prev.get("status") == "ok" and prev.get("data", {}).get("closed"):
                    await asyncio.sleep(2.5)
                print("== launch META GUI ==")
                launch = await drv.call("meta_session", {"action": "launch", "timeout": 90},
                                        soft_timeout=120, note="scene1: launch visible META GUI")
                if launch.get("status") != "ok":
                    await asyncio.sleep(3.0)
                    launch = await drv.call("meta_session", {"action": "launch", "timeout": 90},
                                            soft_timeout=120, note="scene1: retry launch META GUI")
                drv.check("scene1: meta_session launch ok", launch.get("status") == "ok", launch.get("error"))
                if launch.get("status") != "ok":
                    raise RuntimeError("META launch failed: %r" % (launch.get("error"),))
                ldata = launch.get("data") or {}
                drv.check("scene1: owned GUI session", ldata.get("owned") is True and ldata.get("window_id"),
                          {k: ldata.get(k) for k in ("owned", "window_id", "version")})
                drv.check("scene1: remote port loopback only", ldata.get("listen_scope") == "loopback",
                          ldata.get("listen_scope"))
                if do_video:
                    rec.start_record()
                await asyncio.sleep(1.0)

                # ---------------- Scene 1: model load ----------------
                print("== scene 1: load static model, isometric, fit ==")
                opened = await drv.step("meta_open", {"result_path": str(static_op2), "units": "mm,MPa",
                                                      "operation_id": "demo-open-static"},
                                        soft_timeout=120, pause=1.2)
                drv.check("scene1: open static op2 ok", opened.get("status") == "ok", opened.get("error"))
                m0 = opened.get("model_id")
                d = opened.get("data") or {}
                drv.check("scene1: 70589 nodes / 68164 shells (+ connectors = 70692 elements)",
                          d.get("nodes") == 70589 and d.get("elements") == 70692, d.get("nodes"))
                await drv.step("meta_catalog", {"model_id": m0, "kind": "cases", "limit": 50}, pause=0.3)
                vw = await drv.step("meta_view", {"model_id": m0, "orientation": "isometric", "fit": True,
                                                 "edges": False, "deformation_scale": 1,
                                                 "operation_id": "demo-view-iso"}, pause=1.2)
                drv.check("scene1: view readback present & deformation scale 1 verified",
                          ((vw.get("data") or {}).get("applied") or {}).get("deformation_scale") == 1.0
                          and (vw.get("evidence") or {}).get("display") == "verified",
                          {k: (vw.get("data") or {}).get("applied", {}).get(k)
                           for k in ("deformation_scale", "deformation_scale_readback_ok")})
                await drv.shot("01_scene1_model_isometric", model_id=m0)
                if inject_capture_failure:
                    # Deliberate fault injection: capture for a non-existent model
                    # must fail and make the whole run fail and exit non-zero.
                    await drv.step("meta_capture", {"target": "viewport", "name": "injected_failure",
                                                    "model_id": "m999",
                                                    "operation_id": "demo-inject-capture-failure"},
                                   pause=0.2)

                # ---------------- Scene 2: displacement ----------------
                print("== scene 2: torsion displacement, 1x -> 20x, max node annotation ==")
                sel = await drv.step("meta_select", {"model_id": m0, "case_id": "107", "field_id": "displacement",
                                                      "operation_id": "demo-select-107"}, pause=0.4)
                drv.check("scene2: selected SUBCASE 107", (sel.get("data") or {}).get("subcase") == 107, sel.get("error"))
                cont1 = await drv.step("meta_contour", {"model_id": m0, "field_id": "displacement",
                                                         "component": "magnitude",
                                                         "operation_id": "demo-contour-u-1x"}, pause=1.0)
                d = cont1.get("data") or {}
                drv.check("scene2: displacement legend max ~1.39308",
                          _close(d.get("range", {}).get("max", 0), 1.393080, 1e-4), d.get("range"))
                drv.check("scene2: contour returns the displayed label",
                          d.get("displayed_label") == "Displacements,Translational,Magnitude",
                          d.get("displayed_label"))
                q1 = await drv.step("meta_query", {"kind": "max", "model_id": m0}, pause=0.3)
                qd1 = q1.get("data") or {}
                drv.check("scene2: 1x max U = 1.393080 node 39486",
                          _close(qd1.get("value", 0), 1.3930803537368774, 1e-4)
                          and (qd1.get("entity") or {}).get("id") == 39486, qd1)
                await drv.shot("02_scene2_disp_1x", model_id=m0)
                # X-component contour: default query must follow the displayed component
                cx = await drv.step("meta_contour", {"model_id": m0, "field_id": "displacement",
                                                     "component": "x",
                                                     "operation_id": "demo-contour-ux"}, pause=0.5)
                qx = await drv.step("meta_query", {"kind": "max", "model_id": m0}, pause=0.25)
                qxd = qx.get("data") or {}
                drv.check("scene2: X contour default query uses X (0.07746039 @58236)",
                          _close(qxd.get("value", 0), 0.07746039, 1e-5)
                          and (qxd.get("entity") or {}).get("id") == 58236
                          and qxd.get("component") == "x",
                          {k: qxd.get(k) for k in ("value", "component", "entity")})
                drv.numeric["displacement_x_107"] = {
                    "value": qxd.get("value"), "node": (qxd.get("entity") or {}).get("id")}
                await drv.expect_error("meta_query",
                                       {"kind": "max", "model_id": m0, "component": "magnitude"},
                                       "FIELD_MISMATCH")
                await drv.step("meta_contour", {"model_id": m0, "field_id": "displacement",
                                                "component": "magnitude",
                                                "operation_id": "demo-contour-u-1x-restore"}, pause=0.5)
                rev_before_scale = (await drv.step("meta_status", {}, pause=0.1)).get("revision")
                v20 = await drv.step("meta_view", {"model_id": m0, "deformation_scale": 20,
                                                   "operation_id": "demo-view-scale20"}, pause=0.8)
                ap20 = (v20.get("data") or {}).get("applied") or {}
                scale_rb_ok = bool(ap20.get("deformation_scale_readback_ok") is True
                                   and ap20.get("deformation_scale") == 20
                                   and (v20.get("evidence") or {}).get("display") == "verified")
                scale_unverified_honest = bool(
                    ap20.get("deformation_scale_readback_ok") is False
                    and ap20.get("deformation_scale") is None
                    and (v20.get("evidence") or {}).get("display") == "unverified"
                    and "deformation_scale_readback_unavailable" in ((v20.get("data") or {}).get("evidence_notes") or []))
                drv.check("scene2: deformation scale requested 20; readback if readable, otherwise honestly unverified",
                          ap20.get("deformation_scale_requested") == 20
                          and (scale_rb_ok or scale_unverified_honest),
                          {k: ap20.get(k) for k in ("deformation_scale", "deformation_scale_requested",
                                                    "deformation_scale_readback_ok", "deformation_scale_source",
                                                    "deformation_scale_raw")})
                tmp20 = await drv.step("meta_capture", {"target": "viewport",
                                                        "name": "demo_scale20_unannotated",
                                                        "model_id": m0,
                                                        "operation_id": "demo-cap-scale20-unannotated"},
                                       pause=0.3)
                sha1x = drv.screens[-1].get("sha256") if drv.screens else None
                sha20 = (tmp20.get("data") or {}).get("sha256")
                drv.check("scene2: unannotated 20x viewport differs from 1x viewport (scale really applied)",
                          tmp20.get("status") == "ok" and bool(sha1x and sha20 and sha1x != sha20),
                          {"sha_1x": sha1x, "sha_20x": sha20})
                rev_after_scale = v20.get("revision")
                drv.check("scene2: scale change bumps revision (no silent scene change)",
                          isinstance(rev_before_scale, int) and isinstance(rev_after_scale, int)
                          and rev_after_scale > rev_before_scale,
                          {"before": rev_before_scale, "after": rev_after_scale})
                q2 = await drv.step("meta_query", {"kind": "max", "model_id": m0, "annotate": True,
                                                   "operation_id": "demo-q-max-u"},
                                    pause=0.4, soft_timeout=30)
                qd2 = q2.get("data") or {}
                drv.check("scene2: 20x value/node unchanged (scale affects shape only)",
                          _close(qd2.get("value", 0), qd1.get("value", -1), 1e-9)
                          and (qd2.get("entity") or {}).get("id") == 39486, qd2.get("value"))
                ann = qd2.get("annotation") or {}
                drv.check("scene2: annotation created & visible in GUI",
                          bool(ann.get("annotation_id")) and ann.get("visible_in_window") is True, ann)
                await drv.shot("03_scene2_disp_20x_max", model_id=m0)
                foc = await drv.step("meta_view", {"model_id": m0, "focus": "node:39486",
                                                   "operation_id": "demo-view-focus-node"}, pause=1.2)
                fd = ((foc.get("data") or {}).get("applied") or {}).get("focus") or {}
                drv.check("scene2: focus on node 39486 applied with readback verification",
                          fd.get("id") == 39486 and (fd.get("view") or {}).get("verified") is True,
                          foc.get("error") or fd.get("view"))
                await drv.shot("04_scene2_disp_focus", model_id=m0)
                await drv.step("meta_view", {"model_id": m0, "fit": True, "operation_id": "demo-view-fit"},
                               pause=0.9)

                # ---------------- Scene 3: stress ----------------
                print("== scene 3: shell von Mises stress (top&bottom, no averaging) ==")
                await drv.step("meta_view", {"model_id": m0, "deformation_scale": 0,
                                             "operation_id": "demo-view-undeformed"}, pause=0.5)
                cont = await drv.step("meta_contour", {"model_id": m0, "field_id": "stress",
                                                       "component": "von_mises", "position": "centroid",
                                                       "section": "max_top_bottom", "averaging": "none",
                                                       "operation_id": "demo-contour-mises"}, pause=1.0)
                sd = cont.get("data") or {}
                drv.check("scene3: stress field label = Stresses,Von Mises,Top and Bottom",
                          "Stresses,Von Mises,Top and Bottom" in (sd.get("scalar_labels_of_resultset") or [])
                          and sd.get("displayed_label") == "Stresses,Von Mises,Top and Bottom",
                          sd.get("scalar_labels_of_resultset"))
                drv.check("scene3: legend max ~75.054742 MPa",
                          _close(sd.get("range", {}).get("max", 0), 75.054742, 0.01), sd.get("range"))
                # Top-only contour/query consistency
                ctop = await drv.step("meta_contour", {"model_id": m0, "field_id": "stress",
                                                       "component": "von_mises", "position": "centroid",
                                                       "section": "top", "averaging": "none",
                                                       "operation_id": "demo-contour-mises-top"}, pause=0.6)
                tdisp = (ctop.get("data") or {}).get("displayed_label")
                qtop = await drv.step("meta_query", {"kind": "max", "model_id": m0}, pause=0.3)
                qtd = qtop.get("data") or {}
                drv.check("scene3: TOP contour displays Top face and default query returns TOP max 56.579319 @28725",
                          tdisp == "Stresses,Von Mises,Top"
                          and _close(qtd.get("value", 0), 56.579319, 0.01)
                          and (qtd.get("entity") or {}).get("id") == 28725
                          and qtd.get("section") == "top",
                          {"label": tdisp, "value": qtd.get("value"), "entity": qtd.get("entity")})
                drv.numeric["stress_top"] = {
                    "value": qtd.get("value"), "layer": qtd.get("layer"),
                    "entity": qtd.get("entity"), "section": qtd.get("section")}
                await drv.step("meta_contour", {"model_id": m0, "field_id": "stress",
                                                "component": "von_mises", "position": "centroid",
                                                "section": "max_top_bottom", "averaging": "none",
                                                "operation_id": "demo-contour-mises-back"}, pause=0.6)
                qs = await drv.step("meta_query", {"kind": "max", "model_id": m0, "annotate": True,
                                                   "operation_id": "demo-q-max-mises"},
                                    pause=0.5, soft_timeout=30)
                qsd = qs.get("data") or {}
                drv.check("scene3: raw shell max 75.054742 MPa at elem 23795 (bottom face)",
                          _close(qsd.get("value", 0), 75.054742, 0.01)
                          and (qsd.get("entity") or {}).get("id") == 23795
                          and qsd.get("layer") == "bottom",
                          {k: qsd.get(k) for k in ("value", "layer", "entity", "top", "bottom")})
                drv.numeric["stress_raw"] = {k: qsd.get(k) for k in ("value", "layer", "entity", "top", "bottom")}
                drv.numeric["stress_probe_23795"] = {"top": qsd.get("top"), "bottom": qsd.get("bottom")}
                probe66402 = await drv.step("meta_query", {"kind": "probe", "model_id": m0,
                                                           "entity": "element:66402",
                                                           "field_id": "stress", "section": "max_top_bottom"},
                                            pause=0.3)
                pd = probe66402.get("data") or {}
                drv.check("scene3: rigid-filtered reference scope probe elem 66402 = 51.786433 MPa (separate scope)",
                          _close(pd.get("value", 0), 51.786433, 0.01)
                          and _close(pd.get("top", 0), 35.567528, 0.01),
                          {k: pd.get(k) for k in ("value", "top", "bottom", "layer")})
                drv.numeric["stress_filtered_probe"] = {"value": pd.get("value"), "top": pd.get("top"),
                                                        "bottom": pd.get("bottom"), "entity": pd.get("entity")}
                foco = await drv.step("meta_view", {"model_id": m0, "focus": "element:23795",
                                                    "operation_id": "demo-view-focus-elem"}, pause=1.2)
                fod = ((foco.get("data") or {}).get("applied") or {}).get("focus") or {}
                drv.check("scene3: focus on hot-spot element 23795 applied with readback verification",
                          fod.get("id") == 23795 and (fod.get("view") or {}).get("verified") is True,
                          foco.get("error") or fod.get("view"))
                await drv.shot("05_scene3_stress_focus", model_id=m0)
                await drv.step("meta_view", {"model_id": m0, "fit": True, "operation_id": "demo-view-fit2"},
                               pause=0.9)
                await drv.shot("06_scene3_stress_full", model_id=m0)

                # ---------------- Scene 4: case switching ----------------
                print("== scene 4: switch cases 101..107 ==")
                case_values = {}
                for cid in range(101, 108):
                    await drv.step("meta_select", {"model_id": m0, "case_id": str(cid),
                                                   "field_id": "displacement",
                                                   "operation_id": "demo-switch-%d" % cid}, pause=0.25)
                    cc = await drv.step("meta_contour", {"model_id": m0, "field_id": "displacement",
                                                         "component": "magnitude",
                                                         "operation_id": "demo-contour-%d" % cid}, pause=0.35)
                    qq = await drv.step("meta_query", {"kind": "max", "model_id": m0,
                                                       "annotate": (cid == 101)},
                                        pause=0.25, soft_timeout=25)
                    qdd = qq.get("data") or {}
                    legend = (cc.get("data") or {}).get("range") or {}
                    case_values[cid] = {"max_u": qdd.get("value"),
                                        "node": (qdd.get("entity") or {}).get("id"),
                                        "legend": legend}
                    if cid == 101:
                        drv.check("scene4: SUBCASE 101 max U ~36.791374 node 28954",
                                  _close(qdd.get("value", 0), 36.791374, 1e-4)
                                  and (qdd.get("entity") or {}).get("id") == 28954, qdd)
                        await asyncio.sleep(0.6)
                        await drv.shot("07_scene4_case101", model_id=m0)
                    if cid == 102:
                        st = await drv.step("meta_status", {}, pause=0.2)
                        anns = (st.get("data") or {}).get("annotations") or []
                        drv.check("scene4: annotations from case 101 cleared after switching to 102",
                                  len(anns) == 0, anns)
                    await drv.step("meta_contour", {"model_id": m0, "field_id": "stress",
                                                    "component": "von_mises", "position": "centroid",
                                                    "section": "max_top_bottom", "averaging": "none",
                                                    "operation_id": "demo-contour-s-%d" % cid},
                                   pause=0.35)
                    await drv.step("meta_contour", {"model_id": m0, "field_id": "displacement",
                                                    "component": "magnitude",
                                                    "operation_id": "demo-contour-u2-%d" % cid},
                                   pause=0.25)
                drv.numeric["cases_displacement"] = case_values
                def _legend_ok(v):
                    u = v.get("max_u")
                    lm = (v.get("legend") or {}).get("max")
                    if u is None or lm is None or v.get("node") is None:
                        return False
                    return abs(float(lm) - float(u)) <= max(1e-4, abs(float(u)) * 0.001)
                case_ok = all(_legend_ok(v) for v in case_values.values())
                drv.check("scene4: all 7 cases refreshed legend max to match queried max and node",
                          case_ok, {str(k): {"u": v.get("max_u"), "legend": v.get("legend")}
                                    for k, v in case_values.items()})
                await drv.step("meta_select", {"model_id": m0, "case_id": "107",
                                               "field_id": "displacement",
                                               "operation_id": "demo-switch-back-107"}, pause=0.4)
                await drv.step("meta_contour", {"model_id": m0, "field_id": "displacement",
                                                "component": "magnitude", "operation_id": "demo-contour-107-final"},
                               pause=0.4)
                await drv.step("meta_query", {"kind": "max", "model_id": m0, "annotate": True,
                                              "operation_id": "demo-q-107-final"},
                               pause=0.5, soft_timeout=25)
                await drv.shot("08_scene4_case107", model_id=m0)

                # ---------------- Scene 5: modal ----------------
                print("== scene 5: modal shapes 108/109 + animation ==")
                mo = await drv.step("meta_open", {"result_path": str(modal_op2), "units": "mm,MPa",
                                                  "operation_id": "demo-open-modal"},
                                    soft_timeout=120, pause=1.2)
                drv.check("scene5: modal op2 opened in separate window (static kept)",
                          mo.get("status") == "ok" and (mo.get("data") or {}).get("analysis") == "modal"
                          and (mo.get("data") or {}).get("window") not in (None, "MetaPost"),
                          {k: (mo.get("data") or {}).get(k) for k in ("analysis", "window")})
                m1 = mo.get("model_id")
                cat = await drv.step("meta_catalog", {"model_id": m1, "kind": "cases", "limit": 10}, pause=0.2)
                items = (cat.get("data") or {}).get("items") or []
                freqs = {}
                for c in items:
                    for md in c.get("modes") or []:
                        freqs[(c["case_id"], md["mode"])] = md["frequency"]
                drv.numeric["modal_frequencies"] = {"%s-%s" % k: v for k, v in freqs.items()}
                drv.check("scene5: SUBCASE 108 mode 7 ~71.11725 Hz",
                          _close(freqs.get((108, 7), 0), 71.11725, 0.001), freqs.get((108, 7)))
                drv.check("scene5: SUBCASE 109 mode 1 ~27.608 Hz",
                          _close(freqs.get((109, 1), 0), 27.608, 0.001), freqs.get((109, 1)))
                await drv.step("meta_catalog", {"model_id": m1, "kind": "frames", "case_id": "108",
                                                "limit": 20}, pause=0.2)
                # 108 mode 7
                s108 = await drv.step("meta_select", {"model_id": m1, "case_id": "108", "mode": 7,
                                                      "operation_id": "demo-select-108-7"}, pause=0.4)
                d108 = s108.get("data") or {}
                drv.check("scene5: selected 108/7 frequency 71.11725",
                          _close(d108.get("frequency", 0), 71.11725, 0.001), d108.get("frequency"))
                await drv.step("meta_view", {"model_id": m1, "orientation": "isometric", "fit": True,
                                             "deformation_scale": 10, "operation_id": "demo-view-m1"},
                               pause=0.8)
                p1 = await drv.step("meta_animate", {"action": "play", "model_id": m1, "speed": 25,
                                                     "operation_id": "demo-anim-108-play"}, pause=1.6)
                p1d = p1.get("data") or {}
                drv.check("scene5: 108/7 animation played and stayed on 108/7 in all stability samples",
                          p1.get("status") == "ok" and p1d.get("stable") is True
                          and all((s.get("subcase"), s.get("mode")) == (108, 7)
                                  for s in (p1d.get("stability_samples") or [])),
                          {"samples": p1d.get("stability_samples"), "error": p1.get("error")})
                await drv.step("meta_animate", {"action": "pause", "model_id": m1,
                                                "operation_id": "demo-anim-108-pause"}, pause=0.5)
                st = await drv.step("meta_status", {}, pause=0.2)
                cur = next((m.get("current") for m in (st.get("data") or {}).get("models", [])
                            if m.get("model_id") == m1), {}) or {}
                drv.check("scene5: 108/7 paused still on SUBCASE 108 mode 7",
                          cur.get("subcase") == 108 and cur.get("mode") == 7, cur)
                await drv.shot("09_scene5_108_mode7_paused", model_id=m1)
                await drv.step("meta_animate", {"action": "play", "model_id": m1,
                                                "operation_id": "demo-anim-108-resume"}, pause=1.0)
                await drv.step("meta_animate", {"action": "pause", "model_id": m1,
                                                "operation_id": "demo-anim-108-pause2"}, pause=0.3)
                stp = await drv.step("meta_animate", {"action": "stop", "model_id": m1,
                                                      "operation_id": "demo-anim-108-stop"}, pause=0.3)
                drv.check("scene5: stop restored base state",
                          bool((stp.get("data") or {}).get("restored_base_state")), stp.get("data"))
                # Cross-window drift regression: operate the static model, then play m1
                # directly WITHOUT re-selecting the mode (old failure showed 109/6, 108/7).
                await drv.step("meta_select", {"model_id": m0, "case_id": "107", "field_id": "displacement",
                                               "operation_id": "demo-cross-select-m0"}, pause=0.3)
                await drv.step("meta_contour", {"model_id": m0, "field_id": "displacement",
                                                "component": "magnitude",
                                                "operation_id": "demo-cross-contour-m0"}, pause=0.3)
                await drv.step("meta_view", {"model_id": m0, "orientation": "isometric", "fit": True,
                                             "operation_id": "demo-cross-view-m0"}, pause=0.4)
                pcw = await drv.step("meta_animate", {"action": "play", "model_id": m1, "speed": 20,
                                                      "operation_id": "demo-anim-cross-play"},
                                     pause=0.8)
                pcwd = pcw.get("data") or {}
                drv.check("scene5: cross-window play without re-select re-locks base 108/7 and never drifts",
                          pcw.get("status") == "ok" and pcwd.get("stable") is True
                          and pcwd.get("base_reselected") is True
                          and all((s.get("subcase"), s.get("mode")) == (108, 7)
                                  for s in (pcwd.get("stability_samples") or [])),
                          {"samples": pcwd.get("stability_samples"), "error": pcw.get("error")})
                await drv.step("meta_animate", {"action": "pause", "model_id": m1,
                                                "operation_id": "demo-anim-cross-pause"}, pause=0.3)
                await drv.step("meta_animate", {"action": "stop", "model_id": m1,
                                                "operation_id": "demo-anim-cross-stop"}, pause=0.3)
                # 109 mode 1
                s109 = await drv.step("meta_select", {"model_id": m1, "case_id": "109", "mode": 1,
                                                      "operation_id": "demo-select-109-1"}, pause=0.4)
                d109 = s109.get("data") or {}
                drv.check("scene5: selected 109/1 frequency 27.608",
                          _close(d109.get("frequency", 0), 27.608, 0.001), d109.get("frequency"))
                await drv.step("meta_view", {"model_id": m1, "orientation": "isometric", "fit": True,
                                             "deformation_scale": 10, "operation_id": "demo-view-m1b"},
                               pause=0.8)
                p109 = await drv.step("meta_animate", {"action": "play", "model_id": m1, "speed": 25,
                                                       "operation_id": "demo-anim-109-play"}, pause=1.5)
                p109d = p109.get("data") or {}
                drv.check("scene5: 109/1 animation stayed on 109/1 in all stability samples",
                          p109.get("status") == "ok" and p109d.get("stable") is True
                          and all((s.get("subcase"), s.get("mode")) == (109, 1)
                                  for s in (p109d.get("stability_samples") or [])),
                          {"samples": p109d.get("stability_samples"), "error": p109.get("error")})
                await drv.step("meta_animate", {"action": "pause", "model_id": m1,
                                                "operation_id": "demo-anim-109-pause"}, pause=0.5)
                await drv.shot("10_scene5_109_mode1_paused", model_id=m1)
                # verify resume changes pose then final hold on paused pose
                await drv.step("meta_animate", {"action": "play", "model_id": m1,
                                                "operation_id": "demo-anim-109-resume"}, pause=1.0)
                await drv.step("meta_animate", {"action": "pause", "model_id": m1,
                                                "operation_id": "demo-anim-109-pause2"}, pause=0.4)
                stf = await drv.step("meta_status", {}, pause=0.2)
                curf = next((m.get("current") for m in (stf.get("data") or {}).get("models", [])
                             if m.get("model_id") == m1), {}) or {}
                drv.check("scene5: final paused state is SUBCASE 109 mode 1",
                          curf.get("subcase") == 109 and curf.get("mode") == 1, curf)
                fin = await drv.shot("11_scene5_final_109_mode1", pause=0.4, model_id=m1)
                s1 = (drv.screens[-2] if len(drv.screens) >= 2 else {}).get("sha256")
                s2 = drv.screens[-1].get("sha256") if drv.screens else None
                drv.check("scene5: resumed pose differs from first pause (animation really moved)",
                          bool(s1 and s2 and s1 != s2), {"paused": s1, "resumed": s2})
                st = await drv.step("meta_status", {}, pause=0.2)
                sd = st.get("data") or {}
                drv.check("scene5: static model preserved after modal scene",
                          any(m.get("model_id") == m0 for m in sd.get("models", [])), None)
                drv.check("scene5: final active window is modal window with 109/1",
                          (st.get("data") or {}).get("active_window") == (mo.get("data") or {}).get("window"),
                          (st.get("data") or {}).get("active_window"))
                drv.numeric["displacement_107"] = {"value": qd2.get("value"),
                                                   "node": (qd2.get("entity") or {}).get("id")}
                drv.numeric["displacement_101"] = case_values.get(101, {})
                run["checks"] = drv.checks
                run["steps"] = drv.steps
                run["screenshots"] = drv.screens
                run["numeric"] = drv.numeric
                run["tools"] = tool_names
                run["session"] = launch.get("data")
                pending = [c for c in drv.checks if not c["ok"]]
                print("\nchecks: %d passed / %d total (artifact verification follows)"
                      % (len(drv.checks) - len(pending), len(drv.checks)))
    except Exception:
        run["exception"] = traceback.format_exc()
        print(run["exception"])
        rc = 1
    finally:
        if rec.is_alive():
            rec.stop_record()
        run["finished_at"] = time.time()
        run["script_duration_s"] = round(run["finished_at"] - run["started_at"], 1)
        run["recorded_frames"] = rec.count
        run["recording_error"] = rec.error
        if drv is not None:
            run.setdefault("checks", drv.checks)
            run.setdefault("steps", drv.steps)
            run.setdefault("screenshots", drv.screens)
            run.setdefault("numeric", drv.numeric)
        video = None
        ffmpeg = _find_ffmpeg() if do_video else None
        if ffmpeg and rec.count > 1:
            video = run_dir / "meta_demo_recording.mp4"
            cmd = [ffmpeg, "-y", "-framerate", "4", "-i", str(run_dir / "recording_frames" / "f_%05d.jpg"),
                   "-vf", "scale=1280:720", "-r", "12", "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "26", "-pix_fmt", "yuv420p", str(video)]
            try:
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
                if video.exists():
                    run["recording"] = str(video).replace("\\", "/")
                else:
                    video = None
            except Exception as exc:
                run["recording_error"] = "ffmpeg failed: %s" % exc
                video = None
        if video is None and rec.count > 1:
            try:
                from PIL import Image
                frames = sorted((run_dir / "recording_frames").glob("f_*.jpg"))
                step = max(1, len(frames) // 120)
                imgs = [Image.open(f).convert("P", palette=Image.ADAPTIVE) for f in frames[::step]]
                gif = run_dir / "meta_demo_recording.gif"
                imgs[0].save(gif, save_all=True, append_images=imgs[1:], duration=250, loop=0)
                run["recording"] = str(gif).replace("\\", "/")
            except Exception as exc:
                run["recording_error"] = "gif fallback failed: %s" % exc
            if do_video:
                run["recording_error"] = (run.get("recording_error") or "") + "; MP4 was not produced"
        art_summary, art_failures = verify_artifacts(
            run_dir, run.get("screenshots", []), expected_screens=EXPECTED_SCREENSHOTS,
            do_video=do_video, ffmpeg=ffmpeg)
        run["artifact_verification"] = art_summary
        run["video_duration_s"] = ((art_summary.get("video") or {}).get("duration_s")
                                   if do_video else None)
        run["video_probe"] = art_summary.get("video")
        failures = collect_failures(run.get("steps", []), run.get("checks", []),
                                    art_failures, run.get("exception", ""))
        run["failed_checks"] = [c for c in run.get("checks", []) if not c.get("ok")]
        run["failed_steps"] = [{"tool": s.get("tool"), "status": s.get("status"),
                                "note": s.get("note"), "error": s.get("error")}
                               for s in run.get("steps", []) if s.get("status") != "ok"]
        run["failures"] = failures
        run["all_passed"] = not failures
        if failures:
            rc = 1
        print("overall: %s | steps %d (failed %d) | checks %d (failed %d) | artifacts failed %d"
              % ("PASS" if run["all_passed"] else "FAIL",
                 len(run.get("steps", [])), len(run["failed_steps"]),
                 len(run.get("checks", [])), len(run["failed_checks"]), len(art_failures)))
        if do_video and art_summary.get("video"):
            vp = art_summary["video"]
            print("video: duration %ss @ %s fps, %sx%s, frames %s, decoder_ok=%s"
                  % (vp.get("duration_s"), vp.get("fps"), vp.get("width"), vp.get("height"),
                     vp.get("frames"), vp.get("decoder_ok")))
        for f in failures[:20]:
            print("FAILURE:", json.dumps(f, ensure_ascii=False)[:500])
        (run_dir / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
        (run_dir / "numeric_results.json").write_text(
            json.dumps(run.get("numeric", {}), ensure_ascii=False, indent=1), encoding="utf-8")
        print("run dir:", run_dir)
        print("recording:", run.get("recording") or run.get("recording_error"))
    return rc


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case-root", default=str(DEFAULT_CASE))
    ap.add_argument("--no-video", action="store_true",
                    help="Skip desktop recording and video encoding. Keep META viewport captures.")
    ap.add_argument("--out", default="")
    ap.add_argument("--server-exe", default="", help="path to installed caeweave-meta.exe")
    ap.add_argument("--inject-capture-failure", action="store_true",
                    help="deliberately fail one capture; the whole run must fail (non-zero exit)")
    args = ap.parse_args()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    run_dir = Path(args.out) if args.out else (ROOT / "out" / "meta" / ("demo_" + stamp))
    rc = asyncio.run(run_demo(Path(args.case_root), run_dir, do_video=not args.no_video,
                              server_exe=args.server_exe,
                              inject_capture_failure=args.inject_capture_failure))
    try:
        run = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        print("screenshots:", len(run.get("screenshots", [])))
        for c in run.get("checks", []):
            print("  %s %s" % ("OK  " if c["ok"] else "FAIL", c["check"]))
        print("all_passed:", run.get("all_passed"), "failures:", len(run.get("failures", [])))
    except Exception:
        pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
