"""Tells what a running export is doing, and stops it when a person clicks Cancel.

The caller picks who is told: `Dialog` for an export started by a click, `Log` for one started by a
program. The code that reads a design calls `current()`, which says nothing unless `reporting` is
around it. Nothing that goes wrong with the telling stops an export.
"""

import contextlib
import subprocess
import threading
import time

STEPS = "Reading steps"
SHAPES = "Reading shapes"
COLORS = "Fusion is writing the colors (this can take several minutes)"
WRITING = "Writing the SolidCraft file"
DESCRIBING = "Describing the steps that aren't editable"

TITLE = "Export to SolidCraft"
# A part with fewer steps than this is read too fast for a count of its own.
MANY_STEPS = 25
# The dialog is redrawn at most this often between two steps, in seconds.
_REDRAW = 0.1
_FULL = 1000


# The line under the others while parts are read again, which can take hours on a long design.
CANCEL_KEEPS = "Cancel keeps the result there is already."


class Canceled(BaseException):
    """The person clicked Cancel. Not an Exception: many readers go on after one of those, and no
    reader may go on after this."""

    def __init__(self):
        super().__init__("it was canceled, and nothing was exported")
        self.unchanged = True  # whether the design is as it was before
        self.notes = []        # what the person still has to know

    def __str__(self):
        return "\n".join([self.args[0], *self.notes])

    def message(self):
        """What to tell the person."""
        said = "The export was canceled. Nothing was exported."
        if self.unchanged:
            said += " Your design is as it was before."
        notes = dict.fromkeys(note[len("Info: "):] if note.startswith("Info: ") else note for note in self.notes)
        return "\n\n".join([said, *notes])


class Progress:
    """Tells nobody anything. This is what the extraction code gets by default."""

    def stage(self, text):
        """What starts now, one of the texts above."""

    def parts(self, total, word="part"):
        """How many parts are read from here on, and what to call one."""

    def part(self):
        """The next part starts, with its steps."""

    def step(self, done, total):
        """`done` of `total` steps are read, and the next one starts."""

    def again(self, text):
        """What to say in place of the stages while parts are read again, or None once they are."""

    def holds(self, result):
        """Whether there is a result already, which a click on Cancel keeps."""

    def check(self):
        """Raises Canceled once the person has clicked Cancel."""

    def resume(self):
        """Go on after Canceled, because the click only ended a part of the export."""

    def close(self):
        """Nothing more is told for now."""


class _Telling(Progress):
    """Works out the line to tell. `_tell(line, new)` gets it; `new` is False when only a count moved."""

    def __init__(self):
        self._stage, self._word = STEPS, "part"
        self._again = None
        self._holds = False
        self._part = self._parts = self._step = self._steps = 0
        self._share = 0.0  # how much of the reading is done, from 0 to 1

    def stage(self, text):
        self.check()
        self._stage, self._step, self._steps = text, 0, 0
        self._tell(self._line(), True)
        self.check()

    def again(self, text):
        self._again = text

    def holds(self, result):
        self._holds = result

    def parts(self, total, word="part"):
        self._part, self._parts, self._word, self._share = 0, total, word, 0.0

    def part(self):
        self._part += 1
        self._share = max(self._share, self._read(0.0))
        self.stage(STEPS)

    def step(self, done, total):
        self.check()
        self._step, self._steps = done + 1, total
        # A part can be read more than once, and the bar doesn't go back for that.
        self._share = max(self._share, self._read(done / total if total else 0.0))
        self._tell(self._line(), False)
        self.check()

    def _read(self, of_part):
        return min(1.0, (max(self._part, 1) - 1 + of_part) / max(self._parts, 1))

    def _line(self):
        counts = []
        if self._stage in (STEPS, SHAPES) and self._part and self._parts > 1:
            counts.append(f"{self._word} {self._part} of {self._parts}")
        if self._stage == STEPS and self._step and self._steps >= MANY_STEPS:
            counts.append(f"step {self._step} of {self._steps}")
        stage = self._again if self._again and self._stage in (STEPS, SHAPES) else self._stage
        line = stage + (": " + ", ".join(counts) if counts else "")
        return line + "\n" + CANCEL_KEEPS if self._holds else line

    def _tell(self, line, new):
        raise NotImplementedError


class Log(_Telling):
    """Writes each line when it starts, and again with its seconds when it ends. Single steps aren't
    written. `write` takes one line."""

    def __init__(self, write):
        super().__init__()
        self._write, self._running, self._since = write, None, 0.0

    def _tell(self, line, new):
        if new and line != self._running:
            self.close()
            self._running, self._since = line, time.monotonic()
            self._put(line)

    def close(self):
        line, self._running = self._running, None
        if line is not None:
            self._put(f"{line}: took {time.monotonic() - self._since:.1f} s")

    def _put(self, text):
        with contextlib.suppress(Exception):
            self._write(text)


class Dialog(_Telling):
    """Fusion's progress dialog, with Cancel. It opens with the first line. When anything about it
    fails, it is put away, and the export goes on without it."""

    def __init__(self, ui):
        super().__init__()
        self._ui, self._window, self._broken = ui, None, False
        self._canceled = False
        self._drawn = self._pumped = 0.0

    def _tell(self, line, new):
        now = time.monotonic()
        if self._broken or (not new and now - self._drawn < _REDRAW):
            return
        self._drawn = now
        try:
            window = self._window
            if window is None:
                window = self._window = self._ui.createProgressDialog()
                window.cancelButtonText = "Cancel"
                window.isCancelButtonShown = True
                if window.show(TITLE, line, 0, _FULL, 0) is False:
                    raise RuntimeError("Fusion didn't show the dialog")
            window.message = line
            # Never full: a dialog may close itself then.
            window.progressValue = min(_FULL - 1, int(_FULL * self._share))
        except Exception:
            self._broken = True
            self.close()
            return
        self._pump()

    def _pump(self):
        """Let Fusion draw the line and take a click on Cancel."""
        self._pumped = time.monotonic()
        with contextlib.suppress(Exception):
            import adsk
            adsk.doEvents()

    def run(self, args, **options):
        """`subprocess.run`, with the dialog drawn meanwhile. A click on Cancel counts once the program
        is done: ending it could leave a SolidCraft that it started writing files."""
        came = {}

        def work():
            try:
                came["done"] = subprocess.run(args, **options)
            except Exception as why:
                came["why"] = why
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        while thread.is_alive():
            thread.join(_REDRAW)
            if self._window is not None:
                self._pump()
        if "why" in came:
            raise came["why"]
        return came["done"]

    def check(self):
        if self._window is not None and not self._canceled:
            if time.monotonic() - self._pumped >= _REDRAW:
                self._pump()  # a click during a long call into Fusion still waits
            try:
                self._canceled = bool(self._window.wasCancelled)
            except Exception:
                self._broken = True
                self.close()
        if self._canceled:
            raise Canceled()

    def resume(self):
        self._canceled = False
        self.close()  # the window stays canceled, so the next line opens another one

    def close(self):
        window, self._window = self._window, None
        if window is not None:
            with contextlib.suppress(Exception):
                window.hide()


_current = Progress()


def current():
    """Whom the running export tells what it does."""
    return _current


@contextlib.contextmanager
def reporting(progress):
    """Tell `progress` what the export in this block does."""
    global _current
    before, _current = _current, progress
    try:
        yield progress
    finally:
        _current = before
        progress.close()


def busy():
    """Whether an export started by a click is running. Its dialog lets other events of Fusion in, and
    no second export may start from one."""
    return isinstance(_current, Dialog)
