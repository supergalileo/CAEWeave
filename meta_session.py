# -*- coding: utf-8 -*-
"""META session lifecycle for the CAEWeave META MCP connector.

Owns:
* install discovery (``META_POST_HOME`` / extra roots / drive scan),
* launching the official full GUI (``meta_post64.bat -nolauncher -listenport <port>``
  - no ``-b``), handshake and window binding,
* attach/detach/close semantics (only instances started here may be closed),
* a single-flight job queue: META acknowledges ``script execute`` only after the
  script finishes, so long operations run in a worker thread and surface as
  ``running + job_id`` while ``meta_status(job_id=...)`` reads the result file,
* state revision (fingerprint of live META state read back by the worker).
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from meta_bridge import (BridgeError, MetaBridge, MetaRemote, find_windows,
                         validate_png, decode_png_with_pillow)

SERVER_DIR = Path(__file__).resolve().parent
STATE_FILE = Path(os.environ.get("META_MCP_STATE_FILE") or (SERVER_DIR / ".meta_mcp_state.json"))
LOG_DIR = SERVER_DIR / "logs"
OUT_ROOT_DEFAULT = SERVER_DIR / "out" / "meta"

BAT_NAME = "meta_post64.bat"
_PF = (os.environ.get("ProgramFiles")
       or os.environ.get("ProgramW6432")
       or (os.environ.get("SystemDrive", "") + "/Program Files"))
_INSTALL_TEMPLATES = (
    r"BETA_CAE_Systems",
    r"Program Files\BETA_CAE_Systems",
    r"Program Files (x86)\BETA_CAE_Systems",
)
_DRIVES = "CDEFGHIJKLMNOPQRSTUVWXYZ"


def out_root() -> Path:
    env = os.environ.get("META_MCP_OUT")
    root = Path(env) if env else OUT_ROOT_DEFAULT
    root.mkdir(parents=True, exist_ok=True)
    return root


def _log(msg: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        with open(LOG_DIR / "meta_server.log", "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError:
        pass
    print("[meta-mcp] " + msg, file=sys.stderr, flush=True)


# --------------------------------------------------------------- discovery ---
def _version_key(name: str):
    nums = [int(x) for x in re.findall(r"\d+", name)]
    return tuple(nums) if nums else (0,)


def discover_meta_installs() -> list[dict]:
    """Return every folder that holds meta_post64.bat (newest version first)."""
    seen: dict[str, Path] = {}
    env_home = os.environ.get("META_POST_HOME") or os.environ.get("META_HOME")
    if env_home:
        p = Path(env_home)
        if (p / BAT_NAME).is_file():
            seen[str(p.resolve()).lower()] = p.resolve()
    roots: list[Path] = []
    for d in _DRIVES:
        for t in _INSTALL_TEMPLATES:
            # A bare drive letter is relative to that drive's current directory.
            roots.append(Path(f"{d}:/") / t)
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for child in root.iterdir():
                if child.is_dir() and child.name.lower().startswith("meta_post_v") and (child / BAT_NAME).is_file():
                    seen[str(child.resolve()).lower()] = child.resolve()
        except OSError:
            continue
    installs = []
    for p in seen.values():
        ver = re.sub(r"^meta_post_v", "", p.name, flags=re.I)
        installs.append({
            "home": str(p), "version": ver, "bat": str(p / BAT_NAME),
            "odb_converters": _find_odb_converters(p),
        })
    installs.sort(key=lambda x: _version_key(x["version"]), reverse=True)
    return installs


def _find_odb_converters(home: Path) -> list[str]:
    ext = home / "external" / "win64"
    if not ext.is_dir():
        return []
    try:
        return sorted(x.name for x in ext.glob("abaqusodb2meta_*.exe"))
    except OSError:
        return []


def resolve_meta_home(preferred_version: str = "") -> tuple[Path | None, list[dict]]:
    installs = discover_meta_installs()
    if preferred_version:
        want = str(preferred_version).strip().lower().lstrip("v")
        for inst in installs:
            if inst["version"].lower() == want or inst["home"].lower().endswith(want):
                return Path(inst["home"]), installs
        return None, installs
    configured = os.environ.get("META_POST_HOME") or os.environ.get("META_HOME")
    if configured:
        home = Path(configured).resolve()
        if any(Path(inst["home"]) == home for inst in installs):
            return home, installs
    if installs:
        return Path(installs[0]["home"]), installs
    return None, installs


# --------------------------------------------------------------- processes ---
def _tasklist_meta() -> dict[int, str]:
    out = {}
    try:
        txt = subprocess.check_output(["tasklist", "/FO", "CSV", "/NH"],
                                      stderr=subprocess.DEVNULL, timeout=10)
        for line in txt.decode("mbcs", "replace").splitlines():
            parts = [p.strip('"') for p in line.split('","')]
            if len(parts) >= 2 and parts[0].lower() == "meta_post.exe":
                try:
                    out[int(parts[1])] = parts[0]
                except ValueError:
                    pass
    except Exception:
        pass
    return out


def _pid_alive(pid: int) -> bool:
    return pid in _tasklist_meta()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _listening_scope(port: int) -> str:
    try:
        txt = subprocess.check_output(["netstat", "-ano", "-p", "TCP"],
                                      stderr=subprocess.DEVNULL, timeout=10).decode("mbcs", "replace")
    except Exception:
        return "unknown"
    for line in txt.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[1].endswith(":%d" % port) and parts[3].upper() == "LISTENING":
            addr = parts[1].rsplit(":", 1)[0]
            if addr in ("127.0.0.1", "localhost", "[::1]"):
                return "loopback"
            return "all-interfaces (%s)" % addr
    return "not-found"


def _pid_for_port(port: int) -> int | None:
    try:
        txt = subprocess.check_output(["netstat", "-ano", "-p", "TCP"],
                                      stderr=subprocess.DEVNULL, timeout=10).decode("mbcs", "replace")
    except Exception:
        return None
    for line in txt.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(":%d" % port) and parts[3].upper() == "LISTENING":
            try:
                return int(parts[4])
            except ValueError:
                continue
    return None



def _in_job() -> bool:
    """True when this process runs inside a Windows Job Object (MCP clients)."""
    if os.name != "nt":
        return False
    try:
        k = ctypes.windll.kernel32
        k.IsProcessInJob.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_bool)]
        k.IsProcessInJob.restype = ctypes.c_int
        k.GetCurrentProcess.restype = ctypes.c_void_p
        res = ctypes.c_bool(False)
        ok = k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(res))
        return bool(ok and res.value)
    except Exception:
        return False


def _primary_size() -> tuple[int, int]:
    try:
        u = ctypes.windll.user32
        return int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:
        return 1920, 1080


def _bring_window_visible(pid: int) -> dict | None:
    """Maximize the META main window on the primary monitor once at launch."""
    if os.name != "nt":
        return None
    wins = [w for w in find_windows(pid=pid, title_hint="META") if w["visible"]]
    if not wins:
        wins = find_windows(pid=pid, title_hint="META")
    if not wins:
        return None
    wins.sort(key=lambda w: (len(w["title"]), w["zoomed"]), reverse=True)
    hwnd = wins[0]["hwnd"]
    try:
        u = ctypes.windll.user32
        SW_RESTORE, SW_MAXIMIZE, SW_SHOW = 9, 3, 5
        HWND_TOPMOST = -1
        SWP_NOSIZE, SWP_NOMOVE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0040
        u.ShowWindow(hwnd, SW_SHOW)
        u.ShowWindow(hwnd, SW_RESTORE)
        sw, sh = _primary_size()
        u.MoveWindow(hwnd, 20, 20, max(800, int(sw * 0.85)), max(600, int(sh * 0.85)), True)
        time.sleep(0.2)
        u.ShowWindow(hwnd, SW_MAXIMIZE)
        time.sleep(0.2)
        # keep the demo window above other apps on the interactive desktop and
        # try to give it focus (foreground lock may refuse when launched from a
        # background process; topmost still keeps it visible for the engineer)
        u.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, sw, sh, SWP_SHOWWINDOW)
        try:
            u.SetForegroundWindow(hwnd)
            u.BringWindowToTop(hwnd)
        except Exception:
            pass
        time.sleep(0.2)
    except Exception:
        pass
    wins2 = [w for w in find_windows(pid=pid, title_hint="META") if w["visible"]]
    wins2.sort(key=lambda w: (len(w["title"]), w["zoomed"]), reverse=True)
    return wins2[0] if wins2 else wins[0]


# ----------------------------------------------------------------- session ---
class SessionManager:
    """One live META GUI session plus job/revision bookkeeping."""

    def __init__(self) -> None:
        self.state = self._load_state()
        self.bridge: MetaBridge | None = None
        self.remote: MetaRemote | None = None
        self.jobs: dict[str, dict] = {}
        self._op_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._jobs_dir: Path | None = None
        self._fault: dict | None = (self.session or {}).get("fault") if isinstance((self.session or {}).get("fault"), dict) else None

    # -- fault / quarantine ------------------------------------------------
    def fault_info(self) -> dict | None:
        if self._fault:
            return self._fault
        s = self.session or {}
        f = s.get("fault")
        return f if isinstance(f, dict) else None

    def is_faulted(self) -> bool:
        return self.fault_info() is not None

    def fault_error(self) -> BridgeError | None:
        f = self.fault_info()
        if not f:
            return None
        code = f.get("client_code") or ("SESSION_FAULTED" if f.get("kind") == "native_fault" else "OUTCOME_UNKNOWN")
        return BridgeError(code, f.get("message") or "META session is quarantined",
                           {"fault": f,
                            "hint": "the worker queue is paused; call meta_session(action='close') "
                                    "and relaunch a fresh META session"})

    def _mark_faulted(self, code: str, message: str, details: dict | None = None,
                      *, kind: str = "native_fault", client_code: str | None = None) -> dict | None:
        if not self.session:
            return None
        if client_code is None:
            client_code = "SESSION_FAULTED" if kind == "native_fault" else "OUTCOME_UNKNOWN"
        fault = {"code": code, "message": message, "details": details or {},
                 "kind": kind, "client_code": client_code, "at": time.time()}
        self._fault = fault
        self.session["fault"] = fault
        try:
            self._save_state()
        except Exception:
            pass
        _log("session %s quarantined: %s (%s)" % (self.session.get("session_id"), code, kind))
        return fault

    # -- persistence -------------------------------------------------------
    def _load_state(self) -> dict:
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save_state(self) -> None:
        with self._state_lock:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = STATE_FILE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, STATE_FILE)

    @property
    def session(self) -> dict | None:
        s = self.state.get("session")
        return s if isinstance(s, dict) else None

    # -- helpers -----------------------------------------------------------
    def _runtime_dir(self, session_id: str) -> Path:
        d = out_root() / "_runtime" / session_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _new_session_id(self) -> str:
        n = int(self.state.get("session_counter") or 0) + 1
        self.state["session_counter"] = n
        return "s%d" % n

    def _live_socket(self) -> bool:
        s = self.session
        if not s or not s.get("port"):
            return False
        if self.bridge is not None and self.remote is not None and self.remote.sock is not None:
            return True
        # process may be alive after MCP restart: try reconnecting quietly
        try:
            remote = MetaRemote("127.0.0.1", int(s["port"]))
            remote.connect(timeout=2.0)
            bridge = MetaBridge(self._runtime_dir(s["session_id"]), remote)
            resp = bridge.request("hello", {}, timeout=5.0)
            if resp.get("ok"):
                self.remote, self.bridge = remote, bridge
                self._jobs_dir = Path(s["runtime_dir"]) / "jobs"
                return True
        except Exception:
            pass
        return False

    # -- lifecycle ---------------------------------------------------------
    def launch(self, version: str = "", port: int | None = None,
               timeout: float = 90.0) -> dict:
        if self.session and self.fault_error() is not None:
            raise self.fault_error()
        if self._live_socket() and self.session:
            ferr = self.fault_error()
            if ferr is not None:
                raise ferr
            return {"status": "ok", "reused": True, **self.session_view()}
        home, installs = resolve_meta_home(version)
        if home is None:
            raise BridgeError("META_NOT_FOUND",
                              "no META installation found (looked for meta_post64.bat under "
                              "BETA_CAE_Systems roots and META_POST_HOME)",
                              {"searched": [i["home"] for i in installs]})
        bat = home / BAT_NAME
        if not bat.is_file():
            raise BridgeError("META_NOT_FOUND", "missing launcher %s" % bat)
        port = int(port) if port else _free_port()
        sid = self._new_session_id()
        runtime = self._runtime_dir(sid)
        log_dir = runtime / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        before = set(_tasklist_meta().keys())
        env = os.environ.copy()
        env["META_POST_HOME"] = str(home)
        log_path = log_dir / "meta_gui_stdout.log"
        if _in_job():
            # MCP clients launch stdio servers inside a Job Object
            # (KILL_ON_JOB_CLOSE). A GUI started directly by this process would
            # inherit the job and be killed when the client disconnects - and
            # in practice does not complete startup inside the job. Launch a
            # tiny cmd wrapper through Explorer (which already lives outside
            # the job) so META stays a first-class desktop process.
            wrapper = runtime / "launch_meta.cmd"
            wrapper.write_text(
                "@echo off\r\n"
                "set META_POST_HOME=%s\r\n"
                "call \"%s\" -nolauncher -listenport %d < nul > \"%s\" 2>&1\r\n"
                % (home, bat, port, log_path), encoding="ascii", errors="replace")
            try:
                proc = subprocess.Popen(["explorer.exe", str(wrapper)],
                                        cwd=str(runtime),
                                        stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
            except OSError as exc:
                raise BridgeError("META_NOT_FOUND", "failed to start META via explorer wrapper: %s" % exc)
        else:
            args = ["cmd", "/c", str(bat), "-nolauncher", "-listenport", str(port)]
            create = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            log_fh = open(log_path, "wb")
            try:
                proc = subprocess.Popen(args, cwd=str(runtime), env=env,
                                        stdin=subprocess.DEVNULL,
                                        stdout=log_fh, stderr=log_fh,
                                        creationflags=create)
            except OSError as exc:
                log_fh.close()
                raise BridgeError("META_NOT_FOUND", "failed to start %s: %s" % (bat, exc))
            log_fh.close()
        _log("spawned launcher pid=%s port=%s dir=%s in_job=%s" % (proc.pid, port, runtime, _in_job()))
        t0 = time.time()
        remote = MetaRemote("127.0.0.1", port)
        connected = False
        last_err = None
        _dbg_next = 0.0
        while time.time() - t0 < timeout:
            if time.time() >= _dbg_next:
                _dbg_next = time.time() + 20.0
                _new = sorted(set(_tasklist_meta().keys()) - before)
                _wins = []
                for _p in _new:
                    try:
                        _wins.extend([(w.get("title"), w.get("visible"), w.get("zoomed")) for w in find_windows(pid=_p, title_hint="")])
                    except Exception:
                        pass
                _log("wait t=%.0f poll=%s newpids=%s logsize=%s wins=%s" % (
                    time.time() - t0, proc.poll(), _new,
                    log_path.stat().st_size if log_path.exists() else -1, _wins[:6]))
            if proc.poll() is not None and proc.pid not in _tasklist_meta():
                # bat may have exited after spawning meta_post.exe; keep polling
                pass
            try:
                remote.connect(timeout=1.5)
                connected = True
                break
            except Exception as exc:
                last_err = exc
                # detect immediate license/startup failure in log
                if time.time() - t0 > 8 and proc.poll() is not None:
                    tail = _tail(log_path, 600)
                    if "licen" in tail.lower():
                        raise BridgeError("LICENSE_UNAVAILABLE",
                                          "META exited during startup (license?)",
                                          {"log": str(log_path), "tail": tail})
                time.sleep(1.0)
        if not connected:
            # Without a handshake we cannot identify an owned process. Another
            # META instance may have been opened independently during startup.
            _log("launch failed: rc=%s pids=%s log=%r" % (proc.poll(), sorted(set(_tasklist_meta().keys()) - before), _tail(log_path, 600)))
            raise BridgeError("LICENSE_UNAVAILABLE" if _tail(log_path, 4000).lower().find("licen") >= 0 else "GUI_UNAVAILABLE",
                              "timed out waiting for META remote-control port %d after %.0fs" % (port, timeout),
                              {"log": str(log_path), "tail": _tail(log_path, 800), "error": str(last_err)})
        bridge = MetaBridge(runtime, remote)
        try:
            hello = bridge.request("hello", {}, timeout=20.0)
            if not hello.get("ok"):
                raise BridgeError("GUI_UNAVAILABLE", "META hello probe failed",
                                  {"response": hello.get("error")})
        except BridgeError:
            remote.close()
            raise
        pids = set(_tasklist_meta().keys())
        new_pids = sorted(pids - before)
        pid = _pid_for_port(port)
        if pid not in new_pids:
            remote.close()
            raise BridgeError("GUI_UNAVAILABLE", "could not verify ownership of the META listener",
                              {"port": port, "pid": pid})
        win = _bring_window_visible(pid) if pid else None
        app = (hello.get("data") or {}).get("app", {})
        sess = {
            "session_id": sid, "owned": True, "port": port, "pid": pid,
            "window_id": win["hwnd"] if win else None,
            "window_title": win["title"] if win else None,
            "window_zoom": bool(win["zoomed"]) if win else False,
            "home": str(home), "version": app.get("version") or "",
            "app_info": app.get("raw", ""),
            "launcher_pid": proc.pid,
            "runtime_dir": str(runtime), "log": str(log_path),
            "listen_scope": _listening_scope(port),
            "started_at": time.time(),
            "revision": 0, "last_sig": None, "last_state": hello.get("state") or {},
            "operation_id": None,
        }
        self._fault = None
        self.state["session"] = sess
        self.remote, self.bridge = remote, bridge
        self._jobs_dir = runtime / "jobs"
        self._jobs_dir.mkdir(parents=True, exist_ok=True)
        self._save_state()
        _log("launched META %s pid=%s port=%s window=%s scope=%s"
             % (sess["version"], pid, port, sess["window_id"], sess["listen_scope"]))
        return {"status": "ok", "reused": False, **self.session_view()}

    def attach(self, port: int, timeout: float = 15.0) -> dict:
        port = int(port)
        if port <= 0:
            raise BridgeError("META_NOT_FOUND", "attach requires an explicit listening port")
        remote = MetaRemote("127.0.0.1", port)
        try:
            remote.connect(timeout=timeout)
        except Exception as exc:
            raise BridgeError("SESSION_LOST", "cannot connect to META listener on port %d: %s" % (port, exc))
        sid = self._new_session_id()
        runtime = self._runtime_dir(sid)
        bridge = MetaBridge(runtime, remote)
        try:
            hello = bridge.request("hello", {}, timeout=15.0)
        except BridgeError:
            remote.close()
            raise
        if not hello.get("ok"):
            remote.close()
            raise BridgeError("GUI_UNAVAILABLE", "handshake failed: listening port did not answer the worker handshake",
                              {"error": hello.get("error")})
        pid = _pid_for_port(port)
        win = None
        if pid:
            wins = [w for w in find_windows(pid=pid, title_hint="META") if w["visible"]]
            win = wins[0] if wins else None
        app = (hello.get("data") or {}).get("app", {})
        sess = {
            "session_id": sid, "owned": False, "port": port, "pid": pid,
            "window_id": win["hwnd"] if win else None,
            "window_title": win["title"] if win else None,
            "window_zoom": bool(win["zoomed"]) if win else False,
            "home": "", "version": app.get("version") or "",
            "app_info": app.get("raw", ""), "runtime_dir": str(runtime),
            "listen_scope": _listening_scope(port), "started_at": time.time(),
            "revision": 0, "last_sig": None, "last_state": hello.get("state") or {},
        }
        self._fault = None
        self.state["session"] = sess
        self.remote, self.bridge = remote, bridge
        self._jobs_dir = runtime / "jobs"
        self._jobs_dir.mkdir(parents=True, exist_ok=True)
        self._save_state()
        return {"status": "ok", "reused": False, **self.session_view()}

    def detach(self) -> dict:
        s = self.session
        if self.remote is not None:
            self.remote.close()
        self.remote = None
        self.bridge = None
        info = self.session_view() if s else {}
        self._fault = None
        self.state["session"] = None
        self._save_state()
        return {"status": "ok", "detached": True, "previous": info,
                "note": "META left running; connection released"}

    def close(self) -> dict:
        s = self.session
        if not s:
            return {"status": "ok", "closed": False, "note": "no session"}
        if not s.get("owned"):
            raise BridgeError("EXTERNAL_INSTANCE",
                              "session %s was attached to an external META instance; only detach is allowed"
                              % s.get("session_id"))
        pid = s.get("pid")
        faulted = bool(s.get("fault"))
        try:
            if faulted:
                # never send another command into a quarantined process
                pass
            elif self.bridge is not None:
                self.bridge.shutdown_meta(timeout=8.0)
            elif s.get("port"):
                remote = MetaRemote("127.0.0.1", int(s["port"]))
                remote.connect(timeout=3.0)
                try:
                    remote.send_command("options quit", timeout=8.0)
                except BridgeError:
                    pass
                remote.close()
        except Exception:
            pass
        deadline = time.time() + (1.0 if faulted else 10.0)
        while time.time() < deadline and pid and _pid_alive(int(pid)):
            time.sleep(0.2)
        forced = False
        if pid and _pid_alive(int(pid)):
            if not faulted:
                time.sleep(1.5)
        if pid and _pid_alive(int(pid)):
            try:
                subprocess.run(["taskkill", "/F", "/PID", str(int(pid))],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                forced = True
            except Exception:
                pass
        if self.remote is not None:
            self.remote.close()
        self.remote = None
        self.bridge = None
        sid = s.get("session_id")
        self._fault = None
        self.state["session"] = None
        self._save_state()
        return {"status": "ok", "closed": True, "session_id": sid, "pid": pid,
                "forced": forced, "was_faulted": faulted}

    def session_view(self) -> dict:
        s = self.session or {}
        return {k: s.get(k) for k in (
            "session_id", "version", "owned", "pid", "port", "window_id",
            "window_title", "window_zoom", "home", "listen_scope", "started_at",
            "revision")}

    # -- worker exchange ---------------------------------------------------
    def _require_connected(self) -> None:
        if self.session is None:
            raise BridgeError("NOT_CONNECTED", "no META session; call meta_session(action='launch') first")
        if self.bridge is None or self.remote is None or self.remote.sock is None:
            if not self._live_socket():
                raise BridgeError("SESSION_LOST", "META session socket is not available")

    def _update_snapshot(self, resp: dict) -> dict:
        """Refresh revision from the state snapshot returned by every worker call."""
        s = self.session
        if not s:
            return {}
        state = resp.get("state")
        if not isinstance(state, dict):
            return s
        sig = _state_signature(state)
        with self._state_lock:
            if s.get("last_sig") is None:
                s["last_sig"] = sig
            elif sig != s.get("last_sig"):
                s["revision"] = int(s.get("revision") or 0) + 1
                s["last_sig"] = sig
            s["last_state"] = state
            s["last_updated"] = time.time()
        self._save_state()
        return s

    def _write_job(self, job: dict) -> None:
        if not self._jobs_dir:
            return
        try:
            path = self._jobs_dir / ("%s.json" % job["job_id"])
            tmp = path.with_suffix(".json.tmp")
            public = {k: v for k, v in job.items() if k != "event"}
            tmp.write_text(json.dumps(public, ensure_ascii=False, indent=1, default=str),
                           encoding="utf-8")
            os.replace(tmp, path)
        except Exception:
            pass

    def submit(self, action: str, params: dict, *, soft_wait: float = 2.0,
               timeout: float = 30.0, context: dict | None = None) -> dict:
        """Start a worker action; wait up to ``soft_wait`` then return running+job_id."""
        self._require_connected()
        ferr = self.fault_error()
        if ferr is not None:
            raise ferr
        job_id = "j_" + uuid.uuid4().hex[:12]
        job = {"job_id": job_id, "action": action, "params": params,
               "context": context, "status": "queued", "started_at": time.time(),
               "finished_at": None, "result": None, "error": None,
               "final_text": None, "event": threading.Event()}
        self.jobs[job_id] = job

        def _runner():
            acquired = self._op_lock.acquire(timeout=timeout)
            if not acquired:
                job["status"] = "error"
                job["error"] = {"code": "BUSY", "message": "another GUI operation is still in flight"}
                job["finished_at"] = time.time()
                job["event"].set()
                self._write_job(job)
                return
            try:
                job["status"] = "running"
                self._write_job(job)
                ferr = self.fault_error()
                if ferr is not None:
                    raise ferr
                resp = self.bridge.request(action, params, timeout=timeout)
                job["raw"] = resp
                if resp.get("ok"):
                    job["status"] = "done"
                    job["result"] = resp
                else:
                    err = resp.get("error") or {"code": "META_INTERNAL", "message": "unknown"}
                    job["status"] = "error"
                    job["error"] = err
                    job["result"] = resp
                    if (err.get("fatal") or err.get("code") in
                            ("NATIVE_MEMORY_ERROR", "NATIVE_INTERNAL_ERROR")):
                        self._mark_faulted(err.get("code") or "NATIVE_MEMORY_ERROR",
                                           err.get("message") or "native META failure",
                                           err.get("details"), kind="native_fault",
                                           client_code="SESSION_FAULTED")
                self._update_snapshot(resp)
            except BridgeError as exc:
                job["status"] = "error"
                job["error"] = exc.as_dict()
                if exc.code == "OUTCOME_UNKNOWN":
                    self._mark_faulted("OUTCOME_UNKNOWN", exc.message, exc.details,
                                       kind="outcome_unknown", client_code="OUTCOME_UNKNOWN")
                elif exc.code == "SESSION_LOST" and not self.fault_info():
                    self._mark_faulted("SESSION_LOST", exc.message, exc.details,
                                       kind="session_lost", client_code="SESSION_LOST")
            except Exception as exc:  # noqa: BLE001
                job["status"] = "error"
                job["error"] = {"code": "META_INTERNAL", "message": "%s: %s" % (type(exc).__name__, exc)}
            finally:
                job["finished_at"] = time.time()
                job["event"].set()
                self._write_job(job)
                try:
                    self._op_lock.release()
                except RuntimeError:
                    pass

        t = threading.Thread(target=_runner, name="meta-job-%s" % job_id, daemon=True)
        job["thread"] = t
        t.start()
        job["event"].wait(timeout=soft_wait)
        return self._job_view(job)

    def _job_view(self, job: dict) -> dict:
        event: threading.Event = job["event"]
        if event.is_set():
            return {"state": job["status"], "job_id": job["job_id"],
                    "action": job["action"], "finished": True,
                    "result": job.get("result"), "error": job.get("error"),
                    "elapsed": round((job.get("finished_at") or time.time())
                                     - job["started_at"], 2)}
        return {"state": "running", "job_id": job["job_id"],
                "action": job["action"], "finished": False,
                "result": None, "error": None,
                "elapsed": round(time.time() - job["started_at"], 2)}

    def job_status(self, job_id: str) -> dict | None:
        job = self.jobs.get(job_id)
        if job is None and self._jobs_dir:
            path = self._jobs_dir / ("%s.json" % job_id)
            if path.exists():
                try:
                    return {"state": "unknown", **json.loads(path.read_text(encoding="utf-8")),
                            "note": "job belongs to an earlier server process; result file may be present"}
                except Exception:
                    return None
        return self._job_view(job) if job else None

    def get_job(self, job_id: str) -> dict | None:
        """Return the live job record (for post-processing finished jobs)."""
        return self.jobs.get(job_id)

    def save_job(self, job: dict) -> None:
        self._write_job(job)

    def request_sync(self, action: str, params: dict | None = None,
                     timeout: float = 30.0, soft_wait: float = 30.0) -> dict:
        view = self.submit(action, params or {}, soft_wait=soft_wait, timeout=timeout)
        if not view.get("finished"):
            return {"__running__": True, **view}
        if view["state"] == "error":
            raise _bridge_error_from_job(view)
        return view["result"]

    def check_revision(self, expected: int | None) -> dict:
        """Read live state back; raise STATE_CHANGED if the caller's version is stale."""
        status = self.request_sync("status", {}, timeout=15.0, soft_wait=15.0)
        s = self.session or {}
        rev = int(s.get("revision") or 0)
        if expected is not None and int(expected) != rev:
            raise _StateChanged(expected, rev, status.get("data") or {})
        return status

    def wait_idle(self, timeout: float = 0.0) -> bool:
        acquired = self._op_lock.acquire(timeout=timeout) if timeout > 0 else self._op_lock.acquire(False)
        if acquired:
            self._op_lock.release()
            return True
        return False


class _StateChanged(BridgeError):
    def __init__(self, expected, actual, state):
        super().__init__("STATE_CHANGED",
                         "live META state changed (expected revision %s, current %s)" % (expected, actual),
                         {"expected_revision": expected, "current_revision": actual,
                          "state": _public_state(state)})
        self.expected = expected
        self.actual = actual
        self.state = state


def _bridge_error_from_job(view: dict) -> BridgeError:
    err = view.get("error") or {}
    code = err.get("code") or "META_INTERNAL"
    if code == "STATE_CHANGED" and isinstance(err.get("details"), dict):
        return _StateChanged(err["details"].get("expected_revision"),
                             err["details"].get("current_revision"),
                             err["details"].get("state") or {})
    return BridgeError(code, err.get("message") or "worker error", err.get("details") or {})


def _state_signature(state: dict) -> str:
    """Stable fingerprint of the scene parts that define a revision."""
    view = {
        "models": [],
        "scalar_limits": state.get("scalar_limits"),
        "fringe_settings": state.get("fringe_settings"),
        "deform_display": state.get("deform_display"),
        "deformation_scale": state.get("deformation_scale"),
        "fringe_style": state.get("fringe_style"),
    }
    for m in state.get("models", []):
        cur = m.get("current") or {}
        view["models"].append({
            "id": m.get("id"), "name": m.get("name"),
            "subcase": cur.get("subcase"), "mode": cur.get("mode"),
            "resultset_id": cur.get("resultset_id"),
            "generate_sequence": cur.get("generate_sequence"),
            "resultset_kind": cur.get("resultset_kind"),
            "physical_base_resultset_id": m.get("physical_base_resultset_id"),
            "function_label": cur.get("function_label"),
            "nodal_label": cur.get("nodal_label"),
            "visible_parts": m.get("visible_parts"),
            "deformation_display": m.get("deformation_display"),
            "deformation_display_verified": m.get("deformation_display_verified"),
            "deformation_scale_requested": m.get("deformation_scale_requested"),
            "deformation_scale": state.get("deformation_scale"),
        })
    ann = [a.get("id") for a in state.get("annotations", [])]
    view["annotations"] = ann
    return json.dumps(view, sort_keys=True, ensure_ascii=False, default=str)


def _public_state(state: dict) -> dict:
    return {
        "active_window": state.get("active_window"),
        "windows": state.get("windows"),
        "models": [{"id": "m%s" % m.get("id"), "name": m.get("name"),
                    "window": m.get("window"),
                    "deformation_scale_requested": m.get("deformation_scale_requested"),
                    "deformation_state": m.get("deformation_state"),
                    "deformation_display": m.get("deformation_display"),
                    "deformation_display_verified": m.get("deformation_display_verified"),
                    "visible_parts": m.get("visible_parts"),
                    "physical_base_resultset_id": m.get("physical_base_resultset_id"),
                    "animation_target": m.get("animation_target"),
                    "current": m.get("current")} for m in state.get("models", [])],
        "scalar_limits": state.get("scalar_limits"),
        "fringe_settings": state.get("fringe_settings"),
        "deform_display": state.get("deform_display"),
        "deformation_scale": state.get("deformation_scale"),
        "deformation_scale_raw": state.get("deformation_scale_raw"),
        "deformation_scale_source": state.get("deformation_scale_source"),
        "deformation_display": state.get("deformation_display"),
        "deformation_probe": state.get("deformation_probe"),
        "animation": state.get("animation"),
        "annotations": state.get("annotations"),
    }


def _tail(path: Path, n: int) -> str:
    try:
        data = Path(path).read_bytes()
        return data[-n:].decode("utf-8", "replace")
    except Exception:
        return ""
