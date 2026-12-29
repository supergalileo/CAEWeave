"""Conservative sheet-metal screening. Geometry requires numpy, not a solver."""
import argparse
import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import build_overlay as bo


def edges(face):
    for a, b in zip(face, face[1:] + face[:1]):
        yield (a, b) if a < b else (b, a)


def components(faces):
    """Edge-connected patches. Vertex contact is insufficient to merge parts."""
    parent = list(range(len(faces)))

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owners = {}
    for i, face in enumerate(faces):
        for edge in edges(face):
            parent[root(i)] = root(owners.setdefault(edge, i))
    groups = defaultdict(list)
    for i in range(len(faces)):
        groups[root(i)].append(i)
    return groups.values()


def geometry(faces, coords, preview=None):
    import numpy as np
    counts = Counter(edge for face in faces for edge in edges(face))
    if preview is not None:
        # Keep every boundary/branch edge. Sample interior mesh for depth cues.
        step = max(1, len(counts) // 550)
        segments = [round(x, 1) for i, (edge, count) in enumerate(counts.items())
                    if count != 2 or i % step == 0 for node in edge for x in coords[node]]
        preview.append(segments)
    ids = sorted({n for face in faces for n in face})
    xyz = np.array([coords[n] for n in ids], dtype=float)
    if not np.isfinite(xyz).all():
        raise ValueError("Non-finite node coordinates")
    x = xyz - xyz.mean(axis=0)
    axes = np.linalg.eigh(x.T @ x)[1][:, ::-1]
    span = np.ptp(x @ axes, axis=0)
    # Same quadrilateral diagonal as build_overlay.area_of.
    tris = [(coords[f[0]], coords[f[j]], coords[f[j+1]])
            for f in faces for j in range(1, len(f)-1)]
    tri = np.array(tris, dtype=float)
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    weights = np.linalg.norm(normal, axis=1)
    area = float(weights.sum()/2)
    # Small axial index + large aspect ratio flags a possible constant profile.
    axial = np.abs(np.einsum('ij,j->i', normal, axes[:, 0])).sum() / max(2*area, 1e-12)
    return dict(n=len(faces), area=round(area, 4), width=round(float(span[1]), 3),
                aspect=round(float(span[0]/max(1e-8, span[1])), 3),
                axial=round(float(axial), 4), invalid=int((weights < 1e-9).sum()),
                branches=sum(n > 2 for n in counts.values()),
                boundary=sum(n == 1 for n in counts.values()),
                center_mm='/'.join('%.1f' % v for v in (xyz.min(0)+xyz.max(0))/2))


def verify_ansa(prop, ids, parts):
    checksum = hashlib.sha256(','.join(map(str, sorted(ids))).encode()).hexdigest()
    if (prop['elements'] != len(ids) or checksum != prop['eids_sha256']
            or sum(prop['parts'].values()) != len(ids)
            or not set(prop['parts']).issubset(parts)):
        raise ValueError('ANSA 壳单元归属或单元编号与求解模型不一致')


def extract(model, ansa, inventory):
    lines, meta = bo.load_deck(model)
    if meta['missing']:
        raise ValueError('Missing INCLUDE: %s' % meta['missing'])
    xyz, pshell, _, shells, bad, _ = bo.scan(lines)
    expected = bo.sheet_inventory(lines, shells, bad, pshell)
    if bad or len(inventory) != len(expected) or {int(x['pid']) for x in inventory} != set(expected):
        raise ValueError('需完整且无重复的壳清单，并先处理不支持的壳单元')
    if meta['includes'] or hashlib.sha256(Path(model).read_bytes()).hexdigest() != ansa['deck_sha256']:
        raise ValueError('ANSA 与展开的 deck 指纹不同，请用同一份展开后的模型导出')
    if set(ansa['properties']) != set(map(str, expected)):
        raise ValueError('ANSA PID 列表不一致')
    for row in inventory:
        for key, value in expected[int(row['pid'])].items():
            if key not in ('classification', 'evidence') and row.get(key) != str(value):
                raise ValueError('清单与模型不符 PID %s %s' % (row['pid'], key))
    del shells
    materials, props, per_pid = {}, {}, defaultdict(list)
    name = ''
    for line in lines:
        if line.startswith('$CardName:'):
            name = line.split(':', 1)[1].strip()
        if line.startswith('$') or not line.strip():
            continue
        card = bo.card_of(line)[0]
        if card == 'GRID' and bo.fields_of(line, 2)[1].strip() not in ('', '0'):
            raise ValueError('存在局部坐标系，请先将节点转换至全局坐标')
        if card == 'MAT1':
            f = bo.fields_of(line, 5)
            materials[int(f[0])] = (name, bo.num(f[1]) if f[1] else 0,
                                     bo.num(f[4]) if f[4] else 0)
        elif card == 'PSHELL':
            props[int(bo.fields_of(line, 1)[0])] = name
        elif card in bo.SHELL_CARDS:
            f = bo.fields_of(line, 6)
            per_pid[int(f[1])].append((int(f[0]), tuple(map(int, f[2:5 if card == 'CTRIA3' else 6]))))
        name = ''
    del lines
    result = []
    for row in inventory:
        pid = int(row['pid'])
        ap = ansa['properties'][str(pid)]
        elements = per_pid.pop(pid)
        verify_ansa(ap, [e for e, _ in elements], ansa['parts'])
        faces = [ns for _, ns in elements]
        shapes, preview = [], []
        for group in components(faces):
            feat = geometry([faces[i] for i in group], xyz, preview)
            feat['first_eid'] = min(elements[i][0] for i in group)
            shapes.append(feat)
        names = [ansa['parts'][i]['name'] for i in ap['parts']]
        result.append(dict(row=row, material=materials.get(int(row['mid']), ('', 0, 0)),
                           names=names+[ap['name'], props.get(pid, '')],
                           parts=','.join(ap['parts']), shapes=shapes, preview=preview))
    return result


# These signals are deliberately narrow. Generic MATL24/PSHELL, colour labels
# and elastic constants alone cannot establish the manufacturing process.
SHEET = re.compile(r'冲压|钣金|板金|STAMP(?:ING|ED)?\b|SHEET[ _-]*METAL|DEEP[ _-]*DRAWN', re.I)
OTHER = re.compile(r'铸造|铸件|压铸|挤压|挤出|型材|锻造|锻件|玻璃|塑料|刚体|刚性替代|'
                   r'(?<![A-Z])(?:RIGID|CASTING|CAST|EXTRUSION|EXTRUDED|GLASS|PLASTIC|'
                   r'FORGED|FORGING|RUBBER|ADHESIVE|GLUE)(?![A-Z])', re.I)
GRADE = re.compile(r'(?<![A-Z0-9])(?:HC\d+(?:/\d+)?(?:DP|LAD|MS)|B\d+HS|B280VK|DC0[1-7]|'
                   r'SPC[CDGE]|SAPH\d+|HR\d+)(?![A-Z0-9])', re.I)


def classify(names, mat, thickness, shapes):
    """Return (decision, explanation). A property with any doubtful patch stays open."""
    name, young, rho = mat
    text = ' '.join(n or '' for n in names)
    tags = text + ' ' + name
    sheet_name, other = SHEET.search(text), OTHER.search(tags)
    steel_grade = GRADE.search(name)
    steel = 180000 <= young <= 230000 and 7.4e-9 <= rho <= 8.2e-9
    al = 60000 <= young <= 82000 and 2.6e-9 <= rho <= 2.9e-9
    if sheet_name and other:
        return 'mixed', '钣金和非钣金标签同时出现，需逐件核查'
    if other:
        if steel_grade:
            return 'review', '非钣金标签与板材牌号冲突'
        return 'exclude', '非钣金标识 ' + other.group()
    reasons = []
    if not (steel or al) or (steel_grade and not steel):
        reasons.append('材料参数不符合已支持钢铝范围')
    if not sheet_name and not steel_grade:
        reasons.append('缺工艺或明确板材牌号')
    if not 0.35 <= thickness <= 3.5:
        reasons.append('超出自动筛选厚度范围')
    for g in shapes:
        if g['invalid'] or g['branches'] or not g['boundary']:
            reasons.append('退化、分叉或封闭网格')
        if g['n'] < 8 or g['width'] < 8*thickness or g['area'] < 100*thickness**2:
            reasons.append('小块或窄条')
        if g['aspect'] >= 5 and g['axial'] < .08:
            reasons.append('长直等截面嫌疑')
    if reasons or not shapes:
        return 'review', '；'.join(dict.fromkeys(reasons)) or '无几何数据'
    return 'sheet', ('零件工艺 ' + sheet_name.group() if sheet_name else '板材牌号 ' +
                     steel_grade.group()) + '，材料参数与各连通区几何一致'


def write_csv(path, rows, fields):
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        out = csv.DictWriter(f, fieldnames=fields)
        out.writeheader()
        out.writerows(rows)


def report(data, dest):
    dest.mkdir(parents=True, exist_ok=True)
    results, patches = [], []
    for item in data:
        row = item['row'].copy()
        mat, names, shapes = item['material'], item['names'], item['shapes']
        cls, reason = classify(names, mat, float(row['thickness_mm']), shapes)
        if ',' in item['parts'] and cls != 'mixed':
            cls, reason = 'review', '同一属性跨多个 ANSA 零件，需逐件核对'
        if row['classification'] != 'review' or row.get('evidence'):
            raise ValueError('请从原始未审查清单生成建议，不能覆盖人工决定')
        row.update(classification=cls, evidence=reason, material=mat[0], E_MPa=mat[1],
                   rho_t_mm3=mat[2], ansa_parts=item['parts'],
                   ansa_names=' | '.join(dict.fromkeys(names[:-1])), prop_name=names[-1],
                   components=len(shapes), area_m2=round(sum(g['area'] for g in shapes)/1e6, 6),
                   min_width_mm=min(g['width'] for g in shapes),
                   max_aspect=max(g['aspect'] for g in shapes))
        results.append(row)
        for g in shapes:
            patches.append(dict(pid=row['pid'], **g))
    todo = [x for x in results if x['classification'] in ('mixed', 'review')]
    write_csv(dest/'classified.csv', results, results[0].keys())
    write_csv(dest/'needs_confirmation.csv', todo, results[0].keys())
    write_csv(dest/'components.csv', patches, patches[0].keys())
    bundle = [dict(row=r, shapes=item['shapes'], preview=item['preview'])
              for r, item in zip(results, data)]
    payload = json.dumps(bundle, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')
    template = Path(__file__).resolve().parents[1] / 'assets' / 'sheet_review.html'
    (dest/'review.html').write_text(template.read_text(encoding='utf-8-sig').replace(
        '__MODEL__', payload), encoding='utf-8')
    print('PID', len(results), 'components', len(patches), Counter(r['classification'] for r in results))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for opt in ('config', 'ansa', 'out'):
        parser.add_argument('--'+opt, required=True, type=Path)
    args = parser.parse_args()
    try:
        import numpy  # noqa: F401
    except ImportError:
        parser.error('请在离线分析环境安装 numpy')
    cfg = json.loads(args.config.read_text(encoding='utf-8-sig'))
    if cfg.get('units') != 'mm-tonne':
        raise ValueError('需要明确 mm-tonne 单位')
    source = args.config.parent / cfg['sheet_inventory']
    if source.resolve() in {(args.out / n).resolve() for n in (
            'classified.csv', 'needs_confirmation.csv', 'components.csv', 'review.html')}:
        raise ValueError('输出目录不能覆盖输入清单')
    with source.open(encoding='utf-8-sig') as fh:
        rows = list(csv.DictReader(fh))
    data = extract(cfg['model'], json.loads(args.ansa.read_text(encoding='utf-8-sig')), rows)
    report(data, args.out)


if __name__ == '__main__':
    main()
