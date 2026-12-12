"""Compare F54c Straight reliefs using the shared emitter's edge-flange stream.

--emitter regenerates the stream from the shared model fixture.
--base-rule-control also changes the base rule (a diagnostic, not an export). All artifacts stay in .lane. Exit 1 means
no tested depth datum reproduces all five Fusion variants to 0.001.
"""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = [(2, 1, 13682.1593), (3, 1, 13666.1593),
            (2, 3, 13666.1593), (3, 4, 13630.1593), (1, .5, 13700.1593)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cli', type=Path)
    parser.add_argument('--emitter', type=Path, required=True)
    parser.add_argument('--base-rule-control', action='store_true')
    args = parser.parse_args()
    out = ROOT / '.lane' / 'straight-relief' / args.cli.resolve().parent.parent.name
    out.mkdir(parents=True, exist_ok=True)
    model = json.loads((ROOT / 'tests/models/sheet_flange_corner.json').read_text())
    sketch, base, flange = model['timeline']
    points = [[0, 0], [100, 0], [100, 60], [0, 60]]
    for i, line in enumerate(sketch['lines']):
        line.update(start=points[i], end=points[(i + 1) % 4])
    base.update(thickness_mm=2, bend_radius_mm=1)
    flange['parameters'] = dict(type='edge', edges=[[50, 60, 2]], height=20, angle=90,
                                radius=1, position='inside', height_from='outer', flip=False,
                                start_setback=30, end_setback=20, bend_relief_shape='rectangular')
    flange['relief_rule'].update(thickness=2, bend_radius=1, bend_relief_shape='rectangular')
    matches = {offset: True for offset in (0, 3)}
    print('W,D,depth_offset,volume,delta,faces,bbox,match')
    for width, depth, expected in VARIANTS:
        for offset in matches:
            stem = out / f'w{width}-d{depth}-offset{offset}-control{args.base_rule_control}'
            flange['relief_rule'].update(relief_width=width, relief_depth=depth + offset)
            source = Path(str(stem) + '.model.json')
            stream = Path(str(stem) + '.commands.json')
            source.write_text(json.dumps(model, indent=2) + '\n')
            subprocess.run([str(args.emitter.resolve()), 'emit', str(source), '-o', str(stream)], check=True)
            script = json.loads(stream.read_text())
            if not any(c['command'] == 'sheet.flange' and c['params'].get('type') == 'edge'
                       for c in script['commands']):
                raise RuntimeError('shared emitter skipped the edge flange')
            if args.base_rule_control:
                first_rule = next(c for c in script['commands'] if c['command'] == 'sheet.manage_rules')
                first_rule['params'].update(flange['relief_rule'])
            script['commands'].append({'command': 'inspect.measure', 'params': {}})
            stream.write_text(json.dumps(script, indent=2) + '\n')
            result = Path(str(stem) + '.results.json')
            with Path(str(stem) + '.log').open('w') as log:
                subprocess.run([str(args.cli.resolve()), 'run', str(stream), '--results', '--json-out', str(result)],
                               stdout=log, stderr=log, check=True)
            body = json.loads(result.read_text())[-1]['bodies'][0]
            bbox = body.get('bbox_mm', body.get('bbox'))
            match = (abs(body['volume_mm3'] - expected) <= .001 and body['kernel']['faces'] == 22
                     and body['closed'] and all(abs(a-b) <= .001
                         for key, target in [('min', [0, 0, 0]), ('max', [100, 60, 20])]
                         for a, b in zip(bbox[key], target)))
            matches[offset] &= match
            print(f'{width},{depth},{offset},{body["volume_mm3"]:.7f},'
                  f'{body["volume_mm3"]-expected:.7f},{body["kernel"]["faces"]},{json.dumps(bbox)},{match}')
    return 0 if any(matches.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
