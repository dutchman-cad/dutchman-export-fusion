"""One unsaved document for the whole export, where a stored body is written alone.

Adding a component to a big design takes seconds, as Fusion computes the whole design. A new
direct-modeling document takes a copied body and writes its STEP file in a fraction of that. It is
opened once, the user's document is made active again at once, and it is closed unsaved when the
export ends. Without it, a body is copied in the open design as before."""

import gc

from .common import items

_current = None


def current():
    """The scratch document of the running export, or None outside one."""
    return _current


class Session:
    """The scratch document for one export. Entering it opens nothing."""

    def __init__(self, app):
        self.app = app
        self.notes = []
        # Components whose bodies Fusion can't copy to learn their color, such as linked ones.
        self.uncopyable = set()
        self._document = None
        self._design = None
        self._unusable = False
        self._before = None

    def __enter__(self):
        global _current
        self._before, _current = _current, self
        return self

    def __exit__(self, *_):
        global _current
        _current = self._before
        self.close()
        return False

    def open(self):
        """The scratch design, or None when there is none to use."""
        if self._design is None and not self._unusable:
            try:
                self._open()
            except ImportError:
                self._unusable = True  # outside Fusion there are no documents to open
            except Exception as why:
                self._give_up(str(why) or type(why).__name__)
        return self._design

    def _open(self):
        import adsk.core
        import adsk.fusion
        users = self.app.activeDocument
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
            if users is not None and self.app.activeDocument != users:
                self._activate(users)
        self._design = design

    def _activate(self, document):
        try:
            document.activate()
            if self.app.activeDocument == document:
                return
        except RuntimeError:
            pass
        note = ("The export could not make your design the active document again; "
                "switch back to it in Fusion")
        if note not in self.notes:
            self.notes.append(note)
        raise RuntimeError("the design couldn't be made active again")

    def _give_up(self, why):
        self._unusable = True
        self.notes.append(f"Info: the export couldn't use a scratch document ({why}), so it copied stored "
                          "bodies in the open design, which takes longer")
        self.close()

    def write(self, put, export, path):
        """What `export` writes of the one body that `put` puts into the empty scratch design, or
        None when that didn't work. The design is left empty."""
        design = self.open()
        if design is None:
            return None
        root = None
        try:
            root = design.rootComponent
            put(root)
            bodies = items(root.bRepBodies)
            if len(bodies) != 1:
                return None
            # A copy of a hidden body is hidden too, and a STEP file leaves such a body out.
            bodies[0].isLightBulbOn = True
            return export(design.exportManager, root, path)
        except Exception:
            return None
        finally:
            bodies = None
            emptied = self._empty(root)
            design = root = None  # nothing of the document may be left when it is closed
            if not emptied:
                self._give_up("it couldn't be emptied")

    @staticmethod
    def _empty(root):
        """Whether the scratch design has no body any more."""
        try:
            for body in reversed(items(root.bRepBodies)):
                body.deleteMe()
            return not items(root.bRepBodies)
        except Exception:
            return False

    def close(self):
        """Close the scratch document without saving it."""
        document, self._document, self._design = self._document, None, None
        if document is None:
            return
        # Fusion ends when an object of a closed document is freed later (see runner.let_go).
        gc.collect()
        try:
            users = self.app.activeDocument
            if users == document:
                users = None
            closed = document.close(False) is not False
        except RuntimeError:
            users, closed = None, False
        if not closed:
            self.notes.append("Info: the export opened an unsaved scratch document and could not close it; "
                              "close it without saving")
        elif users is not None:
            try:
                if self.app.activeDocument != users:
                    self._activate(users)
            except RuntimeError:
                pass  # said in the notes
