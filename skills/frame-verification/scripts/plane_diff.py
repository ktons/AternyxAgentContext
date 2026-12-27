"""Strict numeric A/B comparison for tightly packed little-endian render planes."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys

import numpy as np


# Storage type, components, normalization divisor. Opaque payloads stay byte arrays.
FORMATS = {
    'RGBA8': ('u1', 4, 1), 'BGRA8': ('u1', 4, 1), 'R8': ('u1', 1, 1),
    'D32_SFLOAT': ('<f4', 1, 1), 'ClosureBase16': ('u1', 16, 1),
}
for stride in (4, 8, 12, 16, 24, 32, 64):
    FORMATS[f'BYTES{stride}'] = ('u1', stride, 1)
for layout in ('R', 'RG', 'RGB', 'RGBA'):
    for bits in (16, 32):
        FORMATS[f'{layout}{bits}_SFLOAT'] = (f'<f{bits // 8}', len(layout), 1)
    for bits in (8, 16):
        FORMATS[f'{layout}{bits}_SNORM'] = (f'<i{bits // 8}', len(layout), 2**(bits-1)-1)
        FORMATS[f'{layout}{bits}_UNORM'] = (f'<u{bits // 8}', len(layout), 2**bits-1)
        FORMATS[f'{layout}{bits}_UINT'] = (f'<u{bits // 8}', len(layout), 1)


def unique_fields(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f'duplicate metadata key {key}')
        obj[key] = value
    return obj


class Plane:
    def __init__(self, prefix: Path):
        self.prefix = prefix
        path = prefix.with_name(prefix.name + '_meta.json')
        meta = json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique_fields)
        if not isinstance(meta, dict):
            raise ValueError(f'{path}: expected object')
        self.size = (meta.get('width'), meta.get('height'))
        if any(type(n) is not int or n <= 0 for n in self.size):
            raise ValueError(f'{path}: invalid size')
        self.fmt = meta.get('format')
        self.semantics = meta.get('semantics')
        if not isinstance(self.fmt, str) or self.fmt not in FORMATS:
            raise ValueError(f'{path}: unsupported format {self.fmt}')
        dtype, self.channels, self.divisor = FORMATS[self.fmt]
        self.dtype = np.dtype(dtype)
        self.nbytes = math.prod(self.size) * self.channels * self.dtype.itemsize
        frames = meta.get('frames')
        if (not isinstance(frames, list) or not frames or
                any(type(n) is not int or n < 0 for n in frames) or len(set(frames)) != len(frames)):
            raise ValueError(f'{path}: invalid, empty or duplicate frames')
        self.seqs = sorted(frames)
        self.hashes = meta.get('sha256', {})
        if 'sha256' in meta and (not isinstance(self.hashes, dict) or
                                 set(self.hashes) != set(map(str, frames))):
            raise ValueError(f'{path}: invalid sha256 manifest')
        self.files = {}
        pattern = re.compile(re.escape(prefix.name) + r'_frame([0-9]+)\.bin')
        for file in prefix.parent.iterdir():
            match = pattern.fullmatch(file.name)
            if not match:
                continue
            seq = int(match[1])
            if seq in self.files:
                raise ValueError(f'{prefix}: duplicate seq {seq}')
            if not file.is_file() or file.stat().st_size != self.nbytes:
                raise ValueError(f'{file}: expected {self.nbytes} bytes')
            self.files[seq] = file
        if sorted(self.files) != self.seqs:
            raise ValueError(f'{prefix}: declared/file seq mismatch {sorted(set(frames) ^ self.files.keys())}')

    def align(self, other, same_type=True):
        if self.size != other.size or self.seqs != other.seqs:
            raise ValueError(f'{self.prefix} vs {other.prefix}: size or seq mismatch')
        if same_type and (self.fmt, self.semantics) != (other.fmt, other.semantics):
            raise ValueError(f'{self.prefix} vs {other.prefix}: format or semantics mismatch')

    def read(self, seq):
        path = self.files[seq]
        data = path.read_bytes()
        if len(data) != self.nbytes:
            raise ValueError(f'{path}: size changed')
        if self.hashes and hashlib.sha256(data).hexdigest() != self.hashes[str(seq)]:
            raise ValueError(f'{path}: sha256 mismatch')
        values = np.frombuffer(data, self.dtype).reshape(-1, self.channels)
        if self.divisor != 1:
            values = np.maximum(-1., values.astype(np.float64) / self.divisor)
        return values

    def mask(self, seq, threshold=0):
        if self.channels != 1:
            raise ValueError(f'{self.prefix}: mask must have one channel')
        values = self.read(seq)[:, 0]
        if not np.isfinite(values).all():
            raise ValueError(f'{self.prefix} seq {seq}: nonfinite mask')
        return values > threshold


def measure(a, b, valid, scope, atol, rtol):
    """Count pixels once, compute error moments over all finite valid components."""
    bad_a = ~np.isfinite(a).all(axis=1)
    bad_b = ~np.isfinite(b).all(axis=1)
    usable = valid & ~(bad_a | bad_b)
    inside = outside = 0
    peak = mae = rmse = None
    if usable.any():
        # Chunk wide payloads so memory does not scale with a float64 copy of the frame.
        peak = total = squares = 0.
        for start in range(0, len(a), 65536):
            block = slice(start, start + 65536)
            keep = usable[block]
            if not keep.any():
                continue
            ref = a[block][keep].astype(np.float64)
            err = np.abs(b[block][keep] - ref)
            peak = max(peak, float(err.max()))
            total += float(err.sum())
            squares += float(np.square(err).sum())
            over = (err > (atol + rtol * np.abs(ref) if rtol else atol)).any(axis=1)
            target = scope[block][keep]
            inside += int((over & target).sum())
            outside += int((over & ~target).sum())
        count = int(usable.sum()) * a.shape[1]
        mae, rmse = total / count, math.sqrt(squares / count)
    return dict(valid_px=int(valid.sum()), finite_valid_px=int(usable.sum()),
                nonfinite_a_px=int((bad_a & valid).sum()), nonfinite_b_px=int((bad_b & valid).sum()),
                scope_px=int((scope & valid).sum()), inside_over_px=inside, outside_over_px=outside,
                max_abs=peak, mae=mae, rmse=rmse,
                ok=bool(valid.any() and np.array_equal(valid, usable) and outside == 0))


def compare(args):
    for name in ('plane', 'valid'):
        value = getattr(args, name)
        if value is not None and (not value or Path(value).name != value or value == '..'):
            raise ValueError(f'invalid {name} prefix')
    for value in (args.atol, args.rtol, args.temporal_atol):
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError('tolerances must be finite and nonnegative')
    if not math.isfinite(args.valid_gt) or (args.valid_gt and not args.valid):
        raise ValueError('invalid valid threshold')
    a, b = (Plane(root / args.plane) for root in (args.a, args.b))
    a.align(b)
    if args.expect_seq is not None and sorted(map(int, args.expect_seq.split(','))) != a.seqs:
        raise ValueError(f'expected seq {args.expect_seq}, got {a.seqs}')
    temporal = args.temporal_atol is not None
    opaque = a.fmt == 'ClosureBase16' or a.fmt.startswith('BYTES') or a.fmt.endswith('_UINT')
    if opaque and (args.atol or args.rtol or temporal):
        raise ValueError('opaque and UINT planes require exact comparisons')
    if temporal and (args.scope or len(a.seqs) < 2 or a.seqs[-1]-a.seqs[0]+1 != len(a.seqs)):
        raise ValueError('temporal comparison requires consecutive frames without scope')
    if args.valid:
        va, vb = (Plane(root / args.valid) for root in (args.a, args.b))
        va.align(vb)
        a.align(va, same_type=False)
    if args.scope:
        target = Plane(args.scope)
        a.align(target, same_type=False)
    rows = []
    previous = None
    for seq in a.seqs:
        x, y = a.read(seq), b.read(seq)
        if args.valid:
            left, right = va.mask(seq, args.valid_gt), vb.mask(seq, args.valid_gt)
            mismatch = int((left ^ right).sum())
            valid = left & right
        else:
            mismatch = 0
            valid = np.ones(len(x), dtype=bool)
        scope = target.mask(seq) if args.scope else np.zeros(len(x), dtype=bool)
        stats = measure(x, y, valid, scope, args.atol, args.rtol)
        stats.update(seq=seq, valid_mismatch_px=mismatch)
        stats['ok'] &= mismatch == 0 and (not args.scope or stats['inside_over_px'] > 0)
        if temporal:
            if previous is not None:
                px, py, pv = previous
                with np.errstate(invalid='ignore'):
                    dx = np.subtract(x, px, dtype=np.float64)
                    dy = np.subtract(y, py, dtype=np.float64)
                delta = measure(dx, dy, valid & pv, scope, args.temporal_atol, 0)
                stats['delta'] = delta
                stats['ok'] &= delta['ok']
                del dx, dy
            previous = x, y, valid
        rows.append(stats)
    return dict(options=vars(args), size=a.size, format=a.fmt, semantics=a.semantics,
                frames=rows, ok=all(r['ok'] for r in rows))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('a', type=Path, help='reference directory')
    parser.add_argument('b', type=Path, help='candidate directory')
    parser.add_argument('--plane', required=True, help='exact resource prefix within each directory')
    parser.add_argument('--expect-seq', help='complete comma-separated sequence list')
    parser.add_argument('--valid', help='scalar prefix in both directories, masks must agree')
    parser.add_argument('--valid-gt', type=float, default=0.)
    parser.add_argument('--scope', type=Path, help='independent scalar prefix path, require changes only here (>0)')
    parser.add_argument('--atol', type=float, default=0.)
    parser.add_argument('--rtol', type=float, default=0.)
    parser.add_argument('--temporal-atol', type=float, help='also check consecutive signed frame deltas')
    args = parser.parse_args(argv)
    try:
        result = compare(args)
        print(json.dumps(result, default=str, allow_nan=False))
        return 0 if result['ok'] else 1
    except (OSError, ValueError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc))))
        return 2


if __name__ == '__main__':
    sys.exit(main())
