"""Offline full-mesh integration test using an existing Class 5 SOL101 deck.

An explicitly artificial density mask exercises G2-to-G3 mapping. No solver
is launched and no topology or final stiffness result is asserted.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE.parent / "scripts"))
from build_patch import cross, norm, patch_components, run, sub, surface
from patch_deck import base_model, overlay_model, read_bulk, SHELLS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, default=REPO / "showcase/class5/work/torsion_final.fem")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    base = args.base.resolve(strict=True)
    overlay = out / "overlay.fem"
    conf = {"model":str(base),"out":str(overlay),"units":"mm-tonne","moment_Nm":760.0,
            "target_subcase":1,"mode":"quick","overlay_thickness":0.8,"mindim":20,
            "selection":"pids","pids":[11],"budget":{"mode":"volume","volume_fraction":0.1},
            "first_overlay_pid":9001}
    overlay_config = out / "overlay_config.json"
    overlay_config.write_text(json.dumps(conf, indent=2), encoding="utf-8")
    builder = REPO / "skills/biw-overlay-topology/scripts/build_overlay.py"
    subprocess.run([sys.executable,"-B",str(builder),str(overlay_config)],check=True,cwd=REPO)
    summary_path = out / "overlay_summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    designs,mids,digest,case,_ = overlay_model(overlay,summary)
    matches,coords,_,_,_,_,_ = base_model(base,designs,mids,digest,case)
    # Pick a small nearly planar demonstration area on the real PID 11 shell mesh.
    chosen = set()
    for eid, (_,_,_,nodes) in matches.items():
        pts = [coords[n] for n in nodes]
        x,y,z = (sum(p[k] for p in pts)/len(pts) for k in range(3))
        if -80<x<80 and -465<y<-385 and -108<z<-85:
            _,normal = surface(pts)
            if abs(normal[2]) < 0.2:
                chosen.add(eid)
    if not chosen:
        raise ValueError("Class 5 fixture region empty; check model revision")
    primary = max(patch_components(chosen,matches), key=lambda c:len(c[0]))[0]
    fixture = out / "synthetic_density.dens"
    fixture.write_text(f"iter 0 {len(designs)}\n"+"".join(f"{eid} {0.9 if eid in primary else 0.1:.6f}\n" for eid in sorted(designs)),encoding="ascii")
    cfg = {"units":"mm-tonne","base_deck":str(base),"overlay_deck":str(overlay),
           "overlay_summary":str(summary_path),"density_file":str(fixture),"iteration":0,"threshold":0.7,
           "budget_kg":0.5,"parents":{"11":{"material_mid":1,"side":1,"thickness_mm":0.8,"gap_mm":0.0}}}
    (out/"preview_config.json").write_text(json.dumps(cfg,indent=2),encoding="utf-8")
    preview = run(cfg,out/"preview","preview")
    with (out/"preview/joint_sites.csv").open(encoding="utf-8") as f:
        candidates = [r for r in csv.DictReader(f) if r["blocked_by_existing_constraint"]=="False" and r["boundary_node"]=="False"]
    if len(candidates)<3:
        raise ValueError("Fixture has fewer than 3 unblocked interior sites")
    def point(row):
        return tuple(float(row[f"patch_{k}"]) for k in "xyz")
    a = min(candidates,key=lambda r:int(r["base_grid"]))
    b = max(candidates,key=lambda r:math.dist(point(a), point(r)))
    ab = sub(point(b),point(a))
    c = max(candidates,key=lambda r:norm(cross(ab,sub(point(r),point(a)))))
    ids = [int(r["base_grid"]) for r in (a,b,c)]
    cfg["joint_model"] = {"type":"rigid_points","assumption":"Class 5 offline integration fixture; not real weld placement",
                         "min_spacing_mm":5.0,"edge_clearance_mm":1.0,
                         "sites_by_component":{preview["components"][0]["key"]:ids}}
    (out/"rigid_config.json").write_text(json.dumps(cfg,indent=2),encoding="utf-8")
    rigid = run(cfg,out/"rigid","build")
    r1 = out/"rigid/torsion_R1_rigid.fem"
    original = base.read_bytes()
    rebuilt = r1.read_bytes()
    end = original.rindex(b"ENDDATA")
    if rebuilt[:end] != original[:end] or not rebuilt.endswith(original[end:]):
        raise ValueError("R1 did not preserve the original deck bytes")
    old_cards = list(read_bulk(base, []))
    r1_cards = list(read_bulk(r1, []))
    if r1_cards[:len(old_cards)] != old_cards:
        raise ValueError("R1 changed an original card")
    old_grids = {int(f[0]) for tag,f in old_cards if tag == "GRID"}
    added = r1_cards[len(old_cards):]
    new_grids = [int(f[0]) for tag,f in added if tag == "GRID"]
    if len(set(new_grids)) != len(new_grids) or set(new_grids) & old_grids:
        raise ValueError("R1 new GRID identifiers collide")
    new_grid_set = set(new_grids)
    for tag,fields in added:
        if tag in SHELLS and not set(map(int,fields[2:2+SHELLS[tag]])) <= new_grid_set:
            raise ValueError("R1 patch shell refers to a base or missing grid")
        if tag == "RBE2" and (int(fields[1]) not in old_grids or int(fields[3]) not in new_grid_set):
            raise ValueError("R1 rigid point grid reference mismatch")
    summary = {"status":"PASS_OFFLINE_INTEGRATION","density_basis":"synthetic mask on real Class5 mesh; no topology solve",
               "g0_case":case,"overlay_elements":len(designs),"retained_shells":rigid["elements_retained"],
               "patch_mass_kg":rigid["plate_mass_kg"],"patch_components":len(rigid["components"]),
               "research_joints":ids,"new_grids":len(new_grids),"base_byte_readback_match":True,
               "added_grid_and_joint_references_verified":True,"solver_launched":False,"r1_deck":str(r1)}
    (out/"validation_summary.json").write_text(json.dumps(summary,indent=2),encoding="utf-8")
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
