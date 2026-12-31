# -*- coding: utf-8 -*-
"""Live acceptance extras that don't fit the continuous demo loop.

A05  manual state switch invalidates a stale expected_revision (STATE_CHANGED)
A07  window-target capture (degraded path) produces a validated PNG
A08  camera/state interplay: stale query is refused instead of mixing cases
Finally restores the showcase display (modal SUBCASE 109 mode 1 paused).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import meta_mcp_server as s  # noqa: E402


def call(fn, *a, **k):
    r = json.loads(fn(*a, **k))
    if r.get("status") == "running":
        jid = r["job_id"]
        for _ in range(400):
            time.sleep(0.3)
            r = json.loads(s.meta_status(job_id=jid))
            if r.get("status") != "running":
                break
    return r


def main() -> int:
    tag = time.strftime("%Y%m%d_%H%M%S")
    out = {"tests": [], "run_tag": tag}
    st = json.loads(s.meta_status())
    if (st.get("data") or {}).get("connected") is not True:
        print("no connected session"); return 2
    # ---------- A05: stale expected_revision after manual switch ----------
    sel101 = call(s.meta_select, "m0", "101", field_id="displacement",
                  operation_id=tag + ":accept-a05-select101")
    rev_101 = sel101.get("revision")
    call(s.meta_contour, "m0", "displacement", component="magnitude",
         operation_id=tag + ":accept-a05-contour101")
    # engineer switches to 107 by hand inside META (simulated directly on the
    # worker, bypassing the MCP revision check)
    manual = s.MANAGER.request_sync("select", {"model_id": "m0", "case_id": "107",
                                               "field_id": "displacement"})
    st2 = json.loads(s.meta_status())
    rev_now = st2.get("revision")
    stale = call(s.meta_query, "max", model_id="m0", expected_revision=rev_101,
                 operation_id=tag + ":accept-a05-stale-query")
    a05 = {
        "select_101_revision": rev_101,
        "manual_switch_revision": rev_now,
        "stale_request_status": stale.get("status"),
        "stale_error_code": (stale.get("error") or {}).get("code"),
        "stale_details_current_revision": ((stale.get("error") or {}).get("details") or {}).get("current_revision"),
        "pass": stale.get("status") == "error"
                and (stale.get("error") or {}).get("code") == "STATE_CHANGED",
    }
    fresh = call(s.meta_query, "max", model_id="m0", expected_revision=rev_now)
    fd = fresh.get("data") or {}
    a05["resync_query"] = {"status": fresh.get("status"), "value": fd.get("value"),
                           "node": (fd.get("entity") or {}).get("id")}
    a05["pass"] = bool(a05["pass"] and fresh.get("status") == "ok"
                       and abs(fd.get("value", 0) - 1.3930803537368774) < 1e-4
                       and (fd.get("entity") or {}).get("id") == 39486)
    out["tests"].append({"id": "A05", **a05})

    # ---------- A07: window capture path ----------
    cap = call(s.meta_capture, "window", name="accept_window_capture",
               operation_id=tag + ":accept-a07-window")
    cd = cap.get("data") or {}
    a07 = {"status": cap.get("status"), "method": cd.get("method"),
           "target_actual": cd.get("target_actual"), "width": cd.get("width"),
           "height": cd.get("height"), "bytes": cd.get("bytes"),
           "path": cd.get("path"),
           "pass": cap.get("status") == "ok" and cd.get("target_actual") == "window"
                   and (cd.get("width") or 0) > 0 and (cd.get("bytes") or 0) > 0}
    out["tests"].append({"id": "A07-window", **a07})

    # ---------- A08: query leaves the configured view undisturbed ----------
    call(s.meta_select, "m0", "107", field_id="displacement", operation_id=tag + ":accept-a08-sel")
    call(s.meta_view, "m0", orientation="isometric", fit=True, deformation_scale=20,
         operation_id=tag + ":accept-a08-view20")
    call(s.meta_contour, "m0", "displacement", component="magnitude",
         operation_id=tag + ":accept-a08-contour")
    cap_before = call(s.meta_capture, "viewport", name="accept_a08_before",
                      operation_id=tag + ":accept-a08-cap-before")
    q = call(s.meta_query, "max", model_id="m0", annotate=False,
             operation_id=tag + ":accept-a08-query")
    cap_after = call(s.meta_capture, "viewport", name="accept_a08_after",
                     operation_id=tag + ":accept-a08-cap-after")
    sb = (cap_before.get("data") or {}).get("sha256")
    sa = (cap_after.get("data") or {}).get("sha256")
    v = call(s.meta_view, "m0", orientation="isometric", fit=True, deformation_scale=20,
             operation_id=tag + ":accept-a08-view20b")
    va = (v.get("data") or {}).get("applied") or {}
    scale = va.get("deformation_scale")
    scale_ok = bool(va.get("deformation_scale_requested") == 20 and (
        (va.get("deformation_scale_readback_ok") is True and scale == 20
         and (v.get("evidence") or {}).get("display") == "verified")
        or (va.get("deformation_scale_readback_ok") is False and scale is None
            and (v.get("evidence") or {}).get("display") == "unverified")))
    a08 = {"scale_readback": scale, "scale_requested": va.get("deformation_scale_requested"),
           "scale_readback_ok": va.get("deformation_scale_readback_ok"),
           "scale_source": va.get("deformation_scale_source"),
           "display_evidence": (v.get("evidence") or {}).get("display"),
           "capture_before": cap_before.get("status"), "capture_after": cap_after.get("status"),
           "view_unchanged_by_query": bool(sb and sa and sb == sa),
           "query_status": q.get("status"),
           "query_value": (q.get("data") or {}).get("value"),
           "pass": q.get("status") == "ok" and scale_ok
                   and bool(sb and sa and sb == sa)}
    out["tests"].append({"id": "A08-view-retain", **a08})

    # ---------- P0-1/P0-3: stress faces, probe, component-following query ----------
    call(s.meta_select, "m0", "107", field_id="displacement", operation_id=tag + ":p0-sel107")
    call(s.meta_contour, "m0", "stress", component="von_mises", position="centroid",
         section="max_top_bottom", averaging="none", operation_id=tag + ":p0-cont-s")
    qs = call(s.meta_query, "max", model_id="m0", operation_id=tag + ":p0-q-s")
    qd = qs.get("data") or {}
    p66 = call(s.meta_query, "probe", model_id="m0", entity="element:66402",
               operation_id=tag + ":p0-probe66402")
    p66d = p66.get("data") or {}
    call(s.meta_contour, "m0", "stress", component="von_mises", position="centroid",
         section="top", averaging="none", operation_id=tag + ":p0-cont-top")
    qtop = call(s.meta_query, "max", model_id="m0", operation_id=tag + ":p0-q-top")
    qtd = qtop.get("data") or {}
    mismatch = call(s.meta_query, "max", model_id="m0", section="max_top_bottom",
                    operation_id=tag + ":p0-q-mismatch")
    p0_stress = {
        "max": {"value": qd.get("value"), "layer": qd.get("layer"),
                "entity": (qd.get("entity") or {}).get("id"),
                "top": qd.get("top"), "bottom": qd.get("bottom")},
        "probe_66402": {"value": p66d.get("value"), "top": p66d.get("top"),
                        "bottom": p66d.get("bottom"), "layer": p66d.get("layer")},
        "top_max": {"value": qtd.get("value"), "entity": (qtd.get("entity") or {}).get("id"),
                    "section": qtd.get("section")},
        "mismatch_code": (mismatch.get("error") or {}).get("code"),
        "mismatch_status": mismatch.get("status"),
        "pass": (qs.get("status") == "ok" and abs((qd.get("value") or 0) - 75.054742) < 0.01
                 and (qd.get("entity") or {}).get("id") == 23795 and qd.get("layer") == "bottom"
                 and p66.get("status") == "ok" and abs((p66d.get("value") or 0) - 51.786433) < 0.01
                 and qtop.get("status") == "ok" and abs((qtd.get("value") or 0) - 56.579319) < 0.01
                 and (qtd.get("entity") or {}).get("id") == 28725
                 and mismatch.get("status") == "error"
                 and (mismatch.get("error") or {}).get("code") == "FIELD_MISMATCH"),
    }
    out["tests"].append({"id": "P0-stress", **p0_stress})

    call(s.meta_contour, "m0", "displacement", component="x", operation_id=tag + ":p0-cont-ux")
    qx = call(s.meta_query, "max", model_id="m0", operation_id=tag + ":p0-q-ux-default")
    qxd = qx.get("data") or {}
    qx_explicit = call(s.meta_query, "max", model_id="m0", component="x",
                       operation_id=tag + ":p0-q-ux-explicit")
    qxe = qx_explicit.get("data") or {}
    p0_comp = {
        "default": {"value": qxd.get("value"), "component": qxd.get("component"),
                    "node": (qxd.get("entity") or {}).get("id")},
        "explicit": {"value": qxe.get("value"), "component": qxe.get("component")},
        "pass": (qx.get("status") == "ok" and qx_explicit.get("status") == "ok"
                 and abs((qxd.get("value") or 0) - 0.07746039) < 1e-5
                 and (qxd.get("entity") or {}).get("id") == 58236
                 and qxd.get("component") == "x"),
    }
    out["tests"].append({"id": "P0-component", **p0_comp})

    # ---------- P0-2: node and element focus ----------
    fn = call(s.meta_view, "m0", focus="node:39486", operation_id=tag + ":p0-focus-node")
    fnd = ((fn.get("data") or {}).get("applied") or {}).get("focus") or {}
    fe = call(s.meta_view, "m0", focus="element:23795", operation_id=tag + ":p0-focus-elem")
    fed = ((fe.get("data") or {}).get("applied") or {}).get("focus") or {}
    fit = call(s.meta_view, "m0", fit=True, operation_id=tag + ":p0-fit")
    fit_view = ((fit.get("data") or {}).get("applied") or {}).get("view_readback") or {}
    p0_focus = {
        "node": {"status": fn.get("status"), "verified": (fnd.get("view") or {}).get("verified"),
                 "reference_error": (fnd.get("view") or {}).get("reference_error")},
        "element": {"status": fe.get("status"), "verified": (fed.get("view") or {}).get("verified"),
                    "reference_error": (fed.get("view") or {}).get("reference_error")},
        "fit_reference": fit_view.get("reference"),
        "pass": (fn.get("status") == "ok" and fe.get("status") == "ok"
                 and (fnd.get("view") or {}).get("verified") is True
                 and (fed.get("view") or {}).get("verified") is True
                 and fit.get("status") == "ok" and bool(fit_view.get("reference"))),
    }
    out["tests"].append({"id": "P0-focus", **p0_focus})

    # ---------- P0-capture: explicit model capture while the other window is active ----------
    call(s.meta_view, "m1", orientation="isometric", fit=True,
         operation_id=tag + ":p0-view-m1-active")
    st_act = json.loads(s.meta_status())
    active_before = (st_act.get("data") or {}).get("active_window")
    cap_m0 = call(s.meta_capture, "viewport", name="accept_bound_m0", model_id="m0",
                  operation_id=tag + ":p0-cap-m0")
    cm0 = cap_m0.get("data") or {}
    cap_m1 = call(s.meta_capture, "viewport", name="accept_bound_m1", model_id="m1",
                  operation_id=tag + ":p0-cap-m1")
    cm1 = cap_m1.get("data") or {}
    sc0 = cm0.get("scene") or {}
    sc1 = cm1.get("scene") or {}
    t0 = sc0.get("target") or {}
    t1 = sc1.get("target") or {}
    p0_capture = {
        "active_before_m0_capture": active_before,
        "m0": {"status": cap_m0.get("status"), "model_id": cm0.get("model_id"),
               "requested": cm0.get("requested_model_id"), "window": cm0.get("window"),
               "subcase": t0.get("subcase"), "sha256": cm0.get("sha256"),
               "scene_check": cm0.get("scene_check")},
        "m1": {"status": cap_m1.get("status"), "model_id": cm1.get("model_id"),
               "window": cm1.get("window"), "subcase": t1.get("subcase"),
               "mode": t1.get("mode"), "sha256": cm1.get("sha256")},
        "pass": (cap_m0.get("status") == "ok" and cap_m1.get("status") == "ok"
                 and cm0.get("model_id") == "m0" and cm0.get("window") == "MetaPost"
                 and cm0.get("requested_model_id") == "m0" and t0.get("subcase") == 107
                 and cm1.get("model_id") == "m1" and cm1.get("window") == "MetaPost_1"
                 and t1.get("subcase") == 109
                 and cm0.get("sha256") != cm1.get("sha256")
                 and (cm0.get("scene_check") or {}).get("matched") is True),
    }
    out["tests"].append({"id": "P0-capture-binding", **p0_capture})

    # ---------- P0-animation: stability samples on 109/1 ----------
    call(s.meta_select, "m1", "109", mode=1, operation_id=tag + ":p0-sel109")
    play = call(s.meta_animate, "play", model_id="m1", speed=25, operation_id=tag + ":p0-anim-play")
    pd = play.get("data") or {}
    samples = pd.get("stability_samples") or []
    pause = call(s.meta_animate, "pause", model_id="m1", operation_id=tag + ":p0-anim-pause")
    paused = (pause.get("data") or {})
    p0_anim = {
        "status": play.get("status"), "stable": pd.get("stable"),
        "samples": samples, "paused": {"subcase": paused.get("subcase"), "mode": paused.get("mode")},
        "pass": (play.get("status") == "ok" and pd.get("stable") is True
                 and len(samples) >= 3
                 and all((x.get("subcase"), x.get("mode")) == (109, 1) for x in samples)
                 and paused.get("subcase") == 109 and paused.get("mode") == 1),
    }
    out["tests"].append({"id": "P0-animation", **p0_anim})

    # ---------- P0-scale evidence: separate requested/readback, verified if readable ----------
    scale_v = call(s.meta_view, "m0", deformation_scale=20, operation_id=tag + ":p0-scale20")
    sv = (scale_v.get("data") or {}).get("applied") or {}
    p0_scale = {
        "requested": sv.get("deformation_scale_requested"),
        "readback": sv.get("deformation_scale"),
        "readback_source": sv.get("deformation_scale_source"),
        "readback_ok": sv.get("deformation_scale_readback_ok"),
        "display_evidence": (scale_v.get("evidence") or {}).get("display"),
        "pass": (scale_v.get("status") == "ok"
                 and sv.get("deformation_scale_requested") == 20
                 and ((sv.get("deformation_scale_readback_ok") is True
                       and sv.get("deformation_scale") == 20
                       and (scale_v.get("evidence") or {}).get("display") == "verified")
                      or (sv.get("deformation_scale_readback_ok") is False
                          and sv.get("deformation_scale") is None
                          and (scale_v.get("evidence") or {}).get("display") == "unverified"))),
    }
    out["tests"].append({"id": "P0-scale-evidence", **p0_scale})

    # ---------- restore showcase display: static 107 displacement + modal 109/1 paused ----------
    call(s.meta_select, "m0", "107", field_id="displacement", operation_id=tag + ":accept-restore-static")
    call(s.meta_view, "m0", orientation="isometric", fit=True, deformation_scale=1,
         operation_id=tag + ":accept-restore-static-view")
    call(s.meta_contour, "m0", "displacement", component="magnitude",
         operation_id=tag + ":accept-restore-static-contour")
    call(s.meta_select, "m1", "109", mode=1, operation_id=tag + ":accept-restore-109-1")
    call(s.meta_view, "m1", orientation="isometric", fit=True, deformation_scale=10,
         operation_id=tag + ":accept-restore-view")
    call(s.meta_animate, "play", model_id="m1", speed=25,
         operation_id=tag + ":accept-restore-play")
    time.sleep(1.2)
    call(s.meta_animate, "pause", model_id="m1", operation_id=tag + ":accept-restore-pause")
    stf = json.loads(s.meta_status())
    out["final_state"] = {
        "active_window": (stf.get("data") or {}).get("active_window"),
        "models": [{"id": m.get("model_id"),
                    "current": (m.get("current") or {}).get("subcase"),
                    "mode": (m.get("current") or {}).get("mode")}
                   for m in (stf.get("data") or {}).get("models", [])],
    }
    out["all_passed"] = all(t["pass"] for t in out["tests"])
    dst = ROOT / "out" / "meta" / "validation"
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "acceptance_extra.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
