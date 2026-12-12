"""Regression for the measured Fusion trim-to-bend synthetic counterpart."""
import json
import os
from pathlib import Path
import subprocess

import pytest


def test_trim_to_bend_cli():
    cli = os.environ.get('SOLIDCRAFT_CLI')
    if not cli:
        pytest.skip('set SOLIDCRAFT_CLI to the released 0.61 CLI')
    root = Path(__file__).resolve().parents[2]
    out = root / '.lane' / 'trim-regression'
    out.mkdir(parents=True, exist_ok=True)
    script = json.loads((root / 'tests/golden/fusion_trim_to_bend.solidcraft.json').read_text())
    script['commands'].extend([
        dict(command='inspect.measure', params={}),
        dict(command='model.faces', params=dict(body='Body1')),
    ])
    source, result = out / 'input.json', out / 'result.json'
    source.write_text(json.dumps(script))
    with (out / 'cli.log').open('w') as log:
        subprocess.run([cli, 'run', str(source), '--results', '--json-out', str(result)],
                       stdout=log, stderr=log, check=True)
    results = json.loads(result.read_text())
    body = results[-2]['bodies'][0]
    assert body['closed']
    assert body['volume_mm3'] == pytest.approx(17305.6, rel=1e-4)
    assert body['kernel']['faces'] == 24
    faces = results[-1]['faces']
    assert len(faces) == 24
    ends = {f['name']: f for f in faces}
    assert ends['F3:end1:F2:side:l3']['centroid'][0] == pytest.approx(97.646446609)
    assert ends['F3:end0:F2:side:l2']['centroid'][1] == pytest.approx(57.646446609)
