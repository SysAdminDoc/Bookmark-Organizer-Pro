import inspect

import pytest

from scripts import extension_e2e_smoke as smoke


def test_report_accepts_passed_and_unsupported_browser_checks():
    smoke.validate_report(
        [
            smoke.CheckResult("loaded", "passed", "ok"),
            smoke.CheckResult("optional_api", "skipped", "unavailable"),
        ]
    )


def test_report_names_every_failed_contract():
    with pytest.raises(smoke.ExtensionSmokeError) as failure:
        smoke.validate_report(
            [
                smoke.CheckResult("service_worker_restart", "failed", "timeout"),
                smoke.CheckResult("offline_queue", "failed", "not persisted"),
            ]
        )
    assert "service_worker_restart: timeout" in str(failure.value)
    assert "offline_queue: not persisted" in str(failure.value)


def test_loaded_extension_smoke_is_persistent_headless_and_behavioral():
    source = inspect.getsource(smoke.run_smoke)
    assert "launch_persistent_context" in source
    assert 'channel="chromium"' in source
    assert "headless=True" in source
    assert "--disable-extensions-except" in source
    assert "--load-extension" in source
    restart_source = inspect.getsource(smoke._restart_extension)
    assert '"Target.closeTarget"' in restart_source
    assert '"service_worker"' in restart_source
    for contract in (
        "permissions",
        "context_menu_registration",
        "side_panel",
        "live_api_pairing",
        "service_worker_restart",
        "context_menu_save",
        "tab_strip_save",
        "sanitized_capture",
        "offline_queue",
        "reading_list",
        "local_network_access",
    ):
        assert contract in source
    load_source = inspect.getsource(smoke._load_unpacked_over_cdp)
    assert '"Extensions.loadUnpacked"' in load_source


class _FakeWorker:
    def __init__(self, result):
        self.result = result

    def evaluate(self, _expression, _arg=None):
        return self.result


class _FakeManager:
    def __init__(self, saved):
        self.saved = saved

    def url_exists(self, _url):
        return self.saved


def test_local_network_access_check_fails_when_chrome_asked_or_the_save_was_blocked():
    untouched = {"local-network-access": "prompt", "loopback-network": "prompt"}
    saved = {"before": untouched, "after": untouched, "status": 201, "queued": False}
    assert smoke._local_network_access_check(_FakeWorker(saved), _FakeManager(True)).status == "passed"

    granted = dict(saved, after={"local-network-access": "granted", "loopback-network": "granted"})
    assert smoke._local_network_access_check(_FakeWorker(granted), _FakeManager(True)).status == "failed"

    blocked = dict(saved, status=0, queued=True)
    assert smoke._local_network_access_check(_FakeWorker(blocked), _FakeManager(False)).status == "failed"


def test_smoke_refuses_the_real_data_folder(monkeypatch, tmp_path):
    import bookmark_organizer_pro.constants as constants

    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.fail.Keyring")
    with pytest.raises(smoke.ExtensionSmokeError, match="real data folder"):
        smoke._isolate_data_dir(smoke.REAL_DATA_DIR)
    assert smoke.main(["--data-dir", str(smoke.REAL_DATA_DIR / "nested")]) == 2

    monkeypatch.setattr(constants, "APP_DIR", smoke.REAL_DATA_DIR)
    with pytest.raises(smoke.ExtensionSmokeError, match="refusing to run"):
        smoke._isolate_data_dir(tmp_path)

    monkeypatch.setattr(constants, "APP_DIR", tmp_path / "isolated")
    assert smoke._isolate_data_dir(tmp_path) == tmp_path / "isolated"


def test_smoke_defaults_to_disposable_profile_and_data_directories():
    source = inspect.getsource(smoke.main)
    assert "bop-extension-profile-" in source
    assert "bop-extension-data-" in source
    assert "profile_temp.cleanup()" in source
    assert "data_temp.cleanup()" in source
