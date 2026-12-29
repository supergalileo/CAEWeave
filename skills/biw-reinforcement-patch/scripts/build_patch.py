"""Create offset reinforcement shell patches from a frozen G0/G2 pair.

Preview exports independent shells and a joint-site inventory. Build supports
reviewed discrete RBE2 sites or explicitly calibrated PBUSH/CBUSH joints.
Neither mode starts a solver or CAE session.
"""
from __future__ import annotations

import argparse
from collections import defaultdict, deque
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

from patch_deck import base_model, field, number, overlay_model, read_density


def sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def cross(a, b):
    return (a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0])


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def norm(v):
    return math.sqrt(dot(v, v))


def unit(v):
    length = norm(v)
    if length <= 1e-10:
        raise ValueError("Degenerate element or cancelling surface normal")
    return tuple(x/length for x in v)


def surface(points):
    triangles = [cross(sub(points[1], points[0]), sub(points[2], points[0]))]
    if len(points) == 4:
        triangles.append(cross(sub(points[2], points[0]), sub(points[3], points[0])))
    normals = [unit(n) for n in triangles]
    if len(normals) == 2 and dot(*normals) <= 0:
        raise ValueError("Folded or inverted quadrilateral")
    area = sum(norm(n)/2 for n in triangles)
    normal = unit(tuple(sum(n[k] for n in triangles) for k in range(3)))
    return area, normal


def patch_components(chosen, matches):
    """Edge-connected components per original PID, with consistent winding."""
    edges = defaultdict(list)
    neighbors = defaultdict(list)
    for eid in chosen:
        _, pid, _, nodes = matches[eid]
        for a, b in zip(nodes, nodes[1:] + nodes[:1]):
            edges[(pid, min(a,b), max(a,b))].append((eid, a, b))
    boundary = defaultdict(list)
    for (pid, _, _), uses in edges.items():
        if len(uses) > 2:
            raise ValueError(f"Non-manifold patch edge on PID {pid}")
        if len(uses) == 1:
            eid, a, b = uses[0]
            boundary[eid].append((a,b))
        else:
            (e1,a,b), (e2,c,d) = uses
            if (a,b) != (d,c):
                raise ValueError(f"Inconsistent shell normal winding on PID {pid}: {e1}/{e2}")
            neighbors[e1].append(e2)
            neighbors[e2].append(e1)
    seen = set()
    for start in sorted(chosen):
        if start in seen:
            continue
        stack, group = deque([start]), []
        seen.add(start)
        while stack:
            eid = stack.popleft()
            group.append(eid)
            for adj in neighbors[eid]:
                if adj not in seen:
                    seen.add(adj)
                    stack.append(adj)
        group.sort()
        yield group, [edge for e in group for edge in boundary[e]]


def offset_component(group, matches, coords, distance, limit_deg):
    areas, directions, incident = {}, {}, defaultdict(list)
    for e in group:
        nodes = matches[e][3]
        area, normal = surface([coords[n] for n in nodes])
        areas[e], directions[e] = area, normal
        for n in nodes:
            incident[n].append(e)
    positions = {}
    cosine_limit = math.cos(math.radians(limit_deg))
    for n, elements in incident.items():
        normal = unit(tuple(sum(areas[e]*directions[e][k] for e in elements) for k in range(3)))
        if any(dot(normal, directions[e]) < cosine_limit for e in elements):
            raise ValueError(f"Sharp crease or cancelling normals at base GRID {n}; split/review patch")
        positions[n] = tuple(coords[n][k] + distance*normal[k] for k in range(3))
    new_area, min_ratio, max_ratio = 0.0, math.inf, 0.0
    for e in group:
        area, normal = surface([positions[n] for n in matches[e][3]])
        ratio = area/areas[e]
        if dot(normal, directions[e]) <= 0 or ratio < 0.25 or ratio > 4.0:
            raise ValueError(f"Offset inverts or severely distorts overlay shell {e}")
        min_ratio, max_ratio = min(min_ratio, ratio), max(max_ratio, ratio)
        new_area += area
    return positions, sum(areas.values()), new_area, [min_ratio,max_ratio]


def segment_distance(p, a, b):
    v, w = sub(b,a), sub(p,a)
    length2 = dot(v,v)
    f = min(1.0, max(0.0, dot(w,v)/length2)) if length2 else 0.0
    return norm(tuple(w[i]-f*v[i] for i in range(3)))


def check_sites(sites, positions, edge_segments, blocked, joint):
    if len(sites) < 3 or len(sites) != len(set(sites)):
        raise ValueError("Each retained patch needs at least three distinct reviewed joint sites")
    if set(sites) - positions.keys() or set(sites) & blocked:
        raise ValueError("A joint site is outside the patch or participates in an original rigid/SPC/MPC card")
    if len(sites) == len(positions):
        raise ValueError("All-node rigid tying is not a discrete reinforcement connection")
    site_pts = [positions[n] for n in sites]
    min_spacing = min(math.dist(a,b) for i,a in enumerate(site_pts) for b in site_pts[i+1:])
    if min_spacing < float(joint["min_spacing_mm"]):
        raise ValueError("Joint site spacing is below the reviewed minimum")
    a = site_pts[0]
    b = max(site_pts[1:], key=lambda p: math.dist(a,p))
    span = sub(b,a)
    if max(norm(cross(span, sub(p,a)))/norm(span) for p in site_pts) < 1e-5*norm(span):
        raise ValueError("Joint sites are collinear")
    clearance = None
    if edge_segments:
        clearance = min(segment_distance(positions[n], positions[u], positions[v])
                        for n in sites for u,v in edge_segments)
        if clearance < float(joint["edge_clearance_mm"]):
            raise ValueError("Joint is too close to the reviewed patch perimeter")
    reach = max(min(math.dist(p,q) for q in site_pts) for p in positions.values())
    if joint.get("max_reach_mm") is not None and reach > float(joint["max_reach_mm"]):
        raise ValueError("Patch has a region beyond the reviewed joint coverage distance")
    return {"min_site_spacing_mm": min_spacing, "min_boundary_clearance_mm": clearance,
            "max_nearest_site_distance_mm": reach}


def joint_cards(joint, approved_nodes, coords, positions, grid_map, allocate):
    if joint["type"] == "rigid_points":
        return [f"RBE2,{allocate()},{n},123456,{grid_map[n]}" for n in approved_nodes]
    stiffness = [float(k) for k in joint["stiffness"]]
    pid = allocate()
    cards = [f"PBUSH,{pid},K,"+",".join(real(k) for k in stiffness)]
    for n in approved_nodes:
        axis = unit(sub(positions[n], coords[n]))
        # G0 fixes roll; use a stable perpendicular vector. Equal in-plane
        # and rocking K values make engineering response roll-independent.
        basis = min(((1,0,0),(0,1,0),(0,0,1)), key=lambda v: abs(dot(axis,v)))
        tangent = unit(cross(axis,basis))
        xyz = tuple(coords[n][i]+2.0*tangent[i] for i in range(3))
        g0 = allocate()
        cards.append(f"GRID,{g0},0,"+",".join(real(v) for v in xyz))
        cards.append(f"CBUSH,{allocate()},{pid},{n},{grid_map[n]},{g0}")
    return cards


def real(v):
    s = f"{v:.10g}"
    return s if "." in s or "e" in s.lower() else s + ".0"


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(1024*1024), b""):
            digest.update(data)
    return digest.hexdigest()


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"Empty generated table: {path.name}")
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def write_full_deck(base, output, lines, source_hash):
    digest = hashlib.sha256()
    inserted = False
    with base.open("rb") as original, output.open("xb") as result:
        for raw in original:
            digest.update(raw)
            if raw.strip().upper() == b"ENDDATA":
                if inserted:
                    raise ValueError("Multiple ENDDATA cards")
                result.write(b"$ ---- G3 independent shell patch and explicit point joints ----\n")
                result.write(("\n".join(lines)+"\n").encode("ascii"))
                inserted = True
            result.write(raw)
    if not inserted or digest.hexdigest() != source_hash:
        output.unlink()
        raise ValueError("Base deck changed or missing ENDDATA; R1 deck withheld")


def run(cfg, out, mode, components=None):
    threshold = float(cfg["threshold"])
    budget = float(cfg["budget_kg"])
    iteration = int(cfg["iteration"])
    min_cells = int(cfg.get("min_component_elements", 1))
    normal_limit = float(cfg.get("max_normal_deviation_deg", 60))
    if not (0 < threshold <= 1 and 0 < budget < math.inf and iteration >= 0 and min_cells >= 1 and 0 < normal_limit < 90):
        raise ValueError("Invalid threshold, budget, iteration, minimum component size or normal limit")
    if cfg.get("units") != "mm-tonne":
        raise ValueError("G3 requires mm-N-tonne units")
    inputs = {k: Path(cfg[k]).resolve(strict=True) for k in ("base_deck", "overlay_deck", "overlay_summary", "density_file")}
    if len(set(inputs.values())) != len(inputs):
        raise ValueError("Source inputs must be distinct files")
    source_hashes = {k: sha256(p) for k,p in inputs.items()}
    summary = json.loads(inputs["overlay_summary"].read_text(encoding="utf-8"))
    if summary.get("units") != "mm-tonne":
        raise ValueError("Overlay summary units differ")
    designs, mids, digest, case, hi = overlay_model(inputs["overlay_deck"], summary)
    density = read_density(inputs["density_file"], designs.keys(), iteration)
    matches, coords, props, materials, blocked, ranges, maxid = base_model(
        inputs["base_deck"], designs, mids, digest, case)
    chosen = {e for e,d in density.items() if d >= threshold}
    if not chosen:
        raise ValueError("Threshold selects no design elements")
    specs = {int(pid): value for pid,value in cfg["parents"].items()}
    groups = list(patch_components(chosen, matches))
    # Optional explicit component selection: keep only named edge-connected
    # patch components (keys as listed by a prior preview in report.json).
    # Preview explores all components; build then has to name the chosen ones.
    requested = list(components) if components else list(cfg.get("components") or [])
    if isinstance(cfg.get("components"), str) and not components:
        raise ValueError("components must be a list of component keys")
    requested = list(dict.fromkeys(str(k) for k in requested))
    tagged = []
    for group, perimeter in groups:
        parent = matches[group[0]][1]
        tagged.append((f"{parent}:{min(matches[e][0] for e in group)}", group, perimeter))
    available = [key for key, _, _ in tagged]
    if requested:
        unknown = [k for k in requested if k not in set(available)]
        if unknown:
            raise ValueError(f"Unknown component key(s) {unknown}; available: {sorted(available)}")
        selected = set(requested)
        too_small = [k for k, grp, _ in tagged if k in selected and len(grp) < min_cells]
        if too_small:
            raise ValueError(f"Selected component(s) {sorted(too_small)} smaller than min_component_elements={min_cells}")
        tagged = [row for row in tagged if row[0] in selected]
    joint = cfg.get("joint_model") or {}
    if mode == "build":
        if joint.get("type") not in ("rigid_points", "calibrated_cbush") or not joint.get("assumption") or ranges:
            raise ValueError("Build requires reviewed point joints, engineering assumption and direct constraints")
        if joint["type"] == "calibrated_cbush":
            k = [float(x) for x in joint["stiffness"]]
            if len(k) != 6 or not all(math.isfinite(v) and v >= 0 for v in k) or min(k[:3]) <= 0:
                raise ValueError("CBUSH requires six finite stiffnesses, positive translational values and nonnegative rotations")
            if not math.isclose(k[1],k[2],rel_tol=1e-9) or not math.isclose(k[4],k[5],rel_tol=1e-9):
                raise ValueError("Anisotropic joint roll requires an explicit physical orientation; this mode uses equal K2/K3 and K5/K6")
            if not joint.get("calibration_source"):
                raise ValueError("Calibrated CBUSH requires the stiffness source and connection process")
        for key in ("min_spacing_mm", "edge_clearance_mm"):
            if not math.isfinite(float(joint[key])) or float(joint[key]) < 0:
                raise ValueError(f"Invalid joint criterion: {key}")
        if joint.get("max_reach_mm") is not None and not (0 < float(joint["max_reach_mm"]) < math.inf):
            raise ValueError("max_reach_mm must be finite and positive")
    approved = joint.get("sites_by_component", {}) if mode == "build" else {}
    next_id = max(maxid, hi)+1
    def allocate():
        nonlocal next_id
        result = next_id
        next_id += 1
        if result > 99_999_999:
            raise ValueError("New ID exceeds eight-digit range")
        return result
    lines, maps, sites, component_results, discarded = [], [], [], [], []
    used_components = set()
    total_mass = 0.0
    for key, group, perimeter in tagged:
        parent = matches[group[0]][1]
        if len(group) < min_cells:
            discarded.append({"component": key,"elements": len(group)})
            continue
        if parent not in specs:
            raise ValueError(f"Specify patch material, thickness, side and gap for parent PID {parent}")
        spec = specs[parent]
        side, t, gap = int(spec["side"]), float(spec["thickness_mm"]), float(spec["gap_mm"])
        mid = int(spec["material_mid"])
        if side not in (-1,1) or not (0 < t < math.inf and 0 <= gap < math.inf) or mid not in materials:
            raise ValueError(f"Invalid parent PID {parent} configuration")
        rho = number(field(materials[mid], 4))
        if not 1e-11 <= rho <= 1e-6 or number(field(materials[mid], 1)) <= 0:
            raise ValueError(f"Material {mid} needs positive E and mass density in t/mm^3")
        base_t = number(props[parent][2])
        if base_t <= 0:
            raise ValueError(f"Nonpositive base thickness on PID {parent}")
        distance = side*(0.5*(base_t+t)+gap)
        positions, base_area, patch_area, ratio = offset_component(group, matches, coords, distance, normal_limit)
        mass = patch_area*t*rho*1000.0
        total_mass += mass
        patch_pid = allocate()
        lines.append(f"PSHELL,{patch_pid},{mid},{real(t)},{mid},,{mid}")
        grid_map = {}
        for old, xyz in sorted(positions.items()):
            new = allocate()
            grid_map[old] = new
            lines.append(f"GRID,{new},0,"+",".join(real(v) for v in xyz))
        for e in group:
            base_eid, _, kind, ns = matches[e]
            new = allocate()
            lines.append(f"{kind},{new},{patch_pid},"+",".join(str(grid_map[n]) for n in ns))
            maps.append({"component":key,"overlay_eid":e,"base_eid":base_eid,"parent_pid":parent,
                         "patch_eid":new,"patch_pid":patch_pid,"density":density[e]})
        perimeter_nodes = {n for pair in perimeter for n in pair}
        approved_nodes = [int(n) for n in approved.get(key, [])]
        connection_check = {}
        if mode == "build":
            connection_check = check_sites(approved_nodes, positions, perimeter, blocked, joint)
            used_components.add(key)
            lines.extend(joint_cards(joint, approved_nodes, coords, positions, grid_map, allocate))
        for n, xyz in sorted(positions.items()):
            sites.append({"component":key,"parent_pid":parent,"base_grid":n,"patch_grid":grid_map[n],
                          "base_x":coords[n][0],"base_y":coords[n][1],"base_z":coords[n][2],
                          "patch_x":xyz[0],"patch_y":xyz[1],"patch_z":xyz[2],
                          "boundary_node":n in perimeter_nodes,"blocked_by_existing_constraint":n in blocked,
                          "approved_rigid_point":n in approved_nodes})
        component_results.append({"key":key,"parent_pid":parent,"patch_pid":patch_pid,"material_mid":mid,
            "base_thickness_mm":base_t,"patch_thickness_mm":t,"signed_offset_mm":distance,
            "area_base_mm2":base_area,"area_patch_mm2":patch_area,"offset_area_ratio_range":ratio,
            "mass_kg":mass,"elements":len(group),"nodes":len(positions),"boundary_edges":len(perimeter),
            "joint_count":len(approved_nodes),"joint_checks":connection_check})
    if not component_results:
        raise ValueError("No patch survives the minimum component size")
    if mode == "build" and used_components != set(approved):
        raise ValueError("Approved joint list contains a missing or discarded component")
    if mode == "build" and total_mass > budget + 1e-9:
        raise ValueError(f"Offset full-thickness plate mass {total_mass:.6g} kg exceeds budget {budget:.6g} kg")
    if any(sha256(path) != source_hashes[k] for k,path in inputs.items()):
        raise ValueError("Input changed during inspection; use frozen G0/G2/density files")
    out.mkdir(parents=True, exist_ok=False)
    patch = out / "patch_cards.inc"
    patch.write_text("$ G3 independent patch; no production joint claim\n"+"\n".join(lines)+"\n", encoding="ascii")
    write_csv(out / "element_map.csv", maps)
    write_csv(out / "joint_sites.csv", sites)
    if mode == "build":
        suffix = "rigid" if joint["type"] == "rigid_points" else "cbush"
        write_full_deck(inputs["base_deck"], out / f"torsion_R1_{suffix}.fem", lines, source_hashes["base_deck"])
    status = "GEOMETRY_PREVIEW" if mode == "preview" else (
        "RIGID_RESEARCH_DECK_UNSOLVED" if joint["type"] == "rigid_points" else "CALIBRATED_JOINT_DECK_UNSOLVED")
    report = {"status":status,
        "input_sha256":source_hashes,"inputs":{k:str(v) for k,v in inputs.items()},"case":case,
        "density_iteration":iteration,"threshold":threshold,"elements_selected":len(chosen),
        "elements_retained":len(maps),"discarded_components":discarded,"components":component_results,
        "component_selection":{"requested":requested,"available":sorted(available),"selected":[k for k,_,_ in tagged]},
        "joint_type":joint.get("type") if mode == "build" else None,
        "joint_assumption":joint.get("assumption") if mode == "build" else None,
        "joint_calibration_source":joint.get("calibration_source") if mode == "build" else None,
        "joint_stiffness":joint.get("stiffness") if mode == "build" and joint["type"] == "calibrated_cbush" else None,
        "joint_mass_kg":None,"plate_mass_kg":total_mass,"budget_kg":budget,"plate_mass_within_budget":total_mass <= budget,
        "remaining_validation":["surface side and fit / interference", "physical joint process and calibration",
                                "mesh and connection QC", "datacheck and independent SOL101", "solver total mass and K"],
        "candidate_constraint_scan_limited":sorted(ranges),"outputs":{p.name:sha256(p) for p in out.iterdir()}}
    (out / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="fresh output directory")
    parser.add_argument("--mode", choices=("preview", "build"), default="preview")
    parser.add_argument("--component", action="append", default=None, metavar="KEY",
                        help="restrict to an edge-connected patch component key (e.g. 7:211199); repeatable, overrides config components")
    args = parser.parse_args(argv)
    try:
        settings = json.loads(args.config.read_text(encoding="utf-8-sig"))
        report = run(settings, args.out.resolve(), args.mode, components=args.component)
    except (ValueError, OSError, KeyError, TypeError, IndexError) as exc:
        print(f"G3 rejected: {exc}", file=sys.stderr)
        return 1
    print(f"{report['status']}: {report['elements_retained']} shells, "
          f"{len(report['components'])} patches, {report['plate_mass_kg']:.6f} kg")
    return 0


if __name__ == "__main__":
    sys.exit(main())
