"""docs/fusion-steps.md has one row for each kind of step that the timeline reader knows."""

import itertools
import os
import re

from extract import model

PAGE = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "fusion-steps.md")


def rows():
    """The first cell of each row of the page's first table, the one of the steps."""
    with open(PAGE, encoding="utf-8") as page:
        lines = list(itertools.takewhile(
            lambda line: line.startswith("|"),
            itertools.dropwhile(lambda line: not line.startswith("|"), page)))
    # The first two lines are the headings and the rule below them.
    return [line.split("|")[1] for line in lines[2:]]


def named():
    return [name for cell in rows() for name in re.findall(r"`(\w+)`", cell)]


def test_every_row_names_one_kind_of_step():
    assert [cell for cell in rows() if len(re.findall(r"`(\w+)`", cell)) != 1] == []
    assert len(named()) == len(set(named()))


def test_every_kind_of_step_has_a_row():
    assert sorted(set(model._FEATURES) - set(named())) == []


def test_every_row_names_a_kind_of_step_that_is_read():
    assert sorted(set(named()) - set(model._FEATURES)) == []
