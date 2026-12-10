#!/usr/bin/env python3
"""Flag likely English lists missing a serial comma; review exceptions explicitly.

This is a prose heuristic, not a grammar parser. Markdown paragraphs are
joined across wrapped lines. Source comments and Python docstrings are skipped.
"""
import argparse
import ast
import io
import json
from pathlib import Path
import re
import tokenize

ROOT = Path(__file__).resolve().parent.parent
PATTERN = re.compile(r", (?P<item>(?:(?!(?:and|or)\b)[\w`.*'/-]+ ){0,5}[\w`.*'/-]+) (?P<conj>and|or) (?=[\w`.*])")
# Clauses and introductory phrases are reviewed through the allowlist.

def missing_commas(text):
    return PATTERN.finditer(text)

def strings(source, suffix):
    if suffix == ".py":
        tree = ast.parse(source)
        docstrings = { (node.body[0].value.lineno, node.body[0].value.col_offset)
            for node in ast.walk(tree) if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str) }
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.STRING and token.start not in docstrings:
                yield token.start[0], token.string
        return
    # Consume comments before strings, including Rust raw and C# verbatim strings.
    pattern = re.compile(r'//[^\n]*|/\*.*?\*/|r(?P<hash>\#*)".*?"(?P=hash)|@"(?:""|[^"])*"|"(?:\\.|[^"\\])*"', re.S)
    for match in pattern.finditer(source):
        if not match[0].startswith(("//", "/*")):
            yield source.count("\n", 0, match.start()) + 1, match[0]

def files(root):
    for name in ("README.md", "CONTRIBUTING.md", "CHANGELOG.md"):
        if (root / name).is_file():
            yield root / name
    yield from sorted(p for p in (root / "docs").rglob("*") if p.is_file())
    yield from sorted(p for p in (root / "addin").rglob("*") if p.suffix in (".py", ".cs"))
    yield from sorted((root / "crates").glob("*/src/**/*.rs"))

def passages(path):
    source = path.read_text(encoding="utf-8")
    if path.suffix in (".rs", ".cs", ".py"):
        yield from strings(source, path.suffix)
        return
    if path.name == "CHANGELOG.md":
        headings = list(re.finditer(r"^## +", source, re.M))
        if len(headings) > 1:
            source = source[:headings[1].start()]
    # Preserve paragraph boundaries and approximate original line numbers.
    for match in re.finditer(r"[^\n]+(?:\n(?!\s*\n)[^\n]+)*", source):
        yield source.count("\n", 0, match.start()) + 1, re.sub(r"\s+", " ", match[0])

def scan(root=ROOT):
    entries = json.loads((root / "scripts/oxford-comma-allowlist.json").read_text())
    for entry in entries:
        if not all(isinstance(entry.get(k), str) and entry[k].strip() for k in ("path", "text", "reason")):
            raise ValueError("allowlist entries require path, exact text, and reason")
    allowed = {(e["path"], e["text"]) for e in entries}
    for path in files(root):
        relative = path.relative_to(root).as_posix()
        for line, text in passages(path):
            for hit in missing_commas(text):
                if (relative, hit[0]) not in allowed:
                    yield relative, line, hit[0]

def main():
    hits = list(scan())
    for path, line, text in hits:
        print(f"{path}:{line}: {text}")
    print(f"Oxford comma check: {len(hits)} missing commas")
    return bool(hits)

if __name__ == "__main__":
    raise SystemExit(main())
