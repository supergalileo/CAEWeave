"""Sheet screening must preserve uncertainty, including on shared properties."""
import sys
import importlib.util
import hashlib
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from classify_sheet import classify, components, geometry, verify_ansa, extract
import build_overlay as bo
from test_overlay import deck_lines


class Screening(unittest.TestCase):
    def setUp(self):
        self.geo = dict(n=500, branches=0, boundary=100, aspect=2, width=75,
                        axial=0.35, area=15000, invalid=0)
        self.steel = ('HC340/590DP', 210000, 7.85e-9)

    def label(self, name='CardColor:#112233', mat=None, shapes=None):
        return classify([name], mat or self.steel, 1.2, shapes or [self.geo])[0]

    def test_sheet_grade_and_geometry(self):
        self.assertEqual(self.label(), 'sheet')
        self.assertEqual(self.label(shapes=[self.geo, dict(self.geo, boundary=0)]), 'review')
        self.assertEqual(self.label(shapes=[dict(self.geo, branches=4)]), 'review')

    def test_placeholder_is_not_process_evidence(self):
        al = ('MATL24_95000014', 69000, 2.69e-9)
        self.assertEqual(self.label(mat=al), 'review')
        self.assertEqual(self.label('冲压件', al), 'sheet')
        self.assertEqual(self.label('EXTRUSION', al), 'exclude')
        self.assertEqual(self.label('CASTING', self.steel), 'review')
        self.assertEqual(self.label('冲压件/铸件', al), 'mixed')

    def test_ambiguous_material_and_profile(self):
        self.assertEqual(self.label(mat=('RIGID', 207000, 7.86e-9)), 'exclude')
        self.assertEqual(self.label(mat=('MATL003', 70000, 2.55e-9)), 'review')
        self.assertEqual(self.label(shapes=[dict(self.geo, aspect=9, axial=.01)]), 'review')

    def test_shared_vertex_not_shared_edge(self):
        parts = list(components([(1,2,3),(3,4,5),(4,5,6)]))
        self.assertEqual(sorted(len(p) for p in parts), [1,2])

    @unittest.skipUnless(importlib.util.find_spec('numpy'), 'optional geometry dependency')
    def test_geometry(self):
        xyz = {1:(0,0,0),2:(10,0,0),3:(10,10,0),4:(0,10,0)}
        feat = geometry([(1,2,3),(1,3,4)], xyz)
        self.assertAlmostEqual(feat['area'], 100.)
        self.assertEqual(feat['boundary'], 4)

    def test_bad_ansa_mapping(self):
        with self.assertRaises(ValueError):
            verify_ansa({'elements':1, 'parts':{'1':1}, 'eids_sha256':'wrong'}, [7], {'1':{}})

    @unittest.skipUnless(importlib.util.find_spec('numpy'), 'optional geometry dependency')
    def test_fixed_width_deck_and_ansa_id_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            deck = Path(directory) / 'fixture.fem'
            deck.write_text('\n'.join(deck_lines()) + '\n')
            lines, _ = bo.load_deck(deck)
            _, props, _, shells, bad, _ = bo.scan(lines)
            rows = [{k: str(v) for k, v in row.items()}
                    for row in bo.sheet_inventory(lines, shells, bad, props).values()]
            ansa = dict(deck_sha256=hashlib.sha256(deck.read_bytes()).hexdigest(),
                        parts={'9': {'name': 'STAMPED'}}, properties={})
            for pid, ids in [('10', '100,101'), ('20', '102')]:
                count = len(ids.split(','))
                ansa['properties'][pid] = dict(elements=count, name='PSHELL', parts={'9': count},
                    eids_sha256=hashlib.sha256(ids.encode()).hexdigest())
            items = extract(deck, ansa, rows)
            self.assertEqual(len(items), 2)
            self.assertEqual(items[0]['shapes'][0]['n'], 2)
            self.assertIn('STAMPED', items[0]['names'])


if __name__ == '__main__':
    unittest.main()
