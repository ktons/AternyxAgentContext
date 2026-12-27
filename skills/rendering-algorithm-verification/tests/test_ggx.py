import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from ggx_reference import evaluate, half


class GgxReference(unittest.TestCase):
    def test_analytic_rough_limit(self):
        # alpha=1, F=1 and normal incidence give integral from 0 to 1 of x/(1+x).
        r = evaluate(1, 1, 1, 64)
        self.assertAlmostEqual(r['furnace_fine'], 1 - math.log(2), delta=1e-5)
        self.assertAlmostEqual(r['mirror_brdf_times_nol'], 1 / (4 * math.pi))

    def test_smooth_grazing(self):
        r = evaluate(0.04, 0.1, 0.04, 64)
        self.assertAlmostEqual(r['mirror_brdf_times_nol'], 188621.46, delta=0.01)
        self.assertTrue(r['half_overflow'])
        self.assertIsNone(r['half_rne'])
        self.assertEqual(r['half_if_clamped'], 65504)
        self.assertAlmostEqual(r['furnace_fine'], 0.04 + 0.96 * 0.9**5, delta=0.002)

    def test_round_to_nearest(self):
        self.assertEqual(half(65519), 65504)
        self.assertIsNone(half(65520))

    def test_invalid_domain(self):
        for args in [(0, 0, 0, 8), (1.1, 1, 0, 8), (1, 1, math.nan, 8), (1, 1, 1, 1)]:
            with self.assertRaises(ValueError):
                evaluate(*args)
