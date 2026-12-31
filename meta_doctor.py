# -*- coding: utf-8 -*-
"""Diagnose the CAEWeave META MCP environment.

    python meta_doctor.py            # human report
    python meta_doctor.py --json     # machine readable
    python meta_doctor.py --config <path>/mcp.json

Exit codes: 0 = META found and config coherent; 1 = META found but MCP config
missing/stale; 2 = no usable META installation or MCP SDK.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from meta_session import (BAT_NAME, LOG_DIR, SERVER_DIR, STATE_FILE,
                          discover_meta_installs, resolve_meta_home)

DEFAULT_CONFIGS = [
    os.path.expanduser(r"~/.workbuddy/mcp.json"),
    os.path.expanduser(r"~/.cursor/mcp.json"),
]


def _mcp_sdk_version() -> str | None:
    try:
        import mcp  # noqa: F401
        try:
            return getattr(mcp, "__version__", "installed")
        except Exception:
            return "installed"
    except Exception:
        return None


def _check_config(path: str) -> dict:
    out = {"path": path, "exists": Path(path).is_file(), "server_present": False,
           "snippet": None}
    py = sys.executable.replace("\\", "/")
    server = str(SERVER_DIR / "meta_mcp_server.py").replace("\\", "/")
    snippet = {
        "mcpServers": {
            "caeweave-meta": {
                "command": py,
                "args": [server],
                "env": {},
            }
        }
    }
    out["snippet"] = snippet
    if out["exists"]:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            servers = data.get("mcpServers") or data.get("servers") or {}
            out["server_present"] = "caeweave-meta" in servers
            out["servers"] = list(servers.keys())
        except Exception as exc:
            out["error"] = str(exc)
    return out


def build_report(config_paths: list[str]) -> dict:
    installs = discover_meta_installs()
    home, _ = resolve_meta_home("")
    report = {
        "meta_found": home is not None,
        "selected_home": str(home) if home else None,
        "installations": installs,
        "mcp_sdk": _mcp_sdk_version(),
        "python": sys.executable,
        "python_version": sys.version.split()[0],
        "configs": [],
        "session_state": None,
        "out_root": str(SERVER_DIR / "out" / "meta"),
        "exit_code": 0,
    }
    for p in config_paths:
        report["configs"].append(_check_config(p))
    if STATE_FILE.is_file():
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            sess = st.get("session")
            report["session_state"] = {
                "session_id": sess.get("session_id") if sess else None,
                "pid": sess.get("pid") if sess else None,
                "port": sess.get("port") if sess else None,
                "owned": bool(sess.get("owned")) if sess else None,
                "revision": sess.get("revision") if sess else None,
                "window_id": sess.get("window_id") if sess else None,
            }
        except Exception:
            report["session_state"] = {"error": "unreadable state file"}
    if home is None or report["mcp_sdk"] is None:
        report["exit_code"] = 2
    elif not any(c["server_present"] for c in report["configs"]):
        report["exit_code"] = 1
    return report


def print_human(rep: dict) -> None:
    print("CAEWeave META MCP doctor")
    print("=" * 40)
    print("META installs found: %d" % len(rep["installations"]))
    for inst in rep["installations"]:
        print("  - %s (v%s)  ODB converters: %d" %
              (inst["home"], inst["version"], len(inst.get("odb_converters") or [])))
    print("selected home:      ", rep["selected_home"])
    print("MCP SDK:            ", rep["mcp_sdk"] or "MISSING (pip install 'mcp>=1.2.0')")
    print("Python:             ", rep["python_version"], rep["python"])
    print("out root:           ", rep["out_root"])
    st = rep.get("session_state")
    if st:
        print("session state:      ", st)
    print("MCP configs:")
    for c in rep["configs"]:
        print("  - %s exists=%s caeweave-meta=%s" %
              (c["path"], c["exists"], c["server_present"]))
    if rep["exit_code"] != 0:
        print("\nPaste into your MCP client config (mcpServers):")
        print(json.dumps(rep["configs"][0]["snippet"], ensure_ascii=False, indent=2))
    print("\nWindows display note: META must run in an interactive desktop session; "
          "remote-control port is bound on localhost.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Diagnose META MCP environment")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--config", action="append", default=[])
    args = ap.parse_args(argv)
    configs = args.config or DEFAULT_CONFIGS
    rep = build_report(configs)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=1))
    else:
        print_human(rep)
    return int(rep["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
