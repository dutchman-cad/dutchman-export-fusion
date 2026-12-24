#!/usr/bin/env python3
"""Check where each SolidCraft sheet.flange position puts the bend, on a 40 x 30 mm sheet.

For each position, bend angle, flip and picked face it flanges the front edge of the sheet,
then compares the volume and bounding box with the closed-form values. It measures only
SolidCraft: it shows what a Fusion bend position would have to build to map onto each one.

The five positions pass on SolidCraft 0.61.0 and 0.62.0 (bounding box within 1e-6 mm, volume
within 1e-6 relative). Fusion's Tangent to Side and Legacy, each a position and an offset, are
checked on a 1 mm sheet as well; they haven't been run yet.

    python3 scripts/measure-flange-positions.py --cli path/to/solidcraft-cli
"""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

LENGTH, WIDTH, RADIUS, HEIGHT = 40, 30, 2, 12
THICKNESS = 2
OUTER = RADIUS + THICKNESS
# How far inside the picked edge each position starts the bend, for a bend angle in radians.
INSET = {
    'inside': lambda a: OUTER * math.tan(a / 2),
    'outside': lambda a: 0.0,
    'middle': lambda a: OUTER * math.tan(a / 2) / 2,
    'material_outside': lambda a: RADIUS * math.tan(a / 2),
    'tangent': lambda a: OUTER * math.sin(min(a, math.pi / 2)),
    # Fusion's own, as the add-in writes them (docs/fusion-bend-positions.md).
    'Tangent to Side': lambda a: OUTER,
    'Legacy': lambda a: RADIUS * math.tan(a / 2) + THICKNESS / math.sin(a),
}
# The position and the offset that the add-in writes for Fusion's own.
WRITTEN = {
    'Tangent to Side': ('tangent', lambda a: -OUTER * (1 - math.sin(min(a, math.pi / 2)))),
    'Legacy': ('material_outside', lambda a: -THICKNESS / math.sin(a)),
}


def expected(position, angle, down):
    """Volume and bounding box of the sheet with one flange on its y = 0 edge."""
    turn = math.radians(angle)
    inset = INSET[position](turn)
    # The height is measured from the outer virtual sharp, so the flat leg is what is left.
    leg = HEIGHT - OUTER * math.tan(turn / 2)
    volume = LENGTH * ((WIDTH - inset) * THICKNESS + turn * (RADIUS + THICKNESS / 2) * THICKNESS
                       + leg * THICKNESS)
    # Cross section as (distance out past the edge, height above the sheet's lower face),
    # for a flange bending up: the bend turns about (-inset, OUTER).
    out, up = [-WIDTH, -inset], [0.0, THICKNESS]
    for radius in (RADIUS, OUTER):
        stations = [0.0, turn] + ([math.pi / 2] if turn > math.pi / 2 else [])
        for station in stations:
            out.append(-inset + radius * math.sin(station))
            up.append(OUTER - radius * math.cos(station))
        out.append(-inset + radius * math.sin(turn) + leg * math.cos(turn))
        up.append(OUTER - radius * math.cos(turn) + leg * math.sin(turn))
    low, high = min(up), max(up)
    if down:
        low, high = THICKNESS - high, THICKNESS - low
    return volume, [0, -max(out), low], [LENGTH, -min(out), high]


def main():
    global THICKNESS, OUTER
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cli', type=Path, required=True)
    cli = parser.parse_args().cli.resolve()
    out = Path(tempfile.mkdtemp(prefix='flange-positions-'))
    cases, failed, worst_volume, worst_box = 0, 0, 0.0, 0.0
    for thickness, position in [(2, name) for name in INSET] + [(1, name) for name in WRITTEN]:
        THICKNESS, OUTER = thickness, RADIUS + thickness
        name, offset = WRITTEN.get(position, (position, lambda a: 0.0))
        for angle in (60, 90, 120):
            for flip in (False, True):
                for pick in (0, THICKNESS):
                    commands = [
                        dict(command='sketch.create', params=dict(plane='XY', name='S')),
                        dict(command='sketch.rectangle.two_point', params=dict(p0=[0, 0], p1=[LENGTH, WIDTH])),
                        dict(command='sketch.finish', params={}),
                        dict(command='sheet.manage_rules', params=dict(
                            name='R', thickness=THICKNESS, bend_radius=RADIUS, k_factor=0.44)),
                        dict(command='sheet.flange', params=dict(type='base', sketch='S', rule='R')),
                        dict(command='sheet.flange', params=dict(
                            type='edge', edges=[[LENGTH / 2, 0, pick]], height=HEIGHT, angle=angle,
                            radius=RADIUS, position=name, offset=offset(math.radians(angle)), flip=flip,
                            bend_relief_shape='tear')),
                        dict(command='inspect.measure', params={})]
                    script, results = out / 's.json', out / 'r.json'
                    script.write_text(json.dumps(dict(commands=commands)))
                    results.unlink(missing_ok=True)
                    run = subprocess.run([str(cli), 'run', str(script), '--results', '--json-out', str(results)],
                                         capture_output=True, text=True)
                    label = f'{position} T={thickness} {angle} flip={flip} face={pick}'
                    cases += 1
                    if run.returncode:
                        failed += 1
                        print(label, 'CLI failed:', run.stderr[-300:])
                        continue
                    body = json.loads(results.read_text())[-1]['bodies'][0]
                    # The picked face sets which way the flange bends; flip reverses it.
                    volume, low, high = expected(position, angle, flip != (pick == 0))
                    volume_error = abs(body['volume_mm3'] / volume - 1)
                    got = body['bbox']['min'] + body['bbox']['max']
                    box_error = max(abs(a - b) for a, b in zip(got, low + high))
                    worst_volume, worst_box = max(worst_volume, volume_error), max(worst_box, box_error)
                    if volume_error > 1e-6 or box_error > 1e-6 or not body['closed']:
                        failed += 1
                        print(label, 'volume', body['volume_mm3'], 'want', volume, 'box', got, 'want', low + high)
    print(f'{cases} cases, {failed} failed, worst relative volume error {worst_volume:.1e}, '
          f'worst bounding box error {worst_box:.1e} mm')
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
