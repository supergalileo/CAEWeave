"""Regression fixtures for dependency audit and constrained sliver repair."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'seam_solver_prep.py'
spec = importlib.util.spec_from_file_location('seam_solver_prep', SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

DECK = '''BEGIN BULK
GRID,1,,0.,0.,0.
GRID,2,,0.,5.,0.
GRID,3,,0.2,5.,0.
GRID,4,,5.,0.,0.
GRID,5,,5.,5.,0.
GRID,6,,0.,5.,2.
GRID,7,,0.,5.,4.
CTRIA3,101,1,1,2,3
CQUAD4,102,1,1,3,5,4
PSHELL,1,1,2.,1,1.,1
MAT1,1,210000.,,0.3,7.85E-9
RBE2,201,2,123,6
RBE2,202,6,123,7
RBE2,203,7,123,6
ENDDATA
'''


class TestPreflight(unittest.TestCase):
    def test_audit_identifies_duplicate_chain_and_sliver(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'weld.nas'
            p.write_text(DECK)
            report = mod.audit(mod.nas.read_deck(p), mod._rigids(mod.nas.read_cards(p)))
            self.assertFalse(report['ok'])
            self.assertEqual(report['duplicate_dependent_dofs'], 3)
            self.assertEqual(report['dependent_master_nodes'], 2)
            self.assertEqual([s['element'] for s in report['slivers']], [101])

    def test_explicit_repairs_produce_a_fresh_readable_assembly(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p, out, report = root / 'weld.nas', root / 'prepared.nas', root / 'audit.json'
            p.write_text(DECK)
            self.assertEqual(mod.main([str(p), '--out', str(out), '--rigid-6dof',
                                       '--repair-slivers', '--report', str(report)]), 0)
            self.assertEqual(p.read_text(), DECK)
            result = json.loads(report.read_text())
            self.assertEqual(result['sliver_repairs'][0]['collapsed_node'], 3)
            deck = mod.nas.read_deck(out)
            self.assertNotIn(3, deck['nodes'])
            self.assertEqual(deck['quads'][102][1], [1, 2, 5, 4])
            rigids = mod._rigids(mod.nas.read_cards(out))
            self.assertEqual(len(rigids), 1)
            self.assertEqual(rigids[0][2], '123456')
            self.assertTrue(mod.audit(deck, rigids)['ok'])

    def test_does_not_collapse_a_welded_endpoint_or_a_large_short_edge(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'weld.nas'
            p.write_text(DECK)
            cards = mod.nas.read_cards(p)
            rigids = mod._rigids(cards) + [(204, 3, '123', [7])]
            deck = mod.nas.read_deck(p)
            self.assertEqual(mod.repair_slivers(deck, rigids), [])
            self.assertEqual(mod.repair_slivers(deck, mod._rigids(cards), max_edge=.1), [])
            self.assertIn(101, deck['tris'])

    def test_long_rigid_continuation_readback(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'rbe2.nas'
            values = [31, 1, '123456', *range(2, 16)]
            p.write_text('BEGIN BULK\n' + mod._free_card('RBE2', values) + '\nENDDATA\n')
            self.assertEqual(mod._rigids(mod.nas.read_cards(p))[0], (31, 1, '123456', list(range(2, 16))))


if __name__ == '__main__':
    unittest.main(verbosity=2)
