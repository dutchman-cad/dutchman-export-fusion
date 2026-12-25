"""One unsaved document for the whole export, where a stored body is written alone.

Adding a component to a big design takes seconds, as Fusion computes the whole design. A new
direct-modeling document takes a copied body and writes its STEP file in a fraction of that. It is
opened once, the user's document is made active again at once, and it is closed unsaved when the
export ends. Without it, a body is copied in the open design as before."""

import gc
import traceback

from .common import items

_current = None

LEFT_OPEN = ("Info: the export opened an unsaved scratch document and could not close it; "
             "close it without saving")


class Lost(BaseException):
    """The user's design couldn't be made the active document again. Not an Exception: the export
    reads names and links from the active document, so no reader may catch this and go on."""


def _drop(error):
    """Free what the frames behind `error` hold. Fusion ends when an object of a closed document is
    freed later (see runner.let_go)."""
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        traceback.clear_frames(error.__traceback__)
        error = error.__cause__ or error.__context__


def current():
    """The scratch document of the running export, or None outside one."""
    return _current


class Session:
    """The scratch document for one export. Entering it opens nothing."""

    def __init__(self, app):
        self.app = app
        self.notes = []
        # Set when a document other than the user's couldn't be made active again.
        self.strayed = False
        # Components where Fusion couldn't copy a body in the open design either to learn its color.
        self.uncopyable = set()
        self._document = None
        self._design = None
        self._unusable = False
        self._sealed = False
        self._users = None  # the document the user had active when the scratch document opened
        # Why the last `write` gave nothing.
        self.why = None
        self._before = None

    def __enter__(self):
        global _current
        self._before, _current = _current, self
        return self

    def __exit__(self, *_):
        global _current
        _current = self._before
        self.close(final=True)
        return False

    def seal(self):
        """Open no document from here on. Opening one while a timeline is rolled back isn't measured."""
        self._sealed = True

    def open(self):
        """The scratch design, or None when there is none to use."""
        if self._design is None and not self._unusable and not self._sealed:
            why = None
            try:
                self._open()
            except ImportError:
                self._unusable = True  # outside Fusion there are no documents to open
            except Exception as exc:
                why = str(exc) or type(exc).__name__
                _drop(exc)
            if why is not None:
                self._give_up(why)  # outside the handler, so the error holds nothing any more
        return self._design

    def _open(self):
        import adsk.core
        import adsk.fusion
        self._users = self.app.activeDocument
        document = None
        try:
            document = self.app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
            if document is None:
                raise RuntimeError("Fusion opened no new document")
            self._document = document
            design = adsk.fusion.Design.cast(document.products.itemByProductType("DesignProductType"))
            design.designType = adsk.fusion.DesignTypes.DirectDesignType
        finally:
            # Everything else reads the active document.
            if self._users is not None and self.app.activeDocument != self._users:
                if not self._activate(self._users):
                    raise RuntimeError("the design couldn't be made active again")
        self._design = design

    def _activate(self, document):
        try:
            document.activate()
            return self.app.activeDocument == document
        except RuntimeError:
            return False

    def _give_up(self, why):
        self._unusable = True
        self.notes.append(f"Info: the export couldn't use a scratch document ({why}), so it copied stored "
                          "bodies in the open design, which takes longer")
        self.close()

    def write(self, put, export, path, count=1):
        """What `export` writes of the `count` bodies that `put` puts into the empty scratch design,
        or None when that didn't work, and `why` then says the reason. The design is left empty."""
        self.why = None
        design = self.open()
        if design is None:
            self.why = "there is no scratch document"
            return None
        before = self.app.activeDocument
        root = None
        try:
            root = design.rootComponent
            put(root)
            bodies = items(root.bRepBodies)
            if len(bodies) != count:
                self.why = f"Fusion made {len(bodies)} copies of {count} bodies"
                return None
            # A copy of a hidden body is hidden too, and a STEP file leaves such a body out.
            for body in bodies:
                body.isLightBulbOn = True
            return export(design.exportManager, root, path)
        except Exception as exc:
            self.why = str(exc) or type(exc).__name__
            _drop(exc)
            return None
        finally:
            bodies = body = None
            emptied = self._empty(root)
            design = root = None  # nothing of the document may be left when it is closed
            if not emptied:
                self._give_up("it couldn't be emptied")
            self._restore(before)

    def _restore(self, back):
        """Make `back` the active document again. Raises Lost when that is the user's and it can't be
        done. Any other one, such as a linked design that is being read, sets `strayed`."""
        if back is None or self.app.activeDocument == back or self._activate(back):
            return
        if back != self._users:
            self.strayed = True
            return
        raise Lost("the export could not make your design the active document again after it used a "
                   "scratch document. Switch back to your design in Fusion, close the unsaved document "
                   "without saving, and export again")

    @staticmethod
    def _empty(root):
        """Whether the scratch design has no body any more."""
        try:
            for body in reversed(items(root.bRepBodies)):
                body.deleteMe()
            return not items(root.bRepBodies)
        except Exception:
            return False

    def close(self, final=False):
        """Close the scratch document without saving it, and make sure of the active document: the
        user's, or during the export the one that was active just before, as a linked design is while
        its parts are read."""
        document, self._document, self._design = self._document, None, None
        if document is not None:
            gc.collect()  # nothing of the document may be left (see _drop)
            back = self._users
            try:
                active = self.app.activeDocument
                if not final and active is not None and active != document:
                    back = active
                closed = document.close(False) is not False
            except RuntimeError as exc:
                closed = False
                _drop(exc)
            if not closed:
                self.notes.append(LEFT_OPEN)
        elif final:
            back = self._users
        else:
            return
        self._restore(back)
