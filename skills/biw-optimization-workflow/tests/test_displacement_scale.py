import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from displacement_scale import div_color


class TestDisplacementScale(unittest.TestCase):
    def test_limits_and_clipping(self):
        for x in (-2, -1):
            self.assertEqual(div_color(x), (33, 102, 172))
            self.assertEqual(div_color(-x), (178, 24, 43))

    def test_zero_is_continuous(self):
        for x in (-1e-6, 0, 1e-6):
            self.assertEqual(div_color(x), (247, 247, 247))

    def test_intensity_increases_with_magnitude(self):
        for sign in (-1, 1):
            colors = [div_color(sign * i / 100) for i in range(101)]
            for a, b in zip(colors, colors[1:]):
                self.assertTrue(all(u >= v for u, v in zip(a, b)), (a, b))


if __name__ == "__main__":
    unittest.main()
