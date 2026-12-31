# -*- coding: utf-8 -*-
"""Numerical cross-check: META live values vs independent PCH / acceptance data.

Parses the OptiStruct PCH displacement blocks directly (independent path) and
compares them with META read-back values recorded by tools/meta_demo.py:
  * max displacement magnitude & node per subcase (PCH vs META)
  * shell von Mises raw peak & element (results_summary.json vs META)
  * rigid-filtered reference element 66402 (results_summary.json vs META probe)
  * modal frequencies (modal_frequencies.csv vs META catalogue)

Tolerance rule (requirements 7.1): |diff| <= max(abs_tol, |ref| * 0.001)
  displacement abs_tol 0.0001 mm, stress 0.01 MPa, frequency 0.001 Hz.

Usage:
  python tools/meta_crosscheck.py --demo out/meta/demo_xxx
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def parse_pch_displacements(path: Path) -> dict:
    out = {}  # subcase -> {"max_value": float, "node": int, "n_nodes": int}
    section = None
    subcase = None
    cur = None
    for raw in path.open("r", encoding="latin1", errors="replace"):
        line = raw.rstrip("\r\n")
        if not line:
            continue
        if line.startswith("$"):
            up = line.upper()
            if up.startswith("$DISPLACEMENTS"):
                section = "U"
                continue
            if up.startswith("$ELEMENT STRESSES"):
                section = "S"
                cur = None
                continue
            if up.startswith("$EIGENVECTOR"):
                section = None
                cur = None
                continue
            if up.startswith("$SUBCASE ID"):
                try:
                    subcase = int(line.split("=")[-1].strip())
                except ValueError:
                    subcase = None
                cur = None
                continue
            continue
        if section != "U" or subcase is None:
            continue
        if line.startswith("-CONT-"):
            continue
        # displacement line: nodeid  G  ux uy uz
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            nid = int(parts[0])
            ux, uy, uz = float(parts[2]), float(parts[3]), float(parts[4])
        except ValueError:
            continue
        mag = math.sqrt(ux * ux + uy * uy + uz * uz)
        rec = out.setdefault(subcase, {"max_value": -1.0, "node": None, "n_nodes": 0,
                                       "max_x": None, "max_x_node": None})
        rec["n_nodes"] += 1
        if mag > rec["max_value"]:
            rec["max_value"] = mag
            rec["node"] = nid
        if rec["max_x"] is None or ux > rec["max_x"]:
            rec["max_x"] = ux
            rec["max_x_node"] = nid
    return out


def parse_pch_shell_stresses(path: Path, subcase: int = 107) -> dict:
    """Parse CQUAD4/CTRIA3 stress records of one subcase, both faces.

    Each shell record holds two fibre blocks of 8 values: [z, sx, sy, sxy, ...].
    Plane-stress von Mises is computed from (sx, sy, sxy) per face; the face
    with z < 0 is the bottom face.  Returns per-face maxima with element ids
    and the individual element values.
    """
    records = {}
    state = {"sub": None, "shell": False, "cur": None, "nums": []}

    def flush():
        cur, nums = state["cur"], state["nums"]
        if cur is not None and len(nums) >= 16:
            f1, f2 = nums[:8], nums[8:16]

            def vm(f):
                sx, sy, sxy = f[1], f[2], f[3]
                return math.sqrt(max(0.0, sx * sx - sx * sy + sy * sy + 3.0 * sxy * sxy))

            bottom = vm(f1) if f1[0] < 0 else vm(f2)
            top = vm(f2) if f1[0] < 0 else vm(f1)
            records[cur] = {"top": top, "bottom": bottom,
                            "z": [f1[0], f2[0]]}
        state["cur"] = None
        state["nums"] = []

    with path.open("r", encoding="latin1") as fh:
        for line in fh:
            if line.startswith("$"):
                if line.startswith("$SUBCASE ID"):
                    flush()
                    try:
                        state["sub"] = int(line.split("=")[-1].strip())
                    except ValueError:
                        state["sub"] = None
                elif line.startswith("$ELEMENT TYPE"):
                    flush()
                    state["shell"] = ("CQUAD4" in line or "CTRIA3" in line)
                continue
            if state["sub"] != subcase or not state["shell"]:
                continue
            if line.startswith("-CONT-"):
                state["nums"].extend(float(x) for x in line.replace("-CONT-", "").split())
            else:
                flush()
                parts = line.split()
                if len(parts) >= 2:
                    state["cur"] = int(parts[0])
                    state["nums"] = [float(x) for x in parts[1:]]
    flush()
    if not records:
        return {"n": 0, "top": None, "bottom": None, "elements": {}, "subcase": subcase}
    top_elem, top_rec = max(records.items(), key=lambda kv: kv[1]["top"])
    bot_elem, bot_rec = max(records.items(), key=lambda kv: kv[1]["bottom"])
    return {"n": len(records), "subcase": subcase,
            "top": {"value": top_rec["top"], "element": top_elem},
            "bottom": {"value": bot_rec["bottom"], "element": bot_elem},
            "elements": records}


def tol(ref: float, abs_tol: float) -> float:
    return max(abs_tol, abs(float(ref)) * 0.001)


def row(check, meta_val, ref_val, meta_loc, ref_loc, abs_tol, unit):
    diff = abs(float(meta_val) - float(ref_val))
    t = tol(ref_val, abs_tol)
    loc_ok = (meta_loc is None or ref_loc is None or int(meta_loc) == int(ref_loc))
    ok = diff <= t and loc_ok
    return {"check": check, "meta": meta_val, "reference": ref_val,
            "abs_diff": round(diff, 9), "tolerance": round(t, 9),
            "meta_location": meta_loc, "reference_location": ref_loc,
            "unit": unit, "pass": bool(ok)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--case-root", default=str(ROOT / "caseModel" / "SubFrame" / "out"))
    ap.add_argument("--demo", default="")
    ap.add_argument("--out", default=str(ROOT / "out" / "meta" / "validation"))
    args = ap.parse_args(argv)
    case_root = Path(args.case_root)
    demo = Path(args.demo) if args.demo else sorted((ROOT / "out" / "meta").glob("demo_*"))[-1]
    numeric = json.loads((demo / "numeric_results.json").read_text(encoding="utf-8"))
    summary = json.loads((case_root / "result" / "results_summary.json").read_text(encoding="utf-8"))
    pch = parse_pch_displacements(case_root / "result" / "class5_static.pch")
    rows = []
    # 1) displacements from PCH for 101..107
    cases = numeric.get("cases_displacement") or {}
    ref_disp = {}
    for cid in range(101, 108):
        ref = summary["cases"].get(str(cid), {})
        ref_val = ref.get("max_disp_mm")
        ref_node = ref.get("max_disp_grid")
        ref_disp[cid] = {"pch": pch.get(cid), "summary": {"value": ref_val, "node": ref_node}}
        ckey = str(cid)
        if ckey in cases and cases[ckey].get("max_u") is not None:
            rows.append(row("U max SUBCASE %d META vs PCH" % cid, cases[ckey]["max_u"],
                            pch[cid]["max_value"], cases[ckey]["node"], pch[cid]["node"],
                            0.0001, "mm"))
            rows.append(row("U max SUBCASE %d META vs results_summary" % cid, cases[ckey]["max_u"],
                            ref_val, cases[ckey]["node"], ref_node, 0.0001, "mm"))
        # legend max vs PCH max
        legend = cases.get(ckey, {}).get("legend") or {}
        if legend.get("max") is not None and cid in pch:
            rows.append(row("U legend max SUBCASE %d META vs PCH" % cid, legend["max"],
                            pch[cid]["max_value"], None, pch[cid]["node"], 0.0001, "mm"))
    # 2) stress raw peak from results_summary
    raw = numeric.get("stress_raw") or {}
    ref101 = None
    for cid in ("107", "101"):
        c = summary["cases"].get(cid) or {}
        if c.get("peak_MPa") is not None:
            ref101 = (cid, c["peak_MPa"], c["peak_element"])
            break
    if raw.get("value") is not None and ref101:
        rows.append(row("von Mises raw peak (subcase %s) META vs results_summary" % ref101[0],
                        raw["value"], ref101[1], (raw.get("entity") or {}).get("id"),
                        ref101[2], 0.01, "MPa"))
    # 3) rigid-filtered reference element probe
    probe = numeric.get("stress_filtered_probe") or {}
    for cid in ("107", "101"):
        c = summary["cases"].get(cid) or {}
        rf = c.get("rigid_attachment_filtered") or {}
        if rf.get("peak_MPa") is not None:
            if probe.get("value") is not None and int((probe.get("entity") or {}).get("id")) == int(rf["peak_element"]):
                rows.append(row("von Mises rigid-filtered reference elem %d (subcase %s)" %
                                (rf["peak_element"], cid), probe["value"], rf["peak_MPa"],
                                (probe.get("entity") or {}).get("id"), rf["peak_element"],
                                0.01, "MPa"))
            break
    # 3b) displacement X component & face-resolved shell stresses (PCH direct)
    pch_shell = parse_pch_shell_stresses(case_root / "result" / "class5_static.pch", 107)
    dx = numeric.get("displacement_x_107") or {}
    if dx.get("value") is not None and pch.get(107, {}).get("max_x") is not None:
        rows.append(row("Ux max SUBCASE 107 META vs PCH", dx["value"],
                        pch[107]["max_x"], dx.get("node"), pch[107].get("max_x_node"),
                        0.0001, "mm"))
    if pch_shell["n"]:
        pch_saved = {"n": pch_shell["n"], "top": pch_shell["top"],
                     "bottom": pch_shell["bottom"],
                     "elements_23795": pch_shell["elements"].get(23795),
                     "elements_66402": pch_shell["elements"].get(66402)}
        stop = numeric.get("stress_top") or {}
        if stop.get("value") is not None:
            rows.append(row("von Mises 107 TOP face max META vs PCH", stop["value"],
                            pch_shell["top"]["value"], (stop.get("entity") or {}).get("id"),
                            pch_shell["top"]["element"], 0.01, "MPa"))
        if raw.get("value") is not None and pch_shell["bottom"]["value"] is not None:
            rows.append(row("von Mises 107 BOTTOM face peak META vs PCH", raw["value"],
                            pch_shell["bottom"]["value"], (raw.get("entity") or {}).get("id"),
                            pch_shell["bottom"]["element"], 0.01, "MPa"))
        e23795 = pch_shell["elements"].get(23795) or {}
        probe_top = numeric.get("stress_top_probe_23795") or {}
        if probe_top.get("top") is not None and e23795.get("top") is not None:
            rows.append(row("elem 23795 TOP face META vs PCH", probe_top["top"],
                            e23795["top"], 23795, 23795, 0.01, "MPa"))
        if probe_top.get("bottom") is not None and e23795.get("bottom") is not None:
            rows.append(row("elem 23795 BOTTOM face META vs PCH", probe_top["bottom"],
                            e23795["bottom"], 23795, 23795, 0.01, "MPa"))
        e66402 = pch_shell["elements"].get(66402) or {}
        if probe.get("top") is not None and e66402.get("top") is not None:
            rows.append(row("elem 66402 TOP face META vs PCH", probe["top"],
                            e66402["top"], 66402, 66402, 0.01, "MPa"))
        if probe.get("bottom") is not None and e66402.get("bottom") is not None:
            rows.append(row("elem 66402 BOTTOM face META vs PCH", probe["bottom"],
                            e66402["bottom"], 66402, 66402, 0.01, "MPa"))
    else:
        pch_saved = None
    # 4) modal frequencies
    freqs_csv = {}
    with (case_root / "result" / "modal_frequencies.csv").open(encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            freqs_csv["%s-%s" % (r["sid"], r["mode"])] = float(r["Hz"])
    mf = numeric.get("modal_frequencies") or {}
    for key, label in (("108-7", "SUBCASE 108 mode 7"), ("109-1", "SUBCASE 109 mode 1")):
        if key in mf and key in freqs_csv:
            rows.append(row("%s frequency META vs modal_frequencies.csv" % label,
                            mf[key], freqs_csv[key], None, None, 0.001, "Hz"))
    # modal calibration vs results_summary modal if present
    modal_sum = summary.get("modal") or summary.get("modal_cases") or {}
    # write outputs
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {"demo": str(demo), "case_root": str(case_root), "rows": rows,
               "pch_displacements": {str(k): v for k, v in sorted(pch.items())},
               "reference_displacement": {str(k): v for k, v in ref_disp.items()},
               "pch_shell_stress_107": pch_saved,
               "all_passed": all(r["pass"] for r in rows)}
    stamp = demo.name
    (out_dir / ("crosscheck_%s.json" % stamp)).write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    lines = ["| Check | META | Reference | abs diff | tolerance | location | result |",
             "| --- | ---: | ---: | ---: | ---: | --- | --- |"]
    for r in rows:
        loc = ("%s vs %s" % (r["meta_location"], r["reference_location"])
               if r["meta_location"] is not None and r["reference_location"] is not None else "-")
        lines.append("| %s | %.6f | %.6f | %.6g | %.6g | %s | %s |" % (
            r["check"], r["meta"], r["reference"], r["abs_diff"], r["tolerance"], loc,
            "PASS" if r["pass"] else "FAIL"))
    md = "\n".join(lines) + "\n"
    (out_dir / ("crosscheck_%s.md" % stamp)).write_text(md, encoding="utf-8")
    print(md)
    print("all_passed:", payload["all_passed"])
    return 0 if payload["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
