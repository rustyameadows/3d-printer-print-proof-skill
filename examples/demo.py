"""Generate synthetic landscape paths for Print Proof. Preview only, never print."""

import argparse
from math import cos, hypot, pi, sin, sqrt, tau
from pathlib import Path


def landscape(fine):
    lines = ["; SYNTHETIC VISUALIZATION ONLY. DO NOT PRINT.",
             "; filament_colour = #F5E5C6;#006867;#E54F27;#E59E12", "G90", "M83"]
    stroke = 0.36 if fine else 0.64
    height = 0.16

    def path(points, width=0.42):
        # Rounded bead area divided by the cross section of 1.75 mm filament.
        flow = (width - height * (1 - pi / 4)) * height / (pi * 0.875**2)
        (x, y), *rest = points
        lines.append(f";WIDTH:{width}\nG1 X{x:.4f} Y{y:.4f}")
        for u, v in rest:
            e = hypot(u - x, v - y) * flow
            lines.append(f"G1 X{u:.4f} Y{v:.4f} E{e:.6f}")
            x, y = u, v

    def layer(i):
        z = round(i * height, 3)
        lines.append(f";LAYER_CHANGE\n;Z:{z}\n;HEIGHT:{height}\nG1 Z{z}")

    # A rounded 40 × 28 mm ivory tile with alternating raster directions.
    for i in range(1, 7):
        layer(i)
        lines.append("T0")
        for radius in (2.8, 2.4):
            loop = []
            for corner, (x, y) in enumerate([(37, 25), (3, 25), (3, 3), (37, 3)]):
                for j in range(13):
                    a = (corner + j / 12) * pi / 2
                    loop.append((x + radius * cos(a), y + radius * sin(a)))
            path(loop + loop[:1])
        w, h = (28, 40) if i % 2 else (40, 28)
        for row in range(2, int(h / 0.4) - 2):
            y = 0.4 * row + 0.2
            offset = max(0, 3 - min(y, h - y))
            inset = 3 - sqrt(2.12**2 - offset**2)
            ends = (inset, w - inset) if row % 2 else (w - inset, inset)
            path([(y, x) if i % 2 else (x, y) for x in ends])

    for i in (7, 8):
        layer(i)
        lines.append("T2")
        for ring in range(11):
            r = 0.2 + ring * 0.4
            path([(26 + r * cos(j * tau / 96), 18 + r * sin(j * tau / 96))
                  for j in range(97)])
        lines.append("T3")
        for ray in range(-2, 19):
            a = ray * pi / 16
            path([(26 + r * cos(a), 18 + r * sin(a))
                  for r in (5.4, 6.65 if ray % 2 else 7.6)], stroke)
        for x, y, length in [(4, 21, 7), (7, 22.4, 8), (9, 23.8, 3.5)]:
            path([(x, y), (x + length, y)], stroke)

        # Nested ridges compress gently toward the bottom of the composition.
        for tool, rows in [(1, (0, 1, 2, 3, 7, 8, 9)), (3, (4,)), (2, (5, 6))]:
            lines.append(f"T{tool}")
            for row in rows:
                crest = [(x, 13 - row * 1.04 + (3.1 - row * 0.22) * sin((x - 1) / 5.2))
                         for x in (2.6 + j * 0.2 for j in range(175))]
                path(crest, stroke)
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fine", action="store_true", help="Reduce relief strokes from 0.64 to 0.36 mm.")
    args = parser.parse_args()
    args.output.write_text(landscape(args.fine), encoding="ascii")
