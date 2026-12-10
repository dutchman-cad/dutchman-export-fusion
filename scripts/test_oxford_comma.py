"""Regression coverage for the serial-comma checker."""
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("oxford", Path(__file__).with_name("check-oxford-comma.py"))
oxford = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oxford)


def test_lists():
    assert list(oxford.missing_commas("lines, arcs and circles"))
    assert list(oxford.missing_commas("lines, arcs or circles"))
    assert not list(oxford.missing_commas("lines, arcs, and circles"))
    assert not list(oxford.missing_commas("lines and arcs"))


def test_source_strings_only():
    for suffix, source in [
        (".rs", '// lines, arcs and circles\nlet x = r#"lines, arcs and circles"#;'),
        (".cs", '/* lines, arcs and circles */ var x = @"lines, arcs and circles";'),
        (".py", '\"\"\"lines, arcs and circles\"\"\"\nx = "lines, arcs and circles" # comment'),
    ]:
        spans = list(oxford.strings(source, suffix))
        assert len(spans) == 1
        assert list(oxford.missing_commas(spans[0][1]))


def test_scope_wrapping_and_allowlist(tmp_path):
    (tmp_path / "scripts").mkdir()
    allowlist = tmp_path / "scripts/oxford-comma-allowlist.json"
    allowlist.write_text("[]")
    (tmp_path / "README.md").write_text("lines, arcs and\ncircles")
    (tmp_path / "CHANGELOG.md").write_text("# Changes\n## New\nClean.\n## Old\nlines, arcs and circles")
    hits = list(oxford.scan(tmp_path))
    assert len(hits) == 1 and hits[0][0] == "README.md"
    allowlist.write_text(json.dumps([dict(path="README.md", text=hits[0][2], reason="Test fixture")]))
    assert not list(oxford.scan(tmp_path))
    (tmp_path / "CONTRIBUTING.md").write_text("lines, arcs and circles")
    assert len(list(oxford.scan(tmp_path))) == 1  # Path-specific exception.
