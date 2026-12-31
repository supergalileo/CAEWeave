# -*- coding: utf-8 -*-
"""CAEWeave META MCP server - drive BETA CAE META (GUI) for CAE post-processing.

This is the ``caeweave-meta`` stdio server (MCP).  It is a *lightweight*
connector: it does not render anything itself.  It controls one visible META
GUI session through META's official remote control and delegates every
engineering action to META's own Python API (``meta.*``) and session commands.
All numbers returned come from live read-back inside META, never from a
reference table.

Tools (10): ``meta_session`` ``meta_status`` ``meta_open`` ``meta_catalog``
``meta_select`` ``meta_contour`` ``meta_view`` ``meta_query`` ``meta_animate``
``meta_capture``.

Conventions (shared with the ANSA connector):
* stdio carries MCP only; logs go to stderr / ``logs/meta_server.log``.
* mutating calls accept ``operation_id`` and are recorded in an idempotent
  ledger (``.meta_mcp_ledger.json``) before anything is sent to META.
* every response carries layered ``evidence`` (transport / state / display /
  engineering); ``engineering`` is never auto-promoted.
* state-dependent calls accept ``expected_revision``; if the live META state
  changed underneath (e.g. the engineer switched load case by hand) the call
  stops with ``STATE_CHANGED`` and reports the current scene.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
import traceback
from pathlib import Path
from typing import Any

try:
    from mcp.server.fastmcp import FastMCP as _ServerClass
    MCP_SDK_SERIES = "1.x (FastMCP)"
except ModuleNotFoundError:
    try:
        from mcp.server.mcpserver import MCPServer as _ServerClass
        MCP_SDK_SERIES = "2.x (MCPServer)"
    except ModuleNotFoundError as _mcp_error:  # pragma: no cover
        raise SystemExit(
            "No usable MCP SDK: %s\n"
            "Install either series: pip install 'mcp>=1.2.0' (1.x or 2.x)\n"
            % _mcp_error) from _mcp_error

from ansa_ledger import (
    FAILED, SUCCESS, UNKNOWN, LedgerError, OperationConflict,
    OperationLedger, OperationOutcomeUnknown, fingerprint, new_operation_id,
)
from meta_bridge import (BridgeError, capture_window_png, decode_png_with_pillow,
                         find_windows, validate_png)
from meta_session import (LOG_DIR, SERVER_DIR, STATE_FILE, SessionManager,
                          _StateChanged, _bring_window_visible,
                          _bridge_error_from_job, _public_state,
                          discover_meta_installs, out_root, resolve_meta_home)

SERVER_NAME = "caeweave-meta"
CAPABILITIES = [
    "meta_gui_session", "static_op2", "modal_op2", "deformation_scale",
    "scalar_contour", "view_orientation_fit_focus", "part_visibility",
    "nodal_element_query", "extremum_annotation", "modal_animation",
    "native_viewport_capture", "window_capture_fallback",
    "odb_p1_reserved",
]

INSTRUCTIONS = """\
轻量级 META MCP 后处理连接器（CAEWeave）。
先 meta_session(action='launch') 启动可见 META GUI；meta_open 加载结果；meta_catalog 查看工况/模态/字段；
meta_select 切换工况/模态；meta_contour 显示云图；meta_view 调整视角/变形倍率/零件显示；
meta_query 取值/极值并可在 GUI 中标注；meta_animate 播放模态振型；meta_capture 保存真实 META 截图。
所有数值来自 META 实时回读；修改现场的操作建议带 operation_id，依赖当前现场的调用带 expected_revision。
"""

mcp = _ServerClass(SERVER_NAME, instructions=INSTRUCTIONS)
MANAGER = SessionManager()
LEDGER_PATH = Path(os.environ.get("META_MCP_LEDGER_FILE")
                   or (SERVER_DIR / ".meta_mcp_ledger.json"))
LEDGER = OperationLedger(LEDGER_PATH, max_records=4096)


# ------------------------------------------------------------------ helpers ---
def _log(msg: str) -> None:
    print("[meta-mcp] " + msg, file=sys.stderr, flush=True)


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1, default=str)


def _evidence(transport: str = "ack", state: str = "verified",
              display: str = "unverified", engineering: str = "unverified") -> dict:
    return {"transport": transport, "state": state,
            "display": display, "engineering": engineering}


def _session_brief() -> dict:
    s = MANAGER.session or {}
    return {"session_id": s.get("session_id"), "revision": int(s.get("revision") or 0)}


def _error(code: str, message: str, details: dict | None = None, *,
           session_id: str | None = None, revision: int | None = None,
           job_id: str | None = None, operation_id: str | None = None,
           model_id: str | None = None, evidence: dict | None = None) -> str:
    s = MANAGER.session or {}
    body = {
        "status": "error",
        "session_id": session_id if session_id is not None else s.get("session_id"),
        "revision": revision if revision is not None else int(s.get("revision") or 0),
        "error": {"code": code, "message": message, "details": details or {}},
        "evidence": evidence or _evidence(transport="none", state="unverified"),
    }
    if job_id:
        body["job_id"] = job_id
    if operation_id:
        body["operation_id"] = operation_id
    if model_id:
        body["model_id"] = model_id
    return _json(body)


def _ok(data: Any, *, session_id: str | None = None, model_id: str | None = None,
        operation_id: str | None = None, evidence: dict | None = None,
        extra: dict | None = None) -> str:
    s = MANAGER.session or {}
    body = {
        "status": "ok",
        "session_id": session_id if session_id is not None else s.get("session_id"),
        "model_id": model_id,
        "revision": int(s.get("revision") or 0),
        "data": data,
        "evidence": evidence or _evidence(),
    }
    if operation_id:
        body["operation_id"] = operation_id
    if extra:
        body.update(extra)
    return _json(body)


def _running(job_view: dict, *, action: str, operation_id: str | None = None,
             model_id: str | None = None, evidence: dict | None = None) -> str:
    s = MANAGER.session or {}
    body = {
        "status": "running",
        "session_id": s.get("session_id"),
        "model_id": model_id,
        "revision": int(s.get("revision") or 0),
        "job_id": job_view["job_id"],
        "data": {"job_id": job_view["job_id"], "action": action,
                 "elapsed": job_view.get("elapsed"), "finished": False},
        "evidence": evidence or _evidence(transport="ack", state="pending"),
    }
    if operation_id:
        body["operation_id"] = operation_id
    body["next"] = "call meta_status(job_id='%s') to read the final result" % job_view["job_id"]
    return _json(body)


def _ensure_session(session_id: str = "") -> dict:
    s = MANAGER.session
    if not s:
        raise BridgeError("NOT_CONNECTED",
                          "no META session; call meta_session(action='launch') first")
    if session_id and str(session_id) != str(s.get("session_id")):
        raise BridgeError("SESSION_LOST",
                          "session_id %r is not the active session (%s)" % (session_id, s.get("session_id")))
    ferr = MANAGER.fault_error() if hasattr(MANAGER, "fault_error") else None
    if ferr is not None:
        raise ferr
    if MANAGER.bridge is None or MANAGER.remote is None or MANAGER.remote.sock is None:
        if not MANAGER._live_socket():
            raise BridgeError("SESSION_LOST",
                              "META session %s is no longer reachable" % s.get("session_id"))
    return s


def _ledger_reserve(tool: str, operation_id: str | None, params: dict) -> dict | None:
    if not operation_id:
        return None
    fp = fingerprint(tool, params)
    try:
        rec = LEDGER.reserve(operation_id, tool, fp)
    except OperationConflict as exc:
        raise BridgeError("ID_CONFLICT", str(exc))
    except OperationOutcomeUnknown as exc:
        raise BridgeError("OUTCOME_UNKNOWN", str(exc))
    except LedgerError as exc:
        raise BridgeError("LEDGER_ERROR", str(exc))
    return rec


def _ledger_finish(operation_id: str | None, status: str, summary: str = "",
                   error: str = "", elapsed: float | None = None,
                   extra: dict | None = None) -> None:
    if not operation_id:
        return
    try:
        LEDGER.finish(operation_id, status, summary=summary, error=error,
                      elapsed=elapsed, extra=extra)
    except Exception:
        pass


def _replay_response(rec: dict, operation_id: str) -> str:
    stored = (rec.get("extra") or {}).get("response") or {}
    body = dict(stored)
    body["status"] = "ok"
    body["replayed"] = True
    cur_rev = int((MANAGER.session or {}).get("revision") or 0)
    stored_rev = body.get("revision")
    body["still_current"] = (stored_rev == cur_rev)
    body["operation_id"] = operation_id
    body["note"] = ("identical operation_id + params replayed from ledger; META was not touched"
                    + ("" if body["still_current"] else "; scene has changed since it ran"))
    return _json(body)


def _run_worker(action: str, params: dict, *, timeout: float = 30.0,
                soft_wait: float = 2.0) -> dict:
    """Submit a worker action; returns either {state: done, result} or {running}."""
    try:
        return MANAGER.submit(action, params, soft_wait=soft_wait, timeout=timeout)
    except BridgeError:
        raise
    except Exception as exc:
        raise BridgeError("META_INTERNAL", "%s: %s" % (type(exc).__name__, exc))



def _focus_model(model_id: str) -> None:
    """Bring the 3D window that owns ``model_id`` to the internal active state.

    META needs the owning window active before case/contour/view commands take
    effect. Window activation is applied between two script executions (event
    loop), so a short settle pause is used only when the window actually
    changed. Focus alone does not change the revision.
    """
    if not model_id:
        return
    try:
        resp = MANAGER.request_sync("focus", {"model_id": model_id}, timeout=10.0, soft_wait=10.0)
        if isinstance(resp, dict) and (resp.get("data") or {}).get("was_active") is False:
            time.sleep(0.08)
    except BridgeError:
        pass


def _refresh_revision(expected_revision: int | None) -> None:
    MANAGER.check_revision(expected_revision)


def _sync_state() -> dict:
    """Round-trip a status snapshot so META's event loop settles queued commands.

    META applies some display commands asynchronously; reading back through a
    second worker call guarantees the returned legend limits / deformation
    scale / revision describe the settled scene, not the pre-command one.
    """
    view = MANAGER.submit("status", {}, soft_wait=10.0, timeout=15.0)
    if view.get("finished") and view.get("state") == "done":
        return (view.get("result") or {}).get("data") or {}
    return {}


def _worker_sync(action: str, params: dict, timeout: float = 15.0) -> dict:
    """Run a short worker action synchronously and return its response dict."""
    view = MANAGER.submit(action, params, soft_wait=min(timeout, 10.0), timeout=timeout)
    if not view.get("finished"):
        jid = view.get("job_id")
        rec = MANAGER.get_job(jid) if hasattr(MANAGER, "get_job") else None
        if rec is not None and rec.get("event") is not None:
            rec["event"].wait(timeout)
            try:
                view = MANAGER._job_view(rec)
            except Exception:
                pass
    if not view.get("finished"):
        raise BridgeError("OUTCOME_UNKNOWN",
                          "worker action %s did not finish (job %s)" % (action, view.get("job_id")),
                          {"job_id": view.get("job_id")})
    if view.get("state") == "error":
        raise _bridge_error_from_job(view)
    res = view.get("result") or {}
    if not res.get("ok"):
        err = res.get("error") or {}
        raise BridgeError(err.get("code") or "META_INTERNAL",
                          err.get("message") or "worker action failed", err.get("details") or {})
    return res


def _display_probe(model_id: str, requested_scale: float | None = None) -> dict:
    params = {"model_id": model_id}
    if requested_scale is not None:
        params["requested_scale"] = float(requested_scale)
    resp = _worker_sync("display_probe", params, timeout=15.0)
    return resp.get("data") or {}


def _probe_summary(probe: dict | None) -> dict | None:
    if not isinstance(probe, dict):
        return None
    return {k: probe.get(k) for k in (
        "verified", "inferred_display", "observed_scale", "scale_requested",
        "scale_matches_request", "contradicts_request", "reason",
        "resultset_id", "resultset_kind", "generate_sequence", "node_id",
        "tolerance", "residual_undeformed", "residual_requested_scale",
        "original_screen", "expected_deformed_screen", "observed_endpoint",
        "method") if k in probe}


def _resolve_model_id(model_id: str) -> str:
    """Return an explicit model_id or resolve the active window's single model.

    Raises a structured FIELD_MISSING when the active window holds several
    models and none can be identified unambiguously - never guesses.
    """
    if model_id and str(model_id).strip():
        return str(model_id).strip()
    st = _sync_state()
    active = st.get("active_window")
    models = st.get("models") or []
    own = [m for m in models if m.get("window") == active]
    if len(own) == 1:
        return "m%d" % int(own[0]["id"])
    active_models = [m for m in own if m.get("active")]
    if len(active_models) == 1:
        return "m%d" % int(active_models[0]["id"])
    if len(models) == 1:
        return "m%d" % int(models[0]["id"])
    raise BridgeError(
        "FIELD_MISSING",
        "model_id is required: the active window %r does not hold a unique model" % active,
        {"active_window": active,
         "models": [{"model_id": "m%d" % int(m["id"]), "window": m.get("window"),
                     "active": m.get("active"), "name": m.get("name")} for m in models],
         "hint": "pass model_id (e.g. 'm0')"})


# --------------------------------------------------------------- 1. session ---
@mcp.tool()
def meta_session(action: str, version: str = "", port: int = 0,
                 timeout: int = 90, operation_id: str = "") -> str:
    """Start / attach / detach / close a META GUI session.

    action: launch | attach | detach | close.
    launch starts the official full META GUI (meta_post64.bat, no -b) with a
    localhost remote-control port and returns session_id/version/owner/window_id.
    attach connects only to an explicitly given listening port that answers the
    handshake. detach leaves META running; close only works on instances
    started by this server.
    """
    action = (action or "").strip().lower()
    params = {"action": action, "version": version, "port": port}
    try:
        rec = _ledger_reserve("meta_session", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
    except BridgeError as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    t0 = time.time()
    try:
        if action == "launch":
            res = MANAGER.launch(version=version or "", port=port or None,
                                 timeout=float(timeout))
            data = {"session_id": res["session_id"], "version": res.get("version"),
                    "owner": "owned" if res.get("owned") else "external",
                    "owned": bool(res.get("owned")), "pid": res.get("pid"),
                    "port": res.get("port"), "window_id": res.get("window_id"),
                    "window_title": res.get("window_title"),
                    "window_maximized": res.get("window_zoom"),
                    "listen_scope": res.get("listen_scope"),
                    "reused": res.get("reused", False),
                    "home": res.get("home"), "capabilities": CAPABILITIES}
            out = _ok(data, operation_id=operation_id or None,
                      evidence=_evidence(transport="ack", state="verified", display="verified"))
            _ledger_finish(operation_id or None, SUCCESS, "META launched", elapsed=time.time() - t0,
                           extra={"response": json.loads(out), "revision": (MANAGER.session or {}).get("revision")})
            return out
        if action == "attach":
            if not port:
                return _error("META_NOT_FOUND", "attach requires an explicit port",
                              operation_id=operation_id or None)
            res = MANAGER.attach(port, timeout=float(timeout or 15))
            data = {"session_id": res["session_id"], "version": res.get("version"),
                    "owner": "external", "owned": False, "pid": res.get("pid"),
                    "port": res.get("port"), "window_id": res.get("window_id"),
                    "window_title": res.get("window_title"),
                    "listen_scope": res.get("listen_scope"),
                    "capabilities": CAPABILITIES}
            out = _ok(data, operation_id=operation_id or None,
                      evidence=_evidence(transport="ack", state="verified", display="unverified"))
            _ledger_finish(operation_id or None, SUCCESS, "attached", elapsed=time.time() - t0,
                           extra={"response": json.loads(out)})
            return out
        if action == "detach":
            if not MANAGER.session:
                return _ok({"detached": True, "note": "no active session"},
                           operation_id=operation_id or None)
            res = MANAGER.detach()
            out = _ok(res, operation_id=operation_id or None,
                      evidence=_evidence(transport="ack", state="verified"))
            _ledger_finish(operation_id or None, SUCCESS, "detached", elapsed=time.time() - t0,
                           extra={"response": json.loads(out)})
            return out
        if action == "close":
            if not MANAGER.session:
                return _ok({"closed": False, "note": "no active session"},
                           operation_id=operation_id or None)
            res = MANAGER.close()
            out = _ok(res, operation_id=operation_id or None,
                      evidence=_evidence(transport="ack", state="verified"))
            _ledger_finish(operation_id or None, SUCCESS, "closed", elapsed=time.time() - t0,
                           extra={"response": json.loads(out)})
            return out
        return _error("FIELD_MISSING", "action must be launch|attach|detach|close",
                      {"supported": ["launch", "attach", "detach", "close"]},
                      operation_id=operation_id or None)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, FAILED, error=exc.message)
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    except Exception as exc:
        _log("meta_session crashed: %s" % traceback.format_exc())
        _ledger_finish(operation_id or None, UNKNOWN, error=str(exc))
        return _error("META_INTERNAL", "%s: %s" % (type(exc).__name__, exc),
                      operation_id=operation_id or None)


def _open_response(view: dict, operation_id: str | None, result_path: str) -> str:
    """Use the same model and ledger contract for direct and polled opens."""
    resp = view.get("result") or {}
    data = resp.get("data") or {}
    if view.get("state") != "done" or not resp.get("ok") or not data.get("model_id"):
        err = view.get("error") or resp.get("error") or {}
        code = err.get("code", "META_INTERNAL")
        message = err.get("message", "open returned no model identifier")
        _ledger_finish(operation_id, UNKNOWN if code == "OUTCOME_UNKNOWN" else FAILED, error=message)
        return _error(code, message, err.get("details"), operation_id=operation_id,
                      job_id=view.get("job_id"))
    out = _ok(data, model_id=data["model_id"], operation_id=operation_id,
              evidence=_evidence(transport="ack", state="verified", display="verified"),
              extra={"job_id": view["job_id"]} if view.get("job_id") else None)
    body = json.loads(out)
    _ledger_finish(operation_id, SUCCESS, "opened %s" % result_path,
                   elapsed=view.get("elapsed"), extra={"response": body, "revision": body["revision"]})
    return out


# ---------------------------------------------------------------- 2. status ---
@mcp.tool()
def meta_status(session_id: str = "", job_id: str = "") -> str:
    """Report META installs/capabilities (disconnected) or live session state.

    With job_id: report that job's progress/final result.
    Connected: visibility, windows, models, current case/frame/field, legend
    limits, deformation scale, annotations, revision, job results.
    """
    try:
        if job_id:
            info = MANAGER.job_status(job_id)
            if info is None:
                return _error("JOB_NOT_FOUND", "unknown job_id %r" % job_id, job_id=job_id)
            if info.get("finished"):
                job = MANAGER.get_job(job_id) if hasattr(MANAGER, "get_job") else None
                if job is not None and job.get("action") == "open":
                    if not job.get("final_text"):
                        job["final_text"] = _open_response(
                            info, job.get("open_operation_id"), job["params"]["result_path"])
                        MANAGER.save_job(job)
                    return job["final_text"]
                if job is not None and job.get("action") == "capture" and job.get("capture_ctx"):
                    txt = job.get("final_text")
                    if not txt:
                        view = {"state": job.get("status"), "result": job.get("result"),
                                "error": job.get("error")}
                        txt = _capture_postprocess(view, job["capture_ctx"])
                        job["final_text"] = txt
                        try:
                            MANAGER.save_job(job)
                        except Exception:
                            pass
                    return txt
                res = info.get("result")
                if info.get("state") == "done" and res and res.get("ok"):
                    data = res.get("data")
                    return _ok({"job_id": job_id, "action": info.get("action"),
                                "data": data, "elapsed": info.get("elapsed"),
                                "state_snapshot": _public_state(res.get("state") or {})},
                               evidence=_evidence(transport="ack", state="verified",
                                                  display="verified"))
                err = info.get("error") or (res or {}).get("error") or {}
                return _error(err.get("code", "META_INTERNAL"),
                              err.get("message", "job failed"), err.get("details"),
                              job_id=job_id)
            return _json({"status": "running", "session_id": (MANAGER.session or {}).get("session_id"),
                          "revision": int((MANAGER.session or {}).get("revision") or 0),
                          "job_id": job_id, "data": {"job_id": job_id,
                          "action": info.get("action"), "elapsed": info.get("elapsed"),
                          "state": info.get("state")},
                          "evidence": _evidence(transport="ack", state="pending")})

        if not MANAGER.session:
            home, installs = resolve_meta_home("")
            return _ok({
                "connected": False,
                "meta_found": home is not None,
                "selected_home": str(home) if home else None,
                "installations": installs,
                "capabilities": CAPABILITIES,
                "mcp_sdk": MCP_SDK_SERIES,
                "out_root": str(out_root()),
                "next": "call meta_session(action='launch') to start a visible META GUI",
            }, evidence=_evidence(transport="none", state="unverified"))

        _ensure_session(session_id)
        view = _run_worker("status", {}, timeout=15.0, soft_wait=10.0)
        if not view.get("finished") or view.get("state") == "running":
            return _running(view, action="status")
        if view.get("state") == "error":
            err = view.get("error") or {}
            return _error(err.get("code", "META_INTERNAL"), err.get("message", "status failed"),
                          err.get("details"), session_id=session_id or None)
        resp = view["result"]
        data = resp.get("data") or {}
        s = MANAGER.session or {}
        jobs = [MANAGER._job_view(j) for j in list(MANAGER.jobs.values())[-5:]]
        body = {
            "connected": True,
            "session": {k: s.get(k) for k in ("session_id", "version", "owned", "pid", "port",
                                              "window_id", "window_title", "window_zoom",
                                              "listen_scope", "home")},
            "revision": int(s.get("revision") or 0),
            "app": data.get("app"),
            "windows": data.get("windows"),
            "active_window": data.get("active_window"),
            "models": data.get("models"),
            "scalar_limits": data.get("scalar_limits"),
            "fringe_style": data.get("fringe_style"),
            "fringe_settings": data.get("fringe_settings"),
            "deform_display": data.get("deform_display"),
            "deformation_scale": data.get("deformation_scale"),
            "deformation_scale_raw": data.get("deformation_scale_raw"),
            "deformation_scale_source": data.get("deformation_scale_source"),
            "deformation_display": data.get("deformation_display"),
            "deformation_probe": data.get("deformation_probe"),
            "animation": data.get("animation"),
            "annotations": data.get("annotations"),
            "our_annotations": data.get("our_annotations"),
            "jobs": jobs,
        }
        active_models = [m for m in (data.get("models") or [])
                         if m.get("window") == data.get("active_window")]
        display_ok = all(bool(m.get("deformation_display_verified")) for m in active_models)
        return _ok(body, session_id=s.get("session_id"),
                   evidence=_evidence(transport="ack", state="verified",
                                      display="verified" if display_ok else "unverified"))
    except _StateChanged as exc:
        return _error(exc.code, exc.message, exc.details)
    except BridgeError as exc:
        return _error(exc.code, exc.message, exc.details)
    except Exception as exc:
        _log("meta_status crashed: %s" % traceback.format_exc())
        return _error("META_INTERNAL", "%s: %s" % (type(exc).__name__, exc))


# ------------------------------------------------------------------ 3. open ---
@mcp.tool()
def meta_open(result_path: str, model_path: str = "", units: str = "",
              session_id: str = "", timeout: int = 300, operation_id: str = "") -> str:
    """Load a result file (OptiStruct OP2) into META, keeping existing models.

    result_path: absolute path to .op2 (static or modal).
    model_path: optional matching FEM (.fem/.nas) when the OP2 carries no geometry.
    units: explicit unit declaration e.g. 'mm,MPa' (stored with the model).
    Reopening the same file reuses the loaded model.
    """
    try:
        _ensure_session(session_id)
    except BridgeError as exc:
        return _error(exc.code, exc.message, exc.details, session_id=session_id or None)
    params = {"result_path": result_path, "model_path": model_path, "units": units}
    try:
        rec = _ledger_reserve("meta_open", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
    except BridgeError as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    try:
        view = _run_worker("open", params, timeout=float(timeout), soft_wait=2.0)
        if not view.get("finished") or view.get("state") == "running":
            job = MANAGER.get_job(view["job_id"])
            if job is not None:
                job["open_operation_id"] = operation_id or None
            return _running(view, action="open", operation_id=operation_id or None)
        return _open_response(view, operation_id or None, result_path)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, UNKNOWN if exc.code == "OUTCOME_UNKNOWN" else FAILED,
                       error=exc.message)
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)


# --------------------------------------------------------------- 4. catalog ---
@mcp.tool()
def meta_catalog(model_id: str, kind: str, case_id: str = "",
                 cursor: int = 0, limit: int = 50, session_id: str = "") -> str:
    """List cases / steps / frames / fields / parts of a loaded model.

    kind: cases | steps | frames | fields | parts. For frames pass case_id.
    Returns real names, stable ids, frequencies/times, paginated (limit<=200).
    """
    try:
        _ensure_session(session_id)
        limit = max(1, min(int(limit or 50), 200))
        params = {"model_id": model_id, "kind": kind, "case_id": case_id or None,
                  "cursor": int(cursor or 0), "limit": limit}
        view = _run_worker("catalog", params, timeout=30.0, soft_wait=8.0)
        if not view.get("finished") or view.get("state") == "running":
            return _running(view, action="catalog", model_id=model_id)
        if view.get("state") == "error":
            err = view.get("error") or {}
            return _error(err.get("code", "META_INTERNAL"), err.get("message", "catalog failed"),
                          err.get("details"))
        data = (view["result"].get("data")) or {}
        return _ok(data, model_id=model_id,
                   evidence=_evidence(transport="ack", state="verified", display="unverified"))
    except BridgeError as exc:
        return _error(exc.code, exc.message, exc.details)


# ---------------------------------------------------------------- 5. select ---
@mcp.tool()
def meta_select(model_id: str, case_id: str, mode: int | None = None,
                frame_id: int | None = None, field_id: str = "",
                session_id: str = "", expected_revision: int | None = None,
                operation_id: str = "") -> str:
    """Activate a result state (case/mode) and clear annotations created by this tool.

    case_id: solver subcase id (e.g. 107, 108, 109). For modal results pass mode
    (or frame_id=step/mode). Returns read-back ids, label, frequency/time.
    """
    try:
        _ensure_session(session_id)
        params = {"model_id": model_id, "case_id": str(case_id), "mode": mode,
                  "frame_id": frame_id, "field_id": field_id}
        rec = _ledger_reserve("meta_select", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
        _refresh_revision(expected_revision)
        _focus_model(model_id)
        view = _run_worker("select", {**params, "expected_revision": expected_revision},
                           timeout=30.0, soft_wait=2.0)
        if not view.get("finished") or view.get("state") == "running":
            return _running(view, action="select", model_id=model_id,
                            operation_id=operation_id or None)
        if view.get("state") == "error":
            err = view.get("error") or {}
            _ledger_finish(operation_id or None, FAILED, error=err.get("message", ""))
            return _error(err.get("code", "META_INTERNAL"), err.get("message", "select failed"),
                          err.get("details"), operation_id=operation_id or None)
        data = view["result"].get("data") or {}
        _sync_state()
        notes = []
        probe_d = _display_probe(model_id, data.get("deformation_scale_requested"))
        probe = probe_d.get("probe") or {}
        data["deformation_probe"] = _probe_summary(probe)
        data["deformation_display"] = probe.get("inferred_display") or "unknown"
        data["deformation_display_verified"] = bool(probe.get("verified"))
        if probe.get("verified"):
            data["deformation_scale"] = float(data.get("deformation_scale_requested") or 0.0)
            data["deformation_scale_source"] = "visual_pointer_probe"
            data["deformation_scale_readback_ok"] = True
        else:
            data["deformation_scale"] = None
            data["deformation_scale_source"] = "visual_pointer_probe_unverified"
            data["deformation_scale_readback_ok"] = False
            notes.append("deformation_display_unverified")
        if notes:
            data["evidence_notes"] = notes
        out = _ok(data, model_id=model_id, operation_id=operation_id or None,
                  evidence=_evidence(transport="ack", state="verified",
                                     display="verified" if probe.get("verified") else "unverified"))
        _ledger_finish(operation_id or None, SUCCESS, "selected case %s" % case_id,
                       extra={"response": json.loads(out),
                              "revision": (MANAGER.session or {}).get("revision")})
        return out
    except _StateChanged as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, FAILED, error=exc.message)
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)


# --------------------------------------------------------------- 6. contour ---
@mcp.tool()
def meta_contour(model_id: str, field_id: str, component: str = "",
                 position: str = "", section: str = "", averaging: str = "",
                 range: dict | None = None, session_id: str = "",
                 expected_revision: int | None = None, operation_id: str = "") -> str:
    """Display a scalar contour on the current case/mode.

    field_id: 'displacement' (component magnitude|x|y|z, nodal) or
    'stress' (component von_mises, position centroid, section
    max_top_bottom|top|bottom, averaging none) or 'off' to hide.
    range: optional fixed legend {'min':a,'max':b} or {'auto':true}.
    Returns field/component/layer/averaging/unit/legend limits read back from META.
    """
    try:
        _ensure_session(session_id)
        params = {"model_id": model_id, "field_id": field_id, "component": component,
                  "position": position, "section": section, "averaging": averaging,
                  "range": range}
        rec = _ledger_reserve("meta_contour", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
        _refresh_revision(expected_revision)
        _focus_model(model_id)
        view = _run_worker("contour", params, timeout=60.0, soft_wait=2.0)
        if not view.get("finished") or view.get("state") == "running":
            return _running(view, action="contour", model_id=model_id,
                            operation_id=operation_id or None)
        if view.get("state") == "error":
            err = view.get("error") or {}
            _ledger_finish(operation_id or None, FAILED, error=err.get("message", ""))
            return _error(err.get("code", "META_INTERNAL"), err.get("message", "contour failed"),
                          err.get("details"), operation_id=operation_id or None)
        data = view["result"].get("data") or {}
        st = _sync_state()
        if data.get("display") == "on":
            prev = data.get("previous_limits")
            want_auto = bool((data.get("range") or {}).get("auto"))
            lim = st.get("scalar_limits")
            # fixed->auto must be proven by settled read-back, not the stale value
            if want_auto and isinstance(prev, list) and len(prev) == 2:
                deadline = time.time() + 1.2
                while time.time() < deadline and isinstance(lim, list) and len(lim) == 2 \
                        and abs(float(lim[0]) - float(prev[0])) < 1e-12 \
                        and abs(float(lim[1]) - float(prev[1])) < 1e-12:
                    time.sleep(0.12)
                    st = _sync_state()
                    lim = st.get("scalar_limits")
            if isinstance(lim, list) and len(lim) == 2 and data.get("range"):
                data["range"]["min"], data["range"]["max"] = float(lim[0]), float(lim[1])
                data["range"]["readback"] = "settled_state"
                data["range"]["fringe_srange_set"] = (st.get("fringe_settings") or {}).get("srange_set")
            if st.get("fringe_style"):
                data["fringe_style"] = st.get("fringe_style")
            if st.get("fringe_settings"):
                data["fringe_settings"] = st.get("fringe_settings")
            probe_d = _display_probe(model_id, 0.0)
            probe = probe_d.get("probe") or {}
            data["deformation_probe"] = _probe_summary(probe)
            data["deformation_display"] = probe.get("inferred_display") or "unknown"
            data["deformation_display_verified"] = bool(probe.get("verified"))
            if probe.get("contradicts_request"):
                _ledger_finish(operation_id or None, FAILED,
                               error="undeformed display contradicted by pointer probe")
                return _error("DEFORM_DISPLAY_MISMATCH",
                              "the geometry is still drawn deformed after requesting undeformed (0x) display",
                              {"probe": _probe_summary(probe),
                               "current_resultset": data.get("displayed_label")},
                              operation_id=operation_id or None, model_id=model_id,
                              evidence=_evidence(transport="ack", state="verified", display="unverified"))
            if probe.get("verified"):
                data["deformation_scale"] = 0.0
                data["deformation_scale_source"] = "visual_pointer_probe"
                data["deformation_scale_readback_ok"] = True
                data["deformation_state"] = "undeformed"
            else:
                data["deformation_scale"] = None
                data["deformation_scale_source"] = "visual_pointer_probe_unverified"
                data["deformation_scale_readback_ok"] = False
                data["evidence_notes"] = ["deformation_display_unverified"]
        display_ev = "verified" if data.get("deformation_display_verified") else "unverified"
        out = _ok(data, model_id=model_id, operation_id=operation_id or None,
                  evidence=_evidence(transport="ack", state="verified", display=display_ev))
        _ledger_finish(operation_id or None, SUCCESS, "contour %s" % field_id,
                       extra={"response": json.loads(out),
                              "revision": (MANAGER.session or {}).get("revision")})
        return out
    except _StateChanged as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, FAILED, error=exc.message)
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)


# ------------------------------------------------------------------ 7. view ---
def _parse_visibility(visibility: str) -> dict | None:
    if not visibility:
        return None
    v = visibility.strip()
    if v.startswith("{"):
        try:
            return json.loads(v)
        except ValueError:
            pass
    low = v.lower()
    if low in ("restore", "all", "reset"):
        return {"action": "restore"}
    m = re.match(r"^isolate\s*[:(]?\s*([0-9,\s]+)\)?$", v, flags=re.I)
    if m:
        ids = [int(x) for x in re.findall(r"\d+", m.group(1))]
        return {"action": "isolate", "part_ids": ids}
    m = re.match(r"^isolate\s+(.+)$", v, flags=re.I)
    if m:
        ids = [int(x) for x in re.findall(r"\d+", m.group(1))]
        return {"action": "isolate", "part_ids": ids}
    raise BridgeError("FIELD_MISSING",
                      "visibility must be 'isolate(part_id,..)' or 'restore'")


@mcp.tool()
def meta_view(model_id: str, orientation: str = "", fit: bool = False,
              deformation_scale: float | None = None, edges: bool | None = None,
              focus: str = "", visibility: str = "", session_id: str = "",
              expected_revision: int | None = None, operation_id: str = "") -> str:
    """Change camera/display: orientation(iso/front/top/right/left/back/bottom),
    fit, deformation_scale (0=undeformed, positive=factor), edges on/off,
    focus ('node:39486' / 'element:23795'), visibility ('isolate(1,2)'/'restore').
    Only explicitly passed parameters change. Returns applied/read-back values.
    """
    try:
        _ensure_session(session_id)
        vis = _parse_visibility(visibility)
        params = {"model_id": model_id, "orientation": orientation,
                  "fit": bool(fit), "deformation_scale": deformation_scale,
                  "edges": edges, "focus": focus, "visibility": vis}
        rec = _ledger_reserve("meta_view", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
        _refresh_revision(expected_revision)
        _focus_model(model_id)
        worker_params = dict(params)
        worker_params["fit"] = bool(fit)
        view = _run_worker("view", worker_params, timeout=45.0, soft_wait=2.0)
        if not view.get("finished") or view.get("state") == "running":
            return _running(view, action="view", model_id=model_id,
                            operation_id=operation_id or None)
        if view.get("state") == "error":
            err = view.get("error") or {}
            _ledger_finish(operation_id or None, FAILED, error=err.get("message", ""))
            return _error(err.get("code", "META_INTERNAL"), err.get("message", "view failed"),
                          err.get("details"), operation_id=operation_id or None)
        data = view["result"].get("data") or {}
        st = _sync_state()
        applied = data.get("applied") or {}
        unverified = []
        if "deformation_scale_requested" in applied:
            requested = float(applied.get("deformation_scale_requested"))
            probe_d = _display_probe(model_id, requested)
            probe = probe_d.get("probe") or {}
            applied["deformation_probe"] = _probe_summary(probe)
            data["deformation_probe"] = _probe_summary(probe)
            applied["deformation_display"] = probe.get("inferred_display") or "unknown"
            data["deformation_display"] = probe.get("inferred_display") or "unknown"
            applied["deformation_display_verified"] = bool(probe.get("verified"))
            data["deformation_display_verified"] = bool(probe.get("verified"))
            applied["deformation_scale_raw"] = st.get("deformation_scale_raw",
                                                       applied.get("deformation_scale_raw"))
            if probe.get("contradicts_request"):
                _ledger_finish(operation_id or None, FAILED,
                               error="deformation display contradicts requested factor")
                return _error("DEFORM_DISPLAY_MISMATCH",
                              "displayed deformation state contradicts requested scale %s" % requested,
                              {"probe": _probe_summary(probe), "requested_scale": requested},
                              operation_id=operation_id or None, model_id=model_id,
                              evidence=_evidence(transport="ack", state="verified", display="unverified"))
            if probe.get("verified") and probe.get("scale_matches_request"):
                applied["deformation_scale"] = requested
                applied["deformation_scale_source"] = "visual_pointer_probe"
                applied["deformation_scale_readback_ok"] = True
            else:
                applied["deformation_scale"] = None
                applied["deformation_scale_source"] = "visual_pointer_probe_unverified"
                applied["deformation_scale_readback_ok"] = False
                unverified.append("deformation_display_unverified")
            data["deformation_state"] = applied.get("deformation_state")
        if applied.get("focus"):
            if not ((applied["focus"].get("view") or {}).get("verified") is True):
                unverified.append("focus_readback_unverified")
        if "view_readback" not in applied:
            unverified.append("view_readback_unavailable")
        if st.get("active_window"):
            data["active_window"] = st.get("active_window")
        if unverified:
            data["evidence_notes"] = unverified
        out = _ok(data, model_id=model_id, operation_id=operation_id or None,
                  evidence=_evidence(transport="ack", state="verified",
                                     display="unverified" if unverified else "verified"))
        _ledger_finish(operation_id or None, SUCCESS, "view updated",
                       extra={"response": json.loads(out),
                              "revision": (MANAGER.session or {}).get("revision")})
        return out
    except _StateChanged as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, FAILED, error=exc.message)
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)


# ----------------------------------------------------------------- 8. query ---
@mcp.tool()
def meta_query(kind: str, model_id: str = "", scope: str = "all",
               entity: str = "", annotate: bool = False, field_id: str = "",
               component: str = "", section: str = "", session_id: str = "",
               expected_revision: int | None = None, operation_id: str = "") -> str:
    """Probe or find min/max of the current field, optionally annotate in GUI.

    kind: probe | min | max. entity: 'node:39486' or 'element:23795' (probe).
    scope: all | visible. Current field comes from the active state/contour
    (displacement magnitude/components or shell von Mises, top&bottom taken
    as the larger face). annotate=true writes a persistent META annotation.
    """
    try:
        _ensure_session(session_id)
        model_id = _resolve_model_id(model_id)
        params = {"kind": kind, "model_id": model_id, "scope": scope, "entity": entity,
                  "annotate": bool(annotate), "field_id": field_id,
                  "component": component, "section": section}
        rec = _ledger_reserve("meta_query", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
        _refresh_revision(expected_revision)
        _focus_model(model_id)
        view = _run_worker("query", params, timeout=45.0, soft_wait=2.0)
        if not view.get("finished") or view.get("state") == "running":
            return _running(view, action="query", model_id=model_id or None,
                            operation_id=operation_id or None)
        if view.get("state") == "error":
            err = view.get("error") or {}
            _ledger_finish(operation_id or None, FAILED, error=err.get("message", ""))
            return _error(err.get("code", "FIELD_MISSING"), err.get("message", "query failed"),
                          err.get("details"), operation_id=operation_id or None)
        data = view["result"].get("data") or {}
        if annotate and data.get("annotation"):
            st = _sync_state()
            ids = [a.get("id") for a in (st.get("annotations") or [])]
            data["annotation"]["visible_in_window"] = data["annotation"]["annotation_id"] in ids
        out = _ok(data, model_id=model_id or None, operation_id=operation_id or None,
                  evidence=_evidence(transport="ack", state="verified",
                                     display="verified" if data.get("annotation") else "unverified"))
        if annotate:
            _ledger_finish(operation_id or None, SUCCESS, "query %s annotated" % kind,
                           extra={"response": json.loads(out),
                                  "revision": (MANAGER.session or {}).get("revision")})
        elif operation_id:
            _ledger_finish(operation_id or None, SUCCESS, "query %s" % kind,
                           extra={"response": json.loads(out),
                                  "revision": (MANAGER.session or {}).get("revision")})
        return out
    except _StateChanged as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, FAILED, error=exc.message)
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)


# --------------------------------------------------------------- 9. animate ---
@mcp.tool()
def meta_animate(action: str, model_id: str = "", speed: int = 0,
                 session_id: str = "", expected_revision: int | None = None,
                 operation_id: str = "") -> str:
    """Play / pause / stop the modal mode-shape animation of the current mode.

    Requires a modal resultset selected with meta_select. play re-selects and
    locks the original base resultset before starting; the server samples the
    state after starting and stops/restores the view if the case/mode drifts
    (ANIMATION_DRIFT). pause freezes the pose; stop halts and resets.
    speed = fps (optional).
    """
    try:
        _ensure_session(session_id)
        action = (action or "").strip().lower()
        if action not in ("play", "pause", "stop"):
            return _error("FIELD_MISSING", "action must be play|pause|stop",
                          {"supported": ["play", "pause", "stop"]},
                          operation_id=operation_id or None)
        model_id = _resolve_model_id(model_id)
        params = {"model_id": model_id, "action": action, "speed": speed}
        rec = _ledger_reserve("meta_animate", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
        _refresh_revision(expected_revision)
        _focus_model(model_id)
        view = _run_worker("animate", params, timeout=30.0, soft_wait=2.0)
        if not view.get("finished") or view.get("state") == "running":
            return _running(view, action="animate", model_id=model_id or None,
                            operation_id=operation_id or None)
        if view.get("state") == "error":
            err = view.get("error") or {}
            _ledger_finish(operation_id or None, FAILED, error=err.get("message", ""))
            return _error(err.get("code", "FIELD_MISSING"), err.get("message", "animate failed"),
                          err.get("details"), operation_id=operation_id or None,
                          model_id=model_id)
        data = view["result"].get("data") or {}
        target_key = "m%d" % int(model_id[1:]) if str(model_id).lower().startswith("m") else str(model_id)

        def _cur_state(st: dict, key: str) -> dict | None:
            for mm in st.get("models") or []:
                if "m%d" % int(mm.get("id")) == key:
                    return mm
            return None

        if action == "play":
            expected_sub = int(data.get("subcase"))
            expected_mode = int(data.get("mode"))
            samples = []
            drift = None
            for i in range(4):
                time.sleep(0.12)
                st = _sync_state()
                cur = _cur_state(st, target_key)
                cs = (cur or {}).get("current") or {}
                others = {}
                for mm in st.get("models") or []:
                    key = "m%d" % int(mm.get("id"))
                    if key == target_key:
                        continue
                    c = mm.get("current") or {}
                    others[key] = (c.get("subcase"), c.get("mode"), c.get("resultset_kind"))
                sample = {"t": round(0.12 * (i + 1), 2),
                          "subcase": cs.get("subcase"), "mode": cs.get("mode"),
                          "resultset_id": cs.get("resultset_id"),
                          "resultset_kind": cs.get("resultset_kind"),
                          "generate_sequence": cs.get("generate_sequence"),
                          "function_label": cs.get("function_label"),
                          "other_models": others}
                samples.append(sample)
                if (cs.get("subcase") != expected_sub or
                        int(cs.get("mode") or 0) != expected_mode):
                    drift = {"reason": "target_state_changed", "sample": sample}
                    break
            if drift:
                cleanup = None
                try:
                    cleanup = MANAGER.request_sync("animate", {"model_id": model_id, "action": "stop"},
                                                   timeout=25.0, soft_wait=25.0)
                except Exception as exc:  # noqa: BLE001
                    cleanup = {"error": str(exc)}
                _ledger_finish(operation_id or None, FAILED, error="animation drifted")
                return _error("ANIMATION_DRIFT",
                              "animation left the requested case/mode; stopped and restored",
                              {"expected": {"subcase": expected_sub, "mode": expected_mode},
                               "samples": samples, "drift": drift,
                               "cleanup": (cleanup or {}).get("data") if isinstance(cleanup, dict) else None},
                              operation_id=operation_id or None, model_id=model_id,
                              evidence=_evidence(transport="ack", state="unverified",
                                                 display="unverified"))
            data["stability_samples"] = samples
            data["stable"] = True
            data["observed"] = samples[-1] if samples else None
            out = _ok(data, model_id=model_id or None, operation_id=operation_id or None,
                      evidence=_evidence(transport="ack", state="verified", display="verified"))
        else:
            st = _sync_state()
            cur = _cur_state(st, target_key)
            cs = (cur or {}).get("current") or {}
            data["observed"] = {"subcase": cs.get("subcase"), "mode": cs.get("mode"),
                                "resultset_id": cs.get("resultset_id"),
                                "resultset_kind": cs.get("resultset_kind"),
                                "generate_sequence": cs.get("generate_sequence"),
                                "function_label": cs.get("function_label")}
            if action == "pause":
                if (cs.get("subcase") != data.get("subcase") or
                        int(cs.get("mode") or 0) != int(data.get("mode") or 0)):
                    _ledger_finish(operation_id or None, FAILED, error="pause state mismatch")
                    return _error("ANIMATION_DRIFT", "paused state does not match the selected mode",
                                  {"expected": {"subcase": data.get("subcase"), "mode": data.get("mode")},
                                   "observed": data["observed"]},
                                  operation_id=operation_id or None, model_id=model_id)
                leaked = []
                for mm in st.get("models") or []:
                    key = "m%d" % int(mm.get("id"))
                    if key == target_key:
                        continue
                    c = mm.get("current") or {}
                    if c.get("resultset_kind") != "original":
                        leaked.append({"model_id": key, "resultset_id": c.get("resultset_id"),
                                       "resultset_kind": c.get("resultset_kind"),
                                       "generate_sequence": c.get("generate_sequence")})
                if leaked:
                    _ledger_finish(operation_id or None, FAILED,
                                   error="non-target model still on generated animation state")
                    return _error("ANIMATION_STATE_LEAK",
                                  "paused modal pose kept, but another window is still animation-generated",
                                  {"leaked": leaked, "state": _public_state(st)},
                                  operation_id=operation_id or None, model_id=model_id,
                                  evidence=_evidence(transport="ack", state="unverified",
                                                     display="unverified"))
                data["other_models_original"] = True
            elif action == "stop":
                if data.get("restored_base_state") and data.get("base_resultset_id") is not None:
                    if cs.get("resultset_id") != data.get("base_resultset_id"):
                        _ledger_finish(operation_id or None, FAILED, error="stop did not restore base state")
                        return _error("STATE_CHANGED", "stop did not restore the base resultset",
                                      {"expected_resultset_id": data.get("base_resultset_id"),
                                       "observed": data["observed"]},
                                      operation_id=operation_id or None, model_id=model_id)
                leaked = []
                for mm in st.get("models") or []:
                    c = mm.get("current") or {}
                    if c.get("resultset_kind") != "original":
                        leaked.append({"model_id": "m%d" % int(mm.get("id")),
                                       "resultset_kind": c.get("resultset_kind"),
                                       "generate_sequence": c.get("generate_sequence")})
                if leaked:
                    _ledger_finish(operation_id or None, FAILED,
                                   error="generated animation state remained after stop")
                    return _error("ANIMATION_STATE_LEAK",
                                  "stop left a model on a generated animation state",
                                  {"leaked": leaked}, operation_id=operation_id or None,
                                  model_id=model_id,
                                  evidence=_evidence(transport="ack", state="unverified",
                                                     display="unverified"))
                data["all_models_original"] = True
            out = _ok(data, model_id=model_id or None, operation_id=operation_id or None,
                      evidence=_evidence(transport="ack", state="verified", display="verified"))
        _ledger_finish(operation_id or None, SUCCESS, "animate %s" % action,
                       extra={"response": json.loads(out),
                              "revision": (MANAGER.session or {}).get("revision")})
        return out
    except _StateChanged as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, FAILED, error=exc.message)
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)


# --------------------------------------------------------------- 10. capture ---
def _safe_capture_name(name: str) -> str:
    raw = (name or "").strip().replace("\\", "/")
    if not raw:
        raw = "capture_" + time.strftime("%Y%m%d_%H%M%S")
    if raw.lower().endswith(".png"):
        raw = raw[:-4]
    parts = [p for p in raw.split("/") if p not in ("", ".", "..")]
    safe = []
    for p in parts:
        cleaned = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", p)
        if cleaned:
            safe.append(cleaned)
    if not safe:
        safe = ["capture_" + time.strftime("%Y%m%d_%H%M%S")]
    return "/".join(safe)


def _capture_postprocess(view: dict, ctx: dict) -> str:
    """Validate / publish / ledger-finish a finished capture worker result.

    Called both by the synchronous tool call and by ``meta_status(job_id)``
    when a slow capture returns ``running`` first, so the asynchronous path
    cannot skip PNG validation, publishing, the sidecar or ledger completion.
    """
    target = ctx.get("target") or "viewport"
    name = ctx.get("name") or ""
    allow_window_fallback = bool(ctx.get("allow_window_fallback"))
    model_id = (ctx.get("model_id") or "") or None
    operation_id = ctx.get("operation_id") or None
    staging = Path(ctx["staging"])
    sess = ctx.get("sess") or {}
    expected = ctx.get("expected") or {}

    def fail(code: str, message: str, details=None, evidence=None) -> str:
        try:
            if staging.exists():
                staging.unlink()
        except OSError:
            pass
        _ledger_finish(operation_id, FAILED, error=message)
        return _error(code, message, details, operation_id=operation_id,
                      model_id=model_id, evidence=evidence)

    method = None
    fallback_reason = None
    scene = None
    worker_ok = False
    worker_meta = {}
    if target == "viewport":
        if view.get("state") == "done":
            resp = view.get("result") or {}
            if resp.get("ok"):
                d = resp.get("data") or {}
                worker_ok = True
                method = "native_viewport"
                scene = d.get("scene") or {}
                worker_meta = {"source": d.get("source"),
                               "display_probe": d.get("display_probe"),
                               "display_evidence": d.get("display_evidence")}
                if model_id and scene.get("model_id") != model_id:
                    return fail("CAPTURE_TARGET_MISMATCH",
                                "captured window %r does not hold the requested model %r"
                                % (scene.get("window"), model_id),
                                {"requested_model_id": model_id,
                                 "captured_model_id": scene.get("model_id"),
                                 "captured_window": scene.get("window")})
                if expected.get("window") and scene.get("window") != expected.get("window"):
                    return fail("CAPTURE_TARGET_MISMATCH",
                                "captured window %r is not the window that owns %s"
                                % (scene.get("window"), model_id),
                                {"expected": expected, "scene": scene})
                tgt = scene.get("target") or {}
                for key in ("subcase", "mode", "function_label"):
                    if expected.get(key) is not None and tgt.get(key) != expected.get(key):
                        return fail("CAPTURE_TARGET_MISMATCH",
                                    "captured state mismatch for %s (expected %r, actual %r)"
                                    % (key, expected.get(key), tgt.get(key)),
                                    {"expected": expected, "actual": tgt, "scene": scene})
                if d.get("scene_unchanged") is False:
                    return fail("CAPTURE_FAILED",
                                "scene changed while the PNG was being written; candidate discarded",
                                {"scene": scene})
            else:
                err = resp.get("error") or {}
                fallback_reason = "%s: %s" % (err.get("code", "CAPTURE_FAILED"), err.get("message", ""))
                if (not allow_window_fallback or
                        err.get("code") in ("CAPTURE_DISPLAY_MISMATCH",
                                            "CAPTURE_TARGET_MISMATCH",
                                            "GENERATED_STATE_NOT_PHYSICAL",
                                            "GENERATED_STATE_UNVERIFIED",
                                            "GENERATED_STATE_RESTORE_FAILED")):
                    return fail(err.get("code", "CAPTURE_FAILED"), fallback_reason,
                                err.get("details"))
        else:
            err = view.get("error") or {}
            fallback_reason = "%s: %s" % (err.get("code", "CAPTURE_FAILED"), err.get("message", ""))
            if (not allow_window_fallback or
                    err.get("code") in ("CAPTURE_DISPLAY_MISMATCH",
                                        "CAPTURE_TARGET_MISMATCH",
                                        "GENERATED_STATE_NOT_PHYSICAL",
                                        "GENERATED_STATE_UNVERIFIED",
                                        "GENERATED_STATE_RESTORE_FAILED")):
                return fail(err.get("code", "CAPTURE_FAILED"), fallback_reason,
                            err.get("details"))

    if not worker_ok:
        # window capture (explicit target='window' or allowed viewport fallback)
        st = _sync_state()
        if model_id:
            mstate = next((m for m in (st.get("models") or [])
                           if "m%d" % int(m.get("id")) == model_id), None)
            if mstate is None:
                return fail("CAPTURE_FAILED", "requested model %s disappeared" % model_id)
            if expected.get("window") and mstate.get("window") != expected.get("window"):
                return fail("CAPTURE_TARGET_MISMATCH",
                            "model %s is not in the expected window" % model_id,
                            {"expected": expected, "actual_window": mstate.get("window")})
            if st.get("active_window") != mstate.get("window"):
                return fail("CAPTURE_TARGET_MISMATCH",
                            "window %r of model %s is not the active META page (active: %r); "
                            "window capture would grab the wrong scene"
                            % (mstate.get("window"), model_id, st.get("active_window")),
                            {"expected": expected, "active_window": st.get("active_window")})
            cur = mstate.get("current") or {}
            for key in ("subcase", "mode", "function_label"):
                if expected.get(key) is not None and cur.get(key) != expected.get(key):
                    return fail("CAPTURE_TARGET_MISMATCH",
                                "scene changed before window capture (%s)" % key,
                                {"expected": expected, "actual": cur})
        hwnd = sess.get("window_id")
        if sess.get("pid"):
            try:
                win = _bring_window_visible(int(sess["pid"]))
                if win and win.get("hwnd"):
                    hwnd = win["hwnd"]
                    _sess = MANAGER.session or {}
                    _sess["window_id"] = hwnd
                    _sess["window_title"] = win.get("title")
                    _sess["window_zoom"] = bool(win.get("zoomed"))
                    MANAGER._save_state()
                    time.sleep(0.35)
            except Exception:
                pass
        if not hwnd:
            wins = [w for w in find_windows(pid=sess.get("pid"), title_hint="META") if w["visible"]]
            hwnd = wins[0]["hwnd"] if wins else None
        if not hwnd:
            return fail("CAPTURE_FAILED", "no bound META window available for window capture",
                        {"reason": fallback_reason})
        try:
            capture_window_png(int(hwnd), str(staging))
        except BridgeError as exc:
            return fail("CAPTURE_FAILED", exc.message, {"reason": fallback_reason, **exc.details})
        method = "window_fallback" if target == "viewport" else "window"
        st2 = _sync_state()
        active_now = st2.get("active_window")
        scene = {"window_capture": True, "window_id": hwnd, "window": active_now,
                 "model_id": model_id,
                 "active_window": active_now,
                 "fallback_reason": fallback_reason}
        if model_id:
            mstate = next((m for m in (st2.get("models") or [])
                           if "m%d" % int(m.get("id")) == model_id), None)
            cur = (mstate or {}).get("current") or {}
            scene["target"] = {"id": int(mstate["id"]), "subcase": cur.get("subcase"),
                               "mode": cur.get("mode"),
                               "function_label": cur.get("function_label")} if mstate else None
            if mstate is None or mstate.get("window") != active_now:
                return fail("CAPTURE_TARGET_MISMATCH",
                            "active META page changed during window capture",
                            {"expected": expected, "active_window": active_now})
            for key in ("subcase", "mode", "function_label"):
                if expected.get(key) is not None and cur.get(key) != expected.get(key):
                    return fail("CAPTURE_TARGET_MISMATCH",
                                "scene changed while the window PNG was written (%s)" % key,
                                {"expected": expected, "actual": cur})

    if worker_ok:
        st = _sync_state()
        if model_id:
            mstate = next((m for m in (st.get("models") or [])
                           if "m%d" % int(m.get("id")) == model_id), None)
            if mstate is None:
                return fail("CAPTURE_FAILED", "requested model %s disappeared after capture" % model_id)
            if expected.get("window") and mstate.get("window") != expected.get("window"):
                return fail("CAPTURE_TARGET_MISMATCH",
                            "model %s changed window during capture" % model_id,
                            {"expected": expected, "actual_window": mstate.get("window")})
            cur = mstate.get("current") or {}
            for key in ("subcase", "mode", "function_label"):
                if expected.get(key) is not None and cur.get(key) != expected.get(key):
                    return fail("CAPTURE_TARGET_MISMATCH",
                                "scene changed while capturing (%s)" % key,
                                {"expected": expected, "actual": cur})
        src = worker_meta.get("source") or {}
        if src.get("resultset_kind") != "original" and not src.get("animation_pose_allowed"):
            return fail("CAPTURE_TARGET_MISMATCH",
                        "capture was produced from an animation-generated resultset for a "
                        "non-animation target",
                        {"source": src, "scene": scene})

    # ---- validate the produced PNG ---------------------------------------
    try:
        meta_png = validate_png(staging)
    except BridgeError as exc:
        return fail("CAPTURE_FAILED", exc.message, exc.details)
    pill = decode_png_with_pillow(staging)
    if pill is not None and pill.get("blank"):
        return fail("CAPTURE_FAILED", "PNG decodes but is blank (Pillow check)",
                    {"validation": meta_png, "pillow": pill})
    low_res = meta_png["width"] < 1280 or meta_png["height"] < 720

    # ---- publish ---------------------------------------------------------
    safe = _safe_capture_name(name)
    pub_dir = out_root() / "captures" / str(sess.get("session_id") or "session")
    dest = pub_dir / (safe + ".png")
    dest.parent.mkdir(parents=True, exist_ok=True)
    counter = 1
    base = dest
    while dest.exists():
        dest = base.with_name(base.stem + "_%d.png" % counter)
        counter += 1
    shutil.copyfile(staging, dest)
    sidecar = dest.with_suffix(".json")
    scene_model = (scene or {}).get("model_id") or model_id
    scene_window = (scene or {}).get("window")
    tgt = (scene or {}).get("target") or {}
    source_meta = worker_meta.get("source") or {}
    display_evidence = worker_meta.get("display_evidence") or {
        "verified": False, "inferred_display": "unknown",
        "reason": "window_capture_has_no_native_display_probe",
        "method": "none",
    }
    display_probe = _probe_summary(worker_meta.get("display_probe"))
    display_ev = "verified" if display_evidence.get("verified") else "unverified"
    data_obj = {
        "ok": True, "capture_time": time.time(),
        "session_id": sess.get("session_id"),
        "model_id": scene_model,
        "requested_model_id": model_id,
        "window": scene_window,
        "name": safe,
        "path": str(dest).replace("\\", "/"),
        "sidecar": str(sidecar).replace("\\", "/"),
        "source_file": str(staging).replace("\\", "/"),
        "method": method,
        "target": target,
        "target_actual": "viewport" if method == "native_viewport" else "window",
        "fallback_reason": fallback_reason,
        "width": meta_png["width"], "height": meta_png["height"],
        "bytes": meta_png["bytes"], "sha256": meta_png["sha256"],
        "low_resolution": low_res,
        "validation": {"png_decode": True, "blank": False,
                       "luma_std": meta_png["luma_std"],
                       "pillow": pill},
        "scene": scene,
        "resultset_source": source_meta,
        "deformation_probe": display_probe,
        "display_evidence": display_evidence,
        "evidence_notes": ([] if display_evidence.get("verified")
                           else ["display_state_unverified"]),
        "scene_check": {
            "requested_model_id": model_id,
            "expected": expected,
            "captured_model_id": scene_model,
            "captured_window": scene_window,
            "captured_state": {"subcase": tgt.get("subcase"), "mode": tgt.get("mode"),
                               "function_label": tgt.get("function_label"),
                               "resultset_id": tgt.get("resultset_id"),
                               "resultset_kind": tgt.get("resultset_kind"),
                               "generate_sequence": tgt.get("generate_sequence")},
            "resultset_kind": source_meta.get("resultset_kind"),
            "restored_from_generated": bool(source_meta.get("restored_from_generated")),
            "animation_pose_allowed": bool(source_meta.get("animation_pose_allowed")),
            "display_verified": bool(display_evidence.get("verified")),
            "matched": True,
            "state_unchanged": True,
        },
    }
    sidecar.write_text(json.dumps(data_obj, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        staging.unlink()
    except OSError:
        pass
    out = _ok(data_obj, model_id=model_id, operation_id=operation_id,
              evidence=_evidence(transport="ack", state="verified", display=display_ev))
    _ledger_finish(operation_id, SUCCESS, "captured %s" % dest.name,
                   extra={"response": json.loads(out),
                          "revision": (MANAGER.session or {}).get("revision")})
    return out


@mcp.tool()
def meta_capture(target: str = "viewport", name: str = "",
                 allow_window_fallback: bool = False, model_id: str = "",
                 session_id: str = "", expected_revision: int | None = None,
                 operation_id: str = "") -> str:
    """Save a verified PNG of the current META scene, bound to a model/window.

    target: viewport (native META 3D window PNG, preferred) or window.
    model_id: when given, the capture is taken from the window that owns that
    model, after activating it, and the model/window/case/mode/field are
    verified before and after writing the PNG (mismatch fails CAPTURE_FAILED /
    CAPTURE_TARGET_MISMATCH). If the native viewport capture fails and
    allow_window_fallback=true, the bound META window is captured instead
    (target_actual=window, reason given). Validates the PNG (decode,
    dimensions, blank/black check, scene unchanged) and publishes it with a
    sidecar JSON (sha256, captured scene, expected scene, method, units source).
    """
    session_id = session_id or ""
    operation_id = operation_id or ""
    try:
        sess = _ensure_session(session_id)
    except BridgeError as exc:
        return _error(exc.code, exc.message, exc.details, session_id=session_id or None)
    target = (target or "viewport").strip().lower()
    if target not in ("viewport", "window"):
        return _error("FIELD_MISSING", "target must be viewport or window",
                      operation_id=operation_id or None)
    model_id = (model_id or "").strip()
    params = {"target": target, "name": name, "allow_window_fallback": bool(allow_window_fallback),
              "model_id": model_id, "expected_revision": expected_revision}
    staging = None
    try:
        rec = _ledger_reserve("meta_capture", operation_id or None, params)
        if rec is not None:
            return _replay_response(rec, operation_id)
        if expected_revision is not None:
            _refresh_revision(expected_revision)
        else:
            _sync_state()
        if model_id:
            _focus_model(model_id)
            # META applies window activation asynchronously; poll until the
            # model's own window is the active page so the native viewport
            # capture includes that page's fringe / annotations.
            deadline = time.time() + 2.5
            st = {}
            while time.time() < deadline:
                st = _sync_state()
                mstate = next((m for m in (st.get("models") or [])
                               if "m%d" % int(m.get("id")) == model_id), None)
                if mstate and mstate.get("window") == st.get("active_window"):
                    break
                time.sleep(0.08)
        else:
            st = _sync_state()
        expected = {}
        if model_id:
            mstate = next((m for m in (st.get("models") or [])
                           if "m%d" % int(m.get("id")) == model_id), None)
            if mstate is None:
                _ledger_finish(operation_id or None, FAILED, error="model not found")
                return _error("MODEL_NOT_FOUND", "model not found: %r" % model_id,
                              {"models": ["m%d" % int(m.get("id")) for m in (st.get("models") or [])]},
                              operation_id=operation_id or None, model_id=model_id)
            cur = mstate.get("current") or {}
            expected = {"model_id": model_id, "window": mstate.get("window"),
                        "subcase": cur.get("subcase"), "mode": cur.get("mode"),
                        "function_label": cur.get("function_label")}
        runtime = Path(sess.get("runtime_dir") or (out_root() / "_runtime" / str(sess["session_id"])))
        staging_dir = runtime / "captures"
        staging_dir.mkdir(parents=True, exist_ok=True)
        req_tag = time.strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(3).hex()
        staging = staging_dir / ("cap_%s.png" % req_tag)
        sess_ctx = {k: sess.get(k) for k in ("session_id", "pid", "window_id", "runtime_dir")}
        ctx = {"target": target, "name": name,
               "allow_window_fallback": bool(allow_window_fallback),
               "model_id": model_id or None, "operation_id": operation_id or None,
               "staging": str(staging), "expected": expected, "sess": sess_ctx}
        if target == "viewport":
            view = _run_worker("capture", {"path": str(staging).replace("\\", "/"),
                                           "model_id": model_id,
                                           "expected": expected},
                               timeout=35.0, soft_wait=25.0)
        else:
            view = {"state": "done", "result": {"ok": False, "error": {
                "code": "WINDOW_TARGET", "message": "window capture requested"}}, "error": None}
        if not view.get("finished") and view.get("state") == "running":
            jid = view.get("job_id")
            job = MANAGER.get_job(jid) if hasattr(MANAGER, "get_job") else None
            if job is not None:
                job["capture_ctx"] = ctx
                job["capture_operation_id"] = operation_id or None
                try:
                    MANAGER.save_job(job)
                except Exception:
                    pass
            return _running(view, action="capture", model_id=model_id or None,
                            operation_id=operation_id or None)
        return _capture_postprocess(view, ctx)
    except _StateChanged as exc:
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None)
    except BridgeError as exc:
        _ledger_finish(operation_id or None, FAILED, error=exc.message)
        try:
            if staging is not None and staging.exists():
                staging.unlink()
        except OSError:
            pass
        return _error(exc.code, exc.message, exc.details, operation_id=operation_id or None,
                      model_id=model_id or None)
    except Exception as exc:
        _log("meta_capture crashed: %s" % traceback.format_exc())
        _ledger_finish(operation_id or None, UNKNOWN, error=str(exc))
        return _error("CAPTURE_FAILED", "%s: %s" % (type(exc).__name__, exc),
                      operation_id=operation_id or None, model_id=model_id or None)


def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _log("caeweave-meta starting (MCP SDK %s, out=%s)" % (MCP_SDK_SERIES, out_root()))
    mcp.run()


if __name__ == "__main__":
    main()
