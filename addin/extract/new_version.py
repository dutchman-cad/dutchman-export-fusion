"""A daily, optional release check. This module never imports or calls Fusion."""

import contextlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import urllib.parse
import urllib.request

PROJECT_PAGE = "https://github.com/dutchman-cad/dutchman-export-fusion"
LATEST_URL = "https://api.github.com/repos/dutchman-cad/dutchman-export-fusion/releases/latest"
DAY = 24 * 60 * 60
_LIMIT = 65536


def version_number(text):
    """A numeric SemVer key; a final release sorts after its previews."""
    if not isinstance(text, str) or len(text) > 256:
        return None
    match = re.fullmatch(
        r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
        r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
        r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", text)
    if not match:
        return None
    major, minor, patch, preview = match.groups()
    parts = []
    if preview is not None:
        for part in preview.split("."):
            if not part or (part.isdigit() and len(part) > 1 and part.startswith("0")):
                return None
            parts.append((0, int(part)) if part.isdigit() else (1, part))
    return (int(major), int(minor), int(patch), preview is None, tuple(parts))


def installed_version():
    path = Path(__file__).resolve().parents[1] / "DutchmanExport.manifest"
    version = json.loads(path.read_text(encoding="utf-8"))["version"]
    if version_number(version) is None:
        raise ValueError("DutchmanExport.manifest has no valid version")
    return version


def settings_path():
    """Beside the user's other application settings, outside the installed add-in."""
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "dutchman-export-fusion" / "new-version.json"


def _release(answer):
    if not isinstance(answer, dict) or answer.get("prerelease") is not False or answer.get("draft") is not False:
        return None
    tag = answer.get("tag_name")
    key = version_number(tag)
    if key is None or not key[3]:
        return None
    page = PROJECT_PAGE + "/releases/tag/" + urllib.parse.quote(tag, safe="")
    if answer.get("html_url") != page:
        return None
    return {"tag_name": tag, "html_url": page, "prerelease": False, "draft": False}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never follow a response to another address.


def _ask():
    request = urllib.request.Request(LATEST_URL, headers={"User-Agent": "dutchman-export-fusion"})
    with urllib.request.build_opener(_NoRedirect()).open(request, timeout=3) as response:
        data = response.read(_LIMIT + 1)
    return json.loads(data) if len(data) <= _LIMIT else None


class Checker:
    """Only plain data crosses the thread boundary. Disk or network failures stay silent."""

    def __init__(self, path=None, clock=time.time, ask=_ask):
        self.path = Path(path) if path is not None else settings_path()
        self.clock, self.ask = clock, ask
        self._lock = threading.RLock()
        self._disk_lock = threading.Lock()
        self._running = False
        self._state = {"enabled": True, "asked_at": 0, "release": None, "offered": None, "startup_asked": False,
                       "no_time_limit": False}
        with contextlib.suppress(Exception):
            with self.path.open(encoding="utf-8") as file:
                state = json.loads(file.read(_LIMIT + 1))
            if isinstance(state, dict):
                self._state["enabled"] = state.get("enabled") is not False
                stamp = state.get("asked_at")
                if isinstance(stamp, (int, float)) and 0 <= stamp < float("inf"):
                    self._state["asked_at"] = stamp
                self._state["release"] = _release(state.get("release"))
                if isinstance(state.get("offered"), str):
                    self._state["offered"] = state["offered"]
                self._state["startup_asked"] = state.get("startup_asked") is True
                self._state["no_time_limit"] = state.get("no_time_limit") is True

    @property
    def enabled(self):
        with self._lock:
            return self._state["enabled"]

    def _save(self):
        # File writes never hold the lock used by the export's cached notice.
        with self._disk_lock:
            with self._lock:
                snapshot = dict(self._state)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(snapshot), encoding="utf-8")
            os.replace(temporary, self.path)

    @property
    def no_time_limit(self):
        """Whether an export may look for more editable steps for as long as it takes. It's kept in this file
        so that the add-in has only one."""
        with self._lock:
            return self._state["no_time_limit"]

    def set_enabled(self, enabled):
        return self._set("enabled", enabled)

    def set_no_time_limit(self, on):
        return self._set("no_time_limit", on)

    def _set(self, key, value):
        with self._lock:
            self._state[key] = bool(value)
        try:
            self._save()
            return True
        except Exception:
            return False

    def first_offer(self, page):
        """True once for each release page: the line stays, the question after an export doesn't."""
        with self._lock:
            if self._state["offered"] == page:
                return False
            self._state["offered"] = page
        with contextlib.suppress(Exception):
            self._save()
        return True

    def first_startup_question(self):
        """True once for this account, and only if that is on disk: never ask at every start."""
        with self._lock:
            if self._state["startup_asked"]:
                return False
            self._state["startup_asked"] = True
        try:
            self._save()
            return True
        except Exception:
            return False

    def start(self):
        """Return immediately, even when the server never answers. No join on the UI thread."""
        with self._lock:
            now = self.clock()
            if (not self._state["enabled"] or self._running
                    or (self._state["asked_at"] and now - self._state["asked_at"] < DAY)):
                return
            self._running = True
            self._state["asked_at"] = now
        try:
            threading.Thread(target=self._work, daemon=True).start()
        except Exception:
            with self._lock:
                self._running = False

    def _work(self):
        try:
            with self._lock:
                if not self._state["enabled"]:
                    return
                self._state["release"] = None
            # Save attempts too: being offline must not cause repeated questions.
            self._save()
            with self._lock:
                if not self._state["enabled"]:
                    return
            release = _release(self.ask())
            with self._lock:
                if self._state["enabled"]:
                    self._state["release"] = release
            self._save()
        except Exception:
            pass
        finally:
            with self._lock:
                self._running = False

    def notice(self, installed):
        """A cached (line, release page), or None. Never performs network IO."""
        with self._lock:
            release = self._state["release"] if self._state["enabled"] else None
            if not release or self.clock() - self._state["asked_at"] >= DAY:
                return None
            current, latest = version_number(installed), version_number(release["tag_name"])
            if current is None or latest <= current:
                return None
            version = release["tag_name"].removeprefix("v")
            return (f"New version {version} is available (installed: {installed}). If Dutchman installed this add-in, update it there; otherwise download it from the release page.",
                    release["html_url"])


# The Windows setup's entry in Installed apps, for this account only.
INSTALLED_APPS = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\DutchmanExportFusion_is1"


def refresh_installed_apps(version, registry=None):
    """True when the entry's version was corrected: Dutchman and the zip replace the add-in without the setup.

    Never creates an entry, and never fails."""
    try:
        if registry is None:
            if sys.platform != "win32":
                return False
            import winreg as registry
        with registry.OpenKey(registry.HKEY_CURRENT_USER, INSTALLED_APPS, 0,
                              registry.KEY_QUERY_VALUE | registry.KEY_SET_VALUE) as key:
            if registry.QueryValueEx(key, "DisplayVersion")[0] == version:
                return False
            registry.SetValueEx(key, "DisplayVersion", 0, registry.REG_SZ, version)
        return True
    except Exception:
        return False


_checker = None


def checker():
    global _checker
    if _checker is None:
        _checker = Checker()
    return _checker
