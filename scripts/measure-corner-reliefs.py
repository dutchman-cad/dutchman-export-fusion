"""Replay synthetic corners with a released CLI; outputs stay in .lane."""
import argparse
import copy
import json
from pathlib import Path
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('cli', type=Path)
args = parser.parse_args()
root = Path(__file__).resolve().parents[1]
out = root / '.lane' / 'corner-measurements'
out.mkdir(parents=True, exist_ok=True)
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
        result = stem.with_suffix('.results.json')
        source.write_text(json.dumps(script, indent=2) + '\n')
        with stem.with_suffix('.log').open('w') as log:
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
