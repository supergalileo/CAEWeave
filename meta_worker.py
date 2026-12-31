# -*- coding: utf-8 -*-
"""Runs *inside* BETA CAE META (embedded Python 3.11) - CAEWeave META bridge worker.

The external MCP server copies this file into a per-session runtime directory,
writes ``worker_current.json`` (pointing at a request folder) and sends::

    script execute "<runtime>/meta_worker.py::run()"

The worker reads ``request.json``, executes one action against the live META
GUI session (official ``meta`` Python API + session commands), and writes
``response.json`` atomically.  It never imports anything from the repository.

This file is intentionally dependency-free (stdlib + meta only).
"""
import json
import os
import re
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "worker_state.json")
POINTER_FILE = os.path.join(HERE, "worker_current.json")


# ------------------------------------------------------------------ errors ---
class WorkerError(Exception):
    def __init__(self, code, message, details=None):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.details = details or {}


# ------------------------------------------------------------------- utils ---
def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1, default=str)
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass
    os.replace(tmp, path)


def _load_state():
    return _read_json(STATE_FILE, {}) or {}


def _save_state(state):
    _write_json(STATE_FILE, state)


def _norm(path):
    return os.path.abspath(path).replace("\\", "/") if path else path


def _m(model_id):
    from meta import models
    mid = _meta_id(model_id)
    m = models.ModelById(mid)
    if m is None or not getattr(m, "id", None) is not None:
        raise WorkerError("MODEL_NOT_FOUND", "model not found: %r" % (model_id,))
    return m


def _meta_id(model_id):
    if isinstance(model_id, int):
        return model_id
    s = str(model_id).strip()
    if s.startswith("m") or s.startswith("M"):
        s = s[1:]
    return int(s)


def _win_for_model(model, prefer=None):
    """Return the window that currently owns ``model`` (active page)."""
    from meta import windows
    if prefer:
        try:
            w = windows.WindowByName(prefer)
            if w:
                return w
        except Exception:
            pass
    active = windows.ActiveWindow()
    try:
        if active is not None:
            for mm in active.get_models("all"):
                if int(mm.id) == int(model.id):
                    return active
    except Exception:
        pass
    for w in windows.Windows():
        try:
            for mm in w.get_models("all"):
                if int(mm.id) == int(model.id):
                    return w
        except Exception:
            continue
    return active



def _activate(m, win):
    """Make ``m`` and its window the active editing target (needed with 2+ windows)."""
    try:
        if win is not None:
            win.activate()
    except Exception:
        pass
    try:
        if not getattr(m, "active", 0):
            m.activate()
    except Exception:
        pass


def _model_record(state, model_id):
    return (state.get("models") or {}).get(str(_meta_id(model_id)), {})


def _units_for(state, model_id):
    rec = _model_record(state, model_id)
    return rec.get("units") or {}


def _unit_text(units, kind):
    val = (units or {}).get(kind)
    if val:
        return val
    return "unspecified"


def _safe_appinfo():
    try:
        from meta import session as m_session
        s = m_session.ApplicationInformation() or ""
        first = s.splitlines()[0] if s.splitlines() else s
        version = ""
        import re as _re
        m = _re.search("version" + ":" + r"\s*([0-9A-Za-z_.-]+)", s)
        if m:
            version = m.group(1)
        return {"raw": s[:600], "version": version, "headline": first.strip()}
    except Exception:
        return {"raw": "", "version": "", "headline": ""}


# --------------------------------------------------------------- snapshot ---
def _parse_float(value):
    try:
        return float(str(value).strip())
    except Exception:
        return None


def _deformation_scale_readback():
    """Read META's current-window deformation scale factor.

    META exposes ``CUR_DEF_SCALE_FACTOR``; it returns ``Varies`` whenever the
    loaded states do not share a single display factor.  There is no numeric
    read-back for that case, so callers must treat ``None`` as unreadable.
    The display on/off state is verified separately with the native pointer
    projection probe (``_probe_deformation_display``).
    """
    from meta import utils as mutils
    try:
        raw = mutils.MetaGetVariable("CUR_DEF_SCALE_FACTOR")
    except Exception:
        return None, "", "unavailable"
    val = _parse_float(raw)
    if val is not None:
        return val, str(raw), "meta_variable"
    return None, str(raw if raw is not None else ""), "unavailable"


def _model_window_name(m):
    try:
        w = _win_for_model(m)
        return w.name if w is not None else None
    except Exception:
        return None


def snapshot():
    """Cheap read-back of the visible META session (no heavy result arrays)."""
    from meta import windows, models, annotations, utils as mutils
    state = _load_state()
    out = {"app": _safe_appinfo(), "windows": [], "active_window": None,
           "models": [], "annotations": [], "deformation_scale": None,
           "deformation_scale_raw": "", "deformation_scale_source": "unavailable",
           "deformation_display": "unknown", "deformation_probe": None,
           "deform_display": state.get("deform_display") or "on",
           "scalar_limits": None, "fringe_style": None, "fringe_settings": None,
           "animation": state.get("animation") or {"playing": False, "active": False}}
    try:
        act = windows.ActiveWindow()
        out["active_window"] = act.name if act else None
    except Exception:
        act = None
    try:
        for w in windows.Windows():
            try:
                sz = list(w.get_size())
            except Exception:
                sz = None
            out["windows"].append({"name": w.name, "active": bool(getattr(w, "active", 0)),
                                   "size": sz})
    except Exception as e:
        out["windows_error"] = repr(e)
    try:
        if act is not None:
            out["scalar_limits"] = [float(act.get_scalar_limit("min")),
                                    float(act.get_scalar_limit("max"))]
            try:
                fs = act.get_fringe_settings("scalar") or {}
                out["fringe_style"] = fs.get("style")
                out["fringe_settings"] = {k: fs.get(k) for k in
                                          ("srange_set", "rangebehavior", "style")}
            except Exception:
                pass
            try:
                out["fringe_active"] = list(act.get_fringe_names("active") or [])
            except Exception:
                pass
    except Exception as e:
        out["fringe_error"] = repr(e)
    scale, raw, source = _deformation_scale_readback()
    out["deformation_scale"] = scale
    out["deformation_scale_raw"] = raw
    out["deformation_scale_source"] = source
    anim = state.get("animation") or {}
    try:
        for m in models.Models():
            rec = _model_record(state, int(m.id))
            item = {"id": int(m.id), "name": m.name, "deck": m.deck,
                    "active": bool(getattr(m, "active", 0)),
                    "label": getattr(m, "label", ""),
                    "window": _model_window_name(m)}
            eff_scale = _effective_deformation_scale(m, state)
            item["deformation_scale_requested"] = eff_scale
            item["deformation_state"] = "undeformed" if eff_scale == 0.0 else "deformed"
            item["disp_scale"] = rec.get("disp_scale")
            item["deformation_display"] = rec.get("deformation_display") or "unknown"
            item["deformation_display_verified"] = rec.get("deformation_display_verified")
            item["deformation_probe"] = rec.get("deformation_probe")
            item["physical_base_resultset_id"] = (rec.get("physical_base") or {}).get("resultset_id")
            item["animation_target"] = bool(anim.get("active")
                                            and int(anim.get("model") or -1) == int(m.id))
            try:
                item["visible_parts"] = sorted(int(x) for x in
                                               _visible_part_ids(m, list(m.get_parts() or [])))
            except Exception as exc:
                item["visible_parts"] = None
                item["visible_parts_error"] = repr(exc)
            try:
                allr = list(m.get_resultsets(exclude_generated=False) or [])
                item["base_resultsets_count"] = sum(1 for x in allr if _gen_seq(x) == 0)
                item["generated_resultsets_count"] = sum(1 for x in allr if _gen_seq(x) not in (0, None))
            except Exception:
                item["base_resultsets_count"] = None
                item["generated_resultsets_count"] = None
            try:
                cur = m.get_current_resultset()
                if cur is not None:
                    seq = _gen_seq(cur)
                    item["current"] = {
                        "resultset_id": cur.get_id(),
                        "generate_sequence": seq,
                        "resultset_kind": _rs_kind(cur),
                        "is_original": bool(seq == 0),
                        "subcase": cur.subcase, "mode": cur.mode,
                        "step": cur.step, "time": cur.time,
                        "frequency": cur.frequency,
                        "name": cur.name,
                        "scalar_labels": list(cur.get_string_scalar_labels() or []),
                        "vector_labels": list(cur.get_string_vector_labels() or []),
                        "deformation_labels": list(cur.get_string_deformation_labels() or []),
                        "function_label": cur.function_data_label,
                        "nodal_label": cur.nodal_data_label,
                        "layers": list(cur.get_layers() or []),
                    }
                else:
                    item["current"] = None
            except Exception as e:
                item["current_error"] = repr(e)
            out["models"].append(item)
        active_models = [x for x in out["models"] if x.get("window") == out.get("active_window")]
        if active_models:
            out["deformation_display"] = active_models[0].get("deformation_display")
            out["deformation_probe"] = active_models[0].get("deformation_probe")
    except Exception as e:
        out["models_error"] = repr(e)
    try:
        out["annotations"] = [{"id": int(a.id), "text": (a.text or "")[:80]}
                              for a in annotations.AnnotationsOfWindow(out["active_window"] or "")]
    except Exception:
        pass
    return out


# ------------------------------------------- physical / generated result state ---
def _gen_seq(rs):
    """META's native generation index: 0 = original physical resultset."""
    if rs is None:
        return None
    try:
        return int(rs.generate_sequence)
    except Exception:
        return None


def _rs_kind(rs):
    seq = _gen_seq(rs)
    if seq is None:
        return "unknown"
    return "original" if seq == 0 else "animation_generated"


def _is_generated(rs):
    seq = _gen_seq(rs)
    return None if seq is None else seq != 0


def _angle_of_name(name):
    m = re.search(r"ANGLE\s+([0-9.+-]+)", name or "", flags=re.I)
    try:
        return float(m.group(1)) if m else None
    except Exception:
        return None


def _source_dict(m, win, rs, state, *, restored_from_generated=False,
                 restored_generated_id=None, restored_generated_seq=None,
                 animation_pose_allowed=False):
    rec = _model_record(state, m.id) if state is not None else {}
    cur = rs
    seq = _gen_seq(cur)
    base = (rec.get("physical_base") or {}) if isinstance(rec, dict) else {}
    out = {
        "model_id": "m%d" % int(m.id),
        "window": win.name if win is not None else None,
        "resultset_id": cur.get_id() if cur is not None else None,
        "resultset_kind": _rs_kind(cur),
        "generate_sequence": seq,
        "is_original": bool(seq == 0),
        "subcase": int(round(float(cur.subcase))) if cur is not None else None,
        "mode": int(round(float(cur.mode))) if cur is not None else None,
        "name": (cur.name or "")[:240] if cur is not None else None,
        "function_label": cur.function_data_label if cur is not None else None,
        "nodal_label": cur.nodal_data_label if cur is not None else None,
        "scalar_labels": list(cur.get_string_scalar_labels() or []) if cur is not None else [],
        "deformation_labels": list(cur.get_string_deformation_labels() or []) if cur is not None else [],
        "layers": list(cur.get_layers() or []) if cur is not None else [],
        "angle": _angle_of_name(cur.name) if cur is not None else None,
        "physical_base_resultset_id": base.get("resultset_id"),
        "restored_from_generated": bool(restored_from_generated),
        "restored_generated_resultset_id": restored_generated_id,
        "restored_generated_sequence": restored_generated_seq,
        "animation_pose_allowed": bool(animation_pose_allowed),
        "deformation_scale_requested": rec.get("deformation_scale_requested"),
        "deformation_state": rec.get("deformation_state"),
        "deformation_display": rec.get("deformation_display"),
        "deformation_display_verified": rec.get("deformation_display_verified"),
    }
    try:
        gen = cur.get_resultsets("generator") if (cur is not None and seq and seq > 0) else []
        if gen:
            g0 = gen[0]
            out["generator_resultset_id"] = g0.get_id()
            out["generator_generate_sequence"] = _gen_seq(g0)
    except Exception:
        pass
    return out


def _record_physical_base(state, m, rs, extra=None):
    if rs is None:
        return None
    if _gen_seq(rs) != 0:
        raise WorkerError("GENERATED_STATE_NOT_PHYSICAL",
                          "refusing to record a generated resultset as the physical base",
                          {"resultset_id": rs.get_id(), "generate_sequence": _gen_seq(rs)})
    rec = (state.setdefault("models", {})).setdefault(str(int(m.id)), {})
    base = {
        "resultset_id": rs.get_id(),
        "subcase": int(round(float(rs.subcase))),
        "mode": int(round(float(rs.mode))),
        "name": (rs.name or "")[:240],
        "function_label": rs.function_data_label,
        "nodal_label": rs.nodal_data_label,
        "scalar_labels": list(rs.get_string_scalar_labels() or []),
        "deformation_labels": list(rs.get_string_deformation_labels() or []),
        "layers": list(rs.get_layers() or []),
        "generate_sequence": 0,
    }
    if extra:
        base.update(extra)
    rec["physical_base"] = base
    _save_state(state)
    return base


def _find_base_by_id(m, rid):
    if rid is None:
        return None
    try:
        rid = int(rid)
    except Exception:
        return None
    for r in _base_resultsets(m):
        try:
            if int(r.get_id()) == rid and _gen_seq(r) == 0:
                return r
        except Exception:
            continue
    return None


def _recorded_base(m, state, rs=None):
    rec = _model_record(state, m.id)
    base = rec.get("physical_base") or {}
    cand = _find_base_by_id(m, base.get("resultset_id"))
    if cand is not None:
        return cand
    if rs is not None and _gen_seq(rs) == 0:
        return rs
    return None


def _restore_physical_base(m, win, state, trigger="operation"):
    """Replace a generated current state with the recorded original resultset.

    META's animation can advance every 3D window on the page.  This function
    switches this model back to its original physical resultset (sequence 0),
    verifies the switch by read-back, and reports the provenance.  It never
    touches other models, so a paused modal pose in another window is kept.
    """
    cur = m.get_current_resultset()
    if cur is None:
        raise WorkerError("FIELD_MISSING", "model m%d has no current resultset" % int(m.id))
    cur_seq = _gen_seq(cur)
    if cur_seq == 0:
        return _source_dict(m, win, cur, state)
    if cur_seq is None:
        raise WorkerError("GENERATED_STATE_UNVERIFIED",
                          "cannot read META generate_sequence for the current resultset",
                          {"resultset_id": cur.get_id(), "name": (cur.name or "")[:160]})
    base = _recorded_base(m, state)
    if base is None:
        try:
            gens = cur.get_resultsets("generator") or []
            if gens and _gen_seq(gens[0]) == 0:
                base = gens[0]
        except Exception:
            base = None
    if base is None:
        raise WorkerError("GENERATED_STATE_UNVERIFIED",
                          "current state of m%d is animation-generated (sequence %s) and no original "
                          "base resultset is recorded; refusing to read it as engineering data"
                          % (int(m.id), cur_seq),
                          {"trigger": trigger, "current": _resultset_summary(cur),
                           "physical_base": _model_record(state, m.id).get("physical_base")})
    _activate(m, win)
    ok = False
    try:
        ok = win.set_current_resultset(m, base)
    except Exception as exc:
        raise WorkerError("GENERATED_STATE_RESTORE_FAILED",
                          "META raised while restoring original resultset: %s" % exc,
                          {"trigger": trigger, "base": _resultset_summary(base),
                           "current": _resultset_summary(cur)})
    cur2 = m.get_current_resultset()
    if (not ok or cur2 is None or cur2.get_id() != base.get_id()
            or _gen_seq(cur2) != 0):
        raise WorkerError("GENERATED_STATE_RESTORE_FAILED",
                          "META did not accept the original physical resultset for m%d" % int(m.id),
                          {"trigger": trigger, "base": _resultset_summary(base),
                           "current": _resultset_summary(cur2), "return": bool(ok)})
    return _source_dict(m, win, cur2, state, restored_from_generated=True,
                        restored_generated_id=cur.get_id(),
                        restored_generated_seq=cur_seq)


def _ensure_physical_resultset(m, win, state, operation, allow_animation_pose=False,
                               require_base_id=None):
    """Guarantee the current resultset is an original physical state.

    * original (generate_sequence == 0) -> accepted;
    * animation-generated on a non-animation model -> restored to its recorded
      physical base and read back;
    * animation-generated pose of the active animation model -> rejected for
      engineering queries; only capture may explicitly allow the paused pose;
    * unknown generation status -> rejected.
    """
    cur = m.get_current_resultset()
    if cur is None:
        raise WorkerError("FIELD_MISSING", "no current resultset; call meta_select first")
    seq = _gen_seq(cur)
    if seq is None:
        raise WorkerError("GENERATED_STATE_UNVERIFIED",
                          "cannot verify resultset provenance (generate_sequence unreadable)",
                          {"resultset_id": cur.get_id(), "name": (cur.name or "")[:160]})
    if seq == 0:
        rec = _model_record(state, m.id)
        if not rec.get("physical_base"):
            _record_physical_base(state, m, cur)
        if require_base_id is not None and cur.get_id() != int(require_base_id):
            raise WorkerError("STATE_CHANGED",
                              "current original resultset %s is not the recorded physical base %s"
                              % (cur.get_id(), require_base_id),
                              {"current": _resultset_summary(cur),
                               "physical_base": rec.get("physical_base")})
        return _source_dict(m, win, cur, state)
    anim = state.get("animation") or {}
    target = False
    try:
        target = bool(anim.get("active")
                      and int(anim.get("model") or -1) == int(m.id)
                      and int(round(float(cur.subcase))) == int(anim.get("subcase") or -2)
                      and int(round(float(cur.mode))) == int(anim.get("mode") or -3))
    except Exception:
        target = False
    if target:
        if allow_animation_pose:
            return _source_dict(m, win, cur, state, animation_pose_allowed=True)
        raise WorkerError(
            "GENERATED_STATE_NOT_PHYSICAL",
            "current state of m%d is animation-generated (sequence %s); engineering queries "
            "must use an original physical resultset" % (int(m.id), seq),
            {"operation": operation, "current": _resultset_summary(cur),
             "physical_base": _model_record(state, m.id).get("physical_base"),
             "hint": "pause and select the original case/mode with meta_select, or query the "
                     "static model; generated poses are visual-only"})
    return _restore_physical_base(m, win, state, trigger=operation)


def _cleanup_generated_resultsets(m, keep_ids=None, state=None):
    """Delete generated animation resultsets for one model (never originals)."""
    keep = set(int(x) for x in (keep_ids or []))
    out = {"model_id": "m%d" % int(m.id), "deleted": [], "failed": [],
           "before_generated": 0, "after_generated": 0}
    try:
        allr = list(m.get_resultsets(exclude_generated=False) or [])
    except Exception as exc:
        out["error"] = repr(exc)
        return out
    cur = m.get_current_resultset()
    cur_id = cur.get_id() if cur is not None else None
    gens = [r for r in allr if _gen_seq(r) not in (0, None)]
    out["before_generated"] = len(gens)
    for r in gens:
        try:
            rid = int(r.get_id())
        except Exception:
            continue
        if rid in keep or rid == cur_id:
            continue
        try:
            r.delete()
            out["deleted"].append(int(rid))
        except Exception as exc:
            out["failed"].append({"id": int(rid), "error": repr(exc)[:160]})
    try:
        rem = list(m.get_resultsets(exclude_generated=False) or [])
        out["after_generated"] = sum(1 for x in rem if _gen_seq(x) not in (0, None))
        out["after_total"] = len(rem)
    except Exception:
        pass
    return out


def _restore_others_after_animation(state, target_model_id, trigger="pause"):
    """Restore every other model's original base and drop generated residue."""
    from meta import models
    out = []
    for mm in models.Models() or []:
        if int(mm.id) == int(target_model_id):
            continue
        w = _win_for_model(mm)
        item = {"model_id": "m%d" % int(mm.id)}
        try:
            src = _restore_physical_base(mm, w, state, trigger=trigger)
            item["restored"] = src.get("restored_from_generated")
            item["resultset_id"] = src.get("resultset_id")
            item["resultset_kind"] = src.get("resultset_kind")
            item["cleanup"] = _cleanup_generated_resultsets(mm)
        except Exception as exc:
            item["error"] = "%s: %s" % (type(exc).__name__, exc)
        out.append(item)
    return out


# ---------------------------------------------------- resultset bookkeeping ---
def _all_states(model):
    """Distinct logical states (ignoring scalar-label variants) of a model."""
    seen = {}
    for r in _base_resultsets(model):
        try:
            if r.name == "ORIGINAL STATE":
                continue
            sub = int(round(float(r.subcase)))
            mode = int(round(float(r.mode)))
            freq = float(r.frequency or 0.0)
            t = float(r.time or 0.0)
            step = float(r.step or 0.0)
            key = (sub, mode, step, round(t, 6), round(freq, 5))
            e = seen.get(key)
            if e is None:
                e = {"subcase": sub, "mode": mode, "step": step, "time": t,
                     "frequency": freq, "name": r.name,
                     "labels_scalar": set(), "labels_deform": set(),
                     "resultset_ids": []}
                seen[key] = e
            for lab in (r.get_string_scalar_labels() or []):
                e["labels_scalar"].add(lab)
            for lab in (r.get_string_deformation_labels() or []):
                e["labels_deform"].add(lab)
            e["resultset_ids"].append(r.get_id())
        except Exception:
            continue
    out = []
    for key in sorted(seen.keys()):
        e = seen[key]
        e["labels_scalar"] = sorted(e["labels_scalar"])
        e["labels_deform"] = sorted(e["labels_deform"])
        out.append(e)
    return out


def _states_for_case(model, case_id):
    states = _all_states(model)
    hits = [s for s in states if int(s["subcase"]) == int(case_id)]
    if not hits:
        # allow matching by state name / label substring
        needle = str(case_id).strip().lower()
        hits = [s for s in states if needle and needle in s["name"].lower()]
    return hits, states


def _base_resultsets(model):
    try:
        rs = model.get_resultsets(exclude_generated=True)
        if rs is not None:
            return list(rs)
    except Exception:
        pass
    return list(model.get_resultsets() or [])


def _find_resultset(model, subcase, mode, want_scalar=None, want_deform=None):
    """Pick the resultset variant for (subcase, mode) carrying requested label."""
    cands = []
    for r in _base_resultsets(model):
        try:
            if r.name == "ORIGINAL STATE":
                continue
            if int(round(float(r.subcase))) != int(subcase):
                continue
            if mode is not None and int(round(float(r.mode))) != int(mode):
                continue
            cands.append(r)
        except Exception:
            continue
    if not cands:
        return None

    def has_scalar(r):
        labs = set(r.get_string_scalar_labels() or [])
        if r.function_data_label and r.function_data_label != "NONE":
            labs.add(r.function_data_label)
        return labs

    def has_deform(r):
        labs = set(r.get_string_deformation_labels() or [])
        return r.nodal_data_label and r.nodal_data_label != "NONE" or bool(labs)

    if want_scalar:
        exact = [r for r in cands if want_scalar in has_scalar(r)]
        if exact:
            # prefer one that also carries a deformation
            exact.sort(key=lambda r: 0 if has_deform(r) else 1)
            return exact[0]
        return None
    if want_deform:
        exact = [r for r in cands if want_deform in set(r.get_string_deformation_labels() or [])]
        if exact:
            return exact[0]
    # default: prefer state with deformation attached, then any with scalar, then first
    ordered = sorted(cands, key=lambda r: (0 if has_deform(r) else 1,
                                           0 if has_scalar(r) else 1))
    return ordered[0]


def _resultset_summary(r):
    if r is None:
        return None
    return {
        "resultset_id": r.get_id(), "subcase": r.subcase, "mode": r.mode,
        "step": r.step, "time": r.time, "frequency": r.frequency,
        "generate_sequence": _gen_seq(r), "resultset_kind": _rs_kind(r),
        "is_original": bool(_gen_seq(r) == 0),
        "name": r.name,
        "function_label": r.function_data_label,
        "nodal_label": r.nodal_data_label,
        "scalar_labels": list(r.get_string_scalar_labels() or []),
        "deformation_labels": list(r.get_string_deformation_labels() or []),
        "layers": list(r.get_layers() or []),
    }


def _delete_annotations(ids):
    from meta import annotations
    left = []
    for aid in ids:
        try:
            annotations.DeleteAnnotation(int(aid))
        except Exception:
            left.append(aid)
    return left


def _clear_our_annotations(state):
    ids = list(state.get("annotations") or [])
    if ids:
        _delete_annotations(ids)
    state["annotations"] = []
    state["annotation_meta"] = {}
    _save_state(state)


def _next_annotation_id(state):
    n = int(state.get("annotation_counter") or 900000) + 1
    state["annotation_counter"] = n
    return n


# ----------------------------------------------------------- field mapping ---
STRESS_LABEL_HINTS = ("von mises", "vonmises")
DISP_LABEL_HINTS = ("displacement",)
STRESS_EXPRESSIONS = {"max_top_bottom": "Stresses,VonMises,TopandBottom",
                      "top": "Stresses,VonMises,Top",
                      "bottom": "Stresses,VonMises,Bottom"}
STRESS_LABELS = {"max_top_bottom": "Stresses,Von Mises,Top and Bottom",
                 "top": "Stresses,Von Mises,Top",
                 "bottom": "Stresses,Von Mises,Bottom"}
DISP_EXPRESSIONS = {"magnitude": "Displacements,Translational,Magnitude",
                    "x": "Displacements,Translational,Direction-X",
                    "y": "Displacements,Translational,Direction-Y",
                    "z": "Displacements,Translational,Direction-Z"}


def _norm_label(label):
    return re.sub(r"\s+", "", (label or "").strip().lower())


def _stress_face_of_label(label):
    """Return max_top_bottom|top|bottom only for the plain von Mises labels."""
    low = _norm_label(label)
    prefix = "stresses,vonmises,"
    if not low.startswith(prefix):
        return None
    return {"topandbottom": "max_top_bottom", "top": "top",
            "bottom": "bottom"}.get(low[len(prefix):])


def _disp_component_of_label(label):
    """Return magnitude|x|y|z for translational displacement scalar labels."""
    low = _norm_label(label)
    for prefix in ("displacements,translational,", "eigenvectors,translational,"):
        if low.startswith(prefix):
            return {"magnitude": "magnitude", "direction-x": "x",
                    "direction-y": "y", "direction-z": "z"}.get(low[len(prefix):])
    return None


def _field_spec(field_id, component="", position="", section="", averaging=""):
    """Normalise user field input into a concrete META scalar expression."""
    fid = (field_id or "").strip().lower()
    comp = (component or "").strip().lower()
    if fid in ("stress", "von_mises", "vonmises", "mises", "stresses"):
        if comp in ("", "von_mises", "vonmises", "mises"):
            comp = "von_mises"
        else:
            raise WorkerError("POSITION_UNSUPPORTED",
                              "stress component %r not supported; use von_mises" % component,
                              {"supported_components": ["von_mises"]})
        pos = (position or "centroid").strip().lower()
        if pos not in ("centroid", "elem", "element", "centre", "center"):
            raise WorkerError("POSITION_UNSUPPORTED",
                              "stress position %r not supported for P0 (shell centroid only)" % position,
                              {"supported_positions": ["centroid"], "layers": ["top", "bottom"],
                               "section": ["max_top_bottom", "top", "bottom"]})
        sec = (section or "max_top_bottom").strip().lower()
        if sec not in ("max_top_bottom", "max", "top", "bottom", "both"):
            raise WorkerError("POSITION_UNSUPPORTED",
                              "stress section %r not supported" % section,
                              {"supported_sections": ["max_top_bottom", "top", "bottom"]})
        avg = (averaging or "none").strip().lower()
        if avg not in ("none", "off", "raw", "element"):
            raise WorkerError("POSITION_UNSUPPORTED",
                              "averaging %r not supported: P0 stress is element centroid (no cross-element averaging)" % averaging,
                              {"supported_averaging": ["none"]})
        face = "max_top_bottom" if sec in ("max_top_bottom", "max", "both") else sec
        return {
            "field_id": "stress", "field_name": "von Mises stress",
            "component": "von_mises", "supercomponent": "Stresses",
            "mises_flavour": "VonMises",
            "expression": STRESS_EXPRESSIONS[face],
            "label_expect": STRESS_LABELS[face],
            "position": "centroid", "section": face,
            "layers": ["top", "bottom"] if face == "max_top_bottom" else [face],
            "averaging": "none",
            "unit_kind": "stress", "kind": "element", "face": face,
        }
    if fid in ("displacement", "disp", "u", "displacements"):
        if comp in ("", "magnitude", "mag", "total", "norm"):
            comp = "magnitude"
            csv = "Magnitude"
        elif comp in ("x", "ux"):
            comp = "x"; csv = "Direction-X"
        elif comp in ("y", "uy"):
            comp = "y"; csv = "Direction-Y"
        elif comp in ("z", "uz"):
            comp = "z"; csv = "Direction-Z"
        else:
            raise WorkerError("POSITION_UNSUPPORTED",
                              "displacement component %r not supported" % component,
                              {"supported_components": ["magnitude", "x", "y", "z"]})
        pos = (position or "nodal").strip().lower()
        if pos not in ("nodal", "node"):
            raise WorkerError("POSITION_UNSUPPORTED",
                              "displacement position %r not supported (nodal only)" % position,
                              {"supported_positions": ["nodal"]})
        avg = (averaging or "none").strip().lower()
        if avg not in ("none", "off", "raw", "nodal"):
            raise WorkerError("POSITION_UNSUPPORTED",
                              "averaging is not applicable to nodal displacement magnitude",
                              {"supported_averaging": ["none"]})
        return {
            "field_id": "displacement", "field_name": "displacement",
            "component": comp, "supercomponent": "Displacements",
            "mises_flavour": None,
            "expression": DISP_EXPRESSIONS[comp],
            "label_expect": DISP_EXPRESSIONS[comp],
            "position": "nodal", "section": None,
            "layers": ["one"], "averaging": "none",
            "unit_kind": "length", "kind": "nodal", "face": None,
        }
    raise WorkerError("FIELD_MISSING",
                      "unknown field_id %r; supported: displacement, stress" % field_id,
                      {"supported_fields": ["displacement", "stress"]})


def _ensure_scalar_loaded(model, state, spec):
    """Load the scalar expression for all states if not yet present; return label."""
    from meta import results
    rec = _model_record(state, model.id)
    result_path = rec.get("result_path")
    deck = rec.get("deck") or "NASTRAN"
    expr = spec["expression"]
    # detect an existing label matching the exact field/component/face semantics
    existing = None
    for r in _base_resultsets(model):
        for lab in (r.get_string_scalar_labels() or []):
            if _label_matches(lab, spec):
                existing = lab
                break
        if existing:
            break
    if existing:
        return existing
    loaded = results.LoadScalar(int(model.id), result_path, deck, "all", expr,
                                "failed", True)
    if not loaded:
        raise WorkerError("FIELD_MISSING",
                          "META returned no resultset for scalar expression %r" % expr,
                          {"field_id": spec["field_id"], "expression": expr})
    lab = loaded[0].function_data_label
    if not _label_matches(lab, spec):
        raise WorkerError("FIELD_MISSING",
                          "META loaded label %r which does not match requested %r"
                          % (lab, spec.get("label_expect")),
                          {"field_id": spec["field_id"], "expression": expr,
                           "loaded_label": lab})
    rec["loaded_scalar_labels"] = _existing_labels(model, state)
    _save_state(state)
    return lab


def _label_matches(label, spec):
    if spec["field_id"] == "stress":
        face = _stress_face_of_label(label)
        return face is not None and face == spec.get("face", spec.get("section"))
    if spec["field_id"] == "displacement":
        comp = _disp_component_of_label(label)
        return comp is not None and comp == spec["component"]
    return False


# --------------------------------------------------------------- actions ----
def action_hello(params):
    from meta import windows, models
    snap = snapshot()
    return {"ok": True, "worker": "meta_worker/1.0", "app": snap["app"],
            "windows": snap["windows"], "active_window": snap["active_window"],
            "model_count": len(snap["models"]),
            "models": snap["models"]}


def action_status(params):
    state = _load_state()
    snap = snapshot()
    models_info = []
    for item in snap.get("models", []):
        mid = item["id"]
        rec = _model_record(state, mid)
        extra = dict(item)
        extra["model_id"] = "m%d" % mid
        extra["nodes"] = rec.get("n_nodes")
        extra["elements"] = rec.get("n_elems")
        extra["parts_count"] = rec.get("n_parts")
        extra["result_path"] = rec.get("result_path")
        extra["model_path"] = rec.get("model_path")
        extra["units"] = rec.get("units") or {}
        extra["analysis"] = rec.get("analysis")
        extra["loaded_scalar_labels"] = rec.get("loaded_scalar_labels", [])
        extra["loaded_deformation_labels"] = rec.get("loaded_deformation_labels", [])
        models_info.append(extra)
    snap["models"] = models_info
    snap["our_annotations"] = list(state.get("annotations") or [])
    snap["owner_session"] = state.get("session_id")
    return snap


def _window_snapshot(w):
    return {"name": w.name, "active": bool(getattr(w, "active", 0)),
            "size": list(w.get_size()) if w else None}


def action_open(params):
    from meta import models, windows, results, utils as mutils
    state = _load_state()
    result_path = _norm(params.get("result_path"))
    model_path = _norm(params.get("model_path")) if params.get("model_path") else None
    deck = (params.get("deck") or "").strip() or "NASTRAN"
    if not result_path or not os.path.isfile(result_path):
        raise WorkerError("META_NOT_FOUND", "result file not found: %r" % result_path)
    if model_path and not os.path.isfile(model_path):
        raise WorkerError("META_NOT_FOUND", "model file not found: %r" % model_path)
    ext = os.path.splitext(result_path)[1].lower()
    if ext == ".odb":
        raise WorkerError("ODB_READER_MISSING",
                          "Abaqus ODB reading is P1 scope; use the abaqusodb2meta converter "
                          "and re-open the converted result (see docs/meta-mcp-validation.md)",
                          {"ext": ext})

    # reuse an existing model opened from the same file
    for m in models.Models() or []:
        rec = _model_record(state, m.id)
        if _norm(m.name) == result_path or _norm(rec.get("result_path")) == result_path:
            win = _win_for_model(m)
            try:
                win.activate()
            except Exception:
                pass
            return {"model_id": "m%d" % m.id, "meta_model_id": int(m.id),
                    "reused": True, "window": win.name if win else None,
                    "result_path": result_path,
                    "nodes": rec.get("n_nodes"), "elements": rec.get("n_elems"),
                    "parts": rec.get("n_parts"),
                    "analysis": rec.get("analysis"),
                    "units": rec.get("units") or {},
                    "loaded_scalar_labels": rec.get("loaded_scalar_labels", []),
                    "loaded_deformation_labels": rec.get("loaded_deformation_labels", [])}

    existing_models = list(models.Models() or [])
    if existing_models:
        # keep existing model(s) untouched: open a fresh 3D window for the new one
        idx = len(windows.Windows() or [])
        wname = params.get("window_name") or ("MetaPost_%d" % idx)
        win = windows.Create3DWindow(wname)
        if win is None:
            raise WorkerError("GUI_UNAVAILABLE", "could not create a second 3D window")
    else:
        win = windows.ActiveWindow()
        if win is None:
            raise WorkerError("GUI_UNAVAILABLE", "no active 3D window")

    # load geometry from the result file first (OP2 usually carries geometry)
    loaded_model = None
    try:
        loaded_model = models.LoadModel(win.name, result_path, deck, "failed", "off")
    except Exception:
        loaded_model = None
    if loaded_model is None or not hasattr(loaded_model, "id") or loaded_model.id is None:
        # fallback to the session command used by the official examples
        mutils.MetaCommand('read geom %s "%s"' % (deck.capitalize(), result_path))
        loaded_model = models.ModelById(int(models.Models()[-1].id))
    mid = int(loaded_model.id)
    m = models.ModelById(mid)
    n_nodes = len(m.get_nodes())
    n_elems = len(m.get_elements())
    n_parts = len(m.get_parts())
    if n_nodes == 0:
        if model_path:
            # OP2 without geometry: pair with the same-solve FEM (explicitly checked)
            try:
                m.delete()
            except Exception:
                pass
            m2 = models.LoadModel(win.name, model_path, deck, "failed", "off")
            if m2 is None or not getattr(m2, "id", None) is not None:
                raise WorkerError("MODEL_MISMATCH", "could not load geometry FEM %r" % model_path)
            m = models.ModelById(int(m2.id)); mid = int(m.id)
            n_nodes = len(m.get_nodes()); n_elems = len(m.get_elements())
            n_parts = len(m.get_parts())
            if n_nodes == 0:
                raise WorkerError("MODEL_EMPTY", "no nodes loaded from %r" % model_path)
        else:
            raise WorkerError("MODEL_EMPTY",
                              "result file carried no geometry; pass model_path with the matching FEM")

    # scan result contents
    def_list = []
    scalar_list = []
    try:
        def_list = list(results.DeformationTypesList(result_path, deck, "read_results_expression", "all") or [])
    except Exception:
        def_list = []
    try:
        scalar_list = list(results.ScalarTypesList(result_path, deck, "read_results_expression", "all") or [])
    except Exception:
        scalar_list = []

    loaded_deform = []
    loaded_scalar = []
    analysis = "unknown"
    try:
        if any(d.lower().startswith("eigenvector") for d in def_list):
            analysis = "modal"
            data = next((d for d in def_list if d.lower().startswith("eigenvector")), "Eigenvectors,Translational")
            rr = results.LoadDeformations(mid, result_path, deck, "all", data, "failed", True)
            if rr:
                loaded_deform.append(rr[0].nodal_data_label)
            # P0 modal display: deformation only (mode shape + frequency in the
            # window header).  Scalar contour is reserved for static results.
        elif any(d.lower().startswith("displacement") for d in def_list):
            analysis = "static"
            data = next((d for d in def_list if d.lower().startswith("displacements")), "Displacements,Translational")
            rr = results.LoadDeformations(mid, result_path, deck, "all", data, "failed", True)
            if rr:
                loaded_deform.append(rr[0].nodal_data_label)
            # META keeps ONE scalar result per state: loading another scalar
            # replaces the previous one.  Preload the default magnitude only;
            # stress / other components load on demand in select/contour.
            disp_expr = DISP_EXPRESSIONS["magnitude"]
            if disp_expr in [e.strip() for e in scalar_list] or any(
                    _norm_label(e) == _norm_label(disp_expr) for e in scalar_list):
                rs = results.LoadScalar(mid, result_path, deck, "all", disp_expr, "failed", True)
                if rs:
                    loaded_scalar.append(rs[0].function_data_label)
        else:
            analysis = "geometry" if not def_list else "other"
    except Exception as exc:
        raise WorkerError("RESULTS_INCOMPLETE",
                          "results loading failed in META: %s" % exc,
                          {"traceback": traceback.format_exc()[-1500:]})

    units = params.get("units")
    if isinstance(units, str):
        parsed = {}
        for tok in units.replace(";", ",").split(","):
            t = tok.strip()
            if not t:
                continue
            low = t.lower()
            if low in ("mm", "m", "cm", "in", "um"):
                parsed["length"] = t
            elif low in ("mpa", "pa", "gpa", "kpa", "psi", "n/mm^2"):
                parsed["stress"] = t
        units = parsed
    elif not isinstance(units, dict):
        units = {}

    state["deform_display"] = "on"
    rec = {
        "result_path": result_path, "model_path": model_path, "deck": deck,
        "units": units or {}, "window": win.name, "n_nodes": n_nodes,
        "n_elems": n_elems, "n_parts": n_parts, "analysis": analysis,
        "disp_scale": 1.0,
        "loaded_scalar_labels": _existing_labels(m, state),
        "loaded_deformation_labels": loaded_deform,
        "deformation_scale_requested": 1.0,
        "deformation_state": "deformed",
        "deformation_display": "unknown",
        "deformation_display_verified": False,
        "deformation_probe": None,
        "scalar_expressions_available": scalar_list[:60],
        "deformation_expressions_available": def_list,
        "opened_at": time.time(),
    }
    state.setdefault("models", {})[str(mid)] = rec
    state["session_id"] = state.get("session_id") or params.get("session_id")
    _save_state(state)

    # default display: isometric, fitted, undeformed, mesh edges off
    mutils.MetaCommand("view default isometric")
    mutils.MetaCommand("view center")
    mutils.MetaCommand("grstyle deform on")
    mutils.MetaCommand("%d:disp scale 1" % mid)
    mutils.MetaCommand("grstyle wire off")
    mutils.MetaCommand("grstyle feature on")
    # select first state so the model has a current resultset
    states = _all_states(m)
    first = None
    if states:
        first = _find_resultset(m, states[0]["subcase"], states[0]["mode"] if analysis == "modal" else None)
        if first is not None and _gen_seq(first) == 0:
            win.set_current_resultset(m, first)
            _record_physical_base(state, m, first)

    return {"model_id": "m%d" % mid, "meta_model_id": mid, "reused": False,
            "window": win.name, "result_path": result_path, "model_path": model_path,
            "deck": deck, "nodes": n_nodes, "elements": n_elems, "parts": n_parts,
            "analysis": analysis, "units": units or {},
            "loaded_scalar_labels": rec["loaded_scalar_labels"],
            "loaded_deformation_labels": loaded_deform,
            "scalar_expressions_available": len(scalar_list),
            "deformation_expressions_available": def_list}


def _existing_labels(model, state):
    labels = []
    for r in _base_resultsets(model):
        for lab in (r.get_string_scalar_labels() or []):
            if lab not in labels:
                labels.append(lab)
    return labels


def action_catalog(params):
    from meta import models, windows
    state = _load_state()
    m = _m(params.get("model_id"))
    kind = (params.get("kind") or "").strip().lower()
    limit = int(params.get("limit") or 50)
    if limit <= 0:
        limit = 50
    cursor = int(params.get("cursor") or 0)
    rec = _model_record(state, m.id)
    analysis = rec.get("analysis")

    def page(items):
        total = len(items)
        chunk = items[cursor:cursor + limit]
        nxt = cursor + limit if cursor + limit < total else None
        return {"kind": kind, "total": total, "cursor": cursor, "limit": limit,
                "next_cursor": nxt, "items": chunk}

    states = _all_states(m)
    if kind == "cases":
        groups = {}
        for s in states:
            g = groups.get(s["subcase"])
            if g is None:
                label = s["name"]
                if "::" in label:
                    label = label.split("::", 1)[1].strip()
                    if ":" in label:
                        label = label.rsplit(":", 1)[-1].strip()
                    import re as _re
                    label = _re.sub(r"\s*SUBCASE\s*\d+\s*$", "", label, flags=_re.I).strip()
                    if label.lower().startswith("class5"):
                        label = label.split(" ", 1)[-1] if " " in label else label
                g = {"case_id": s["subcase"], "subcase": s["subcase"],
                     "name": s["name"], "label": label,
                     "kind": analysis, "modes": [], "frames": 0,
                     "time": s["time"]}
                groups[s["subcase"]] = g
            g["frames"] += 1
            if s["mode"] > 0:
                g["modes"].append({"mode": s["mode"], "frequency": s["frequency"],
                                   "name": s["name"]})
        items = [groups[k] for k in sorted(groups.keys())]
        for g in items:
            if g["modes"]:
                g["frequencies"] = [x["frequency"] for x in g["modes"]]
                g["mode_count"] = len(g["modes"])
        return page(items)

    if kind == "steps":
        groups = {}
        for s in states:
            g = groups.get(s["subcase"])
            if g is None:
                g = {"step_id": s["subcase"], "case_id": s["subcase"],
                     "subcase": s["subcase"], "name": s["name"],
                     "frames": 0}
                groups[s["subcase"]] = g
            g["frames"] += 1
        return page([groups[k] for k in sorted(groups.keys())])

    if kind == "frames":
        cid = params.get("case_id")
        if cid is None:
            cid = params.get("parent_id")
        items = []
        if cid is not None:
            hits, _ = _states_for_case(m, cid)
        else:
            hits = states
        for s in hits:
            items.append({"frame_id": s["mode"] if s["mode"] > 0 else s["subcase"],
                          "case_id": s["subcase"], "subcase": s["subcase"],
                          "mode": s["mode"], "step": s["step"],
                          "time": s["time"], "frequency": s["frequency"],
                          "name": s["name"],
                          "labels_scalar": s["labels_scalar"],
                          "labels_deform": s["labels_deform"]})
        return page(items)

    if kind == "fields":
        fields = []
        if analysis == "modal":
            fields.append({
                "field_id": "eigenvector", "name": "Mode shape displacement",
                "components": ["magnitude", "x", "y", "z"],
                "position": "nodal", "normalized": True,
                "note": "eigenvector amplitude is normalized, not a physical static displacement",
                "label_expression": "Eigenvectors,Translational",
            })
        else:
            fields.append({
                "field_id": "displacement", "name": "Displacement",
                "components": ["magnitude", "x", "y", "z"],
                "position": "nodal", "layers": ["one"],
                "expression": "Displacements,Translational,Magnitude",
                "unit_kind": "length",
            })
            if any(l.lower().find("von mises") >= 0 or "vonmises" in l.lower() for l in (rec.get("loaded_scalar_labels") or []) + (rec.get("scalar_expressions_available") or [])) or analysis == "static":
                fields.append({
                    "field_id": "stress", "name": "von Mises stress",
                    "components": ["von_mises"],
                    "position": "centroid",
                    "layers": ["top", "bottom"],
                    "section": ["max_top_bottom", "top", "bottom"],
                    "averaging": "none",
                    "element_types": ["CQUAD4", "CTRIA3"],
                    "expression": "Stresses,VonMises,TopandBottom",
                    "unit_kind": "stress",
                })
        return page(fields)

    if kind == "parts":
        items = []
        for p in m.get_parts() or []:
            item = {"part_id": int(p.id), "name": getattr(p, "name", "") or "",
                    "type": int(getattr(p, "type", 0) or 0)}
            try:
                item["name_short"] = p.get_name() if hasattr(p, "get_name") else item["name"]
            except Exception:
                pass
            items.append(item)
        return page(items)

    raise WorkerError("FIELD_MISSING",
                      "unknown catalog kind %r" % kind,
                      {"supported_kinds": ["cases", "steps", "frames", "fields", "parts"]})



def action_focus(params):
    from meta import models, windows
    m = _m(params.get("model_id"))
    win = _win_for_model(m, params.get("window"))
    if win is None:
        raise WorkerError("GUI_UNAVAILABLE", "no window for model m%d" % int(m.id))
    act = windows.ActiveWindow()
    was = bool(act is not None and act.name == win.name and getattr(act, "active", 0))
    if not was:
        try:
            if win.is_minimized():
                win.restore()
        except Exception:
            pass
    _activate(m, win)
    return {"model": "m%d" % int(m.id), "window": win.name,
            "active_window": (windows.ActiveWindow().name if windows.ActiveWindow() else None),
            "was_active": was}


def action_select(params):
    from meta import models, windows, utils as mutils
    state = _load_state()
    m = _m(params.get("model_id"))
    win = _win_for_model(m, params.get("window"))
    _activate(m, win)
    _clear_our_annotations(state)
    anim = state.get("animation") or {}
    # Only selecting the animated model stops its animation.  Selecting another
    # model (e.g. the static window) must keep a paused modal pose untouched.
    if anim.get("active") and int(anim.get("model") or -1) == int(m.id):
        mutils.MetaCommand("animation off")
        mutils.MetaCommand("states unlock all")
        state["animation"] = {"playing": False, "active": False, "locked": False}
        _save_state(state)
    rec = _model_record(state, m.id)
    analysis = rec.get("analysis")

    case_raw = params.get("case_id")
    if case_raw is None or str(case_raw) == "":
        raise WorkerError("FIELD_MISSING", "case_id is required")
    hits, states = _states_for_case(m, case_raw)
    if not hits:
        raise WorkerError("FIELD_MISSING", "case %r not found in model m%d" % (case_raw, m.id),
                          {"available_cases": sorted({s["subcase"] for s in states})})
    sub = hits[0]["subcase"]
    mode = params.get("mode")
    if mode is None and params.get("frame_id") is not None and analysis == "modal":
        mode = params.get("frame_id")
    if mode is not None:
        try:
            mode = int(mode)
        except Exception:
            raise WorkerError("FIELD_MISSING", "mode must be an integer")
    elif analysis == "modal":
        modes = sorted({s["mode"] for s in hits if s["mode"] > 0})
        if not modes:
            raise WorkerError("FIELD_MISSING", "no modes found for case %r" % case_raw)
        mode = modes[0]

    want_scalar = None
    field_spec = None
    field_id = params.get("field_id")
    if field_id:
        field_spec = _field_spec(field_id, params.get("component") or "",
                                 params.get("position") or "", params.get("section") or "",
                                 params.get("averaging") or "")
        want_scalar = _ensure_scalar_loaded(m, state, field_spec)
    rs = _find_resultset(m, sub, mode, want_scalar=want_scalar)
    if rs is None or _gen_seq(rs) != 0:
        raise WorkerError("FIELD_MISSING",
                          "no original resultset for case %s mode %s in META" % (sub, mode),
                          {"available": [(s["subcase"], s["mode"]) for s in hits]})
    ok = win.set_current_resultset(m, rs)
    cur = m.get_current_resultset()
    if not ok or cur is None or cur.get_id() != rs.get_id() or _gen_seq(cur) != 0:
        raise WorkerError("STATE_CHANGED",
                          "META did not accept the requested original resultset",
                          {"requested": _resultset_summary(rs),
                           "current": _resultset_summary(cur)})
    mutils.MetaCommand("grstyle deform on")
    if analysis == "modal":
        mutils.MetaCommand("grstyle scalarfringe disable")
        try:
            win.hide_fringe("scalar")
        except Exception:
            pass
        mutils.MetaCommand("%d:disp scale 10" % int(m.id))
        scale_applied = 10.0
        rec["deformation_state"] = "deformed"
    else:
        mutils.MetaCommand("%d:disp scale 1" % int(m.id))
        scale_applied = 1.0
        rec["deformation_state"] = "deformed"
    state["deform_display"] = "on"
    _invalidate_display_evidence(state)
    rec["disp_scale"] = scale_applied
    rec["deformation_scale_requested"] = scale_applied
    rec["deformation_display"] = "unknown"
    rec["deformation_display_verified"] = False
    rec["deformation_probe"] = None
    _record_physical_base(state, m, cur, extra={"field_id": field_id or None})
    _save_state(state)
    out = _resultset_summary(cur)
    out.update({
        "model_id": "m%d" % int(m.id), "case_id": sub,
        "frame_id": out["mode"] if out["mode"] > 0 else out["subcase"],
        "window": win.name,
        "deformation_scale_requested": scale_applied,
        "deformation_scale": _deformation_scale_readback()[0],
        "deformation_scale_readback": _deformation_scale_readback()[1],
        "deformation_scale_source": _deformation_scale_readback()[2],
        "resultset_kind": "original", "is_original": True,
        "source": _source_dict(m, win, cur, state),
    })
    return out


def action_contour(params):
    from meta import models, windows, utils as mutils
    state = _load_state()
    m = _m(params.get("model_id"))
    win = _win_for_model(m, params.get("window"))
    _activate(m, win)
    rec = _model_record(state, m.id)
    field_id = (params.get("field_id") or "").strip()
    _clear_our_annotations(state)
    if field_id.lower() in ("off", "none", "hide"):
        mutils.MetaCommand("grstyle scalarfringe disable")
        try:
            win.hide_fringe("scalar")
        except Exception:
            pass
        return {"display": "off", "field_id": "off",
                "scalar_limits": [float(win.get_scalar_limit("min")),
                                  float(win.get_scalar_limit("max"))]}

    spec = _field_spec(field_id, params.get("component") or "",
                       params.get("position") or "", params.get("section") or "",
                       params.get("averaging") or "")
    # never derive contour case/field from an animation-generated current state
    src_before = _ensure_physical_resultset(m, win, state, "contour",
                                           allow_animation_pose=False)
    cur0 = m.get_current_resultset()
    if cur0 is None or _gen_seq(cur0) != 0:
        raise WorkerError("GENERATED_STATE_NOT_PHYSICAL",
                          "contour requires an original physical resultset")
    sub = int(round(float(cur0.subcase)))
    mode = int(round(float(cur0.mode)))
    label = _ensure_scalar_loaded(m, state, spec)
    rs = _find_resultset(m, sub, mode, want_scalar=label)
    if rs is None or _gen_seq(rs) != 0:
        raise WorkerError("FIELD_MISSING",
                          "field %r is not loaded for the current case (subcase %s mode %s)" % (field_id, sub, mode),
                          {"scalar_labels": _existing_labels(m, state)})
    ok = win.set_current_resultset(m, rs)
    cur2 = m.get_current_resultset()
    if not ok or cur2 is None or cur2.get_id() != rs.get_id() or _gen_seq(cur2) != 0:
        raise WorkerError("STATE_CHANGED", "could not activate the original resultset carrying %r" % label,
                          {"requested_label": label, "current": _resultset_summary(cur2)})
    if not _label_matches(cur2.function_data_label, spec):
        raise WorkerError("STATE_CHANGED",
                          "active resultset label %r does not match requested field %r"
                          % (cur2.function_data_label, label),
                          {"requested_label": label,
                           "active_label": cur2.function_data_label,
                           "active_labels": list(cur2.get_string_scalar_labels() or [])})

    # True undeformed display: META ignores "disp scale 0" (1x and 0x PNGs are
    # identical); the native geometry toggle is grstyle deform off/on.
    mutils.MetaCommand("grstyle deform off")
    state["deform_display"] = "off"
    _invalidate_display_evidence(state)
    if rec.get("disp_scale") is None:
        rec["disp_scale"] = 1.0
    rec["deformation_scale_requested"] = 0.0
    rec["deformation_state"] = "undeformed"
    rec["deformation_display"] = "unknown"
    rec["deformation_display_verified"] = False
    rec["deformation_probe"] = None
    rec["loaded_scalar_labels"] = _existing_labels(m, state)
    _save_state(state)
    _record_physical_base(state, m, cur2, extra={"field_id": spec["field_id"],
                                                 "component": spec["component"],
                                                 "section": spec["section"]})
    mutils.MetaCommand("grstyle scalarfringe enable")
    win.show_fringe("scalar")

    previous_limits = [float(win.get_scalar_limit("min")),
                       float(win.get_scalar_limit("max"))]
    rng = params.get("range")
    auto = True
    wanted = None
    if isinstance(rng, dict):
        lo, hi = rng.get("min"), rng.get("max")
        if rng.get("auto") is False or (lo is not None and hi is not None):
            wanted = (lo, hi)
    if wanted and wanted[0] is not None and wanted[1] is not None:
        ok_lim = win.set_scalar_limits([float(wanted[0]), float(wanted[1])])
        auto = False
        if not ok_lim:
            raise WorkerError("FIELD_MISSING", "META rejected scalar limits %r" % (wanted,))
    elif auto:
        # NB: "scalarlimits auto" is a no-op in META 25.0.0; "auto enable" is the
        # command that actually restores automatic full-range limits.
        mutils.MetaCommand('srange window "%s" auto enable' % win.name)

    limits = [float(win.get_scalar_limit("min")), float(win.get_scalar_limit("max"))]
    fs = win.get_fringe_settings("scalar") or {}
    units = _units_for(state, m.id)
    rb_scale, rb_raw, rb_source = _deformation_scale_readback()
    out = {
        "model_id": "m%d" % int(m.id), "field_id": spec["field_id"],
        "field_name": spec["field_name"], "component": spec["component"],
        "expression": spec["expression"], "label": label,
        "displayed_label": cur2.function_data_label,
        "position": spec["position"], "layers": spec["layers"],
        "averaging": spec["averaging"], "section": spec["section"],
        "unit": _unit_text(units, spec["unit_kind"]),
        "unit_kind": spec["unit_kind"],
        "range": {"min": limits[0], "max": limits[1], "auto": auto,
                  "srange_set": fs.get("srange_set"),
                  "readback": "worker_immediate"},
        "previous_limits": previous_limits,
        "fringe_style": fs.get("style"),
        "fringe_bar_visible": True,
        "display": "on",
        "resultset_id": cur2.get_id(), "case_id": sub,
        "mode": mode,
        "resultset_kind": "original", "generate_sequence": 0,
        "is_original": True,
        "frequency": cur2.frequency,
        "scalar_labels_of_resultset": list(cur2.get_string_scalar_labels() or []),
        "deformation_scale_requested": 0.0,
        "deformation_scale": rb_scale,
        "deformation_scale_raw": rb_raw,
        "deformation_scale_source": rb_source,
        "deformation_state": "undeformed",
        "deformation_display": "unknown",
        "deformation_display_verified": False,
        "source": _source_dict(m, win, cur2, state,
                               restored_from_generated=bool(src_before.get("restored_from_generated")),
                               restored_generated_id=src_before.get("restored_generated_resultset_id"),
                               restored_generated_seq=src_before.get("restored_generated_sequence")),
    }
    return out


def _parse_focus(value):
    """Accept 'node:39486', 'element:23795', or {'type','id'}."""
    if isinstance(value, dict):
        return value
    if not value:
        return None
    s = str(value).strip()
    if ":" in s:
        typ, rest = s.split(":", 1)
    elif "=" in s:
        typ, rest = s.split("=", 1)
    else:
        raise WorkerError("FIELD_MISSING", "focus/entity must be like 'node:39486' or 'element:23795'")
    typ = typ.strip().lower()
    rest = rest.strip()
    eid = None
    m = None
    try:
        eid = int(rest)
    except Exception:
        digits = "".join(ch for ch in rest if ch.isdigit())
        if digits:
            eid = int(digits)
    if eid is None:
        raise WorkerError("FIELD_MISSING", "invalid entity id in %r" % value)
    if typ.startswith("node") or typ in ("n", "grid"):
        return {"type": "node", "id": eid}
    if typ.startswith("elem") or typ in ("e", "element"):
        return {"type": "element", "id": eid}
    raise WorkerError("FIELD_MISSING", "unknown entity type %r" % typ)



def _read_view_params(win, mutils):
    """Read back the live camera parameters of ``win`` through a temp saved view."""
    tmp = "__mcp_read_tmp__"
    try:
        mutils.MetaCommand('view delete "%s"' % tmp)
    except Exception:
        pass
    mutils.MetaCommand('view save "%s"' % tmp)
    try:
        out = {
            "camera": [float(v) for v in win.get_view_camera_position(tmp)],
            "reference": [float(v) for v in win.get_view_reference_position(tmp)],
            "up": [float(v) for v in win.get_view_up_vector(tmp)],
            "front": float(win.get_view_front_clipping_distance(tmp)),
            "back": float(win.get_view_back_clipping_distance(tmp)),
            "angle": float(win.get_viewing_angle(tmp)),
            "perspective": int(win.get_view_perspective_mode(tmp)),
        }
    finally:
        try:
            mutils.MetaCommand('view delete "%s"' % tmp)
        except Exception:
            pass
    return out


def _focus_view(win, mutils, x, y, z, zoom=0.42):
    """Centre the camera on (x,y,z) by editing the saved view parameters."""
    tmp = "__mcp_focus_tmp__"
    try:
        mutils.MetaCommand('view delete "%s"' % tmp)
    except Exception:
        pass
    mutils.MetaCommand('view save "%s"' % tmp)
    try:
        cam = win.get_view_camera_position(tmp)
        ref = win.get_view_reference_position(tmp)
        up = win.get_view_up_vector(tmp)
        front = float(win.get_view_front_clipping_distance(tmp))
        back = float(win.get_view_back_clipping_distance(tmp))
        angle = float(win.get_viewing_angle(tmp))
        persp = int(win.get_view_perspective_mode(tmp))
    finally:
        try:
            mutils.MetaCommand('view delete "%s"' % tmp)
        except Exception:
            pass
    dx, dy, dz = cam[0] - ref[0], cam[1] - ref[1], cam[2] - ref[2]
    dist = (dx * dx + dy * dy + dz * dz) ** 0.5 or 1.0
    k = zoom
    ncam = [x + dx * k, y + dy * k, z + dz * k]
    nref = [float(x), float(y), float(z)]
    nfront = max(min(front if front > 0 else dist * 0.01, dist * k * 0.5), dist * k * 0.01)
    nback = max(back, dist * k * 4.0)
    vals = list(ncam) + nref + list(up) + nref + [nfront, nback, angle, persp]
    cmd = "view set " + ",".join("%.10g" % v for v in vals)
    mutils.MetaCommand(cmd)
    after = _read_view_params(win, mutils)
    err = max(abs(after["reference"][i] - nref[i]) for i in range(3))
    tol = max(1e-3, dist * 1e-6)
    if err > tol:
        raise WorkerError("FOCUS_FAILED",
                          "camera reference after focus does not match target "
                          "(max error %.6g)" % err,
                          {"target": nref, "reference": after["reference"]})
    return {"camera": [float(v) for v in ncam], "reference": after["reference"],
            "target": nref, "reference_error": err,
            "distance_before": dist, "distance_after": dist * k,
            "verified": True, "view_after": after}


def action_view(params):
    from meta import models, windows, utils as mutils, parts as parts_mod
    state = _load_state()
    m = _m(params.get("model_id"))
    win = _win_for_model(m, params.get("window"))
    _activate(m, win)
    applied = {}
    src = _ensure_physical_resultset(m, win, state, "view", allow_animation_pose=True)
    applied["resultset_source"] = {k: src.get(k) for k in
                                   ("resultset_id", "resultset_kind", "generate_sequence",
                                    "restored_from_generated", "restored_generated_resultset_id",
                                    "animation_pose_allowed")}
    orientation = params.get("orientation")
    if orientation:
        o = str(orientation).strip().lower()
        alias = {"iso": "isometric", "xy": "top", "xz": "front", "yz": "right",
                 "right": "right", "left": "left", "bottom": "bottom",
                 "back": "back", "top": "top", "front": "front"}
        if o not in ("isometric", "front", "top", "right", "left", "back", "bottom"):
            o = alias.get(o)
        if not o:
            raise WorkerError("FIELD_MISSING", "unknown orientation %r" % orientation,
                              {"supported": ["isometric", "front", "top", "right", "left", "back", "bottom"]})
        mutils.MetaCommand("view default %s" % o)
        applied["orientation"] = o
    if params.get("fit"):
        mutils.MetaCommand("view center")
        applied["fit"] = True
    if params.get("deformation_scale") is not None:
        try:
            val = float(params["deformation_scale"])
        except Exception:
            raise WorkerError("FIELD_MISSING", "deformation_scale must be a number >= 0")
        if val < 0:
            raise WorkerError("FIELD_MISSING", "deformation_scale must be >= 0 (0 = undeformed)")
        if val == 0.0:
            # native undeformed display; "disp scale 0" is ignored by META
            mutils.MetaCommand("grstyle deform off")
            state["deform_display"] = "off"
        else:
            mutils.MetaCommand("grstyle deform on")
            state["deform_display"] = "on"
            mutils.MetaCommand("%d:disp scale %s" % (int(m.id), val))
        _invalidate_display_evidence(state)
        rb_scale, rb_raw, rb_source = _deformation_scale_readback()
        applied["deformation_scale"] = None
        applied["deformation_scale_requested"] = val
        applied["deformation_scale_raw"] = rb_raw
        applied["deformation_scale_source"] = "visual_pointer_probe_pending"
        applied["deformation_scale_readback_ok"] = False
        applied["deformation_state"] = "undeformed" if val == 0 else "deformed"
        applied["deformation_display"] = "unknown"
        rec = _model_record(state, m.id)
        if val > 0.0:
            rec["disp_scale"] = val
        elif rec.get("disp_scale") is None:
            rec["disp_scale"] = 1.0
        rec["deformation_scale_requested"] = val
        rec["deformation_state"] = applied["deformation_state"]
        rec["deformation_display"] = "unknown"
        rec["deformation_display_verified"] = False
        rec["deformation_probe"] = None
        _save_state(state)
    if params.get("edges") is not None:
        edges = bool(params["edges"])
        mutils.MetaCommand("grstyle wire %s" % ("on" if edges else "off"))
        mutils.MetaCommand("grstyle feature %s" % ("on" if edges else "on"))
        applied["edges"] = edges
    if params.get("focus"):
        f = _parse_focus(params.get("focus"))
        # centre the view on a node / element centroid using the view reference
        try:
            rs_cur = m.get_current_resultset()
            if f["type"] == "node":
                from meta import nodes
                n = nodes.Node(id=int(f["id"]), model_id=m.id)
                coords = _node_coords(n, rs_cur)
                if not coords:
                    raise WorkerError("FIELD_MISSING", "node %d has no coordinates" % int(f["id"]))
                x, y, z = coords
                etype = None
            else:
                from meta import elements
                etype = f.get("element_type")
                coords = None
                for t in ([int(etype)] if etype else [3, 1, 2]):
                    try:
                        e = elements.Element(id=int(f["id"]), type=int(t),
                                             second_id=int(f.get("second_id", -1)), model_id=m.id)
                        c = e.get_cog_coordinates(rs_cur)
                        if c is not None:
                            coords = [float(c[0]), float(c[1]), float(c[2])]
                            etype = int(t)
                            break
                    except Exception:
                        continue
                if coords is None:
                    raise WorkerError("FIELD_MISSING", "element %d has no centroid coordinates" % int(f["id"]))
                x, y, z = coords
            info = _focus_view(win, mutils, x, y, z)
            applied["focus"] = {"type": f["type"], "id": int(f["id"]),
                                "element_type": etype,
                                "center": [float(x), float(y), float(z)],
                                "view": info}
        except WorkerError:
            raise
        except Exception as exc:
            raise WorkerError("FOCUS_FAILED", "focus failed: %s" % exc)

    if params.get("visibility"):
        vis = params["visibility"]
        if isinstance(vis, str):
            try:
                vis = json.loads(vis)
            except Exception:
                vis = {"action": vis}
        action = (vis.get("action") or "").lower()
        all_parts = list(m.get_parts() or [])
        by_id = {int(p.id): p for p in all_parts}
        snap_key = "visibility_snapshot_%d" % int(m.id)
        if action in ("isolate", "show"):
            ids = vis.get("part_ids") or params.get("part_ids") or []
            ids = [int(x) for x in ids]
            missing = [i for i in ids if i not in by_id]
            if missing:
                raise WorkerError("FIELD_MISSING", "unknown part ids %r" % missing,
                                  {"available_parts": sorted(by_id.keys())})
            if snap_key not in state:
                prior = _visible_part_ids(m, all_parts)
                state[snap_key] = prior
                _save_state(state)
            m.show_parts([by_id[i] for i in ids], True)
            applied["visibility"] = {"action": "isolate", "part_ids": ids,
                                     "shown": _visible_part_ids(m, all_parts)}
        elif action in ("restore", "all"):
            prior = state.get(snap_key)
            if prior:
                keep = [by_id[i] for i in prior if i in by_id]
                m.show_parts(keep, True)
            else:
                m.show_parts(all_parts, True)
            state.pop(snap_key, None)
            _save_state(state)
            applied["visibility"] = {"action": "restore",
                                     "shown": _visible_part_ids(m, all_parts)}
        else:
            raise WorkerError("FIELD_MISSING", "visibility action must be isolate or restore")

    try:
        applied["view_readback"] = _read_view_params(win, mutils)
    except Exception as exc:
        applied["view_readback_error"] = repr(exc)
    return {"model_id": "m%d" % int(m.id), "window": win.name, "applied": applied}


def _visible_part_ids(m, all_parts):
    out = []
    for p in all_parts:
        try:
            v = getattr(p, "visible", None)
            if callable(v):
                v = v()
            if v is None:
                # no visibility flag exposed -> assume everything still visible except via attribute probe
                out.append(int(p.id))
            elif bool(v):
                out.append(int(p.id))
        except Exception:
            out.append(int(p.id))
    return out


def _displacement_value(m, rs, node_id=None):
    from meta import nodes
    if node_id is not None:
        n = nodes.Node(id=int(node_id), model_id=m.id)
        d = n.get_deformations(rs)
        if d is None:
            raise WorkerError("FIELD_MISSING", "node %s has no deformation in the current resultset" % node_id)
        return {"node_id": int(d.node_id), "x": float(d.x), "y": float(d.y), "z": float(d.z),
                "magnitude": float(d.total),
                "coords": _node_coords(n, rs)}
    defs = m.get_deformations(rs, "all") or []
    return defs


def _node_coords(node, rs):
    try:
        c = node.get_coordinates(rs)
        if c is not None:
            return [float(c.x), float(c.y), float(c.z)]
    except Exception:
        pass
    try:
        return [float(node.x), float(node.y), float(node.z)]
    except Exception:
        return None


def _elem_coords(m, element_id, etype=3, second_id=-1, rs=None):
    try:
        from meta import elements
        e = elements.Element(id=int(element_id), type=int(etype), second_id=int(second_id), model_id=m.id)
        c = e.get_cog_coordinates(rs or m.get_current_resultset())
        return [float(c[0]), float(c[1]), float(c[2])]
    except Exception:
        return None


def _make_annotation(state, m, win, text, kind, target):
    from meta import annotations, nodes, elements
    # remove previous annotation of the same kind
    meta_map = state.setdefault("annotation_meta", {})
    old = meta_map.get(kind)
    reg = state.setdefault("annotations", [])
    if old:
        try:
            annotations.DeleteAnnotation(int(old))
        except Exception:
            pass
        if old in reg:
            reg.remove(old)
    aid = _next_annotation_id(state)
    ann = annotations.CreateEmptyAnnotation(win.name, text, aid)
    if ann is None:
        raise WorkerError("GUI_UNAVAILABLE", "could not create annotation in META window")
    a = annotations.AnnotationById(aid)
    if target["type"] == "node":
        a.set_node(nodes.Node(id=int(target["id"]), model_id=m.id))
    else:
        et = int(target.get("element_type", 3))
        sid = int(target.get("second_id", -1))
        a.set_element(elements.Element(id=int(target["id"]), type=et,
                                       second_id=sid, model_id=m.id))
    anchor = "-260, 26"
    try:
        pos2 = a.get_2d_position()
        if pos2 and len(pos2) >= 2 and float(pos2[0]) < 0.30:
            anchor = "40, 26"
    except Exception:
        pass
    try:
        a.set_settings({
            "anchor_pointer": anchor,
            "background_color": "255,255,255",
            "background_transparency": "0.15",
            "background_auto_color": "off",
            "text_color": "0,0,0",
            "border_color": "255,64,64",
            "border_width": "1",
            "pointer_color": "255,64,64",
            "pointer_style": "arrow",
            "pointer_size": "6",
            "pointer_visibility": "on",
            "text_align": "left",
        })
    except Exception:
        pass
    reg.append(aid)
    meta_map[kind] = aid
    _save_state(state)
    return {"annotation_id": aid, "text": text,
            "pointer": {"type": target["type"], "id": int(target["id"])}}


def _effective_deformation_scale(m, state):
    """Effective requested scale for a model given META's global deform toggle.

    grstyle deform on/off is page-global; per-model ``disp scale`` is retained
    separately in rec["disp_scale"].  When the global toggle is off every model
    is displayed undeformed (effective scale 0).
    """
    if (state.get("deform_display") or "on") == "off":
        return 0.0
    rec = _model_record(state, m.id)
    val = rec.get("disp_scale")
    if val is None:
        val = rec.get("deformation_scale_requested")
    try:
        return float(val) if val is not None else 1.0
    except Exception:
        return 1.0


def _invalidate_display_evidence(state, keep_model_id=None):
    for mid, rec in (state.get("models") or {}).items():
        if keep_model_id is not None and int(mid) == int(keep_model_id):
            rec["deformation_display"] = "unknown"
            rec["deformation_display_verified"] = False
            rec["deformation_probe"] = None
            continue
        rec["deformation_display"] = "unknown"
        rec["deformation_display_verified"] = False
        rec["deformation_probe"] = None


def _probe_node_info(m, rs, state):
    """Pick a node with known non-zero displacement for visual-state probing.

    Reading all deformations is permitted ONLY for an original resultset
    (generate_sequence == 0); a generated animation state is never read this way.
    """
    rec = _model_record(state, m.id)
    kind = _rs_kind(rs)
    rid = rs.get_id()
    cache = rec.get("probe_node_cache") or {}
    if cache.get("resultset_id") == rid and cache.get("node_id") is not None:
        return cache
    if kind == "original":
        node_id = None
        disp = None
        total = 0.0
        try:
            defs = m.get_deformations(rs, "all") or []
        except Exception as exc:
            raise WorkerError("DEFORMATION_PROBE_FAILED",
                              "cannot read deformations for display probe: %s" % exc)
        best = None
        for d in defs:
            try:
                t = abs(float(d.total))
            except Exception:
                continue
            if best is None or t > best[0]:
                best = (t, d)
        if best is not None and best[0] > 0.0:
            d = best[1]
            node_id = int(d.node_id)
            disp = [float(d.x), float(d.y), float(d.z)]
            total = float(best[0])
        if node_id is None:
            try:
                ns = list(m.get_nodes() or [])
            except Exception:
                ns = []
            if ns:
                node_id = int(ns[0].id)
                disp = [0.0, 0.0, 0.0]
        if node_id is None:
            raise WorkerError("DEFORMATION_PROBE_FAILED", "model m%d has no nodes" % int(m.id))
        cache = {"resultset_id": rid, "resultset_kind": "original",
                 "node_id": node_id, "displacement": disp, "total": total}
        rec["probe_node_cache"] = cache
        _save_state(state)
        return cache
    # generated animation pose: reuse a previously probed node id, never read all arrays
    node_id = cache.get("node_id") or rec.get("probe_node_id") or 39486
    try:
        from meta import nodes
        n = nodes.Node(id=int(node_id), model_id=int(m.id))
        if n is None or getattr(n, "id", None) is None:
            raise ValueError("missing")
    except Exception:
        try:
            ns = list(m.get_nodes() or [])
            node_id = int(ns[0].id) if ns else None
        except Exception:
            node_id = None
    return {"resultset_id": rid, "resultset_kind": "animation_generated",
            "node_id": int(node_id) if node_id is not None else None,
            "displacement": None, "total": None}


def _probe_deformation_display(m, win, rs, state, requested_scale=None):
    """Measure where META actually draws a known node (native pointer endpoint).

    META has no scalar read-back for the geometry-deformation display toggle
    (``grstyle deform on/off``; ``CUR_DEFORM`` only returns the active label).
    An annotation pointer attached to a node exposes
    ``get_end_pointer_position()`` in normalized window coordinates.  Comparing
    that endpoint with ``Window.get_screen_position(original)`` and with the
    projection of ``original + scale * displacement`` proves whether the
    rendered geometry is undeformed (scale 0), deformed at the requested
    factor, or something else.  The temporary probe annotation is deleted
    before any screenshot is written.
    """
    from meta import nodes as m_nodes, annotations as m_ann
    rec = _model_record(state, m.id)
    if requested_scale is None:
        requested_scale = _effective_deformation_scale(m, state)
    try:
        requested_scale = float(requested_scale) if requested_scale is not None else None
    except Exception:
        requested_scale = None
    kind = _rs_kind(rs)
    result = {
        "verified": False, "inferred_display": "unknown", "observed_scale": None,
        "scale_matches_request": None, "contradicts_request": None,
        "resultset_id": rs.get_id() if rs is not None else None,
        "resultset_kind": kind, "generate_sequence": _gen_seq(rs),
        "scale_requested": requested_scale,
    }
    try:
        if rs is None:
            raise RuntimeError("no current resultset")
        info = _probe_node_info(m, rs, state)
        nid = info.get("node_id")
        if nid is None:
            raise RuntimeError("no probe node")
        n = m_nodes.Node(id=int(nid), model_id=int(m.id))
        orig = [float(n.x), float(n.y), float(n.z)]

        def project(x, y, z):
            p = win.get_screen_position(float(x), float(y), float(z))
            if p is None or len(p) < 2:
                raise RuntimeError("get_screen_position returned no point")
            return [float(p[0]), float(p[1])]

        orig_screen = project(*orig)
        result.update({"node_id": int(nid), "node_original": orig,
                       "original_screen": orig_screen})
        seq_num = int(state.get("probe_annotation_seq") or 0) + 1
        state["probe_annotation_seq"] = seq_num
        aid = 989000 + (seq_num % 500)
        try:
            m_ann.DeleteAnnotation(aid)
        except Exception:
            pass
        created = m_ann.CreateEmptyAnnotation(win.name, "mcp_display_probe", aid)
        if created is None:
            raise RuntimeError("CreateEmptyAnnotation returned None")
        a = m_ann.AnnotationById(aid)
        a.set_node(m_nodes.Node(id=int(nid), model_id=int(m.id)))
        try:
            a.hide()
        except Exception:
            pass
        time.sleep(0.03)
        ep = a.get_end_pointer_position() or []
        try:
            m_ann.DeleteAnnotation(aid)
        except Exception:
            pass
        if len(ep) < 2:
            raise RuntimeError("annotation pointer endpoint unavailable")
        endpoint = [float(ep[0]), float(ep[1])]
        result["observed_endpoint"] = endpoint
        tol = 5e-6
        result["tolerance"] = tol
        res_orig = ((endpoint[0] - orig_screen[0]) ** 2
                    + (endpoint[1] - orig_screen[1]) ** 2) ** 0.5
        result["residual_undeformed"] = res_orig
        disp = info.get("displacement") if kind == "original" else None
        if kind == "original":
            if disp is None:
                raise RuntimeError("no displacement for probe node")
            result["node_displacement"] = disp
            res_exp = None
            exp_screen = None
            if requested_scale is not None and requested_scale > 0.0:
                dx = disp[0] * requested_scale
                dy = disp[1] * requested_scale
                dz = disp[2] * requested_scale
                exp_screen = project(orig[0] + dx, orig[1] + dy, orig[2] + dz)
                result["expected_deformed_screen"] = exp_screen
                res_exp = ((endpoint[0] - exp_screen[0]) ** 2
                           + (endpoint[1] - exp_screen[1]) ** 2) ** 0.5
                result["residual_requested_scale"] = res_exp
            if requested_scale is not None and requested_scale > 0.0:
                if res_exp is not None and res_exp <= tol:
                    result.update(inferred_display="on", verified=True,
                                  observed_scale=requested_scale,
                                  scale_matches_request=True,
                                  contradicts_request=False,
                                  reason="pointer_at_requested_deformed_position")
                elif res_orig <= tol:
                    result.update(inferred_display="off", verified=False,
                                  observed_scale=0.0, scale_matches_request=False,
                                  contradicts_request=True,
                                  reason="pointer_at_undeformed_position_but_deformation_requested")
                else:
                    result.update(inferred_display="unknown", verified=False,
                                  scale_matches_request=False, contradicts_request=False,
                                  reason="pointer_not_at_undeformed_or_requested_deformed_position")
            elif requested_scale is not None and requested_scale == 0.0:
                if res_orig <= tol:
                    result.update(inferred_display="off", verified=True,
                                  observed_scale=0.0, scale_matches_request=True,
                                  contradicts_request=False,
                                  reason="pointer_at_original_undeformed_position")
                else:
                    result.update(inferred_display="on", verified=False,
                                  observed_scale=None, scale_matches_request=False,
                                  contradicts_request=True,
                                  reason="pointer_not_at_original_position_but_undeformed_requested")
            else:
                if res_orig <= tol:
                    result.update(inferred_display="off", verified=True, observed_scale=0.0,
                                  reason="pointer_at_original_undeformed_position")
                else:
                    result.update(inferred_display="on", verified=True, observed_scale=None,
                                  reason="pointer_not_at_original_position")
        else:
            # generated animation pose: verify only whether geometry is drawn deformed
            if res_orig <= tol:
                result.update(inferred_display="off", verified=False,
                              contradicts_request=True,
                              reason="generated_pose_pointer_at_original_position")
            else:
                result.update(inferred_display="on", verified=True,
                              reason="generated_pose_pointer_displayed_deformed")
    except Exception as exc:
        result.update(verified=False, inferred_display="unknown",
                      reason="probe_failed: %s" % exc)
    rec["deformation_probe"] = result
    rec["deformation_display"] = result.get("inferred_display") or "unknown"
    rec["deformation_display_verified"] = bool(result.get("verified"))
    if result.get("node_id") is not None:
        rec["probe_node_id"] = int(result["node_id"])
    _save_state(state)
    return result


def action_display_probe(params):
    state = _load_state()
    m = _m(params.get("model_id"))
    win = _win_for_model(m, params.get("window"))
    _activate(m, win)
    rs = m.get_current_resultset()
    if rs is None:
        raise WorkerError("FIELD_MISSING", "no current resultset")
    requested = params.get("requested_scale")
    if requested is None:
        requested = _effective_deformation_scale(m, state)
    probe = _probe_deformation_display(m, win, rs, state, requested_scale=requested)
    src = _source_dict(m, win, rs, state)
    return {"model_id": "m%d" % int(m.id), "source": src, "probe": probe,
            "deformation_display": probe.get("inferred_display") or "unknown",
            "deformation_display_verified": bool(probe.get("verified"))}


def _stress_arrays(m, rs, face=None):
    """Return per-face shell centroid von Mises maps from the active resultset.

    Two result shapes exist:
    * ``Stresses,Von Mises,Top and Bottom``: one resultset carrying both
      ``top`` and ``bottom`` layers (read each layer and take the face values).
    * ``Stresses,Von Mises,Top`` / ``...Bottom``: single-layer resultset
      (layers == ['one']); its single value array is that face.
    """
    if _gen_seq(rs) != 0:
        raise WorkerError("GENERATED_STATE_NOT_PHYSICAL",
                          "refusing stress read on an animation-generated state",
                          {"resultset_id": rs.get_id() if rs is not None else None,
                           "generate_sequence": _gen_seq(rs)})
    from meta import constants as mconst
    shell_types = set()
    for name in ("TRIA3", "QUAD4"):
        val = getattr(mconst, name, None)
        if val is not None:
            shell_types.add(int(val))
    if not shell_types:
        shell_types = {1, 3}
    layers = [str(x).lower() for x in (rs.get_layers() or [])]
    label_face = _stress_face_of_label(rs.function_data_label)
    if face is None:
        face = label_face

    def collect(layer):
        if layer in ("top", "bottom") and layer in layers:
            vals = m.get_centroid_scalar(rs, "all", layer=layer)
        else:
            vals = m.get_centroid_scalar(rs, "all")
        d = {}
        for c in vals or []:
            try:
                typ = int(c.type)
                if typ not in shell_types:
                    continue
                if c.value is None:
                    continue
                key = (int(c.element_id), int(getattr(c, "second_id", -1)), typ)
                d[key] = float(c.value)
            except Exception:
                continue
        return d

    out = {"top": {}, "bottom": {}, "_layers": layers, "_label_face": label_face,
           "_shell_types": sorted(shell_types), "_single_layer": False}
    if "top" in layers and "bottom" in layers and label_face == "max_top_bottom":
        out["top"] = collect("top")
        out["bottom"] = collect("bottom")
    else:
        single_face = label_face or face or "top"
        vals = collect("one")
        out["_single_layer"] = True
        if single_face == "bottom":
            out["bottom"] = vals
        else:
            out["top"] = vals
            single_face = "top"
        out["_single_face"] = single_face
    return out


def action_query(params):
    from meta import models, windows
    state = _load_state()
    m = _m(params.get("model_id"))
    win = _win_for_model(m, params.get("window"))
    _activate(m, win)
    rec = _model_record(state, m.id)
    units = _units_for(state, m.id)
    # Verify provenance BEFORE any result read: animation-generated states on
    # static models are restored to the original physical resultset; a paused
    # modal animation pose is visual-only and explicitly rejected for queries.
    src = _ensure_physical_resultset(m, win, state, "query", allow_animation_pose=False)
    rs = m.get_current_resultset()
    if rs is None or _gen_seq(rs) != 0:
        raise WorkerError("GENERATED_STATE_NOT_PHYSICAL",
                          "query requires an original physical resultset (generate_sequence == 0)",
                          {"source": src, "current": _resultset_summary(rs)})
    kind = (params.get("kind") or "max").strip().lower()
    if kind not in ("probe", "min", "max"):
        raise WorkerError("FIELD_MISSING", "kind must be probe|min|max")
    scope = (params.get("scope") or "all").strip().lower()
    if scope not in ("all", "visible"):
        raise WorkerError("FIELD_MISSING", "scope must be all|visible")
    annotate = bool(params.get("annotate"))

    f_label = rs.function_data_label or ""
    labels = list(rs.get_string_scalar_labels() or [])
    cur_mode = int(round(float(rs.mode)))
    is_modal = cur_mode > 0 or "EIGENVECTOR" in f_label.upper() or \
        "EIGENVECTOR" in (rs.nodal_data_label or "").upper()
    display_field = None
    display_comp = None
    display_face = None
    if _stress_face_of_label(f_label):
        display_field = "stress"
        display_face = _stress_face_of_label(f_label)
    elif _disp_component_of_label(f_label):
        display_field = "displacement"
        display_comp = _disp_component_of_label(f_label)
    elif is_modal:
        display_field = "eigenvector"

    field_in = (params.get("field_id") or "").strip().lower()
    comp_in = (params.get("component") or "").strip().lower()
    section_in = (params.get("section") or "").strip().lower()
    comp_map = {"magnitude": "magnitude", "mag": "magnitude", "total": "magnitude",
                "x": "x", "ux": "x", "y": "y", "uy": "y", "z": "z", "uz": "z"}
    section_map = {"max_top_bottom": "max_top_bottom", "max": "max_top_bottom",
                   "both": "max_top_bottom", "top": "top", "bottom": "bottom"}

    if field_in in ("stress", "von_mises", "vonmises", "mises", "stresses"):
        field = "stress"
    elif field_in in ("displacement", "disp", "u", "displacements", "eigenvector", "modal"):
        field = "eigenvector" if is_modal else "displacement"
    elif not field_in:
        field = display_field
        if field is None:
            raise WorkerError("FIELD_MISSING",
                              "cannot infer the displayed field from the current resultset; "
                              "call meta_contour first or pass field_id explicitly",
                              {"function_label": f_label, "scalar_labels": labels,
                               "hint": "supported fields: displacement, stress"})
    else:
        raise WorkerError("FIELD_MISSING", "unknown field_id %r" % params.get("field_id"),
                          {"supported_fields": ["displacement", "stress"]})

    # R4: reject inapplicable parameters and cross-field requests instead of
    # silently returning a value from a different displayed cloud field.
    if field == "stress":
        if comp_in and comp_in not in ("von_mises", "vonmises", "mises"):
            raise WorkerError("FIELD_MISMATCH",
                              "component %r is not applicable to the stress field (only von_mises)"
                              % params.get("component"),
                              {"requested_component": comp_in, "field": "stress",
                               "supported_components": ["von_mises"],
                               "displayed_field": display_field,
                               "displayed_label": f_label})
    else:
        if display_field not in ("displacement", "eigenvector"):
            raise WorkerError("FIELD_MISMATCH",
                              "requested field %r does not match the displayed field %r; "
                              "switch the contour to that field first"
                              % (field, display_field),
                              {"requested_field": field,
                               "displayed_field": display_field,
                               "displayed_label": f_label,
                               "hint": "call meta_contour(field_id=...) first"})
        if section_in:
            raise WorkerError("POSITION_UNSUPPORTED",
                              "section %r is only applicable to the shell stress field" % params.get("section"),
                              {"field": field, "supported_sections": []})
        if field_in in ("stress", "von_mises", "vonmises", "mises", "stresses"):
            raise WorkerError("FIELD_MISMATCH", "requested stress while displacement is displayed",
                              {"displayed_field": display_field, "displayed_label": f_label})

    entity_in = params.get("entity")
    entity = _parse_focus(entity_in) if entity_in else None

    # --------------------------- stress ---------------------------
    if field == "stress":
        if display_face is None:
            raise WorkerError("FIELD_MISMATCH",
                              "stress query requires the stress contour to be displayed "
                              "(current displayed label: %r)" % f_label,
                              {"displayed_label": f_label,
                               "displayed_scalar_labels": labels,
                               "hint": "call meta_contour(field_id='stress', section=...) first"})
        if section_in:
            if section_in not in section_map:
                raise WorkerError("POSITION_UNSUPPORTED", "unsupported stress section %r" % section_in,
                                  {"supported_sections": ["max_top_bottom", "top", "bottom"]})
            section = section_map[section_in]
            if section != display_face:
                raise WorkerError("FIELD_MISMATCH",
                                  "requested stress section %r does not match the displayed contour face %r"
                                  % (section, display_face),
                                  {"requested_section": section,
                                   "displayed_section": display_face,
                                   "displayed_label": f_label,
                                   "hint": "switch the contour to that section first"})
        else:
            section = display_face
        arr = _stress_arrays(m, rs, face=section)
        top, bottom = arr["top"], arr["bottom"]
        if section == "top":
            face_map = top
        elif section == "bottom":
            face_map = bottom
        else:
            face_map = {}
            face_map.update(top)
            face_map.update(bottom)
        keys = sorted(face_map.keys())
        if scope == "visible":
            try:
                vis = set(int(e.id) for e in m.get_elements("visible", window=win) or [])
            except Exception as exc:
                raise WorkerError("SCOPE_UNAVAILABLE",
                                  "visible element filter failed; refusing to fall back to the full model: %s" % exc)
            keys = [k for k in keys if k[0] in vis]
        if not keys:
            raise WorkerError("FIELD_MISSING", "no shell scalar values in the current resultset/scope",
                              {"section": section, "scope": scope})

        def value_of(key):
            tv = top.get(key)
            bv = bottom.get(key)
            if section == "top":
                return (tv, "top", tv, bv)
            if section == "bottom":
                return (bv, "bottom", tv, bv)
            if tv is None and bv is None:
                return (None, "none", tv, bv)
            if tv is None:
                return (bv, "bottom", tv, bv)
            if bv is None:
                return (tv, "top", tv, bv)
            return (tv, "top", tv, bv) if tv >= bv else (bv, "bottom", tv, bv)

        unit = _unit_text(units, "stress")
        base = {"field": "stress", "component": "von_mises", "scope": scope,
                "position": "centroid", "section": section,
                "displayed_section": display_face, "displayed_label": f_label,
                "averaging": "none", "unit": unit, "source": src}
        if kind == "probe":
            if entity is None:
                raise WorkerError("FIELD_MISSING", "probe requires entity like 'element:23795'")
            if entity["type"] != "element":
                raise WorkerError("FIELD_MISSING", "stress probe requires an element entity")
            eid = int(entity["id"])
            hits = [k for k in keys if k[0] == eid]
            if not hits:
                raise WorkerError("FIELD_MISSING", "element %d has no shell stress in the current resultset/scope" % eid)
            k = hits[0]
            val, layer, tv, bv = value_of(k)
            if val is None:
                raise WorkerError("FIELD_MISSING", "element %d has no value on face %s" % (eid, section))
            out = {"kind": "probe", **base,
                   "entity": {"type": "element", "id": eid, "second_id": k[1],
                              "element_type": k[2]},
                   "value": val, "layer": layer, "top": tv, "bottom": bv,
                   "element_type_name": "CQUAD4" if k[2] == 3 else ("CTRIA3" if k[2] == 1 else str(k[2])),
                   "location": _elem_coords(m, eid, k[2], k[1])}
            return out
        ranked = []
        for k in keys:
            v = value_of(k)
            if v[0] is not None:
                ranked.append((v, k))
        if not ranked:
            raise WorkerError("FIELD_MISSING", "no values on face %s" % section)
        if kind == "max":
            (val, layer, tv, bv), k = max(ranked, key=lambda r: r[0][0])
        else:
            (val, layer, tv, bv), k = min(ranked, key=lambda r: r[0][0])
        tie_cut = max(1e-12, abs(val) * 1e-9)
        ties = [int(kk[0]) for (vv, kk) in ranked if abs(vv[0] - val) <= tie_cut]
        out = {"kind": kind, **base,
               "entity": {"type": "element", "id": int(k[0]), "second_id": int(k[1]),
                          "element_type": int(k[2])},
               "value": val, "layer": layer, "top": tv, "bottom": bv,
               "element_type_name": "CQUAD4" if k[2] == 3 else ("CTRIA3" if k[2] == 1 else str(k[2])),
               "ties": ties[:20] if len(ties) > 1 else [],
               "location": _elem_coords(m, k[0], k[2], k[1])}
        if annotate:
            tag = "max_s" if kind == "max" else "min_s"
            label = "Max" if kind == "max" else "Min"
            unit_show = " " + unit if unit != "unspecified" else ""
            layer_note = section.capitalize() if section in ("top", "bottom") else \
                "Mises, %s face" % layer.capitalize()
            text = "%s Mises = %.4f%s\nElem %d (%s)" % (label, val, unit_show, int(k[0]), layer_note)
            out["annotation"] = _make_annotation(state, m, win, text, tag,
                                                  {"type": "element", "id": int(k[0]),
                                                   "element_type": int(k[2]),
                                                   "second_id": int(k[1])})
        return out

    # ------------------------ displacement / modal ------------------------
    if comp_in:
        if comp_in not in comp_map:
            raise WorkerError("POSITION_UNSUPPORTED", "unsupported displacement component %r" % comp_in,
                              {"supported_components": ["magnitude", "x", "y", "z"]})
        comp = comp_map[comp_in]
    else:
        comp = display_comp or "magnitude"
    if display_comp is not None and comp != display_comp:
        raise WorkerError("FIELD_MISMATCH",
                          "requested displacement component %r does not match the displayed contour component %r"
                          % (comp, display_comp),
                          {"requested_component": comp,
                           "displayed_component": display_comp,
                           "displayed_label": f_label,
                           "hint": "switch the contour to that component first"})
    if _gen_seq(rs) != 0:
        raise WorkerError("GENERATED_STATE_NOT_PHYSICAL",
                          "refusing full deformation read on an animation-generated state",
                          {"resultset_id": rs.get_id(), "generate_sequence": _gen_seq(rs)})
    defs = m.get_deformations(rs, "all") or []
    if not defs:
        raise WorkerError("FIELD_MISSING", "no deformation results in the current state")
    visible_ids = None
    if scope == "visible":
        try:
            visible_ids = set(int(n.id) for n in m.get_nodes("visible", window=win) or [])
        except Exception as exc:
            raise WorkerError("SCOPE_UNAVAILABLE",
                              "visible node filter failed; refusing to fall back to the full model: %s" % exc)

    def metric(d):
        if comp == "magnitude":
            return float(d.total)
        return float(getattr(d, comp))

    items = [(metric(d), int(d.node_id), d) for d in defs
             if (visible_ids is None or int(d.node_id) in visible_ids)]
    if not items:
        raise WorkerError("FIELD_MISSING", "no nodes in scope %r" % scope)
    location_label = "modal mode shape (normalized)" if is_modal else "nodal displacement"
    unit = "normalized form" if is_modal else _unit_text(units, "length")
    base = {"field": "eigenvector" if is_modal else "displacement", "component": comp,
            "scope": scope, "position": "nodal",
            "displayed_component": display_comp, "displayed_label": f_label,
            "location_label": location_label, "source": src}
    if kind == "probe":
        if entity is None:
            raise WorkerError("FIELD_MISSING", "probe requires entity like 'node:39486'")
        if entity["type"] != "node":
            raise WorkerError("FIELD_MISSING", "displacement probe requires a node entity")
        nid = int(entity["id"])
        hit = next((it for it in items if it[1] == nid), None)
        if hit is None:
            raise WorkerError("FIELD_MISSING", "node %d not found in current deformations/scope" % nid)
        val, _, d = hit
        out = {"kind": "probe", **base, "entity": {"type": "node", "id": nid},
               "value": val, "unit": unit,
               "components": {"x": float(d.x), "y": float(d.y), "z": float(d.z),
                              "magnitude": float(d.total)},
               "frequency": float(rs.frequency), "mode": int(round(float(rs.mode)))}
        if is_modal:
            out["note"] = "eigenvector component normalized to unit modal displacement"
        return out
    best = max(items, key=lambda t: t[0]) if kind == "max" else min(items, key=lambda t: t[0])
    val, nid, d = best
    ties = [int(x[1]) for x in items if abs(x[0] - val) <= max(1e-12, abs(val) * 1e-9)]
    out = {"kind": kind, **base,
           "entity": {"type": "node", "id": nid}, "value": val, "unit": unit,
           "ties": ties[:20] if len(ties) > 1 else [],
           "location": _node_coords_for_id(m, rs, nid),
           "frequency": float(rs.frequency), "mode": int(round(float(rs.mode)))}
    if is_modal:
        out["note"] = "eigenvector component normalized to unit modal displacement; " \
                      "not a physical static displacement"
    if annotate:
        tag = "max_u" if kind == "max" else "min_u"
        unit_show = "" if is_modal else (" " + unit if unit != "unspecified" else " (unit unspecified)")
        label = "Max" if kind == "max" else "Min"
        if comp != "magnitude":
            label += " U%s" % comp.upper()
        text = "%s %s = %.6f%s\nNode %d" % (label, "|U|" if comp == "magnitude" else "", val, unit_show, nid)
        out["annotation"] = _make_annotation(state, m, win, text, tag,
                                              {"type": "node", "id": nid})
    return out


def _node_coords_for_id(m, rs, nid):
    try:
        from meta import nodes
        n = nodes.Node(id=int(nid), model_id=m.id)
        return _node_coords(n, rs)
    except Exception:
        return None


def _base_modal_resultset(m, subcase, mode):
    cands = []
    for r in _base_resultsets(m):
        try:
            if int(round(float(r.subcase))) != int(subcase):
                continue
            if int(round(float(r.mode))) != int(mode):
                continue
            cands.append(r)
        except Exception:
            continue
    if not cands:
        return None
    cands.sort(key=lambda r: 0 if (r.get_string_deformation_labels() or
                                   (r.nodal_data_label and r.nodal_data_label != "NONE")) else 1)
    return cands[0]


def action_animate(params):
    from meta import models, windows, utils as mutils
    state = _load_state()
    m = _m(params.get("model_id"))
    win = _win_for_model(m, params.get("window"))
    _activate(m, win)
    action = (params.get("action") or "").strip().lower()
    rs = m.get_current_resultset()
    anim = state.get("animation") or {}
    if action == "play":
        if rs is None:
            raise WorkerError("FIELD_MISSING", "no current resultset to animate")
        mode = int(round(float(rs.mode)))
        sub = int(round(float(rs.subcase)))
        if mode <= 0:
            raise WorkerError("FIELD_MISSING",
                              "animation requires a modal resultset (current subcase %s is not a mode)" % rs.subcase,
                              {"hint": "select a modal case/mode with meta_select first"})
        base_rs = _recorded_base(m, state, rs)
        if (base_rs is not None and
                (int(round(float(base_rs.subcase))) != sub or int(round(float(base_rs.mode))) != mode)):
            base_rs = None
        if base_rs is None:
            base_rs = _base_modal_resultset(m, sub, mode)
        if base_rs is None or _gen_seq(base_rs) != 0:
            raise WorkerError("FIELD_MISSING",
                              "no original base resultset for modal case %s mode %s" % (sub, mode))
        resuming = bool(anim.get("active") and anim.get("locked") and not anim.get("playing")
                        and int(anim.get("model") or -1) == int(m.id)
                        and int(anim.get("subcase") or -1) == sub
                        and int(anim.get("mode") or -1) == mode
                        and int(anim.get("base_rs_id") or -1) == base_rs.get_id()
                        and rs is not None and _gen_seq(rs) not in (0, None))
        speed = params.get("speed")
        cleanup = {"other_models": [], "target": None, "resumed": resuming}
        if resuming:
            # Continue the frozen animation pose; do not unlock or regenerate.
            cmds = []
            if speed:
                cmds.append("animation speed %d" % int(round(float(speed))))
            cmds.append("animation forward")
            for c in cmds:
                mutils.MetaCommand(c)
            base_id = base_rs.get_id()
            cleanup["other_models"] = _restore_others_after_animation(state, m.id, "resume")
        else:
            # Fresh playback: stop any old animation, unlock every model, restore
            # all physical bases, and delete stale generated states (prevents
            # sequence stacking and keeps memory bounded) before generating new
            # frames for the target modal state only.
            for c in ("animation off", "states unlock all"):
                mutils.MetaCommand(c)
            cleanup["other_models"] = _restore_others_after_animation(state, m.id, "play_prepare")
            ok = win.set_current_resultset(m, base_rs)
            cur0 = m.get_current_resultset()
            if not ok or cur0 is None or cur0.get_id() != base_rs.get_id() or _gen_seq(cur0) != 0:
                raise WorkerError("STATE_CHANGED",
                                  "could not re-select the base modal resultset before locking",
                                  {"base_resultset_id": base_rs.get_id(),
                                   "base": _resultset_summary(base_rs),
                                   "current": _resultset_summary(cur0)})
            _record_physical_base(state, m, cur0)
            cleanup["target"] = _cleanup_generated_resultsets(m)
            cmds = ["states lock current"]
            if speed:
                cmds.append("animation speed %d" % int(round(float(speed))))
            cmds.append("animation forward")
            for c in cmds:
                mutils.MetaCommand(c)
            base_id = base_rs.get_id()
        anim = {"active": True, "locked": True, "playing": True,
                "base_rs_id": base_id, "subcase": sub, "mode": mode,
                "model": int(m.id), "frequency": float(rs.frequency),
                "window": win.name}
        state["animation"] = anim
        _save_state(state)
        return {"action": "play", "playing": True, "resumed": resuming,
                "base_reselected": not resuming,
                "base_resultset_id": base_id,
                "subcase": sub, "mode": mode,
                "frequency": float(rs.frequency), "speed": speed or None,
                "window": win.name, "commands": cmds,
                "cleanup": cleanup,
                "animation_mode": "harmonic swing of the locked modal state",
                "note": "META advances matching state sequences in every 3D window on the page; "
                        "the worker records each model's original base and restores/cleans "
                        "non-target windows on pause/stop and before any query/capture"}
    if action == "pause":
        mutils.MetaCommand("animation off")
        cur = m.get_current_resultset()
        csub = int(round(float(cur.subcase))) if cur else None
        cmode = int(round(float(cur.mode))) if cur else None
        exp_sub = anim.get("subcase")
        exp_mode = anim.get("mode")
        if anim.get("active") and (csub != exp_sub or cmode != exp_mode):
            mutils.MetaCommand("states unlock all")
            self_id = anim.get("base_rs_id")
            restored = False
            for r in _base_resultsets(m):
                if r.get_id() == self_id:
                    restored = bool(win.set_current_resultset(m, r))
                    break
            _cleanup_generated_resultsets(m)
            others = _restore_others_after_animation(state, m.id, "pause_drift_cleanup")
            state["animation"] = {"playing": False, "active": False, "locked": False}
            _save_state(state)
            raise WorkerError("ANIMATION_DRIFT",
                              "animation left the requested mode (expected %s/%s, got %s/%s); stopped and restored"
                              % (exp_sub, exp_mode, csub, cmode),
                              {"expected_subcase": exp_sub, "expected_mode": exp_mode,
                               "actual_subcase": csub, "actual_mode": cmode,
                               "restored_base_state": restored, "cleanup_other": others})
        # Restore every OTHER model to its original physical base and delete its
        # generated residue; the target modal window keeps the paused pose.
        cleanup_other = _restore_others_after_animation(state, m.id, "pause")
        anim["playing"] = False
        anim["active"] = True
        anim["paused_resultset_id"] = cur.get_id() if cur else None
        anim["paused_sequence"] = _gen_seq(cur)
        state["animation"] = anim
        _save_state(state)
        out = {"action": "pause", "playing": False,
               "subcase": csub, "mode": cmode,
               "frequency": float(cur.frequency) if cur else None,
               "resultset_id": cur.get_id() if cur else None,
               "resultset_kind": _rs_kind(cur), "generate_sequence": _gen_seq(cur),
               "commands": ["animation off"], "cleanup_other": cleanup_other,
               "note": "animation frozen at the current pose; other windows restored to original bases"}
        if cur is not None:
            out["observed"] = {"subcase": csub, "mode": cmode,
                               "resultset_id": cur.get_id(),
                               "function_label": cur.function_data_label,
                               "resultset_kind": _rs_kind(cur),
                               "generate_sequence": _gen_seq(cur)}
        return out
    if action == "stop":
        cmds = ["animation off", "states unlock all"]
        for c in cmds:
            mutils.MetaCommand(c)
        base_id = anim.get("base_rs_id")
        base_rs = _find_base_by_id(m, base_id)
        if base_rs is None:
            cur0 = m.get_current_resultset()
            if cur0 is not None:
                base_rs = _base_modal_resultset(m, int(round(float(cur0.subcase))),
                                                int(round(float(cur0.mode))))
        restored = False
        if base_rs is not None:
            ok = win.set_current_resultset(m, base_rs)
            cur = m.get_current_resultset()
            restored = bool(ok and cur is not None and cur.get_id() == base_rs.get_id()
                            and _gen_seq(cur) == 0)
        if base_rs is not None and not restored:
            cur = m.get_current_resultset()
            raise WorkerError("STATE_CHANGED", "could not restore the base modal state after stop",
                              {"base_resultset_id": base_rs.get_id(),
                               "current": _resultset_summary(cur)})
        if base_rs is not None:
            _record_physical_base(state, m, base_rs)
        cleanup_target = _cleanup_generated_resultsets(m)
        cleanup_other = _restore_others_after_animation(state, m.id, "stop")
        state["animation"] = {"playing": False, "active": False, "locked": False}
        _save_state(state)
        cur = m.get_current_resultset()
        return {"action": "stop", "playing": False,
                "subcase": int(round(float(cur.subcase))) if cur else None,
                "mode": int(round(float(cur.mode))) if cur else None,
                "resultset_id": cur.get_id() if cur else None,
                "resultset_kind": _rs_kind(cur), "generate_sequence": _gen_seq(cur),
                "restored_base_state": restored,
                "base_resultset_id": base_id,
                "commands": cmds + ["reselect base state", "delete generated resultsets"],
                "cleanup_target": cleanup_target, "cleanup_other": cleanup_other,
                "note": "animation stopped, base state restored and all generated resultsets deleted"}
    raise WorkerError("FIELD_MISSING", "action must be play|pause|stop")


def _model_state_brief(mm, state):
    cur = mm.get_current_resultset()
    rec = _model_record(state, int(mm.id))
    item = {"id": int(mm.id), "name": mm.name,
            "window": _model_window_name(mm),
            "deformation_scale_requested": rec.get("deformation_scale_requested"),
            "deformation_state": rec.get("deformation_state"),
            "deformation_display": rec.get("deformation_display") or "unknown",
            "deformation_display_verified": rec.get("deformation_display_verified"),
            "deformation_probe": rec.get("deformation_probe"),
            "physical_base_resultset_id": (rec.get("physical_base") or {}).get("resultset_id")}
    try:
        item["visible_parts"] = sorted(int(x) for x in
                                       _visible_part_ids(mm, list(mm.get_parts() or [])))
    except Exception:
        item["visible_parts"] = None
    if cur is not None:
        seq = _gen_seq(cur)
        item.update({
            "resultset_id": cur.get_id(), "subcase": cur.subcase, "mode": cur.mode,
            "frequency": cur.frequency, "name": cur.name,
            "function_label": cur.function_data_label,
            "nodal_label": cur.nodal_data_label,
            "scalar_labels": list(cur.get_string_scalar_labels() or []),
            "deformation_labels": list(cur.get_string_deformation_labels() or []),
            "layers": list(cur.get_layers() or []),
            "generate_sequence": seq, "resultset_kind": _rs_kind(cur),
            "is_original": bool(seq == 0),
        })
    else:
        item["resultset_id"] = None
        item["generate_sequence"] = None
        item["resultset_kind"] = "none"
        item["is_original"] = False
    return item


def _window_scene(win, target_m, state):
    from meta import windows
    models_in = []
    try:
        for mm in win.get_models("all") or []:
            models_in.append(_model_state_brief(mm, state))
    except Exception as exc:
        models_in = []
    target = None
    if target_m is not None:
        target = next((x for x in models_in if x["id"] == int(target_m.id)), None)
    elif len(models_in) == 1:
        target = models_in[0]
    scale, raw, source = _deformation_scale_readback()
    try:
        limits = [float(win.get_scalar_limit("min")), float(win.get_scalar_limit("max"))]
    except Exception:
        limits = [None, None]
    fringe_settings = None
    try:
        fs = win.get_fringe_settings("scalar") or {}
        style = fs.get("style")
        fringe_settings = {k: fs.get(k) for k in ("srange_set", "rangebehavior", "style")}
    except Exception:
        style = None
    try:
        active = windows.ActiveWindow().name if windows.ActiveWindow() else None
    except Exception:
        active = None
    return {"window": win.name, "window_size": list(win.get_size()),
            "active_window": active, "models": models_in,
            "model_id": target_m is not None and target is not None and "m%d" % int(target_m.id),
            "target": target,
            "scalar_limits": limits, "fringe_style": style,
            "fringe_settings": fringe_settings,
            "deformation_scale": scale, "deformation_scale_raw": raw,
            "deformation_scale_source": source}


def _scene_state_key(scene):
    return json.dumps({
        "window": scene.get("window"),
        "model_id": scene.get("model_id"),
        "models": [{"id": x.get("id"), "subcase": x.get("subcase"), "mode": x.get("mode"),
                    "function_label": x.get("function_label"),
                    "nodal_label": x.get("nodal_label"),
                    "scalar_labels": x.get("scalar_labels"),
                    "deformation_labels": x.get("deformation_labels"),
                    "resultset_id": x.get("resultset_id"),
                    "generate_sequence": x.get("generate_sequence"),
                    "resultset_kind": x.get("resultset_kind"),
                    "deformation_display": x.get("deformation_display"),
                    "deformation_display_verified": x.get("deformation_display_verified"),
                    "visible_parts": x.get("visible_parts")}
                   for x in scene.get("models", [])],
        "scalar_limits": scene.get("scalar_limits"),
        "fringe_style": scene.get("fringe_style"),
        "fringe_settings": scene.get("fringe_settings"),
    }, sort_keys=True, default=str)


def action_capture(params):
    from meta import models, windows
    state = _load_state()
    path = params.get("path")
    if not path:
        raise WorkerError("CAPTURE_FAILED", "no staging path supplied")
    model_id = params.get("model_id")
    target_m = None
    if model_id:
        target_m = _m(model_id)
        win = _win_for_model(target_m)
        if win is None:
            raise WorkerError("GUI_UNAVAILABLE", "no 3D window owns %s" % model_id)
        try:
            ids = [int(mm.id) for mm in win.get_models("all") or []]
        except Exception:
            ids = []
        if int(target_m.id) not in ids:
            raise WorkerError("GUI_UNAVAILABLE",
                              "window %r does not contain model %s" % (win.name, model_id),
                              {"window_models": ids})
    else:
        win = windows.ActiveWindow()
        if win is None:
            raise WorkerError("GUI_UNAVAILABLE", "no active META window")
        try:
            own = list(win.get_models("all") or [])
        except Exception:
            own = []
        if len(own) == 1:
            target_m = own[0]

    if model_id:
        # Never capture an inactive page: META renders scalar fringe overlays
        # only for the active page, so an inactive window PNG would silently
        # lack the contour legend.
        act = windows.ActiveWindow()
        if act is None or act.name != win.name:
            _activate(target_m, win)
            act = windows.ActiveWindow()
            if act is None or act.name != win.name:
                raise WorkerError("CAPTURE_TARGET_MISMATCH",
                                  "window %r for model %s is not the active page (active: %r)"
                                  % (win.name, model_id, act.name if act else None),
                                  {"window": win.name, "active_window": act.name if act else None,
                                   "model_id": model_id})
    # R1: static captures must never come from an animation-generated state.
    # A paused pose of the active animation model is explicitly allowed and
    # labelled; every other generated state is restored to its original base.
    source = None
    if target_m is not None:
        source = _ensure_physical_resultset(target_m, win, state, "capture",
                                            allow_animation_pose=True)
    display_probe = None
    if target_m is not None:
        cur_cap = target_m.get_current_resultset()
        if cur_cap is None:
            raise WorkerError("FIELD_MISSING", "no current resultset for capture")
        req_scale = _effective_deformation_scale(target_m, state)
        display_probe = _probe_deformation_display(target_m, win, cur_cap, state,
                                                   requested_scale=req_scale)
        if display_probe.get("contradicts_request"):
            raise WorkerError("CAPTURE_DISPLAY_MISMATCH",
                              "displayed deformation state contradicts the requested scale (%s)"
                              % display_probe.get("reason"),
                              {"probe": display_probe,
                               "requested_scale": req_scale,
                               "current_resultset": _resultset_summary(cur_cap)})
    expected = params.get("expected") or {}
    scene_before = _window_scene(win, target_m, state)
    if expected:
        if expected.get("model_id") and scene_before.get("model_id") != expected.get("model_id"):
            raise WorkerError("CAPTURE_TARGET_MISMATCH",
                              "capture window %r does not hold the requested model" % win.name,
                              {"expected": expected, "actual_model": scene_before.get("model_id"),
                               "window": win.name})
        if expected.get("window") and win.name != expected.get("window"):
            raise WorkerError("CAPTURE_TARGET_MISMATCH",
                              "requested model lives in window %r, not %r" % (expected.get("window"), win.name),
                              {"expected": expected, "window": win.name})
        tgt = scene_before.get("target") or {}
        for key in ("subcase", "mode", "function_label"):
            if key in expected and expected.get(key) is not None and tgt.get(key) != expected.get(key):
                raise WorkerError("CAPTURE_TARGET_MISMATCH",
                                  "capture target state mismatch for %s (expected %r, actual %r)"
                                  % (key, expected.get(key), tgt.get(key)),
                                  {"expected": expected, "actual": tgt, "window": win.name})

    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass
    ret = None
    try:
        ret = win.save_image(path)
    except Exception as exc:
        raise WorkerError("CAPTURE_FAILED", "Window.save_image raised: %s" % exc,
                          {"window": win.name, "model_id": model_id or None})
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        raise WorkerError("CAPTURE_FAILED",
                          "META Window.save_image returned but produced no file",
                          {"window": win.name, "path": path, "return": str(ret)})
    scene_after = _window_scene(win, target_m, state)
    unchanged = _scene_state_key(scene_before) == _scene_state_key(scene_after)
    target = scene_after.get("target") or {}
    if expected:
        for key in ("subcase", "mode", "function_label"):
            if key in expected and expected.get(key) is not None and target.get(key) != expected.get(key):
                raise WorkerError("CAPTURE_TARGET_MISMATCH",
                                  "capture target state changed while the PNG was written (%s)" % key,
                                  {"expected": expected, "actual": target})
    return {"path": path, "window": win.name,
            "window_size": list(win.get_size()),
            "bytes": os.path.getsize(path),
            "scene_unchanged": unchanged,
            "scene": scene_before,
            "scene_after": scene_after,
            "active_window": scene_before.get("active_window"),
            "source": source,
            "display_probe": display_probe,
            "display_evidence": {
                "verified": bool(display_probe and display_probe.get("verified")),
                "inferred_display": (display_probe or {}).get("inferred_display"),
                "reason": (display_probe or {}).get("reason"),
                "scale_requested": (display_probe or {}).get("scale_requested"),
                "observed_scale": (display_probe or {}).get("observed_scale"),
                "method": "native_annotation_pointer_vs_screen_projection",
            },
            "return": str(ret)}


def action_save_worker_state(params):
    state = _load_state()
    state.update(params.get("state_patch") or {})
    _save_state(state)
    return {"saved": True}



def action_command(params):
    from meta import utils as mutils
    out = []
    for cmd in params.get("commands") or []:
        try:
            out.append({"cmd": cmd, "ret": str(mutils.MetaCommand(cmd))})
        except Exception as exc:
            out.append({"cmd": cmd, "error": repr(exc)})
    return {"results": out}


ACTIONS = {
    "hello": action_hello,
    "status": action_status,
    "open": action_open,
    "catalog": action_catalog,
    "select": action_select,
    "contour": action_contour,
    "view": action_view,
    "query": action_query,
    "animate": action_animate,
    "capture": action_capture,
    "command": action_command,
    "focus": action_focus,
    "display_probe": action_display_probe,
}


def run():
    t0 = time.time()
    pointer = _read_json(POINTER_FILE)
    if not pointer or not pointer.get("request_dir"):
        return
    req_dir = pointer["request_dir"]
    req = _read_json(os.path.join(req_dir, "request.json"))
    if not req:
        return
    resp = {"request_id": req.get("request_id"), "ok": False,
            "started_at": time.time(), "worker": "meta_worker/1.0"}
    try:
        action = req.get("action")
        fn = ACTIONS.get(action)
        if fn is None:
            raise WorkerError("FIELD_MISSING", "unknown worker action %r" % action)
        data = fn(req.get("params") or {})
        resp["ok"] = True
        resp["data"] = data
    except WorkerError as exc:
        resp["error"] = {"code": exc.code, "message": exc.message, "details": exc.details}
    except MemoryError as exc:
        # Native/full-array read exhausted memory.  Mark fatal so the server
        # quarantines the session and stops sending requests to this process.
        try:
            tb = traceback.format_exc()[-3000:]
        except Exception:
            tb = ""
        resp["error"] = {"code": "NATIVE_MEMORY_ERROR",
                         "message": "MemoryError inside META worker: %s" % (str(exc)[:200],),
                         "fatal": True,
                         "details": {"exception_type": "MemoryError",
                                     "phase": "meta_api_call",
                                     "traceback": tb}}
    except SystemError as exc:
        try:
            tb = traceback.format_exc()[-3000:]
        except Exception:
            tb = ""
        resp["error"] = {"code": "NATIVE_INTERNAL_ERROR",
                         "message": "SystemError inside META worker: %s" % (str(exc)[:300],),
                         "fatal": True,
                         "details": {"exception_type": "SystemError",
                                     "phase": "meta_api_call",
                                     "traceback": tb}}
    except Exception as exc:
        resp["error"] = {"code": "META_INTERNAL",
                         "message": "%s: %s" % (type(exc).__name__, exc),
                         "traceback": traceback.format_exc()[-4000:]}
    try:
        resp["state"] = snapshot()
    except Exception:
        resp["state"] = {"error": "snapshot failed"}
    resp["elapsed_ms"] = int((time.time() - t0) * 1000)
    resp["finished_at"] = time.time()
    _write_json(os.path.join(req_dir, "response.json"), resp)
