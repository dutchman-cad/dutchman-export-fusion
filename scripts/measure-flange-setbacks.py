#!/usr/bin/env python3
"""Check SolidCraft's sheet.flange start_setback and end_setback on a 40 x 30 mm sheet.

For each sketch plane, base flange side, edge and picked face it flanges one edge with
unequal setbacks, then compares the stretch the new flange covers and the added volume
with the closed-form values. The exporter depends on this convention: start_setback is
at the end met first walking along the edge with the sheet on the left, seen from the
side the base flange's thickness grew to.

    python3 scripts/measure-flange-setbacks.py --cli path/to/solidcraft-cli
"""
import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'addin'))
from extract.geometry import _STANDARD  # noqa: E402

LENGTH, WIDTH, THICKNESS, RADIUS, HEIGHT = 40, 30, 2, 2, 10
START, END = 5, 12


def add(*vectors):
    return [sum(c) for c in zip(*vectors)]


def mul(scale, vector):
    return [scale * c for c in vector]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def planes():
    for name, (x, y, _) in _STANDARD.items():
        yield name, {'plane': name}, (0, 0, 0), x, y
    yield 'XZ+7', {'plane': 'XZ', 'offset': 7}, mul(7, _STANDARD['XZ'][2]), *_STANDARD['XZ'][:2]
    for label, origin, x, y in (('custom-down', (5, 6, 7), (0, 1, 0), (1, 0, 0)),
                                ('custom-tilt', (1, 2, 3), (1, 0, 0), (0, 0.6, 0.8))):
        yield label, {'plane': {'origin': list(origin), 'x_dir': list(x), 'y_dir': list(y)}}, origin, x, y


def stl_vertices(path):
    data = path.read_bytes()
    count = struct.unpack_from('<I', data, 80)[0]
    return [struct.unpack_from('<3f', data, 84 + 50 * i + 12 + 12 * k) for i in range(count) for k in range(3)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cli', type=Path, required=True)
    cli = parser.parse_args().cli.resolve()
    out = Path(tempfile.mkdtemp(prefix='flange-setbacks-'))
    corners = [(0, 0), (LENGTH, 0), (LENGTH, WIDTH), (0, WIDTH)]
    # name: (mid point, direction into the sheet, direction along the edge, edge length, opposite mid point)
    edges = {'v0': ((20, 0), (0, 1), (1, 0), LENGTH, (20, WIDTH)),
             'vW': ((20, WIDTH), (0, -1), (1, 0), LENGTH, (20, 0)),
             'u0': ((0, 15), (1, 0), (0, 1), WIDTH, (LENGTH, 15)),
             'uL': ((LENGTH, 15), (-1, 0), (0, 1), WIDTH, (0, 15))}
    variants = ((False, 90, 'inside', False), (True, 60, 'outside', False), (False, 90, 'inside', True))
    cases, failed, worst = 0, 0, 0.0
    for plane_name, sketch, origin, x, y in planes():
        for base_flip in (False, True):
            up = mul(-1 if base_flip else 1, cross(x, y))

            def at(u, v, w):
                return add(origin, mul(u, x), mul(v, y), mul(w, up))

            for edge_name, (mid, inward2, along2, length, opposite) in edges.items():
                inward = add(mul(inward2[0], x), mul(inward2[1], y))
                along = add(mul(along2[0], x), mul(along2[1], y))
                for pick in (0, THICKNESS):
                    for flip, angle, position, after_other in variants:
                        commands = [dict(command='sketch.create', params=dict(sketch, name='S'))]
                        commands += [dict(command='sketch.line', params=dict(
                            points=[corners[i], corners[(i + 1) % 4]], ids=[f'l{i + 1}'])) for i in range(4)]
                        commands += [
                            dict(command='sketch.finish', params={}),
                            dict(command='sheet.manage_rules', params=dict(
                                name='R', thickness=THICKNESS, bend_radius=RADIUS, k_factor=0.44)),
                            dict(command='sheet.flange', params=dict(
                                type='base', sketch='S', rule='R', flip=base_flip))]
                        flange = dict(type='edge', height=HEIGHT, radius=RADIUS, bend_relief_shape='tear')
                        if after_other:
                            commands.append(dict(command='sheet.flange', params=dict(
                                flange, edges=[at(*opposite, THICKNESS)])))
                        commands.append(dict(command='inspect.measure', params={}))
                        commands.append(dict(command='sheet.flange', params=dict(
                            flange, edges=[at(*mid, pick)], angle=angle, position=position, flip=flip,
                            start_setback=START, end_setback=END)))
                        commands.append(dict(command='inspect.measure', params={}))
                        script, results, mesh = out / 's.json', out / 'r.json', out / 'o.stl'
                        script.write_text(json.dumps(dict(commands=commands)))
                        run = subprocess.run([str(cli), 'run', str(script), '--results', '--json-out',
                                              str(results), '--out', str(mesh)], capture_output=True, text=True)
                        label = f'{plane_name} base_flip={base_flip} {edge_name} face={pick} {angle} {position}'
                        cases += 1
                        if run.returncode:
                            failed += 1
                            print(label, 'CLI failed:', run.stderr[-300:])
                            continue
                        measured = [r['bodies'][0] for r in json.loads(results.read_text())
                                    if isinstance(r, dict) and r.get('bodies') and isinstance(r['bodies'][0], dict)]
                        inner = dot(add(at(*mid, 0), mul(-1, origin)), inward)
                        stations = []
                        for vertex in stl_vertices(mesh):
                            offset = add(vertex, mul(-1, origin))
                            rise = dot(offset, up)
                            if (rise > THICKNESS + 1.5 or rise < -1.5) and dot(offset, inward) - inner < HEIGHT + 1:
                                stations.append(dot(offset, along))
                        walk = cross(inward, up)
                        want = (START, length - END) if dot(walk, along) > 0 else (END, length - START)
                        half = math.radians(angle) / 2
                        leg = HEIGHT - (RADIUS + THICKNESS) * math.tan(half)
                        taken = (RADIUS + THICKNESS) * math.tan(half) if position == 'inside' else 0
                        section = math.radians(angle) * (RADIUS + THICKNESS / 2) * THICKNESS
                        section += (leg - taken) * THICKNESS
                        exact = (length - START - END) * section
                        error = abs((measured[-1]['volume_mm3'] - measured[0]['volume_mm3']) / exact - 1)
                        worst = max(worst, error)
                        got = (min(stations), max(stations))
                        if (max(abs(a - b) for a, b in zip(want, got)) > 1e-3 or error > 1e-6
                                or not measured[-1]['closed']):
                            failed += 1
                            print(label, 'want', want, 'got', got, 'volume error', error)
    print(f'{cases} cases, {failed} failed, worst relative volume error {worst:.1e}')
    raise SystemExit(1 if failed else 0)


if __name__ == '__main__':
    main()
