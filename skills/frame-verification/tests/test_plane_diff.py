import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import plane_diff


class PlaneTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.a, self.b = (Path(temp.name) / name for name in ('a', 'b'))
        for root in (self.a, self.b):
            root.mkdir()
            self.put(root, 'hdr', 'RGBA16_SFLOAT', [0, 2, 3, 1, 4, 5, 6, 1])
            self.put(root, 'depth', 'D32_SFLOAT', [1, 0])

    def put(self, root, plane, fmt, data, frames=(9,)):
        meta = dict(width=2, height=1, format=fmt, frames=frames)
        (root / f'{plane}_meta.json').write_text(json.dumps(meta))
        for n in frames:
            np.array(data, dtype=plane_diff.FORMATS[fmt][0]).tofile(root / f'{plane}_frame{n}.bin')

    def check(self, code, *args, plane='hdr'):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            actual = plane_diff.main([str(self.a), str(self.b), '--plane', plane, *args])
        result = json.loads(out.getvalue(), parse_constant=self.fail)
        self.assertEqual(code, actual, result)
        self.assertEqual(result['ok'], code == 0)
        return result.get('frames', [])

    def test_hdr_alpha_and_relative_error(self):
        self.check(0, '--expect-seq', '9')
        self.put(self.b, 'hdr', 'RGBA16_SFLOAT', [0, 2, 3, 1, 4, 5, 6, 1.5])
        row = self.check(1)[0]
        self.assertEqual((row['max_abs'], row['mae'], row['outside_over_px']), (.5, .0625, 1))
        self.assertAlmostEqual(row['rmse'], np.sqrt(.25/8))
        self.check(0, '--rtol', '.5')
        self.check(1, '--rtol', '.49')
        self.check(2, '--atol', 'nan')

    def test_nonfinite_even_when_identical(self):
        for root in (self.a, self.b):
            self.put(root, 'hdr', 'RGBA16_SFLOAT', [0, 2, 3, 1, np.inf, np.nan, 6, 1])
        self.assertEqual(self.check(1)[0]['nonfinite_a_px'], 1)
        self.check(0, '--valid', 'depth')
        self.put(self.a, 'depth', 'D32_SFLOAT', [1, np.nan])
        self.check(2, '--valid', 'depth')

    def test_opaque_validity(self):
        for root in (self.a, self.b):
            self.put(root, 'payload', 'ClosureBase16', [0]*31 + [int(root == self.b)])
        self.check(1, plane='payload')
        self.check(0, '--valid', 'depth', plane='payload')
        self.check(2, '--atol', '1', plane='payload')
        self.put(self.b, 'depth', 'D32_SFLOAT', [1, 1])
        self.assertEqual(self.check(1, '--valid', 'depth')[0]['valid_mismatch_px'], 1)
        self.check(1, '--valid', 'depth', '--valid-gt', '1')

    def test_scope_requires_change_and_rejects_spill(self):
        scope = ('--scope', str(self.a / 'depth'))
        self.check(1, *scope)
        self.put(self.b, 'hdr', 'RGBA16_SFLOAT', [1, 2, 3, 1, 4, 5, 6, 1])
        self.assertEqual(self.check(0, *scope)[0]['inside_over_px'], 1)
        self.put(self.b, 'hdr', 'RGBA16_SFLOAT', [1]*8)
        self.assertEqual(self.check(1, *scope)[0]['outside_over_px'], 1)
        self.put(self.a, 'depth', 'D32_SFLOAT', [1, 0], (9, 10))
        self.check(2, *scope)

    def test_mv_temporal(self):
        for root in (self.a, self.b):
            self.put(root, 'mv', 'RG32_SFLOAT', [-1, 1, 0, 0], (10, 9))
        opts = ('--temporal-atol', '0', '--atol', '1')
        self.check(0, *opts, plane='mv')
        np.array([-1, 0, 0, 0], '<f4').tofile(self.b / 'mv_frame10.bin')
        row = self.check(1, *opts, plane='mv')[1]
        self.assertEqual((row['seq'], row['outside_over_px'], row['delta']['max_abs']), (10, 0, 1))
        self.check(2, *opts)

    def test_snorm(self):
        for root in (self.a, self.b):
            self.put(root, 'normal', 'RG16_SNORM', [-32768, 0, 0, 32767] if root == self.a else [-32767, 1, 0, 32767])
        self.assertAlmostEqual(self.check(1, plane='normal')[0]['max_abs'], 1/32767)

    def test_files_and_manifest(self):
        self.check(2, '--expect-seq', '9,10')
        self.put(self.a, 'hdr', 'RGBA16_SFLOAT', [0]*8, (9, 9))
        self.check(2)
        self.put(self.a, 'hdr', 'RGBA16_SFLOAT', [0]*8, (9, 10))
        self.check(2)
        (self.a / 'hdr_frame10.bin').unlink()
        self.check(2)
        self.put(self.a, 'hdr', 'RGBA16_SFLOAT', [0]*8)
        (self.a / 'hdr_frame09.bin').write_bytes(bytes(16))
        self.check(2)

    def test_bad_layout_and_hash(self):
        self.put(self.b, 'hdr', 'RG32_SFLOAT', [0]*4)
        self.check(2)
        self.put(self.b, 'hdr', 'RGBA16_SFLOAT', [0]*9)
        self.check(2)
        self.put(self.b, 'hdr', 'RGBA16_SFLOAT', [0]*8)
        path = self.b / 'hdr_meta.json'
        path.write_text(json.dumps(dict(json.loads(path.read_text()), sha256={'9': 'wrong'})))
        self.check(2)


if __name__ == '__main__':
    unittest.main()
