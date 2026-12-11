#!/usr/bin/env python3
"""Summarize first failures without copying private recipe geometry."""
import csv
import sys
from collections import defaultdict

groups = defaultdict(list)
for row in csv.DictReader(open(sys.argv[1]), delimiter="\t"):
    if row["dutchman_export"] in ("rebuilt", "not-run"):
        continue
    note = row["dx_notes"]
    group = next((label for needle, label in [
        ("Sweep", "non-planar sweep (excluded)"),
        ("G2", "G2 fillet (excluded)"),
        ("was not named", "body names (handled)"),
        ("thin extrude", "thin extrude (handled)"),
        ("single angle", "revolve extents (handled)"),
        ("AssemblyConstraintSet", "assembly constraints"),
        ("sketch is not earlier", "profile snapshot (handled)"),
        ("through-all", "native extents (handled)"),
        ("not an evaluated plane", "native extents (handled)"),
        ("profile curve", "unexported profile curve"),
    ] if needle in note), "unclassified")
    groups[group].append(row["recipe"])
for group, ids in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0])):
    print(f"{len(ids)}\t{group}\t{', '.join(ids)}")
