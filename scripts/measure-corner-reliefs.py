"""Replay synthetic corners with a released CLI; outputs stay in .lane."""
import argparse
import copy
import json
import math
from pathlib import Path
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('cli', type=Path)
parser.add_argument('--T', '--thickness', dest='thickness', type=float)
parser.add_argument('--R', '--radius', dest='radius', type=float, default=1)
parser.add_argument('--gap', type=float, default=.5)
parser.add_argument('--height', type=float, default=20)
parser.add_argument('--angle', type=float, default=90)
parser.add_argument('--fusion-volume', type=float, help='Assert volume, topology and inner-edge clearance')
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
out = root / '.lane' / 'corner-measurements'
out.mkdir(parents=True, exist_ok=True)
# This synthetic command stream is a measurement fixture, not an exporter mapping.
if args.thickness is not None:
    script = {'commands': [{'command': 'parameters.add',
                   'params': {'expression': '40 mm', 'name': 'L'}},
                  {'command': 'sketch.create',
                   'params': {'name': 'Sketch1', 'plane': 'XY'}},
                  {'command': 'sketch.line',
                   'params': {'ids': ['l1'], 'points': [[0.0, 0.0], [100.0, 0.0]]}},
                  {'command': 'sketch.line',
                   'params': {'ids': ['l2'], 'points': [[100.0, 0.0], [100.0, 60.0]]}},
                  {'command': 'sketch.line',
                   'params': {'ids': ['l3'], 'points': [[100.0, 60.0], [0.0, 60.0]]}},
                  {'command': 'sketch.line',
                   'params': {'ids': ['l4'], 'points': [[0.0, 60.0], [0.0, 0.0]]}},
                  {'command': 'sketch.finish', 'params': {}},
                  {'command': 'sheet.manage_rules',
                   'params': {'bend_radius': 1,
                              'gap': 0.5,
                              'k_factor': 0.44,
                              'name': 'Dutchman Extrude1',
                              'thickness': 2,
                              'unfold_method': 'k_factor'}},
                  {'command': 'sheet.flange',
                   'params': {'flip': False,
                              'name': 'Extrude1',
                              'profiles': [{'curves': ['l1', 'l2', 'l3', 'l4']}],
                              'rule': 'Dutchman Extrude1',
                              'sketch': 'Sketch1',
                              'type': 'base'}},
                  {'command': 'sheet.manage_rules',
                   'params': {'bend_radius': 1,
                              'bend_relief_shape': 'tear',
                              'gap': 0.5,
                              'k_factor': 0.44,
                              'name': 'Dutchman flange flange1',
                              'thickness': 2,
                              'unfold_method': 'k_factor'}},
                  {'command': 'sheet.flange',
                   'params': {'angle': 90,
                              'bend_relief_shape': 'tear',
                              'corner_relief': 3,
                              'corner_relief_shape': 'notch',
                              'edges': [[50, 60, 2], [100, 30, 2]],
                              'flip': False,
                              'height': 20,
                              'height_from': 'outer',
                              'name': 'Flange1',
                              'position': 'inside',
                              'radius': 1,
                              'rule': 'Dutchman flange flange1',
                              'type': 'edge'}}]}
    for command in script['commands']:
        params = command['params']
        if command['command'] == 'sheet.manage_rules':
            params.update(thickness=args.thickness, bend_radius=args.radius, gap=args.gap)
        if params.get('type') == 'edge':
            params.update(edges=[[50, 60, args.thickness], [100, 30, args.thickness]],
                          height=args.height, angle=args.angle, radius=args.radius,
                          corner_relief=args.thickness + args.radius)
    script['commands'].extend([dict(command='inspect.measure', params={}),
                               dict(command='model.faces', params=dict(body='Body1'))])
    stem = out / f'notch-T{args.thickness}-R{args.radius}-g{args.gap}-h{args.height}-a{args.angle}'
    source = Path(str(stem) + '.input.json')
    result = Path(str(stem) + '.results.json')
    source.write_text(json.dumps(script, indent=2) + '\n')
    with Path(str(stem) + '.log').open('w') as log:
        subprocess.run([str(args.cli.resolve()), 'run', str(source), '--results',
                        '--json-out', str(result)], stdout=log, stderr=log, check=True)
    results = json.loads(result.read_text())
    body = results[-2]['bodies'][0]
    assert body['closed']
    faces = {f['name']: f for f in results[-1]['faces']}
    clearance_x = 100 - faces['F3:end1:F2:side:l3']['centroid'][0]
    clearance_y = 60 - faces['F3:end0:F2:side:l2']['centroid'][1]
    # Intersect each miter cap with its own inner wall at the cap centroid's
    # height, then compare with the opposite inner wall at that same height.
    # A cap centroid alone includes half the sheet thickness at non-90 bends.
    clearances = []
    for cap_name, axis, own, other in (
            ('F3:end1:F2:side:l3', 0, 'l3', 'l2'),
            ('F3:end0:F2:side:l2', 1, 'l2', 'l3')):
        cap = faces[cap_name]
        z = cap['centroid'][2]
        def plane_constant(face):
            return sum(n * c for n, c in zip(face['plane_normal'], face['centroid']))
        def inner_at(edge, coordinate):
            face = faces['F3:top:F2:side:' + edge]
            normal = face['plane_normal']
            return (plane_constant(face) - normal[2] * z) / normal[coordinate]
        normal = cap['plane_normal']
        end = (plane_constant(cap) - normal[1-axis] * inner_at(own, 1-axis)
               - normal[2] * z) / normal[axis]
        clearances.append(inner_at(other, axis) - end)
    if args.fusion_volume is not None:
        assert abs(body['volume_mm3'] / args.fusion_volume - 1) <= 1e-4
        assert body['kernel']['faces'] == 24
        assert all(abs(c - args.gap / math.sqrt(2)) <= 1e-7 for c in clearances)
    print('inner_edge_clearance_x_mm,inner_edge_clearance_y_mm')
    print(','.join(f'{c:.9f}' for c in clearances))
    print('T,R,gap,height,angle,volume_mm3,kernel_faces,reported_faces,clearance_x_mm,clearance_y_mm')
    print(f"{args.thickness},{args.radius},{args.gap},{args.height},{args.angle},"
          f"{body['volume_mm3']:.9f},{body['kernel']['faces']},{body['faces']},"
          f"{clearance_x:.9f},{clearance_y:.9f}")
    raise SystemExit(0)
base = json.loads((root / 'tests/golden/sheet_flange_corner.solidcraft.json').read_text())
print('size,shape,exit,faces,area_mm2,volume_mm3,removed_vs_tear_mm3')
for size in (3, 8):
    rows = []
    for shape in ('notch', 'round', 'rectangular', 'tear'):
        script = copy.deepcopy(base)
        script['commands'][-1]['params'].update(corner_relief_shape=shape, corner_relief=size)
        script['commands'].append(dict(command='inspect.measure', params={}))
        stem = out / f'{shape}-{size}'
        source = stem.with_suffix('.json')
        result = Path(str(stem) + '.results.json')
        source.write_text(json.dumps(script, indent=2) + '\n')
        with Path(str(stem) + '.log').open('w') as log:
            run = subprocess.run([str(args.cli.resolve()), 'run', str(source), '--results',
                                  '--json-out', str(result)], stdout=log, stderr=log)
        if run.returncode:
            raise SystemExit(f'{shape}/{size}: CLI exit {run.returncode}; see {stem}.log')
        body = json.loads(result.read_text())[-1]['bodies'][0]
        assert body['closed']
        rows.append((shape, body))
    tear_volume = rows[-1][1]['volume_mm3']
    for shape, body in rows:
        print(f"{size},{shape},0,{body['faces']},{body['area_mm2']:.9f},"
              f"{body['volume_mm3']:.9f},{tear_volume-body['volume_mm3']:.9f}")
