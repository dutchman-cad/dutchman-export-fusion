"""docs/fusion-warnings.md explains exporter and timeline-tool messages, and no link in the docs is dead.

A sentence is any text of three words or more in the add-in, program, or timeline tool. `…` stands for
each part that changes, such as a name or a number. A shorter text isn't looked for.
"""

import ast
import glob
import os
import re

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
PAGE = os.path.join(ROOT, "docs", "fusion-warnings.md")
ADD_IN = ("addin/*.py", "addin/extract/*.py", "tools/first_difference.py")
PROGRAM = ("crates/*/src/*.rs",)

# Labels and data, not messages. A new message belongs on the page, not here.
NOT_MESSAGES = {
    "Export to SolidCraft",
    "Export to SolidCraft...",
    "Export this design and its timeline as a SolidCraft design.",
    "SolidCraft design (*.sc)",
    "Export a Fusion timeline to a SolidCraft command script",
    "ANSI Unified Screw Threads",
}

HOLE = "\0"  # a part that changes, until the text is tidied
RUST_TEXT = re.compile(r'//[^\n]*|"((?:[^"\\]|\\.)*)"|\'(?:[^\'\\\n]|\\.)\'', re.S)
RUST_TESTS = re.compile(r"#\[cfg\((?:all\()?test\b")


def read(path):
    with open(path, encoding="utf-8") as file:
        return file.read()


def tidy(text):
    """One line, with `…` for each run of parts that change."""
    text = re.sub(r"\{\}|%[ds]", HOLE, text)  # filled in by `format` or `%`
    text = re.sub(r"(?:\0\s*)+", lambda run: "…" + (" " if run.group()[-1].isspace() else ""), text)
    return re.sub(r"\s+", " ", text).strip()


def is_sentence(text):
    """Three words or more. A name such as `isLightBulbOn` has no space, so it's none."""
    return " " in text and len(re.findall(r"[A-Za-z][a-z']+", text)) >= 3


def joined(node):
    """The text that a Python expression makes, or None when it makes none that can be read here."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else HOLE for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = joined(node.left), joined(node.right)
        if left is None and right is None:
            return None
        return (HOLE if left is None else left) + (HOLE if right is None else right)
    return None


def inside(node):
    """The expressions within a text's changing parts, which can hold sentences of their own."""
    if isinstance(node, ast.JoinedStr):
        return [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
    if isinstance(node, ast.BinOp):
        return [found for side in (node.left, node.right)
                for found in ([side] if joined(side) is None else inside(side))]
    return []


def python_sentences(source):
    """{sentence: line} of Python code, without its docstrings."""
    found = {}
    todo = [ast.parse(source)]
    while todo:
        node = todo.pop()
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        text = joined(node)
        if text is None:
            todo.extend(ast.iter_child_nodes(node))
            continue
        todo.extend(inside(node))
        if is_sentence(tidy(text)):
            line = found.get(tidy(text), node.lineno)
            found[tidy(text)] = min(line, node.lineno)
    return found


def rust_sentences(source):
    """{sentence: line} of Rust code, up to its first test module and without its comments."""
    source = RUST_TESTS.split(source)[0]
    found = {}
    for match in RUST_TEXT.finditer(source):
        if match.group(1) is None:
            continue
        text = re.sub(r"\\\n\s*", "", match.group(1)).replace('\\"', '"').replace("\\n", " ")
        text = tidy(re.sub(r"\{[^{}]*\}", HOLE, text))
        if is_sentence(text):
            found.setdefault(text, source.count("\n", 0, match.start()) + 1)
    return found


def sentences():
    """{sentence: ["file:line", ...]} of everything the add-in, program, and timeline tool can print."""
    found = {}
    for patterns, reader in ((ADD_IN, python_sentences), (PROGRAM, rust_sentences)):
        for path in sorted(path for pattern in patterns for path in glob.glob(os.path.join(ROOT, pattern))):
            name = os.path.relpath(path, ROOT).replace(os.sep, "/")
            for text, line in reader(read(path)).items():
                if text not in NOT_MESSAGES:
                    found.setdefault(text, []).append(f"{name}:{line}")
    return found


def rows():
    """The cells of each row of the page's tables, without the headings."""
    lines = [line for line in read(PAGE).splitlines() if line.startswith("|")]
    cells = [[cell.strip() for cell in line.strip("|").split("|")] for line in lines]
    return [row for row in cells if row[0] != "What it says" and not row[0].startswith("---")]


def explained():
    return [text for row in rows() for text in re.findall(r"`([^`]+)`", row[0])]


def test_every_sentence_the_exporter_can_print_is_explained():
    known = set(explained())
    missing = [f"{places[0]}: {text}" for text, places in sentences().items() if text not in known]
    assert missing == [], "add these to a row of docs/fusion-warnings.md"


def test_the_page_explains_no_sentence_that_is_gone():
    assert sorted(set(explained()) - set(sentences())) == [], "take these out of docs/fusion-warnings.md"


def test_each_sentence_is_explained_once():
    texts = explained()
    assert sorted({text for text in texts if texts.count(text) > 1}) == []


def test_every_row_says_what_it_means_and_what_to_do():
    assert rows()
    assert [row for row in rows() if len(row) != 3 or not all(row)] == []


def test_a_sentence_is_found_in_its_parts():
    source = '''def f(name, why):
    """This text is a docstring."""
    a = f"{name}: the first half " + "and the second" + (why or "a reason inside it")
    return "too short", a
'''
    assert python_sentences(source) == {"…: the first half and the second…": 3, "a reason inside it": 3}


def test_a_sentence_of_the_program_is_found():
    source = ('// "a comment with words"\n'
              'let a = format!("{name}: the \\"first\\" half \\\n      and the second");\n'
              '#[cfg(test)]\nmod checks { const B: &str = "a text of a test"; }\n')
    assert rust_sentences(source) == {'…: the "first" half and the second': 2}


def anchors(path):
    """The names that a page's headings have as link targets on GitHub."""
    headings = re.findall(r"^#+ (.+)$", read(path), re.M)
    return {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings}


def test_no_link_in_the_docs_is_dead():
    pages = [os.path.join(ROOT, name) for name in ("README.md", "CONTRIBUTING.md", "AGENTS.md")]
    pages += glob.glob(os.path.join(ROOT, "docs", "**", "*.md"), recursive=True)
    dead = []
    for page in pages:
        for link in re.findall(r"\]\(([^)\s]+)\)", read(page)):
            if re.match(r"[a-z]+:", link):
                continue
            file, _, anchor = link.partition("#")
            target = os.path.normpath(os.path.join(os.path.dirname(page), file)) if file else page
            if not os.path.exists(target) or (anchor and anchor not in anchors(target)):
                dead.append(f"{os.path.relpath(page, ROOT)}: {link}")
    assert dead == []
