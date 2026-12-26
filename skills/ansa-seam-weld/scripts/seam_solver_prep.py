"""Offline preflight and explicit repair of a shell-only rigid seam assembly.

Use --report for the read-only audit. --out with --rigid-6dof explicitly adopts
full rigid welds and normalizes the dependency domains. --repair-slivers also
permits the narrowly checked short free-edge collapse described below. Never
modifies the input or changes an arbitrary analysis deck's boundary conditions.
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import math
import tempfile
from pathlib import Path


CHECKS = Path(__file__).resolve().parents[2] / 'ansa-midsurface-mesh' / 'scripts' / 'nas_checks.py'
spec = importlib.util.spec_from_file_location('seam_nas_checks', CHECKS)
nas = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nas)

SHELL_TAGS = {'CQUAD4', 'CTRIA3'}
ASSEMBLY_TAGS = {'GRID', 'PSHELL', 'MAT1', 'RBE2', *SHELL_TAGS}


def _rigids(cards):
    """RBE2 uses integer GM IDs followed by optional real ALPHA/TREF values."""
    output = []
    for tag, fields in cards:
        if tag != 'RBE2':
            continue
        eid, master, cm = int(fields[0]), int(fields[1]), fields[2]
        slaves = []
        for token in fields[3:]:
            if not token:
                continue
            if not token.isdigit() or int(token) == 0:
                break
            slaves.append(int(token))
        output.append((eid, master, cm, slaves))
    return output


def _angles(points):
    """Interior vertex angles of a 3D triangle, in degrees."""
    angles = []
    for i in range(3):
        a = [points[(i + 1) % 3][k] - points[i][k] for k in range(3)]
        b = [points[(i + 2) % 3][k] - points[i][k] for k in range(3)]
        length = math.sqrt(sum(x*x for x in a) * sum(x*x for x in b))
        if not length:
            return [0.0]
        cosine = sum(i*j for i, j in zip(a, b)) / length
        angles.append(math.degrees(math.acos(max(-1.0, min(1.0, cosine)))))
    return angles


def audit(deck, rigids, min_angle=3.0):
    nodes = deck['nodes']
    dependencies = collections.Counter()
    master_nodes = set()
    invalid = []
    for eid, gn, cm, gm in rigids:
        master_nodes.add(gn)
        if (not gm or not cm or not set(cm) <= set('123456') or gn in gm
                or len(set(gm)) != len(gm) or any(n not in nodes for n in [gn, *gm])):
            invalid.append(eid)
        for g in gm:
            for dof in set(cm) & set('123456'):
                dependencies[g, dof] += 1
    duplicated = [[n, dof, count] for (n, dof), count in dependencies.items() if count > 1]
    chain = sorted(master_nodes & {n for n, _ in dependencies})
    slivers, missing = [], []
    for eid, (pid, nn) in deck['tris'].items():
        if any(n not in nodes for n in nn):
            missing.append(eid)
            continue
        value = min(_angles([nodes[n] for n in nn]))
        if value < min_angle:
            slivers.append({'element': eid, 'pid': pid, 'min_angle_deg': round(value, 6), 'nodes': nn})
    for eid, (_, nn) in deck['quads'].items():
        if any(n not in nodes for n in nn):
            missing.append(eid)
    return {'rbe2_cards': len(rigids),
            'max_rigid_nodes': max((1 + len(gm) for _, _, _, gm in rigids), default=0),
            'max_rigid_arm_mm': max((math.dist(nodes[gn], nodes[n]) for _, gn, _, gm in rigids
                                     for n in gm if gn in nodes and n in nodes), default=0.0),
            'duplicate_dependent_dofs': len(duplicated),
            'duplicate_samples': duplicated[:30], 'dependent_master_nodes': len(chain),
            'dependent_master_samples': chain[:30], 'invalid_rbe2': invalid,
            'missing_shell_node_refs': missing, 'min_triangle_angle_deg': min_angle,
            'slivers': slivers, 'ok': not (duplicated or chain or invalid or missing or slivers)}


def normalize_rigids(rigids, nodes, first_eid):
    """For explicitly rigid 6-DOF seams, replace each connected domain with one RBE2."""
    parent = {}

    def find(n):
        parent.setdefault(n, n)
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for _, master, _, slaves in rigids:
        for s in slaves:
            a, b = find(master), find(s)
            if a != b:
                parent[b] = a
    groups = collections.defaultdict(list)
    for n in parent:
        groups[find(n)].append(n)
    result = []
    for group in sorted(groups.values(), key=min):
        if len(group) < 2:
            continue
        centre = tuple(sum(nodes[n][k] for n in group) / len(group) for k in range(3))
        master = min(group, key=lambda n: (math.dist(nodes[n], centre), n))
        result.append((first_eid + len(result), master, '123456', sorted(set(group) - {master})))
    return result


def repair_slivers(deck, rigids, max_edge=0.3, min_angle=3.0):
    """Collapse only a short free boundary edge adjoining a welded vertex.

    The other endpoint must be non-rigid, occur on exactly two same-property
    shells, and only the defective triangle may become degenerate. Conserve
    patch area within 1%, preserve shell orientation/shape and never move the
    welded vertex. Anything else requires local remeshing and is left flagged.
    """
    nodes = deck['nodes']
    rigid_nodes = {n for _, gn, _, gm in rigids for n in [gn, *gm]}
    repaired = []
    for info in audit(deck, rigids, min_angle)['slivers']:
        eid = info['element']
        if eid not in deck['tris']:
            continue
        pid, nn = deck['tris'][eid]
        a, b = min(zip(nn, nn[1:] + nn[:1]), key=lambda pair: math.dist(nodes[pair[0]], nodes[pair[1]]))
        short = math.dist(nodes[a], nodes[b])
        if short > max_edge or (a in rigid_nodes) == (b in rigid_nodes):
            continue
        keep, drop = (a, b) if a in rigid_nodes else (b, a)
        all_shells = {**deck['quads'], **deck['tris']}
        edge_count = sum(any({x, y} == {a, b} for x, y in zip(ids, ids[1:] + ids[:1]))
                         for _, ids in all_shells.values())
        affected = [(i, p, ids) for i, (p, ids) in all_shells.items() if drop in ids]
        if edge_count != 1 or len(affected) != 2 or any(p != pid for _, p, _ in affected):
            continue
        previous_area = sum(nas.polygon_area([nodes[n] for n in ids]) for _, _, ids in affected)
        updates = []
        valid = True
        for i, p, ids in affected:
            mapped = [keep if n == drop else n for n in ids]
            if len(set(mapped)) < len(mapped):
                if i != eid:
                    valid = False
                continue
            points = [nodes[n] for n in mapped]
            if (nas.polygon_area(points) <= 1e-9 or
                    (len(points) == 4 and nas.is_concave_quad(points)) or
                    (len(points) == 3 and min(_angles(points)) < min_angle)):
                valid = False
            updates.append((i, p, mapped))
        final_area = sum(nas.polygon_area([nodes[n] for n in ids]) for _, _, ids in updates)
        if not valid or not previous_area or abs(final_area - previous_area) / previous_area > 0.01:
            continue
        del deck['tris'][eid]
        for i, p, ids in updates:
            (deck['quads'] if len(ids) == 4 else deck['tris'])[i] = (p, ids)
        del nodes[drop]
        repaired.append({'element': eid, 'kept_node': keep, 'collapsed_node': drop,
                         'short_edge_mm': short, 'patch_area_delta_fraction': (final_area-previous_area)/previous_area})
    return repaired


def _free_card(tag, fields):
    chunks = [fields[i:i + 8] for i in range(0, len(fields), 8)]
    return '\n'.join(','.join([tag if i == 0 else '+'] + [str(x) for x in chunk])
                     for i, chunk in enumerate(chunks))


def write_assembly(output, cards, deck, rigids):
    """The allowed shell-only card inventory is checked before any rewrite."""
    lines = ['BEGIN BULK']
    for tag, fields in cards:
        if tag == 'GRID' and int(fields[0]) in deck['nodes']:
            lines.append(_free_card(tag, fields))
        elif tag in {'PSHELL', 'MAT1'}:
            lines.append(_free_card(tag, fields))
        elif tag in SHELL_TAGS:
            source = deck['quads'] if tag == 'CQUAD4' else deck['tris']
            eid = int(fields[0])
            if eid in source:
                _, nn = source[eid]
                lines.append(_free_card(tag, fields[:2] + nn + fields[2 + len(nn):]))
    for eid, gn, cm, gm in rigids:
        lines.append(_free_card('RBE2', [eid, gn, cm, *gm]))
    output.write_text('\n'.join([*lines, 'ENDDATA', '']), encoding='ascii')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('deck', type=Path)
    ap.add_argument('--report', type=Path)
    ap.add_argument('--out', type=Path, help='new shell-only deck; input is preserved')
    ap.add_argument('--rigid-6dof', action='store_true', help='explicitly promote all weld RBE2 to full rigid joints')
    ap.add_argument('--repair-slivers', action='store_true', help='allow the constrained free-edge repair')
    ap.add_argument('--min-angle', type=float, default=3.0)
    ap.add_argument('--max-collapse-edge', type=float, default=0.3)
    args = ap.parse_args(argv)
    if not 0 < args.min_angle < 60 or args.max_collapse_edge <= 0:
        ap.error('invalid triangle angle or collapse edge limit')
    if (args.repair_slivers or args.rigid_6dof) and not args.out:
        ap.error('repairs require --out')
    if args.out and (args.out.exists() or args.out.resolve() == args.deck.resolve()):
        ap.error('--out must be a fresh file')
    if args.report and args.report.resolve() in {args.deck.resolve(),
                                                 args.out.resolve() if args.out else None}:
        ap.error('--report must be different from the model paths')
    cards = nas.read_cards(args.deck)
    deck = nas.read_deck(args.deck)
    if deck['parse_errors']:
        ap.error('input deck contains parse errors: '+str(deck['parse_errors'][:3]))
    if not deck['quads'] and not deck['tris']:
        ap.error('no shell elements were read')
    rigids = _rigids(cards)
    report = {'before': audit(deck, rigids, args.min_angle)}
    if args.out:
        if not args.rigid_6dof:
            ap.error('rewrite requires explicit --rigid-6dof')
        if not rigids:
            ap.error('rewrite requires a rigid seam assembly containing RBE2 cards')
        unsupported = {tag for tag, _ in cards if tag not in ASSEMBLY_TAGS and tag not in {'BEGIN BU', 'ENDDATA'}}
        if unsupported:
            ap.error('rewrite requires a bare shell/weld assembly; unsupported cards: '+str(sorted(unsupported)))
        if any(cm not in ('123', '123456') for _, _, cm, _ in rigids):
            ap.error('rewrite supports the weld representations CM=123 and CM=123456 only')
        for tag, fields in cards:
            if tag != 'RBE2':
                continue
            for token in fields[3:]:
                if token and not token.isdigit():
                    try:
                        thermal = nas._to_float(token, 0.0)
                    except ValueError:
                        ap.error('rewrite does not support RBE2 fields or continuation syntax: ' + token)
                    if thermal != 0.0:
                        ap.error('rewrite does not support thermal RBE2 fields')
        if any(tag == 'GRID' and len(fields) > 1 and fields[1] not in ('', '0')
               for tag, fields in cards):
            ap.error('rewrite requires GRID coordinates in the basic coordinate system')
        grid_ids = [int(fields[0]) for tag, fields in cards if tag == 'GRID']
        element_ids = [int(fields[0]) for tag, fields in cards if tag in SHELL_TAGS | {'RBE2'}]
        if len(set(grid_ids)) != len(grid_ids) or len(set(element_ids)) != len(element_ids):
            ap.error('duplicate GRID or element IDs must be resolved before rewrite')
        if report['before']['invalid_rbe2'] or report['before']['missing_shell_node_refs']:
            ap.error('invalid node references or RBE2 must be repaired manually')
        report['sliver_repairs'] = repair_slivers(deck, rigids, args.max_collapse_edge, args.min_angle) if args.repair_slivers else []
        first = max([0, *deck['quads'], *deck['tris'], *(r[0] for r in rigids)]) + 1
        rigids = normalize_rigids(rigids, deck['nodes'], first)
        report['after'] = audit(deck, rigids, args.min_angle)
        if report['after']['ok']:
            # Only publish a deck whose actual written cards pass the same audit.
            with tempfile.TemporaryDirectory(prefix='seam_prep_', dir=args.out.parent) as tmp:
                staged = Path(tmp) / args.out.name
                write_assembly(staged, cards, deck, rigids)
                reread = nas.read_deck(staged)
                reread_rigids = _rigids(nas.read_cards(staged))
                report['readback'] = audit(reread, reread_rigids, args.min_angle)
                if (reread['parse_errors'] or not report['readback']['ok'] or
                        reread_rigids != rigids or reread['nodes'] != deck['nodes'] or
                        reread['quads'] != deck['quads'] or reread['tris'] != deck['tris'] or
                        reread['pshells'] != deck['pshells'] or reread['mat1'] != deck['mat1']):
                    report['after']['ok'] = False
                    report['readback_error'] = 'written deck differed from the repaired in-memory model'
                else:
                    if args.out.exists():
                        raise FileExistsError(args.out)
                    staged.replace(args.out)
                    report['written'] = str(args.out)
    status = report.get('after', report['before'])['ok']
    if args.report:
        args.report.write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return 0 if status else 1


if __name__ == '__main__':
    raise SystemExit(main())
