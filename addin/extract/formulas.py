"""Keeps the formula of a step's size beside its number.

Fusion states a size as a value and as the text that was typed, such as `depth / 2`. `common.param_value`
returns the value as a `Size`, a number that remembers its text. A feature reader works with it as with
any number: turning its sign, doubling it, or adding two sizes changes the text the same way. `state`
then writes the formulas of a finished step into its row.

A formula must never say more than is known. When a size is mixed with a number that has no text, such
as a distance measured on the model, the result keeps no formula, only the fact that it had one. The
converter calculates every formula again and uses it only when it gives the size in the row.
"""

import math
import re

# A number with or without a unit, which is no formula: "10 mm", "1.5e2", "45 deg".
_LITERAL = re.compile(r"(?<![\w.])(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*(?:mm|cm|m|um|in|ft|yd|mil|deg|rad|grad)?(?!\w)")
_LETTER = re.compile(r"[^\W\d]")


def _uses_names(text):
    """Whether a text uses a parameter, or anything else that isn't a plain number."""
    return bool(_LETTER.search(_LITERAL.sub(" ", text)))


class _Stated:
    """What a number remembers: `factor` times `text`, or no text when it can't be said anymore."""

    text = None
    factor = 1.0
    named = False

    @property
    def formula(self):
        """The text that gives this number, or an empty one when it can't be stated."""
        if self.text is None:
            return ""
        if abs(self.factor - 1) <= 1e-12:
            return self.text
        if abs(self.factor + 1) <= 1e-12:
            return f"-({self.text})"
        share = 1 / self.factor
        whole = round(share)
        if abs(whole) > 1 and abs(share - whole) <= 1e-12 * abs(share):
            return f"({self.text}) / {whole}" if whole > 0 else f"-({self.text}) / {-whole}"
        number = "%.17g" % abs(self.factor)
        return f"({self.text}) * {number}" if self.factor > 0 else f"-({self.text}) * {number}"


class Size(_Stated, float):
    """A length, an angle, or a plain number with the formula it came from."""

    def __new__(cls, value, text=None, factor=1.0, named=False):
        size = float.__new__(cls, value)
        size.text, size.factor, size.named = text, factor, named
        return size

    def _times(self, value, factor):
        if not factor and math.isfinite(self):
            return float(value)  # nothing of the size is left
        if self.text is None or not math.isfinite(factor):
            return _without(self, value)
        return Size(value, self.text, self.factor * factor, self.named)

    def _plus(self, other, value, sign, other_sign):
        """`sign` times this size plus `other_sign` times `other`, which is `value`."""
        mine = self._times(float(self) * sign, sign)
        if not isinstance(other, Size):
            # Adding exactly nothing changes nothing. Any other number is one without a text.
            return mine if not other else _without(self, value)
        theirs = other._times(float(other) * other_sign, other_sign)
        if not other and not other.named:
            return mine
        if not self and not self.named:
            return theirs
        named = self.named or other.named
        if self.text is None or other.text is None:
            return Size(value, None, 1.0, named)
        return Size(value, f"({mine.formula}) + ({theirs.formula})", 1.0, named)

    def __neg__(self):
        return self._times(-float(self), -1.0)

    def __pos__(self):
        return self

    def __abs__(self):
        return -self if self < 0 else self

    def __mul__(self, other):
        value = float.__mul__(self, other)
        if value is NotImplemented:
            return value
        return _without(self, value) if isinstance(other, _Stated) else self._times(value, float(other))

    __rmul__ = __mul__

    def __truediv__(self, other):
        value = float.__truediv__(self, other)
        if value is NotImplemented:
            return value
        return _without(self, value) if isinstance(other, _Stated) else self._times(value, 1 / float(other))

    def __add__(self, other):
        value = float.__add__(self, other)
        return value if value is NotImplemented else self._plus(other, value, 1.0, 1.0)

    __radd__ = __add__

    def __sub__(self, other):
        value = float.__sub__(self, other)
        return value if value is NotImplemented else self._plus(other, value, 1.0, -1.0)

    def __rsub__(self, other):
        value = float.__rsub__(self, other)
        return value if value is NotImplemented else self._plus(other, value, -1.0, 1.0)


class Count(_Stated, int):
    """A number of copies with the formula it came from. Calculating with it gives a plain number."""

    def __new__(cls, value, text=None, named=False):
        count = int.__new__(cls, value)
        count.text, count.named = text, named
        return count


def _without(size, value):
    """`value`, which came from `size` in a way that no formula can say."""
    return Size(value, None, 1.0, True) if size.named else float(value)


def read(parameter, value):
    """The value of a Fusion parameter, with its text when it has one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    try:
        text = getattr(parameter, "expression", None)
    except RuntimeError:  # the number counts, also when Fusion has no text for it
        return value
    if not isinstance(text, str) or not text.strip():
        return value
    text = text.strip()
    named = _uses_names(text)
    if isinstance(value, int) and not named:
        return value
    return Size(value, text, 1.0, named)


def unstated(value):
    """`value` without its text: the step uses it in a way that its formula alone doesn't give."""
    return _without(value, float(value)) if isinstance(value, _Stated) else value


def derived(value, *sources):
    """`value`, which was worked out from `sources` in a way that no formula can say."""
    return Size(value, None, 1.0, True) if any(map(follows, sources)) else value


def leave_out(entry, key, *sources):
    """Note that a step depends on one of `sources`, which follows a formula, though no size in its row
    does. `key` is Fusion's name for it."""
    if any(map(follows, sources)):
        entry.setdefault("_left_out", []).append(key)


def fix_plane(row, plane):
    """Put a sketch row on a plane that was worked out from the model, so it can't follow a formula."""
    before = row["plane"].get("offset_mm")
    row["plane"] = plane
    leave_out(row, "plane.offset_mm", before)


def follows(value):
    """Whether a value follows a formula, also one that gives 0 now."""
    return isinstance(value, _Stated) and value.named


def is_unstated(*values):
    """Whether one of the values follows a formula that can't be stated."""
    return any(follows(value) and value.text is None for value in values)


def real(value):
    """`float(value)` that keeps the formula."""
    return value if isinstance(value, Size) else float(value)


def whole(value):
    """`int(value)` that keeps the formula of a count."""
    if isinstance(value, Size) and value.named:
        exact = value.text if value.factor == 1 else None
        return Count(int(value), exact, True)
    return int(value)


def converted(source, value):
    """`value`, which is `source` in another unit. The text states its units itself."""
    if isinstance(source, Size):
        return Size(value, source.text, source.factor, source.named)
    return value


def only(sizes):
    """The first of several equal sizes that become one. It keeps its formula when all of them have it:
    sizes that are only equal by chance part again when a parameter changes."""
    sizes = list(sizes)
    first = sizes[0]
    if not any(map(follows, sizes)):
        return first
    if len({getattr(size, "formula", "") for size in sizes}) == 1:
        return first
    return Size(first, None, 1.0, True)


def fixed_count(count, name, ctx, what="a symmetric pattern"):
    """A count that decides more than the number of copies, such as how many lie on each side."""
    if isinstance(count, Count):
        ctx.warn(f"Info: {name}: its number of copies follows a formula in Fusion, which {what} "
                 "can't keep; it's exported as a number")
        return int(count)
    return count


def _collect(value, path, found):
    if isinstance(value, dict):
        for key, inner in value.items():
            if not str(key).startswith("_"):
                _collect(inner, [*path, str(key)], found)
    elif isinstance(value, (list, tuple)):
        for index, inner in enumerate(value):
            # Numbers in a list are coordinates, apart from a scale's three factors.
            if isinstance(inner, (dict, list, tuple)) or path[-1:] == ["factors"]:
                _collect(inner, [*path, str(index)], found)
    elif isinstance(value, _Stated) and value.named:
        found[".".join(path)] = value.formula


def state(timeline, still=()):
    """Write the formulas of each step's sizes into its row, and return the rows. `still` has the ids of
    the sketches that a step needs where they are now."""
    for entry in timeline:
        left_out = entry.pop("_left_out", ())
        if entry.get("suppressed") or entry.get("kind") == "unsupported":
            continue
        found = dict.fromkeys(left_out, "")
        # Of a sketch only its plane follows. Its curves are written where they are.
        sketch = entry.get("kind") == "sketch"
        _collect({key: value for key, value in entry.items()
                  if (key == "plane" if sketch else key != "formulas")}, [], found)
        if sketch and entry.get("id") in still:
            found = dict.fromkeys(found, "")
        if found:
            entry["formulas"] = found
    return timeline
