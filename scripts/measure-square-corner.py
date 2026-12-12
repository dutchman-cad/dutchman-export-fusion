"""Compare F08g square reliefs; all generated artifacts stay under .lane.

Pass --emitter to regenerate every stream through the shared Rust emitter.
Without it, replay the shared emitter golden with fixture parameters changed.
Exit 1 means at least one measured comparison differs by more than 0.001.
"""
import argparse
import copy
import json
import math
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
# T, R, size, height, angle, Fusion volume, kernel faces
VARIANTS = [
    (2, 1, 8, 20, 90, 17229.1263, 28),
    (2, 2, 8, 20, 90, 17091.6059, 28),
    (3, 1, 12, 20, 90, 25005.0313, 28),
    (2, 1, 6, 20, 90, 17268.5599, 28),
    (2, 1, 2, 20, 90, 17305.5689, 24),
    (2, 1, 8, 30, 120, 18443.0605, 28),
]


def model_for(t, r, size, height, angle, shape):
    model = json.loads((ROOT / 'tests/models/sheet_flange_corner.json').read_text())
    sketch, base, flange = model['timeline']
    points = [[0, 0], [100, 0], [100, 60], [0, 60]]
    for i, line in enumerate(sketch['lines']):
        line.update(start=points[i], end=points[(i + 1) % 4])
    base.update(thickness_mm=t, bend_radius_mm=r)
    flange['parameters'].update(edges=[[50, 60, t], [100, 30, t]], height=height,
                                angle=angle, radius=r, position='inside',
                                corner_relief_shape=shape, corner_relief=size)
    flange['relief_rule'].update(thickness=t, bend_radius=r, gap=.5, k_factor=.44)
    return model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cli', type=Path)
    parser.add_argument('--emitter', type=Path)
    args = parser.parse_args()
    out = ROOT / '.lane' / 'square-corner' / args.cli.resolve().parent.parent.name
    out.mkdir(parents=True, exist_ok=True)
    failed = False
    print('variant,shape,centre_offset,volume,delta_volume,kernel_faces,bbox,match')
    for i, (t, r, size, height, angle, volume, faces) in enumerate(VARIANTS):
        for shape in (('rectangular', 'notch') if i == 4 else ('rectangular',)):
            stem = out / f'a{i}-{shape}'
            model = model_for(t, r, size, height, angle, shape)
            source = Path(str(stem) + '.model.json')
            stream = Path(str(stem) + '.commands.json')
            source.write_text(json.dumps(model, indent=2) + '\n')
            if args.emitter:
                subprocess.run([str(args.emitter.resolve()), 'emit', str(source), '-o', str(stream)], check=True)
                script = json.loads(stream.read_text())
            else:
                script = copy.deepcopy(json.loads((ROOT / 'tests/golden/sheet_flange_corner.solidcraft.json').read_text()))
                sketch, base, flange = model['timeline']
                lines = iter(sketch['lines'])
                for command in script['commands']:
                    p = command['params']
                    if command['command'] == 'sketch.line':
                        line = next(lines)
                        p['points'] = [line['start'], line['end']]
                    elif command['command'] == 'sheet.manage_rules':
                        p.update(flange['relief_rule'])
                    elif p.get('type') == 'edge':
                        p.update(flange['parameters'])
            script['commands'] += [{'command': 'inspect.measure', 'params': {}}]
            stream.write_text(json.dumps(script, indent=2) + '\n')
            result = Path(str(stem) + '.results.json')
            with Path(str(stem) + '.log').open('w') as log:
                subprocess.run([str(args.cli.resolve()), 'run', str(stream), '--results', '--json-out', str(result)], stdout=log, stderr=log, check=True)
            body = json.loads(result.read_text())[-1]['bodies'][0]
            theta = math.radians(angle)
            centre = (t + r) * math.tan(theta / 2) - theta / 2 * (r + .44 * t)
            bbox = body.get('bbox_mm', body.get('bbox'))
            match = abs(body['volume_mm3'] - volume) <= .001 and body['kernel']['faces'] == faces and body['closed']
            if i == 5:
                match &= all(abs(bbox['max'][axis] - bbox['min'][axis] - expected) <= .001
                             for axis, expected in enumerate((97.8038, 57.8038)))
            failed |= not match
            print(f'a{i},{shape},{centre:.9f},{body["volume_mm3"]:.9f},{body["volume_mm3"]-volume:.9f},{body["kernel"]["faces"]},{json.dumps(bbox)},{match}')
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
