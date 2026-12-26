# -*- coding: utf-8 -*-
"""ANSA bolt connection builder — 2 RBE2 + 1 CBAR(PBARL ROD) per bolt.

Runs INSIDE the ANSA process. Drive it through the ansa MCP server:

    exec(open(r"<skill>/scripts/bolt_connection.py", encoding="utf-8").read(), globals())
    RESULT = run(PARAMS)

Two stages, because `base.Open()` on a CATPart REPLACES the model:

    PARAMS["stage"] = "extract"   # walk bolt CATParts, cache axes -> bolt_geo.json
    PARAMS["stage"] = "build"     # current model must already be the structure
    PARAMS["stage"] = "all"       # extract, then re-load structure, then build

PARAMS keys
-----------
stage        : "extract" | "build" | "all"
bolts        : list of CATPart paths (or a directory — all *.CATPart inside)
structure    : path to the structure .nas / .ansa  (needed by "all", optional otherwise)
work_dir     : scratch dir for json/nas exchange files
grab_grow    : node grab radius = hole_radius + this      (default 5.0)
on_axis_tol  : a hole belongs to a bolt if its centre is within this of the axis (default 3.0)
layer_gap    : axial gap that starts a new plate layer (default 3.0)
merge_gap    : adjacent layers closer than this merge into one RBE2 (default 4.0)
single_side  : part-number prefixes treated as single-plate (one RBE2, no beam)
export_nas   : optional NASTRAN output path
save_ansa    : optional .ansa output path
report       : optional json path for the summary

Returns a dict: {"bolts": n, "rbe2": n, "cbar": n, "sides": [...], "warnings": [...]}
"""

import json
import math
import os

from ansa import base, constants, connections

DECK = constants.NASTRAN


# --------------------------------------------------------------------------- #
# geometry helpers
# --------------------------------------------------------------------------- #
def _unit(p0, p1):
    v = [p1[i] - p0[i] for i in range(3)]
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v], n


def _frame(v):
    """Two unit vectors orthogonal to v, for angular coverage checks."""
    ref = [1.0, 0.0, 0.0] if abs(v[0]) < 0.85 else [0.0, 0.0, 1.0]
    e1 = [v[1] * ref[2] - v[2] * ref[1],
          v[2] * ref[0] - v[0] * ref[2],
          v[0] * ref[1] - v[1] * ref[0]]
    n = math.sqrt(sum(x * x for x in e1))
    e1 = [x / n for x in e1]
    e2 = [v[1] * e1[2] - v[2] * e1[1],
          v[2] * e1[0] - v[0] * e1[2],
          v[0] * e1[1] - v[1] * e1[0]]
    return e1, e2


def _gap_deg(centre, v, ids, pos):
    """Largest angular hole in the ring. <= 45 deg means the ring is complete
    for a 5 mm mesh; > 70 deg means nodes were missed."""
    if len(ids) < 2:
        return 360.0
    e1, e2 = _frame(v)
    ang = []
    for nid in ids:
        d = [pos[nid][k] - centre[k] for k in range(3)]
        ang.append(math.degrees(math.atan2(
            sum(d[k] * e2[k] for k in range(3)),
            sum(d[k] * e1[k] for k in range(3)))) % 360.0)
    ang.sort()
    gaps = [ang[i + 1] - ang[i] for i in range(len(ang) - 1)]
    gaps.append(360.0 - ang[-1] + ang[0])
    return max(gaps)


def _node_positions():
    return {n._id: tuple(n.position)
            for n in base.CollectEntities(DECK, None, "GRID")}


def _grab(centre, radius, v, p0, s_lo, s_hi, pos):
    """Nodes within `radius` of the axis through `centre`, axially inside
    [s_lo, s_hi] measured from the bolt origin p0."""
    out = []
    for nid, (x, y, z) in pos.items():
        w = [x - p0[0], y - p0[1], z - p0[2]]
        s = sum(w[k] * v[k] for k in range(3))
        if s < s_lo or s > s_hi:
            continue
        wc = [x - centre[0], y - centre[1], z - centre[2]]
        sc = sum(wc[k] * v[k] for k in range(3))
        rr = [wc[k] - sc * v[k] for k in range(3)]
        rho = math.sqrt(sum(t * t for t in rr))
        if rho <= radius:
            out.append(nid)
    return out


# --------------------------------------------------------------------------- #
# stage 1 — bolt axes from the solid geometry
# --------------------------------------------------------------------------- #
BOLT_EXT = (".catpart", ".stp", ".step", ".igs", ".iges", ".x_t", ".x_b", ".jt")


def _bolt_files(bolts):
    """Expand the input: a directory contributes every CAD file in it.

    This used to accept only `.catpart` from a directory, so a folder of STEP
    bolts produced an empty list and stage 1 answered `bolts: 0` without an
    error - the build then ran on a model with no bolt axes and looked like a
    geometry problem. A path that does not exist is reported too, instead of
    being handed to base.Open.
    """
    # A directory string is a single path, not an iterable of characters.
    if isinstance(bolts, (str, os.PathLike)):
        bolts = [bolts]
    files, missing = [], []
    for b in bolts:
        b = os.fspath(b)
        if os.path.isdir(b):
            files += [os.path.join(b, f) for f in sorted(os.listdir(b))
                      if f.lower().endswith(BOLT_EXT) and os.path.isfile(os.path.join(b, f))]
        elif os.path.isfile(b):
            files.append(b)
        else:
            missing.append(b)
    if missing:
        print("WARNING: %d bolt path(s) not found: %s" % (len(missing), missing[:5]))
    return files


def extract_axes(PARAMS):
    """Walk every bolt CATPart, take the longest tube-centre-line as the shank
    axis, and its diameter as the bolt diameter. Writes bolt_geo.json."""
    work = PARAMS["work_dir"]
    os.makedirs(work, exist_ok=True)
    out = []
    skipped = []
    files = _bolt_files(PARAMS["bolts"])
    if not files:
        raise RuntimeError("MCP_PRECONDITION: no bolt CAD files found")
    for f in files:
        base.Open(f)                                    # replaces the model
        faces = base.CollectEntities(DECK, None, "FACE")
        if not faces:
            skipped.append({"file": os.path.basename(f), "why": "no faces imported"})
            continue
        crv = base.CreateCurvesAtTubesCenterLine(faces)
        best = None
        for c, info in (crv or {}).items():
            try:
                L = base.GetCurveLength(c)
            except Exception:
                L = 0.0
            if best is None or L > best[0]:
                best = (L, c, info)
        if not best:
            # A solid nut with no through hole answers here: it is not a bolt
            # axis, and silently dropping it hides a real input problem.
            skipped.append({"file": os.path.basename(f), "why": "no tube axis"})
            continue
        L, c, info = best
        p0 = base.EvaluateCurvePoint(c, 0.0)
        p1 = base.EvaluateCurvePoint(c, 1.0)
        out.append({"file": os.path.basename(f),
                    "L": round(L, 2),
                    "d": round(info.get("diameter", 0.0), 2),
                    "p0": [round(x, 3) for x in p0],
                    "p1": [round(x, 3) for x in p1]})
    path = os.path.join(work, "bolt_geo.json")
    with open(path, "w") as fh:
        json.dump(out, fh, indent=1)
    skipped_path = os.path.join(work, "bolt_skipped.json")
    if skipped:
        print("WARNING: %d file(s) produced no axis: %s"
              % (len(skipped), [s["file"] for s in skipped[:5]]))
    if skipped or os.path.isfile(skipped_path):
        with open(skipped_path, "w") as fh:
            json.dump(skipped, fh, indent=1)
    if not out:
        raise RuntimeError("MCP_VERIFY_FAILED: no usable bolt axis; see bolt_skipped.json")
    return {"stage": "extract", "bolts": len(out), "skipped": len(skipped), "path": path}


# --------------------------------------------------------------------------- #
# stage 2 — build the connections on the current (structure) model
# --------------------------------------------------------------------------- #
def _scan_holes():
    """One-shot hole survey. Creates Bolt_Type entities, reads them, deletes
    them again — nothing is left behind."""
    parts = base.CollectEntities(DECK, None, "ANSAPART")
    connections.DefineConnectionHoles(
        parts, create="Bolt_Type", output_mode="properties",
        parts_proximity_for_connection_merging=0.0, maximum_length=0.0,
        exclude_single_part_connections=False, match_hole_params="any",
        search_holes=True, use_hole_shape=True, use_hole_proximity=True,
        hole_proximity_distance=100.0, hole_proximity_angle=10.0,
        hole_minimum_diameter=3.0, hole_maximum_diameter=25.0,
        tube_minimum_diameter=0.0, tube_maximum_diameter=0.0,
        search_tubes=False, tubes_feature_line_angle_limit=30.0)
    bl = base.CollectEntities(DECK, None, "Bolt_Type")
    holes = [{"pos": [round(x, 3) for x in b.position],
              "D": round(b.get_entity_values(DECK, ["D"])["D"], 2)} for b in bl]
    for b in bl:
        base.DeleteEntity(b)
    _attach_washers(holes)
    return holes


def _attach_washers(holes):
    """Give every hole the node ids of its washer shells, when the mesh has any.

    A washer ring is part of the meshed plate around the hole: the RBE2 has to
    hold the washer nodes (the load path of a bolted joint); the old radius rule
    (D/2 + grab_grow) fell back to grabbing the hole edge only.  Runs only
    inside ANSA; a missing/muted `mesh.IsolateWashers` leaves holes untouched so
    the radius fallback still works.
    """
    try:
        from ansa import mesh as mesh_api
        shells = base.CollectEntities(DECK, None, "SHELL")
        washers = mesh_api.IsolateWashers(shells, False) or []
    except Exception as exc:  # noqa: BLE001
        return 0
    if not washers:
        return 0
    n_assigned = 0
    for w in washers:
        try:
            nodes = base.CollectEntities(DECK, w, "GRID") or []
            nid = [n._id for n in nodes]
            if len(nid) < 2:
                vals = w.get_entity_values(DECK, ["G1", "G2", "G3", "G4"]) or {}
                nid = [vals[k]._id if hasattr(vals[k], "_id") else vals[k]
                       for k in ("G1", "G2", "G3", "G4") if k in vals]
        except Exception:  # noqa: BLE001
            continue
        if not nid:
            continue
        try:
            wpos = base.GetEntityPosition(w) if hasattr(base, "GetEntityPosition") else None
        except Exception:  # noqa: BLE001
            wpos = None
        if wpos is None:
            pts = [n.position for n in nodes] if nodes else []
            if not pts:
                continue
            wpos = [sum(p[k] for p in pts) / len(pts) for k in range(3)]
        best, bd = None, 1e18
        for h in holes:
            d2 = sum((h["pos"][k] - wpos[k]) ** 2 for k in range(3))
            if d2 < bd:
                best, bd = h, d2
        if best is None:
            continue
        lim = best["D"] / 2.0 + 12.0
        if bd ** 0.5 > lim:
            continue
        cur = best.setdefault("washer_nodes", set())
        cur.update(int(i) for i in nid)
        n_assigned += 1
    return len(washers)


def _mesh_adjacency():
    """node id -> set of neighbour node ids through SHELL elements.

    Built once; the first layer of elements around a hole is boundary nodes
    plus their one-ring neighbours (no reliance on washer recognition).
    """
    adj = {}
    try:
        shells = base.CollectEntities(DECK, None, "SHELL")
    except Exception:  # noqa: BLE001
        return adj
    for sh in shells or []:
        try:
            vals = sh.get_entity_values(DECK, ["G1", "G2", "G3", "G4"]) or {}
        except Exception:  # noqa: BLE001
            continue
        ns = []
        for k in ("G1", "G2", "G3", "G4"):
            v = vals.get(k)
            if v is None:
                continue
            nid = v._id if hasattr(v, "_id") else (v if isinstance(v, int) else None)
            if nid is not None:
                ns.append(int(nid))
        for a in ns:
            adj.setdefault(a, set()).update(b for b in ns if b != a)
    return adj


def _first_layer_nodes(centre, s_centre, d_hole, v, pos, adj, s_lo, s_hi):
    """Boundary nodes of the hole + one ring of neighbours = first element layer."""
    tol = max(0.8, 0.18 * d_hole)
    boundary = set()
    for nid, (x, y, z) in pos.items():
        w = [x - centre[0], y - centre[1], z - centre[2]]
        sw = sum(w[k] * v[k] for k in range(3))
        if abs(sw) > max(1.5, 0.6 * d_hole):
            continue
        ww = [w[k] - sw * v[k] for k in range(3)]
        rho = math.sqrt(sum(t * t for t in ww))
        if abs(rho - d_hole / 2.0) <= tol:
            boundary.add(nid)
    if not boundary:
        return set()
    ring = set(boundary)
    for nid in boundary:
        ring.update(adj.get(nid, ()))
    return ring


def _plan(geo, holes, PARAMS):
    """Group holes per bolt into sides; return one entry per RBE2."""
    on_axis = PARAMS.get("on_axis_tol", 3.0)
    layer_gap = PARAMS.get("layer_gap", 3.0)
    merge_gap = PARAMS.get("merge_gap", 4.0)
    grow = PARAMS.get("grab_grow", 5.0)
    singles = PARAMS.get("single_side", ())
    singles = (singles,) if isinstance(singles, str) else tuple(singles)
    pos = _node_positions()
    adj = _mesh_adjacency()
    if adj:
        pos = {nid: point for nid, point in pos.items() if nid in adj}
    plan = []

    for g in geo:
        p0, p1, d = g["p0"], g["p1"], g["d"]
        v, L = _unit(p0, p1)
        cand = []
        for h in holes:
            w = [h["pos"][k] - p0[k] for k in range(3)]
            s = sum(w[k] * v[k] for k in range(3))
            if s < -5 or s > L + 5:
                continue
            rr = [w[k] - s * v[k] for k in range(3)]
            if math.sqrt(sum(t * t for t in rr)) > on_axis:
                continue                                    # not this bolt
            cand.append({"s": round(s, 2), "pos": h["pos"], "D": h["D"],
                         "washer": h.get("washer_nodes")})
        cand.sort(key=lambda x: x["s"])

        clusters, cur = [], []
        for c in cand:
            if cur and c["s"] - cur[-1]["s"] > layer_gap:
                clusters.append(cur)
                cur = []
            cur.append(c)
        if cur:
            clusters.append(cur)

        explicit_single = g["file"].startswith(singles)
        single = explicit_single or len(clusters) <= 1
        if single:
            sides = [sum(clusters, [])] if clusters else [[]]
        else:
            gaps = [(clusters[i + 1][0]["s"] - clusters[i][-1]["s"], i)
                    for i in range(len(clusters) - 1)]
            k = max(gaps)[1]
            sides = [sum(clusters[:k + 1], []), sum(clusters[k + 1:], [])]

        items = []
        for side in sides:
            if not side:
                items.append(None)
                continue
            s_lo = min(c["s"] for c in side) - 2.5
            s_hi = max(c["s"] for c in side) + 2.5
            centre = [sum(c["pos"][k] for c in side) / len(side) for k in range(3)]
            radius = max(c["D"] for c in side) / 2.0 + grow
            ring = set()
            if adj:
                for c in side:
                    sc = sum((c["pos"][k] - p0[k]) * v[k] for k in range(3))
                    ring |= _first_layer_nodes(c["pos"], sc, c["D"], v, pos, adj,
                                               s_lo, s_hi)
            ring = {n for n in ring if n in pos and s_lo <= sum(
                (pos[n][k] - p0[k]) * v[k] for k in range(3)) <= s_hi}
            wids = set()
            for c in side:
                wids.update(int(x) for x in (c.get("washer") or ()) if int(x) in pos)
            if len(ring) >= 4:
                ids = sorted(ring)
                source = "ring"
            elif wids:
                ids = sorted(wids)
                source = "washer"
            else:
                ids = _grab(centre, radius, v, p0, s_lo, s_hi, pos)
                source = "radius"
            items.append({"c": [round(x, 3) for x in centre], "R": round(radius, 2),
                          "n": len(ids), "nodes": ids,
                          "gap": round(_gap_deg(centre, v, ids, pos), 1),
                          "s": [round(s_lo, 1), round(s_hi, 1)],
                          "holes": len(side), "grab": source})

        # layers the hole finder missed -> fit the ring from the nodes
        covered = [it["s"] for it in items if it]
        for lay in ([] if explicit_single and any(it and it["nodes"] for it in items)
                    else _scan_layers(pos, p0, v, L, d)):
            s_lo, s_hi = lay[0][0], lay[-1][0]
            if len(lay) < 8:
                continue
            if any(not (s_hi < a[0] or s_lo > a[1]) for a in covered):
                continue
            cx = sum(pos[i][0] for _, _, i in lay) / len(lay)
            cy = sum(pos[i][1] for _, _, i in lay) / len(lay)
            cz = sum(pos[i][2] for _, _, i in lay) / len(lay)
            w = [cx - p0[0], cy - p0[1], cz - p0[2]]
            s0 = sum(w[k] * v[k] for k in range(3))
            centre = [p0[k] + v[k] * s0 for k in range(3)]     # snap onto the axis
            rs = sorted(math.dist(pos[i], centre) for _, _, i in lay)
            radius = rs[len(rs) // 2] + grow
            ids = [i for _, _, i in lay if math.dist(pos[i], centre) <= radius]
            items.append({"c": [round(x, 3) for x in centre], "R": round(radius, 2),
                          "n": len(ids), "nodes": ids,
                          "gap": round(_gap_deg(centre, v, ids, pos), 1),
                          "s": [round(s_lo - 2, 1), round(s_hi + 2, 1)],
                          "holes": 0, "fitted": True})
            covered.append([s_lo - 2, s_hi + 2])

        # merge neighbours that belong to the same stack
        items = [it for it in items if it and it["nodes"]]
        items.sort(key=lambda x: x["s"][0])
        merged = []
        for it in items:
            if merged and it["s"][0] - merged[-1]["s"][1] < merge_gap:
                a = merged[-1]
                a["nodes"] = sorted(set(a["nodes"]) | set(it["nodes"]))
                a["s"] = [min(a["s"][0], it["s"][0]), max(a["s"][1], it["s"][1])]
                a["holes"] += it["holes"]
                a["fitted"] = a.get("fitted", False) or it.get("fitted", False)
            else:
                merged.append(dict(it))
        for it in merged:
            c = [sum(pos[k][i] for k in it["nodes"]) / len(it["nodes"]) for i in range(3)]
            w = [c[k] - p0[k] for k in range(3)]
            s0 = sum(w[k] * v[k] for k in range(3))
            c = [p0[k] + v[k] * s0 for k in range(3)]
            it["c"] = [round(x, 3) for x in c]
            it["n"] = len(it["nodes"])
            it["gap"] = round(_gap_deg(c, v, it["nodes"], pos), 1)

        # A declared single-side joint may not turn into a through-bolt just
        # because the fallback found two disjoint ring candidates.
        if explicit_single and len(merged) > 1:
            merged = []
        plan.append({"file": g["file"], "d": d, "p0": p0, "p1": p1,
                     "v": v, "L": round(L, 1), "sides": merged})

    return plan


def _scan_layers(pos, p0, v, L, d):
    raw = []
    for nid, (x, y, z) in pos.items():
        w = [x - p0[0], y - p0[1], z - p0[2]]
        s = sum(w[k] * v[k] for k in range(3))
        if s < -4 or s > L + 4:
            continue
        rr = [w[k] - s * v[k] for k in range(3)]
        rho = math.sqrt(sum(t * t for t in rr))
        if 0.5 < rho < d * 0.5 + 12:
            raw.append((s, rho, nid))
    raw.sort()
    layers, cur = [], []
    for it in raw:
        if cur and it[0] - cur[-1][0] > 1.2:
            layers.append(cur)
            cur = []
        cur.append(it)
    if cur:
        layers.append(cur)
    return layers


def classify_plan(plan, existing=(), centre_tol=3.0):
    """Accept unique, non-overlapping rigid interfaces before creating GRIDs.

    Coaxial nuts and bolts may describe the same physical ring. Reuse an
    identical whole joint, and report ambiguous partial overlaps instead of
    assigning a node to two rigid spiders with CM=123456.
    """
    accepted, shared, rejected = [], [], []
    occupied = [(set(e["nodes"]), e["label"]) for e in existing]
    for p in plan:
        sides = p["sides"]
        rings = [set(it["nodes"]) for it in sides]
        if not 1 <= len(sides) <= 2 or any(len(ring) < 4 for ring in rings):
            rejected.append({"file": p["file"], "why": "missing or incomplete hole side"})
            continue
        duplicate = next((q for q in accepted if len(q["sides"]) == len(sides)
                          and any(all(set(a["nodes"]) == set(b["nodes"])
                                      and math.dist(a["c"], b["c"]) <= centre_tol
                                      for a, b in zip(sides, order))
                                  for order in (q["sides"], list(reversed(q["sides"]))))), None)
        if duplicate:
            shared.append({"file": p["file"], "with": duplicate["file"]})
            continue
        if len(sides) == 1:
            reused = next((e for e in existing if e.get("master") is not None
                           and e.get("centre") is not None
                           and rings[0] <= set(e.get("slaves", ()))
                           and math.dist(sides[0]["c"], e["centre"]) <= centre_tol), None)
            if reused:
                shared.append({"file": p["file"], "with": reused["label"],
                               "grid": reused["master"]})
                continue
        if len(rings) == 2 and rings[0] & rings[1]:
            rejected.append({"file": p["file"], "why": "overlapping sides"})
            continue
        conflicts = sorted({label for ring in rings for nodes, label in occupied
                            if ring & nodes})
        if conflicts:
            rejected.append({"file": p["file"], "why": "overlapping rigid interfaces",
                             "with": conflicts})
            continue
        accepted.append(p)
        occupied.extend((ring, p["file"]) for ring in rings)
    return accepted, shared, rejected


def _existing_rigid_nodes():
    occupied = []
    for kind in ("RBE2", "RBE3"):
        for element in base.CollectEntities(DECK, None, kind):
            nodes = {g._id for g in base.CollectEntities(DECK, element, "GRID") or []}
            if nodes:
                item = {"nodes": nodes, "label": "%s %s" % (kind, element._id)}
                if kind == "RBE2":
                    try:
                        fields = element.get_entity_values(DECK, ["GN", "CM"])
                        gn = fields.get("GN")
                        if set(str(fields.get("CM", ""))) == set("123456") and hasattr(gn, "position"):
                            item.update({"master": gn._id, "centre": gn.position,
                                         "slaves": nodes - {gn._id}})
                    except Exception:
                        pass  # occupied remains a conflict unless reuse can be proved
                occupied.append(item)
    return occupied


def build_connections(PARAMS):
    """Build 2 RBE2 + 1 CBAR per bolt on the model that is currently open."""
    work = PARAMS["work_dir"]
    geo_path = os.path.join(work, "bolt_geo.json")
    with open(geo_path, encoding="utf-8") as fh:
        geo = json.load(fh)
    if not geo:
        raise RuntimeError("MCP_PRECONDITION: bolt_geo.json contains no extracted axes")

    holes = _scan_holes()
    proposals = _plan(geo, holes, PARAMS)
    plan, shared, rejected = classify_plan(proposals, _existing_rigid_nodes(),
                                           PARAMS.get("on_axis_tol", 3.0))
    with open(os.path.join(work, "plan_diagnostics.json"), "w", encoding="utf-8") as fh:
        json.dump({"shared": shared, "rejected": rejected}, fh, indent=1)
    with open(os.path.join(work, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(plan, fh, indent=1)
    if not plan:
        if shared and not rejected:
            return {"stage": "build", "status": "complete", "bolts": len(proposals), "rbe2": 0, "cbar": 0,
                    "sides": [], "warnings": [], "grab": {}, "shared": shared,
                    "rejected": rejected}
        raise RuntimeError("MCP_VERIFY_FAILED: no acceptable bolt interface; see plan_diagnostics.json")

    # centre nodes -> nas -> import  (there is no API to create a GRID)
    lines = ["BEGIN BULK"]
    nid0 = max([900000] + [g._id for g in base.CollectEntities(DECK, None, "GRID")]) + 1
    nid = nid0
    for p in plan:
        ids = []
        for it in p["sides"]:
            lines.append("GRID,%d,,%.4f,%.4f,%.4f" % (nid, it["c"][0], it["c"][1], it["c"][2]))
            ids.append(nid)
            nid += 1
        p["gids"] = ids
    centers = os.path.join(work, "bolt_centers.nas")
    with open(centers, "w", encoding="ascii") as fh:
        fh.write("\n".join(lines + ["ENDDATA"]) + "\n")
    base.InputNastran(centers)

    gs = {n._id: n for n in base.CollectEntities(DECK, None, "GRID")}

    # SET + RBE2
    built = 0
    for p in plan:
        tag = os.path.splitext(p["file"])[0]
        for si, it in enumerate(p["sides"]):
            gn = gs.get(p["gids"][si])
            if gn is None:
                raise RuntimeError("MCP_VERIFY_FAILED: imported bolt centre GRID is missing")
            nodes = [gs[i] for i in it["nodes"] if i in gs]
            if len(nodes) != len(it["nodes"]) or len(nodes) < 4:
                raise RuntimeError("MCP_VERIFY_FAILED: bolt ring nodes are missing after import")
            s = base.CreateEntity(DECK, "SET", {"Name": "BOLT_%s_%d" % (tag, si)})
            if s is None:
                raise RuntimeError("MCP_VERIFY_FAILED: bolt node set creation failed")
            base.AddToSet(s, nodes)
            rigid = base.CreateEntity(DECK, "RBE2", {"GN": gn, "GM NSET": s, "CM": "123456"})
            if rigid is None:
                raise RuntimeError("MCP_VERIFY_FAILED: bolt RBE2 creation failed")
            base.RemoveFromSet(s, [gn])          # Nastran forbids GN inside GM
            built += 1

    # CBAR + PBARL(ROD) — both only via nas import
    lines = ["BEGIN BULK"]
    pid = max([10000] + [e._id for e in base.CollectEntities(DECK, None, "__PROPERTIES__")]) + 1
    eid = max([10000] + [getattr(e, "_id", getattr(e, "eid", 0))
                         for kind in ("SHELL", "SOLID", "RBE2", "RBE3", "CBAR", "CBEAM", "CROD", "CBUSH")
                         for e in base.CollectEntities(DECK, None, kind)]) + 1
    bars = []
    dmap = {}
    for p in plan:
        if len(p["sides"]) < 2:
            continue
        a, b = p["gids"][0], p["gids"][1]
        d = round(p["d"], 2)
        v = p["v"]
        ref = [1.0, 0.0, 0.0] if abs(v[0]) < 0.85 else [0.0, 0.0, 1.0]
        lines.append("PBARL,%d,1,,ROD,%.2f" % (pid, d))
        lines.append("CBAR,%d,%d,%d,%d,%.4f,%.4f,%.4f" % (eid, pid, a, b, ref[0], ref[1], ref[2]))
        dmap[pid] = d
        bars.append((pid, eid, a, b))
        p["bar_pid"] = pid
        p["bar_eid"] = eid
        pid += 1
        eid += 1
    barfile = os.path.join(work, "bars.nas")
    with open(barfile, "w", encoding="ascii") as fh:
        fh.write("\n".join(lines + ["ENDDATA"]) + "\n")
    if bars:
        base.InputNastran(barfile)
        # ANSA does not read DIM1 from PBARL -> write it through the entity
        actual = {getattr(c, "_id", getattr(c, "eid", 0)): c
                  for c in base.CollectEntities(DECK, None, "CBAR")}
        for pid, eid, _, _ in bars:
            c = actual.get(eid)
            if c is None:
                raise RuntimeError("MCP_VERIFY_FAILED: imported CBAR %d is missing or renumbered" % eid)
            pe = c.get_entity_values(DECK, ["PID"])["PID"]
            if pe._id != pid:
                raise RuntimeError("MCP_VERIFY_FAILED: imported CBAR property ID differs from the plan")
            pe.set_entity_values(DECK, {"DIM1": dmap[pid]})
    with open(os.path.join(work, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(plan, fh, indent=1)

    base.RedrawAll()

    grab_counts = {}
    for p in plan:
        for it in p["sides"]:
            g = it.get("grab", "radius")
            grab_counts[g] = grab_counts.get(g, 0) + 1
    result = {"stage": "build", "status": "partial" if rejected else "complete", "bolts": len(proposals), "rbe2": built,
              "cbar": len(bars), "sides": [], "warnings": [],
              "grab": grab_counts, "shared": shared, "rejected": rejected}
    for p in plan:
        for si, it in enumerate(p["sides"]):
            result["sides"].append({
                "bolt": p["file"], "side": si, "nodes": it["n"],
                "gap_deg": it["gap"], "holes": it["holes"],
                "fitted": bool(it.get("fitted")), "grab": it.get("grab", "radius")})
            if it["gap"] > PARAMS.get("max_gap_deg", 45.0):
                result["warnings"].append(
                    "%s side%d: angular gap %.1f deg exceeds recommended limit"
                    % (p["file"], si, it["gap"]))
            if it.get("fitted"):
                result["warnings"].append(
                    "%s side%d: no hole found by the finder, centre fitted from nodes"
                    % (p["file"], si))
    return result


# --------------------------------------------------------------------------- #
# export helpers
# --------------------------------------------------------------------------- #
def patch_pbarl_dims(nas_path, dmap):
    """ANSA writes PBARL without DIM1. Put the diameter back into columns 41-48."""
    lines, n = [], 0
    for ln in open(nas_path, encoding="utf-8", errors="ignore"):
        if ln.startswith("PBARL"):
            s = ln.rstrip("\n")
            try:
                pid = int(s[8:16])
            except ValueError:
                pid = None
            d = dmap.get(pid)
            if d is not None and s[40:48].strip() == "":
                s = s.ljust(40) + "%8.2f" % d
                n += 1
            lines.append(s + "\n")
        else:
            lines.append(ln)
    open(nas_path, "w", encoding="utf-8").write("".join(lines))
    return n


def export(PARAMS):
    """Export NASTRAN + save .ansa, then patch the PBARL diameters back in."""
    work = PARAMS["work_dir"]
    with open(os.path.join(work, "plan.json"), encoding="utf-8") as fh:
        plan = json.load(fh)
    dmap = {}
    for p in plan:
        if len(p["sides"]) < 2:
            continue
        if "bar_pid" not in p:
            raise RuntimeError("MCP_PRECONDITION: bolt plan has no realized bar property ID; rebuild before export")
        dmap[p["bar_pid"]] = round(p["d"], 2)

    out = {"patch": 0}
    if PARAMS.get("export_nas"):
        base.OutputNastran(PARAMS["export_nas"])
        out["patch"] = patch_pbarl_dims(PARAMS["export_nas"], dmap)
        out["nas"] = PARAMS["export_nas"]
    if PARAMS.get("save_ansa"):
        base.SaveAs(PARAMS["save_ansa"])
        out["ansa"] = PARAMS["save_ansa"]
    return out


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #
def run(PARAMS):
    stage = PARAMS.get("stage", "all")
    if stage == "all" and not os.path.isfile(PARAMS.get("structure") or ""):
        raise RuntimeError("MCP_PRECONDITION: stage 'all' needs an existing structure file before CAD extraction")
    if stage not in ("extract", "build", "all"):
        raise RuntimeError("MCP_PRECONDITION: unknown bolt stage %r" % stage)
    result = {}
    if stage in ("extract", "all"):
        result["extract"] = extract_axes(PARAMS)
    if stage == "all":
        structure = os.fspath(PARAMS["structure"])
        if structure.lower().endswith(".ansa"):
            base.Open(structure)
        else:
            base.InputNastran(structure, model_action="overwrite_model")
        if not base.CollectEntities(DECK, None, "SHELL"):
            raise RuntimeError("MCP_VERIFY_FAILED: structure reload produced no shell elements")
    if stage in ("build", "all"):
        result["build"] = build_connections(PARAMS)
        if PARAMS.get("export_nas") or PARAMS.get("save_ansa"):
            result["export"] = export(PARAMS)
    if PARAMS.get("report"):
        with open(PARAMS["report"], "w", encoding="utf-8") as fh:
            json.dump(result, fh, indent=1, default=str)
    print(json.dumps(result, indent=1, default=str))
    return result
