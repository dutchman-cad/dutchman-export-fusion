"""Small synthetic records; no application runtime is needed."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('timeline_tool', ROOT / 'tools/timeline/__main__.py')
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)
FIXTURE = Path(__file__).parent / 'timeline_data/basic.json'


def test_summary_and_step():
    assert tool.summary(FIXTURE)['timeline_indices'] == [0]
    result = tool.detail(tool.record(FIXTURE), 0)
    assert len(result['states']) == 2
    assert result['states'][0]['objects']['feature']['distance'] == 2


def test_compare_groups_and_keeps_error(tmp_path):
    report = tmp_path / 'report.json'
    report.write_text(json.dumps({'timeline': [{'name': 'Step', 'fusion_type': 'ExtrudeFeature', 'reason': 'not handled'}]}))
    groups = tool.compare([str(FIXTURE), str(report)] * 2)
    assert groups[0]['count'] == 2
    step = groups[0]['steps'][0]
    assert step['index'] == 0
    assert step['every_input'] == 'unknown'
    assert 'property unavailable' in str(step['missing'])


def test_diff_and_json(capsys):
    assert tool.main(['diff', str(FIXTURE), str(FIXTURE), '--json']) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_bad_inputs(tmp_path, capsys):
    path = tmp_path / 'bad.json'
    for text in ('{', '[]', '{"format":2}', '[' * 65, '{"a":1,"a":2}', '{"x":NaN}'):
        path.write_text(text)
        assert tool.main(['summary', str(path)]) == 2
        assert 'Traceback' not in capsys.readouterr().err


def test_missing_reference_and_cycle():
    data = tool.record(FIXTURE)
    data['pool']['b']['owner'] = ['ref', 'item']
    data['pool']['b']['pick'] = ['ref', 'absent']
    result = tool.detail(data, 0)
    assert result['states'][0]['missing_references'] == ['absent']


def test_changed_dependency(tmp_path, capsys):
    data = tool.record(FIXTURE)
    data['pool']['b']['distance'] = 3
    path = tmp_path / 'new.json'
    path.write_text(json.dumps(data))
    assert tool.main(['diff', str(FIXTURE), str(path), '--json']) == 0
    assert json.loads(capsys.readouterr().out)[0]['change'] == 'changed'


def test_limits_and_bad_pool(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'record.json'
    monkeypatch.setattr(tool, 'MAX_BYTES', 12)
    path.write_text(' ' * 13)
    assert tool.main(['summary', str(path)]) == 2
    assert '32 MiB limit' in capsys.readouterr().err
    monkeypatch.setattr(tool, 'MAX_BYTES', 4096)
    data = tool.record(FIXTURE)
    data['states'][0]['objects']['item'] = 'missing'
    path.write_text(json.dumps(data))
    assert tool.main(['summary', str(path)]) == 2
    assert 'pool hashes' in capsys.readouterr().err


def test_ambiguous_join(tmp_path):
    data = tool.record(FIXTURE)
    data['pool']['other'] = dict(data['pool']['a'], index=1)
    data['states'][0]['objects']['other'] = 'other'
    path = tmp_path / 'record.json'
    path.write_text(json.dumps(data))
    report = tmp_path / 'report.json'
    report.write_text(json.dumps({'timeline': [{'name': 'Step', 'reason': 'not handled'}]}))
    assert tool.compare([str(path), str(report)])[0]['steps'][0]['join'] == 'ambiguous'
