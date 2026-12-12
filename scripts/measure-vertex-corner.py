"""Replay Fusion Vertex round corner reliefs with a released SolidCraft CLI."""
import argparse
import json
from pathlib import Path
import subprocess

# T, R, gap, height, angle, size, Fusion volume in mm^3 (synthetic 100 x 60 mm base).
VARIANTS = {
    'v0': (2, 1, .5, 20, 90, 4, 17300.397),
    'v1': (2, 2, .5, 20, 90, 4, 17157.641),
    'v2': (3, 1, .5, 20, 90, 4, 25271.752),
    'v3': (2, 1, .5, 30, 120, 4, 18499.219),
}


def commands(thickness, radius, gap, height, angle, size, shape, position, k):
    rule = dict(thickness=thickness, bend_radius=radius, gap=gap, k_factor=k,
                unfold_method='k_factor')
    points = [[0, 0], [100, 0], [100, 60], [0, 60]]
    out = [{'command': 'sketch.create', 'params': {'name': 'S', 'plane': 'XY'}}]
    out += [{'command': 'sketch.line',
             'params': {'ids': [f'l{i + 1}'], 'points': [points[i], points[(i + 1) % 4]]}}
            for i in range(4)]
    out += [{'command': 'sketch.finish', 'params': {}},
            {'command': 'sheet.manage_rules', 'params': dict(rule, name='R', bend_relief_shape='tear')},
            {'command': 'sheet.flange',
             'params': {'name': 'Base', 'type': 'base', 'rule': 'R', 'sketch': 'S', 'flip': False,
                        'profiles': [{'curves': ['l1', 'l2', 'l3', 'l4']}]}},
            {'command': 'sheet.flange',
             'params': {'name': 'Flange', 'type': 'edge', 'rule': 'R', 'angle': angle,
                        'radius': radius, 'height': height, 'height_from': 'outer',
                        'position': position, 'flip': False, 'bend_relief_shape': 'tear',
                        'corner_relief_shape': shape, 'corner_relief': size,
                        'edges': [[50, 60, thickness], [100, 30, thickness]]}},
            {'command': 'inspect.measure', 'params': {}},
            {'command': 'model.faces', 'params': {'body': 'Body1'}}]
    return {'commands': out}


def replay(cli, out, stem, script):
    source, result = out / f'{stem}.json', out / f'{stem}.results.json'
    source.write_text(json.dumps(script) + '\n')
    with (out / f'{stem}.log').open('w') as log:
        run = subprocess.run([str(cli.resolve()), 'run', str(source), '--results',
                              '--json-out', str(result)], stdout=log, stderr=log)
    if run.returncode:
        return None
    results = json.loads(result.read_text())
    return results[-2]['bodies'][0], results[-1]['faces']


def error_cell(got, fusion):
    if got is None:
        return 'refused'
    body = got[0]
    return f"{abs(body['volume_mm3'] / fusion - 1):.2e}/{body['kernel']['faces']}"


def sweep_k(cli, out):
    """Round relief at the Fusion size for every K-factor 0, 0.01, ... 1."""
    rows = []
    for i in range(101):
        row = {}
        for name, (t, r, gap, height, angle, size, fusion) in VARIANTS.items():
            body = replay(cli, out, f'k-{name}', commands(
                t, r, gap, height, angle, size, 'round', 'inside', i / 100))[0]
            row[name] = abs(body['volume_mm3'] / fusion - 1), body['kernel']['faces']
        rows.append((i / 100, row))
    print('variant,best_k,relative_error,kernel_faces,k_within_1e-4')
    for name in VARIANTS:
        k, row = min(rows, key=lambda item: item[1][name][0])
        within = [k for k, row in rows if row[name][0] <= 1e-4]
        span = f'{within[0]}..{within[-1]}' if within else 'none'
        print(f'{name},{k},{row[name][0]:.2e},{row[name][1]},{span}')
    print('k matching all four volumes:',
          [k for k, row in rows if all(error <= 1e-4 for error, _ in row.values())])


def joins(cli, out):
    """Round relief with each corner join choice, made in either order."""
    print('kind,covering_edge,' + ','.join(VARIANTS))
    for kind in ('butt', 'partial_overlap', 'full_overlap'):
        for first, second in (('l2', 'l3'), ('l3', 'l2')):
            cells = []
            for name, (t, r, gap, height, angle, size, fusion) in VARIANTS.items():
                script = commands(t, r, gap, height, angle, size, 'round', 'inside', .44)
                rim = lambda e: f'F3:top:F2:side:{e}|F3:bend.inner:F2:side:{e}'
                flange = next(c for c in script['commands'] if c['params'].get('type') == 'edge')
                flange['params']['corners'] = [dict(covering=rim(first), covered=rim(second), kind=kind)]
                cells.append(error_cell(replay(cli, out, f'join-{kind}-{first}-{name}', script), fusion))
            print(f'{kind},{first},' + ','.join(cells))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cli', type=Path)
    parser.add_argument('--shapes', default='round,notch,rectangular,tear')
    parser.add_argument('--positions', default='inside')
    parser.add_argument('--sizes', default='', help='comma list; default: the Fusion size')
    parser.add_argument('--cylinders', action='store_true')
    parser.add_argument('--sweep-k', action='store_true')
    parser.add_argument('--joins', action='store_true')
    args = parser.parse_args()
    out = Path(__file__).resolve().parents[1] / '.lane' / 'vertex-corner'
    out.mkdir(parents=True, exist_ok=True)
    if args.sweep_k:
        return sweep_k(args.cli, out)
    if args.joins:
        return joins(args.cli, out)
    print('variant,shape,position,size,volume_mm3,relative_error,kernel_faces')
    for name, (t, r, gap, height, angle, size, fusion) in VARIANTS.items():
        for position in args.positions.split(','):
            for shape in args.shapes.split(','):
                for s in [float(v) for v in args.sizes.split(',') if v] or [size]:
                    got = replay(args.cli, out, f'{name}-{shape}-{position}-{s:g}', commands(
                        t, r, gap, height, angle, s, shape, position, .44))
                    if got is None:
                        print(f'{name},{shape},{position},{s:g},refused,,')
                        continue
                    body, faces = got
                    assert body['closed']
                    volume = body['volume_mm3']
                    print(f"{name},{shape},{position},{s:g},{volume:.6f},"
                          f"{abs(volume / fusion - 1):.2e},{body['kernel']['faces']}")
                    if args.cylinders:
                        for face in faces:
                            c = face.get('cylinder')
                            if c:
                                print('  ', face['name'], round(c['radius'], 4),
                                      [round(v, 4) for v in c['origin']],
                                      [round(v, 4) for v in c['axis']])


if __name__ == '__main__':
    main()
