"""Release checks use stand-in replies only; no network and no Fusion."""

import contextlib
import json
import threading
from types import SimpleNamespace as NS

import pytest

from extract import new_version as nv

NOW = 200000.0


def release(tag="v0.1.1", **changes):
    return dict(tag_name=tag, html_url=nv.PROJECT_PAGE + "/releases/tag/" + tag,
                prerelease=False, draft=False, **changes)


@pytest.fixture
def threads(monkeypatch):
    made = []
    real = threading.Thread

    def thread(*args, **kwargs):
        result = real(*args, **kwargs)
        made.append(result)
        return result

    monkeypatch.setattr(nv.threading, "Thread", thread)
    yield made
    for result in made:
        result.join(2)
        assert not result.is_alive()


def checked(tmp_path, threads, answer=None, ask=None):
    check = nv.Checker(tmp_path / "settings" / "new-version.json", clock=lambda: NOW,
                       ask=ask or (lambda: answer))
    check.start()
    threads[-1].join(2)
    assert not threads[-1].is_alive()
    return check


@pytest.mark.parametrize("tag,shown", [("v0.1.1", True), ("v0.1.0", False), ("v0.0.9", False),
                                      ("v0.2.0-preview.1", False), ("v0.1.10", True)])
def test_only_a_newer_final_release_has_a_notice(tmp_path, threads, tag, shown):
    check = checked(tmp_path, threads, release(tag))
    notice = check.notice("0.1.0")
    assert bool(notice) is shown
    if shown:
        line, page = notice
        assert "installed: 0.1.0" in line and tag[1:] in line
        assert "update it there" in line and "download" in line
        assert "\n" not in line
        assert page == release(tag)["html_url"]


def test_versions_compare_numbers_and_previews():
    assert nv.version_number("0.1.0-preview.23") < nv.version_number("0.1.0")
    assert nv.version_number("0.1.0-preview.9") < nv.version_number("0.1.0-preview.23")
    assert nv.version_number("0.1.9") < nv.version_number("0.1.10")
    assert nv.version_number("0.1.0+build.2") == nv.version_number("v0.1.0")
    assert nv.version_number("0.1.0-preview.01") is None
    assert nv.version_number(None) is None


def test_a_preview_install_can_update_to_the_final_release(tmp_path, threads):
    check = checked(tmp_path, threads, release("v0.1.0"))
    assert check.notice("0.1.0-preview.23")


@pytest.mark.parametrize("answer", [None, [], {}, {"tag_name": "v0.1.1"},
                                   release("nonsense"), release("v0.2.0-preview.1"),
                                   dict(release(), prerelease=True), dict(release(), draft=True),
                                   dict(release(), html_url="https://example.invalid/elsewhere")])
def test_broken_answers_and_prereleases_say_nothing(tmp_path, threads, answer):
    check = checked(tmp_path, threads, answer)
    assert check.notice("0.1.0") is None


def test_daily_limit_survives_restart_and_includes_failed_attempts(tmp_path, threads):
    calls = []

    def offline():
        calls.append(1)
        raise OSError("offline")

    check = checked(tmp_path, threads, ask=offline)
    check.start()
    restarted = nv.Checker(check.path, clock=lambda: NOW + 2 * 3600, ask=offline)
    restarted.start()
    assert calls == [1]
    assert restarted.notice("0.1.0") is None
    restarted.clock = lambda: NOW + nv.DAY
    restarted.start()
    threads[-1].join(2)
    assert calls == [1, 1]


def test_switched_off_means_no_question_and_no_notice_after_restart(tmp_path, threads):
    check = checked(tmp_path, threads, release())
    assert check.set_enabled(False)
    restarted = nv.Checker(check.path, clock=lambda: NOW + nv.DAY, ask=lambda: pytest.fail("network while off"))
    restarted.start()
    assert not restarted.enabled and len(threads) == 1
    assert restarted.notice("0.1.0") is None


def test_cache_is_small_and_does_not_keep_other_reply_fields(tmp_path, threads):
    check = checked(tmp_path, threads, dict(release(), body="unused" * 10000))
    assert check.path.stat().st_size < 1024
    assert "unused" not in check.path.read_text()
    restarted = nv.Checker(check.path, clock=lambda: NOW + 100)
    assert restarted.notice("0.1.0") == check.notice("0.1.0")
    restarted.clock = lambda: NOW + nv.DAY
    assert restarted.notice("0.1.0") is None


def test_return_is_immediate_and_off_during_a_request_stays_off(tmp_path, threads):
    entered, finish = threading.Event(), threading.Event()

    def waiting():
        entered.set()
        assert finish.wait(2)
        return release()

    check = nv.Checker(tmp_path / "new-version.json", clock=lambda: NOW, ask=waiting)
    try:
        check.start()
        assert entered.wait(1)  # start returned while the request is still waiting
        check.start()
        assert len(threads) == 1
        assert check.notice("0.1.0") is None
        assert check.set_enabled(False)
    finally:
        finish.set()
    threads[-1].join(2)
    assert not nv.Checker(check.path).enabled
    assert check.notice("0.1.0") is None


def test_unwritable_cache_never_causes_network_or_an_exception(tmp_path, threads):
    parent = tmp_path / "not-a-folder"
    parent.write_text("file")
    check = nv.Checker(parent / "cache.json", clock=lambda: NOW, ask=lambda: pytest.fail("no persistent limit"))
    check.start()
    threads[-1].join(2)
    assert check.notice("0.1.0") is None
    assert not check.set_enabled(False)


def test_bad_settings_are_ignored(tmp_path):
    path = tmp_path / "cache.json"
    for text in ("broken", "[]", '{"asked_at": "never"}', '{"asked_at": NaN}', '{"release": []}'):
        path.write_text(text)
        check = nv.Checker(path)
        assert check.enabled and check.notice("0.1.0") is None


def test_request_has_only_the_fixed_address_name_and_time_limit(monkeypatch):
    calls = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self, limit):
            assert limit == 65537
            return json.dumps(release()).encode()

    def open_request(request, timeout):
        calls.append((request.full_url, request.header_items(), request.data, timeout))
        return Reply()

    def opener(handler):
        assert isinstance(handler, nv._NoRedirect)
        assert handler.redirect_request(None, None, 302, "", {}, "https://example.invalid") is None
        return NS(open=open_request)

    monkeypatch.setattr(nv.urllib.request, "build_opener", opener)
    assert nv._ask() == release()
    assert calls == [(nv.LATEST_URL, [("User-agent", "dutchman-export-fusion")], None, 3)]


def test_settings_live_outside_the_addin(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(nv.Path, "home", lambda: tmp_path)
    for platform, base in (("win32", tmp_path / "roaming"),
                           ("darwin", tmp_path / "Library" / "Application Support"),
                           ("linux", tmp_path / "config")):
        monkeypatch.setattr(nv.sys, "platform", platform)
        assert nv.settings_path() == base / "dutchman-export-fusion" / "new-version.json"


def test_thread_start_failure_is_silent(monkeypatch, tmp_path):
    def unavailable(**kwargs):
        raise RuntimeError("no thread")
    monkeypatch.setattr(nv.threading, "Thread", unavailable)
    check = nv.Checker(tmp_path / "cache.json")
    check.start()
    assert check.notice("0.1.0") is None


def test_a_waiting_settings_write_does_not_block_cached_notice(tmp_path, threads, monkeypatch):
    entered, finish = threading.Event(), threading.Event()
    check = nv.Checker(tmp_path / "cache.json", clock=lambda: NOW)

    def slow_save():
        entered.set()
        assert finish.wait(2)

    monkeypatch.setattr(check, "_save", slow_save)
    monkeypatch.setattr(check, "ask", lambda: None)
    try:
        check.start()
        assert entered.wait(1)
        assert check.notice("0.1.0") is None
    finally:
        finish.set()


@pytest.mark.parametrize("text", ["0.1", "0.1.0+bad..bits", "0.1.0-preview..2", "01.1.0", "9" * 300 + ".1.0"])
def test_malformed_version_numbers_are_ignored(text):
    assert nv.version_number(text) is None


class Registry:
    """The few names of winreg that the add-in uses, over one entry or none."""
    HKEY_CURRENT_USER, KEY_QUERY_VALUE, KEY_SET_VALUE, REG_SZ = "HKCU", 1, 2, "text"

    def __init__(self, entry):
        self.entry = entry

    def OpenKey(self, root, path, reserved, access):
        assert (root, path, access) == ("HKCU", nv.INSTALLED_APPS, 3)
        if self.entry is None:
            raise FileNotFoundError(path)
        return contextlib.nullcontext(self.entry)

    def QueryValueEx(self, key, name):
        return key[name], self.REG_SZ

    def SetValueEx(self, key, name, reserved, kind, value):
        key[name] = value


def test_installed_apps_shows_the_version_that_runs():
    entry = {"DisplayVersion": "0.1.0", "Publisher": "Dutchman contributors"}
    assert nv.refresh_installed_apps("0.1.1", Registry(entry))
    assert entry["DisplayVersion"] == "0.1.1" and entry["Publisher"] == "Dutchman contributors"
    assert not nv.refresh_installed_apps("0.1.1", Registry(entry))
    missing = Registry(None)
    assert not nv.refresh_installed_apps("0.1.1", missing) and missing.entry is None
