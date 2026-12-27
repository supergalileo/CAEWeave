"""Offline, conservative reader for flattened G0/G2 decks used by patch_builder."""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path


SHELLS = {"CQUAD4": 4, "CTRIA3": 3}
OPTIMIZATION = {"DTPL", "DRESP1", "DRESP2", "DRESP3", "DCONSTR", "DCONADD",
                "DOPTPRM", "DESVAR", "DVPREL1", "DVPREL2", "DEQATN", "DLINK"}
RIGID_OR_CONSTRAINT = {"RBE1", "RBE2", "RBE3", "RBAR", "RBAR1", "RROD", "RSPLINE",
                       "MPC", "SPC", "SPCD", "SPC1"}


def number(value):
    value = value.replace("D", "E").replace("d", "e")
    value = re.sub(r"(?<=[0-9.])([+-]\d+)$", r"E\1", value) if "e" not in value.lower() else value
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"Non-finite card field: {value}")
    return result


def field(fields, index, default=""):
    return fields[index] if index < len(fields) and fields[index] else default


def canonical(fields):
    fields = list(fields)
    while fields and not fields[-1]:
        fields.pop()
    return fields


def line_fields(line):
    line = line.split("$", 1)[0].rstrip("\r\n")
    if not line.strip():
        return None
    if "," in line[:9]:
        tag, *fields = [x.strip() for x in line.split(",")]
        if fields and fields[-1].startswith(("+", "*")):
            fields.pop()
        return tag.upper(), fields
    tag = line[:8].strip().upper()
    if tag.endswith("*") or tag.startswith("*"):
        raise ValueError("Large-field deck detected; flatten/convert to small or free field before G3")
    end = 72 if line[72:80].strip().startswith(("+", "*")) else len(line)
    return tag, [line[i:i + 8].strip() for i in range(8, end, 8)]


def read_bulk(path, header):
    """Iterate complete cards, retaining only one continuation group in memory."""
    current = None
    inside = False
    ended = False
    with Path(path).open(encoding="utf-8", errors="replace") as stream:
        for raw in stream:
            line = raw.split("$", 1)[0].strip()
            if not line:
                continue
            if ended:
                raise ValueError(f"Unexpected data after ENDDATA in {path}")
            if not inside:
                if line.upper() == "BEGIN BULK":
                    inside = True
                else:
                    if line.upper().startswith("INCLUDE"):
                        raise ValueError("INCLUDE is unsupported: export a self-contained flattened deck")
                    header.append(line.upper())
                continue
            if line.upper() == "ENDDATA":
                if current:
                    yield current
                current = None
                ended = True
                continue
            parts = line_fields(raw)
            if parts is None:
                continue
            tag, fields = parts
            if tag == "INCLUDE":
                raise ValueError("INCLUDE is unsupported: export a self-contained flattened deck")
            if not tag or tag.startswith("+"):
                if current is None:
                    raise ValueError("Orphan card continuation")
                if "," not in raw[:9]:
                    current[1].extend([""] * ((-len(current[1])) % 8))
                current[1].extend(fields)
            else:
                if current:
                    yield current
                current = (tag, fields)
    if not inside or not ended:
        raise ValueError(f"Missing BEGIN BULK or ENDDATA in {path}")


def case_signature(header, solution):
    if sum(x.startswith("SUBCASE ") for x in header) != 1 or f"SOL {solution}" not in header:
        raise ValueError(f"Expected one SUBCASE and SOL {solution}")
    result = {}
    non_output = []
    allowed_changes = {"TITLE", "LABEL", "SUBTITLE", "OUTPUT", "DESOBJ", "DESGLB", "DENSITY",
                       "DISPLACEMENT", "SPCFORCE", "STRESS", "STRAIN", "GPFORCE", "FORCE", "ESE", "ECHO"}
    for line in header:
        if line.startswith("SUBCASE "):
            result["SUBCASE"] = int(line.split()[1])
        elif "=" in line:
            key, value = (x.strip() for x in line.split("=", 1))
            if key in ("SPC", "LOAD", "ANALYSIS"):
                if key in result:
                    raise ValueError(f"Ambiguous case control: {key}")
                result[key] = value
            elif key.split("(", 1)[0] not in allowed_changes:
                non_output.append((key, value))
        elif not (line.startswith(("SOL ", "OUTPUT,", "DENSITY,")) or line == "CEND"):
            non_output.append(line)
    if not {"SUBCASE", "SPC", "LOAD"} <= result.keys():
        raise ValueError("SUBCASE/SPC/LOAD missing")
    if result.get("ANALYSIS", "STATICS") != "STATICS":
        raise ValueError("G3 requires a static load case")
    result.setdefault("ANALYSIS", "STATICS")
    if non_output:
        result["additional_case_controls"] = non_output
    return result


def digest_card(digest, tag, fields):
    # POST affects output format, not stiffness; retain every other base card.
    if tag == "PARAM" and field(fields, 0).upper() == "POST":
        return
    digest.update((tag + "|" + "|".join(canonical(fields)) + "\n").encode())


def shell(tag, fields):
    count = SHELLS[tag]
    nodes = tuple(int(x) for x in fields[2:2 + count])
    if len(nodes) != count or len(set(nodes)) != count:
        raise ValueError(f"Invalid shell topology: {fields[:6]}")
    return int(fields[0]), int(fields[1]), nodes


def overlay_model(path, summary):
    lo, hi = int(summary["max_eid_old"]), int(summary["max_eid_new"])
    mids = {int(pid): int(mid) for mid, pid in summary["overlay_pids"].items()}
    expected = int(summary["selected"])
    if lo < 0 or expected <= 0 or hi - lo != expected or not mids:
        raise ValueError("Inconsistent overlay summary design EID interval")
    header, elements, properties = [], {}, {}
    digest = hashlib.sha256()
    for tag, fields in read_bulk(path, header):
        if tag in OPTIMIZATION:
            continue
        if tag == "PSHELL" and int(fields[0]) in mids:
            pid = int(fields[0])
            if pid in properties or int(fields[1]) != mids[pid] or number(fields[2]) <= 0:
                raise ValueError(f"Invalid overlay PSHELL {pid}")
            properties[pid] = fields
            continue
        if tag in SHELLS:
            eid, pid, nodes = shell(tag, fields)
            in_range = lo < eid <= hi
            if in_range or pid in mids:
                if not in_range or pid not in mids or eid in elements:
                    raise ValueError(f"Overlay EID/PID interval mismatch: {eid}/{pid}")
                if any(fields[2 + SHELLS[tag]:]):
                    raise ValueError(f"Unexpected overlay shell extras on {eid}")
                elements[eid] = (tag, pid, nodes)
                continue
        digest_card(digest, tag, fields)
    if set(properties) != set(mids) or len(elements) != expected:
        raise ValueError("Overlay design cards do not match summary")
    case = case_signature(header, 200)
    if case["SUBCASE"] != int(summary["target_subcase"]):
        raise ValueError("Overlay target SUBCASE differs from summary")
    return elements, mids, digest.hexdigest(), case, hi


def base_model(path, designs, overlay_mids, expected_digest, expected_case):
    requested = {}
    for eid, (kind, _, nodes) in designs.items():
        key = (kind, nodes)
        if key in requested:
            raise ValueError(f"Ambiguous coincident overlay shells {requested[key]} and {eid}")
        requested[key] = eid
    wanted_nodes = {n for _, _, nodes in designs.values() for n in nodes}
    header, coords, matches, pshells, materials = [], {}, {}, {}, {}
    blocked = set()
    unsupported_constraints = set()
    max_id = 0
    digest = hashlib.sha256()
    for tag, fields in read_bulk(path, header):
        if tag in OPTIMIZATION:
            raise ValueError("G0 base contains optimization cards")
        digest_card(digest, tag, fields)
        if fields and fields[0].isdigit():
            max_id = max(max_id, int(fields[0]))
        if tag == "GRID":
            nid = int(fields[0])
            if nid in wanted_nodes:
                if nid in coords or int(field(fields, 1, "0")) != 0:
                    raise ValueError(f"Duplicate GRID or non-basic coordinate system: {nid}")
                coords[nid] = tuple(number(field(fields, i, "0")) for i in (2, 3, 4))
        elif tag == "PSHELL":
            pid = int(fields[0])
            if pid in pshells:
                raise ValueError(f"Duplicate PSHELL {pid}")
            pshells[pid] = fields
        elif tag == "MAT1":
            mid = int(fields[0])
            if mid in materials:
                raise ValueError(f"Duplicate MAT1 {mid}")
            materials[mid] = fields
        elif tag in SHELLS:
            eid, pid, nodes = shell(tag, fields)
            key = (tag, nodes)
            if key in requested:
                overlay_eid = requested[key]
                if overlay_eid in matches:
                    raise ValueError(f"Ambiguous base match for overlay EID {overlay_eid}")
                # Explicit element offsets or corner-thickness overrides need a separate surface definition.
                zoff = 3 + SHELLS[tag]
                if number(field(fields, zoff, "0")) != 0 or any(fields[zoff + 1:]):
                    raise ValueError(f"Unsupported offset/thickness overrides on base shell {eid}")
                matches[overlay_eid] = (eid, pid, tag, nodes)
        elif tag in RIGID_OR_CONSTRAINT:
            # Conservative: exclude any candidate grid appearing in a rigid/constraint card,
            # including both independent and dependent nodes. Extra numeric matches are harmless.
            blocked.update(int(x) for x in fields if x.isdigit() and int(x) in wanted_nodes)
            if any(x.upper() in {"THRU", "BY"} for x in fields):
                unsupported_constraints.add(tag)
    if digest.hexdigest() != expected_digest or case_signature(header, 101) != expected_case:
        raise ValueError("G0 and G2 original bulk cards or static case controls differ")
    if matches.keys() != designs.keys() or coords.keys() != wanted_nodes:
        raise ValueError("Overlay shells do not map uniquely to the original base mesh")
    for overlay_eid, (_, pid, _, _) in matches.items():
        parent = pshells.get(pid)
        if parent is None or int(parent[1]) != overlay_mids[designs[overlay_eid][1]]:
            raise ValueError(f"Overlay/base material mismatch on {overlay_eid}")
    return matches, coords, pshells, materials, blocked, unsupported_constraints, max_id


def read_density(path, expected_ids, iteration):
    """Strictly read a complete named .dens iteration; missing values are errors."""
    values, current, declared = {}, None, None
    found = False
    with Path(path).open(encoding="ascii") as stream:
        for raw in stream:
            parts = raw.split()
            if not parts:
                continue
            if parts[0].lower() == "iter":
                if current == iteration:
                    break
                if len(parts) < 3:
                    raise ValueError("Malformed .dens iteration header")
                current, declared = int(parts[1]), int(parts[2])
                found |= current == iteration
                continue
            if current != iteration:
                continue
            if len(parts) != 2:
                raise ValueError("Malformed .dens row")
            eid, val = int(parts[0]), number(parts[1])
            if eid in values or not 0 <= val <= 1:
                raise ValueError(f"Duplicate or out-of-range density: {eid}")
            values[eid] = val
    if not found or declared != len(expected_ids) or values.keys() != expected_ids:
        raise ValueError("Selected .dens iteration is incomplete or from a different design domain")
    return values
