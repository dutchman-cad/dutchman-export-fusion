"""Measure a partial-length thread in SolidCraft, to compare against Fusion.

A 20 mm x 40 mm cylinder on the XY plane (Z 0 to 40) gets an M20x2.5 thread,
15 mm long and offset 5 mm, from the top (Fusion's high end when the axis
points +Z) and from the bottom (low end). Pass one or more solidcraft-cli paths.
Artifacts stay in .lane. Exit 1 means a run did not give one closed body.
"""
import argparse
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ENDS = [('high', 40), ('low', 0)]


def script(modeled, start):
    steps = [
        ('sketch.create', {'plane': 'XY', 'name': 'Sketch1'}),
        ('sketch.circle.center', {'center': [0, 0], 'radius': 10, 'id': 'c1'}),
        ('sketch.finish', {}),
        ('solid.extrude', {'sketch': 'Sketch1', 'name': 'Extrude1', 'operation': 'new', 'distance': 40.0,
                           'direction': 'positive', 'profiles': [{'curves': ['c1']}]}),
        # The parameters the exporter writes for a partial-length ThreadFeature.
        ('solid.thread', {'faces': [{'body': 'Body1', 'point': [10, 0, 20]}], 'designation': 'M20x2.5',
                          'modeled': modeled, 'hand': 'right', 'class': '6g', 'extent': 'length',
                          'length': 15.0, 'offset': 5.0, 'from': [10, 0, start]}),
        ('inspect.measure', {}),
    ]
    return {'commands': [{'command': c, 'params': p} for c, p in steps]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cli', type=Path, nargs='+')
    args = parser.parse_args()
    failed = False
    print('cli,mode,end,volume_mm3,faces,closed,bbox,center_of_mass')
    for cli in args.cli:
        release = cli.resolve().parent.parent.name
        out = ROOT / '.lane' / 'partial-thread' / release
        out.mkdir(parents=True, exist_ok=True)
        for modeled in (True, False):
            mode = 'modeled' if modeled else 'cosmetic'
            for end, start in ENDS:
                stem = out / f'{mode}-{end}'
                stream = Path(f'{stem}.commands.json')
                result = Path(f'{stem}.results.json')
                stream.write_text(json.dumps(script(modeled, start), indent=2) + '\n')
                with Path(f'{stem}.log').open('w') as log:
                    code = subprocess.run([str(cli.resolve()), 'run', str(stream), '--results',
                                           '--json-out', str(result)], stdout=log, stderr=log).returncode
                if code:
                    failed = True
                    print(f'{release},{mode},{end},failed: see {stem}.log')
                    continue
                bodies = json.loads(result.read_text())[-1]['bodies']
                body = bodies[0]
                failed |= len(bodies) != 1 or not body['closed']
                print(f'{release},{mode},{end},{body["volume_mm3"]:.7f},{body["kernel"]["faces"]},'
                      f'{body["closed"]},{json.dumps(body["bbox"])},{json.dumps(body["center_of_mass"])}')
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
