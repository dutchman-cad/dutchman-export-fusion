#!/usr/bin/env python3
"""Print tag-specific notes, or the matching version section of CHANGELOG.md."""
import re
import sys
from pathlib import Path


def notes(root, tag):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9.-]+)?", tag):
        raise ValueError("invalid release tag")
    override = root / "release-notes" / (tag + ".md")
    if override.is_file():
        body = override.read_text(encoding="utf-8").strip()
    else:
        sections = re.split(r"^## +", (root / "CHANGELOG.md").read_text(encoding="utf-8"), flags=re.M)
        body = ""
        for section in sections[1:]:
            heading, _, content = section.partition("\n")
            version = heading.split()[0].strip("[]").removeprefix("v")
            if version == tag[1:]:
                body = content.strip()
                break
    if not body:
        raise ValueError(f"no release notes for {tag}; add release-notes/{tag}.md or a versioned changelog section")
    return body


if __name__ == "__main__":
    print(notes(Path(__file__).resolve().parents[1], sys.argv[1]))
