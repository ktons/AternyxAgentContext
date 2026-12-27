"""Double precision GGX controls. Incoming radiance and all directions use linear units."""
import argparse
import json
import math
import struct


def schlick(c, f0):
    return f0 + (1 - f0) * (1 - min(1.0, max(0.0, c))) ** 5


def smith(c, alpha):
    return 2 * c / (c + math.hypot(c, alpha * math.sqrt(max(0, 1 - c*c))))


def furnace(nov, alpha, f0, steps):
    # Sample GGX visible normals (Heitz 2018). In the reflected hemisphere
    # the directional estimator reduces to F(V.H) G1(L) for separable Smith.
    # Rejected directions contribute zero, do not renormalize accepted samples.
    vx = math.sqrt(1 - nov*nov)
    length = math.hypot(alpha * vx, nov)
    x, z = alpha * vx / length, nov / length
    s = 0.5 * (1 + z)
    angles = [math.tau * (j + 0.5) / steps for j in range(steps)]
    circle = [(math.cos(a), math.sin(a)) for a in angles]
    rows = []
    for i in range(steps):
        radius = math.sqrt((i + 0.5) / steps)
        row = []
        for ca, sa in circle:
            t = radius * ca
            b = (1 - s) * math.sqrt(1 - t*t) + s * radius * sa
            h = math.sqrt(max(0, 1 - t*t - b*b))
            hx, hy, hz = alpha * (h*x - b*z), alpha*t, max(0, h*z + b*x)
            inv = 1 / math.hypot(hx, hy, hz)
            voh = (vx*hx + nov*hz) * inv
            nol = min(1, 2 * voh * hz * inv - nov)
            if nol > 0:
                row.append(schlick(voh, f0) * smith(nol, alpha))
        rows.append(math.fsum(row))
    return math.fsum(rows) / (steps * steps)


def half(value):
    try:
        return struct.unpack('<e', struct.pack('<e', float(value)))[0]
    except OverflowError:
        return None


def evaluate(roughness, nov, f0, steps):
    if not (0 <= roughness <= 1 and 0 < nov <= 1 and 0 <= f0 <= 1 and 2 <= steps <= 2048):
        raise ValueError('roughness, f0 in [0,1], nov in (0,1], steps in [2,2048]')
    alpha = max(roughness**2, 0.001)
    # Unit directional input. H=N and NoL=NoV. This is not a hemisphere integral.
    mirror = schlick(nov, f0) * smith(nov, alpha)**2 / (4 * math.pi * alpha**2 * nov)
    coarse = furnace(nov, alpha, f0, steps)
    fine = furnace(nov, alpha, f0, 2 * steps)
    return dict(roughness=roughness, nov=nov, f0=f0, alpha=alpha, steps=steps,
                mirror_brdf_times_nol=mirror, half_rne=half(mirror), half_overflow=half(mirror) is None,
                half_if_clamped=half(min(mirror, 65504)), furnace_coarse=coarse, furnace_fine=fine,
                refinement_delta=abs(fine - coarse))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roughness', type=float, default=0.04)
    parser.add_argument('--nov', type=float, default=0.1)
    parser.add_argument('--f0', type=float, default=0.04)
    parser.add_argument('--steps', type=int, default=128, help='grid width, repeated at double resolution')
    args = parser.parse_args()
    try:
        print(json.dumps(evaluate(**vars(args)), indent=2, allow_nan=False))
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
