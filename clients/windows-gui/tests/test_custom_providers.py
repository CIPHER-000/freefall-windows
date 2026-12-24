from __future__ import annotations

import json
import os
import socket
import sys
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

from freefall_gui import paths  # noqa: E402
from freefall_gui import app as app_module  # noqa: E402
from freefall_gui import settings_dialog as sd  # noqa: E402
from freefall_gui.backend import brain_launch, provider_launch_env  # noqa: E402
from freefall_gui.custom_providers import (  # noqa: E402
    CUSTOM_PROVIDER_ID,
    CustomProvider,
    custom_base_url_env,
    custom_key_env,
    new_custom_provider_id,
    normalize_custom_providers,
    probe_openai_compatible,
    validate_custom_base_url,
)
from freefall_gui.settings import Settings, load_settings, save_settings  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def keys(monkeypatch):
    values: dict[str, str] = {}
    monkeypatch.setattr(sd, "read_user_env", lambda name, default=None: values.get(name, default))
    return values


@pytest.fixture
def messages(monkeypatch):
    seen = {"warnings": [], "questions": [], "answer": QMessageBox.StandardButton.Yes}

    def warning(_parent, title, text, *_args, **_kwargs):
        seen["warnings"].append((title, text))
        return QMessageBox.StandardButton.Ok

    def question(_parent, title, text, *_args, **_kwargs):
        seen["questions"].append((title, text))
        return seen["answer"]

    monkeypatch.setattr(sd.QMessageBox, "warning", warning)
    monkeypatch.setattr(sd.QMessageBox, "question", question)
    return seen


def choose_provider(dialog: sd.SettingsDialog, provider_id: str) -> None:
    index = dialog.provider_combo.findData(provider_id)
    assert index >= 0
    dialog.provider_combo.setCurrentIndex(index)
    QApplication.processEvents()


def open_dialog(qapp, settings: Settings) -> sd.SettingsDialog:
    dialog = sd.SettingsDialog(settings)
    dialog.show()
    QApplication.processEvents()
    return dialog


def custom_profile(name: str = "Cloudflare Workers AI") -> CustomProvider:
    return CustomProvider(
        new_custom_provider_id(name),
        name,
        "https://gateway.example.com/v1",
        "test-model",
    )


def test_ids_and_env_names_are_unique_and_valid():
    first = new_custom_provider_id("Cloudflare Workers AI", [])
    second = new_custom_provider_id("Cloudflare Workers AI", [first])
    assert first != second and first.startswith("custom-")
    assert custom_key_env(first) =="FREEFALL_" + first.upper().replace("-", "_") + "_API_KEY"
    assert custom_base_url_env(first) == "FREEFALL_" + first.upper().replace("-", "_") + "_BASE_URL"


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("https://api.example.com/v1", True),
        ("https://api.example.com/v1/", True),
        ("http://localhost:8000/v1", True),
        ("http://127.0.0.1:8000/v1", True),
        ("http://api.example.com/v1", False),
        ("ftp://api.example.com/v1", False),
        ("https://user:pass@api.example.com/v1", False),
        ("https://api.example.com/v1?key=x", False),
        ("not a url", False),
    ],
)
def test_custom_base_url_validation(url: str, ok: bool):
    if ok:
        assert validate_custom_base_url(url) == url.rstrip("/")
    else:
        with pytest.raises(ValueError):
            validate_custom_base_url(url)


def test_malformed_persisted_custom_records_are_dropped():
    cp = custom_profile()
    rows = [
        {"id": cp.id, "name": cp.name, "base_url": cp.base_url, "model": cp.model},
        {"id": "not-a-custom-id", "name": "Nope", "base_url": "https://x.test/v1", "model": "m"},
        {"id": "custom-bad", "name": "Bad URL", "base_url": "http://remote.test/v1", "model": "m"},
        {"id": cp.id, "name": "Duplicate", "base_url": "https://x.test/v1", "model": "m"},
    ]
    assert normalize_custom_providers(rows) == [cp]


def test_settings_roundtrip_keeps_profiles_without_storing_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "config_path", lambda: tmp_path / "windows-gui.json")
    cp = custom_profile()
    settings = Settings(
        provider=CUSTOM_PROVIDER_ID,
        model=cp.model,
        custom_providers=[cp],
        custom_provider_id=cp.id,
        accepted=[f"{cp.id}:{cp.model}"],
    )
    save_settings(settings)
    text = (tmp_path / "windows-gui.json").read_text(encoding="utf-8")
    assert "sk-test-secret" not in text
    loaded = load_settings()
    assert loaded.provider == CUSTOM_PROVIDER_ID
    assert loaded.custom_provider_id == cp.id
    assert loaded.custom_providers == [cp]
    assert loaded.spec == f"{cp.id}:{cp.model}"
    assert loaded.info.label == cp.name
    assert loaded.info.env_var == cp.env_var


def test_switching_provider_keeps_custom_profiles_in_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "config_path", lambda: tmp_path / "windows-gui.json")
    cp = custom_profile()
    settings = Settings(
        provider="deepseek",
        model="deepseek-flash",
        custom_providers=[cp],
        custom_provider_id=cp.id,
    )
    save_settings(settings)
    loaded = load_settings()
    assert loaded.provider == "deepseek"
    assert loaded.custom_providers == [cp]
    loaded.provider = CUSTOM_PROVIDER_ID
    loaded.model = cp.model
    loaded = loaded.sanitized()
    assert loaded.provider == CUSTOM_PROVIDER_ID and loaded.spec == f"{cp.id}:{cp.model}"


def test_custom_provider_key_presence_uses_its_own_env(monkeypatch):
    cp = custom_profile()
    settings = Settings(
        provider=CUSTOM_PROVIDER_ID,
        model=cp.model,
        custom_providers=[cp],
        custom_provider_id=cp.id,
    )
    monkeypatch.setattr(
        "freefall_gui.settings.read_user_env",
        lambda name: "saved-key" if name == cp.env_var else None,
    )
    assert settings.provider_key_present() is True
    monkeypatch.setattr("freefall_gui.settings.read_user_env", lambda name: None)
    assert settings.provider_key_present() is False


def test_dialog_creates_and_saves_custom_provider(qapp, keys, messages):
    dialog = open_dialog(qapp, Settings())
    try:
        choose_provider(dialog, CUSTOM_PROVIDER_ID)
        assert dialog.custom_box.isVisible()
        dialog.custom_name_edit.setText("Cloudflare Workers AI")
        dialog.custom_base_edit.setText("https://gateway.example.com/v1/")
        dialog.model_edit.setText("test-model")
        dialog.key_edit.setText("sk-test-secret")
        dialog._save()
        assert dialog.result() == QDialog.DialogCode.Accepted
        saved = dialog.out_settings
        assert saved.provider == CUSTOM_PROVIDER_ID
        assert saved.model == "test-model"
        assert len(saved.custom_providers) == 1
        profile = saved.custom_providers[0]
        assert (profile.name, profile.base_url, profile.model) == (
            "Cloudflare Workers AI",
            "https://gateway.example.com/v1",
            "test-model",
        )
        assert dialog.out_custom_keys == {profile.env_var: "sk-test-secret"}
        assert "sk-test-secret" not in json.dumps(asdict(saved))
        assert not messages["warnings"]
    finally:
        dialog.deleteLater()


def test_dialog_adds_two_custom_providers_with_independent_keys(qapp, keys, messages):
    dialog = open_dialog(qapp, Settings())
    try:
        choose_provider(dialog, CUSTOM_PROVIDER_ID)
        dialog.custom_name_edit.setText("First Gateway")
        dialog.custom_base_edit.setText("https://first.example.com/v1")
        dialog.model_edit.setText("first-model")
        dialog.key_edit.setText("first-secret")
        dialog._new_custom_provider()
        dialog.custom_name_edit.setText("Second Gateway")
        dialog.custom_base_edit.setText("https://second.example.com/v1")
        dialog.model_edit.setText("second-model")
        dialog.key_edit.setText("second-secret")
        dialog._save()
        assert dialog.result() == QDialog.DialogCode.Accepted
        saved = dialog.out_settings
        assert {item.name for item in saved.custom_providers} == {"First Gateway", "Second Gateway"}
        envs = {item.name: item.env_var for item in saved.custom_providers}
        assert envs["First Gateway"] != envs["Second Gateway"]
        assert dialog.out_custom_keys == {
            envs["First Gateway"]: "first-secret",
            envs["Second Gateway"]: "second-secret",
        }
        assert not messages["warnings"]
    finally:
        dialog.deleteLater()


def test_dialog_editing_endpoint_invalidates_consent(qapp, keys, messages):
    cp = custom_profile()
    keys[cp.env_var] = "saved-key"
    settings = Settings(
        provider=CUSTOM_PROVIDER_ID,
        model=cp.model,
        custom_providers=[cp],
        custom_provider_id=cp.id,
        accepted=[f"{cp.id}:{cp.model}"],
    )
    dialog = open_dialog(qapp, settings)
    try:
        assert dialog.custom_box.isVisible()
        dialog.custom_base_edit.setText("https://new-gateway.example.com/v1")
        dialog._save()
        assert dialog.result() == QDialog.DialogCode.Accepted
        saved = dialog.out_settings
        assert saved.custom_providers[0].id == cp.id
        assert saved.custom_providers[0].base_url == "https://new-gateway.example.com/v1"
        assert not any(item.startswith(f"{cp.id}:") for item in saved.accepted)
        assert dialog.out_custom_keys == {}
        assert not messages["warnings"]
    finally:
        dialog.deleteLater()


def test_dialog_removes_custom_provider_and_marks_key_for_deletion(qapp, keys, messages):
    cp = custom_profile()
    keys[cp.env_var] = "saved-key"
    keys["DEEPSEEK_API_KEY"] = "deepseek-key"
    settings = Settings(
        provider=CUSTOM_PROVIDER_ID,
        model=cp.model,
        custom_providers=[cp],
        custom_provider_id=cp.id,
        accepted=[f"{cp.id}:{cp.model}"],
    )
    dialog = open_dialog(qapp, settings)
    try:
        dialog._remove_custom_provider()
        QApplication.processEvents()
        assert dialog.provider_combo.currentData() == "deepseek"
        dialog._save()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.out_settings.provider == "deepseek"
        assert dialog.out_settings.custom_providers == []
        assert dialog.out_custom_remove_keys == {cp.env_var}
        assert not any(item.startswith(f"{cp.id}:") for item in dialog.out_settings.accepted)
        assert messages["questions"]
        assert not messages["warnings"]
    finally:
        dialog.deleteLater()


def test_dialog_switches_providers_without_losing_custom_drafts(qapp, keys, messages):
    cp = custom_profile()
    keys[cp.env_var] = "saved-key"
    settings = Settings(
        provider="deepseek",
        model="deepseek-flash",
        custom_providers=[cp],
        custom_provider_id=cp.id,
    )
    dialog = open_dialog(qapp, settings)
    try:
        choose_provider(dialog, CUSTOM_PROVIDER_ID)
        assert dialog.custom_box.isVisible()
        assert dialog.custom_saved_combo.count() == 1
        assert dialog.custom_name_edit.text() == cp.name
        choose_provider(dialog, "openai")
        assert not dialog.custom_box.isVisible()
        choose_provider(dialog, CUSTOM_PROVIDER_ID)
        assert dialog.custom_box.isVisible()
        assert dialog.custom_name_edit.text() == cp.name
        assert dialog.custom_saved_combo.count() == 1
        assert not messages["warnings"]
    finally:
        dialog.deleteLater()


def test_dialog_rejects_missing_fields_and_insecure_url(qapp, keys, messages):
    dialog = open_dialog(qapp, Settings())
    try:
        choose_provider(dialog, CUSTOM_PROVIDER_ID)
        dialog.custom_name_edit.setText("My Gateway")
        dialog._save()
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert messages["warnings"] and "Model ID" in messages["warnings"][-1][1]

        dialog.model_edit.setText("test-model")
        dialog.custom_base_edit.setText("http://remote.example.com/v1")
        dialog._save()
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert "https" in messages["warnings"][-1][1].lower()

        dialog.custom_base_edit.setText("https://gateway.example.com/v1")
        dialog._save()
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert "API key" in messages["warnings"][-1][1]
    finally:
        dialog.deleteLater()


def test_brain_launch_passes_custom_provider_url_and_key_env():
    cp = custom_profile()
    settings = Settings(
        provider=CUSTOM_PROVIDER_ID,
        model=cp.model,
        custom_providers=[cp],
        custom_provider_id=cp.id,
    )
    install = SimpleNamespace(brain_python=r"C:\Program Files\Freefall\brain\python\python.exe")
    args, env = brain_launch(install, settings, 8765, "owner-token")
    assert args[args.index("--provider") + 1] == f"{cp.id}:{cp.model}"
    assert args[args.index("--key-env") + 1] == f"{cp.id}={cp.env_var}"
    assert env[cp.base_url_env] == cp.base_url
    assert env["FREEFALL_PROVIDER"] == f"{cp.id}:{cp.model}"
    assert cp.base_url_env in provider_launch_env(settings)
    assert cp.env_var not in env  # only the env NAME goes in the command, never its value


def test_brain_launch_keeps_predefined_providers_unchanged():
    settings = Settings(provider="deepseek", model="deepseek-flash")
    install = SimpleNamespace(brain_python="python.exe")
    args, env = brain_launch(install, settings, 8765, "owner-token")
    assert args[args.index("--provider") + 1] == "deepseek:deepseek-flash"
    assert "--key-env" not in args
    assert env["FREEFALL_PROVIDER"] == "deepseek:deepseek-flash"


def test_apply_settings_writes_custom_keys_and_removes_deleted_ones(qapp, monkeypatch):
    cp = custom_profile()
    settings = Settings(
        provider=CUSTOM_PROVIDER_ID,
        model=cp.model,
        custom_providers=[cp],
        custom_provider_id=cp.id,
    )
    dialog = SimpleNamespace(
        out_settings=settings,
        out_key=None,
        out_remove_key=False,
        out_custom_keys={cp.env_var: "new-secret"},
        out_custom_remove_keys={"FREEFALL_CUSTOM_OLD_API_KEY"},
    )
    writes, deletes, saved = [], [], []
    monkeypatch.setattr(app_module, "write_user_env", lambda name, value: writes.append((name, value)))
    monkeypatch.setattr(app_module, "delete_user_env", lambda name: deletes.append(name))
    monkeypatch.setattr(app_module, "save_settings", lambda value: saved.append(value))
    monkeypatch.delenv(cp.env_var, raising=False)
    monkeypatch.delenv("FREEFALL_CUSTOM_OLD_API_KEY", raising=False)
    dummy = SimpleNamespace(
        _live_active=False,
        brain=None,
        phone=SimpleNamespace(start=lambda: None),
        hotkeys=SimpleNamespace(set_hotkey=lambda _value: None),
        overlay=SimpleNamespace(hide_status=lambda: None),
        popover=SimpleNamespace(set_settings_changed=lambda: None),
        _sync_launcher=lambda: None,
        stop_live=lambda _why: None,
    )
    app_module.FreefallController._apply_settings(dummy, dialog)
    assert (cp.env_var, "new-secret") in writes
    assert ("FREEFALL_PROVIDER", f"{cp.id}:{cp.model}") in writes
    assert deletes == ["FREEFALL_CUSTOM_OLD_API_KEY"]
    assert saved and dummy.settings.provider == CUSTOM_PROVIDER_ID
    assert dummy.settings.custom_providers == [cp]


class _ProbeHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        return

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        self.rfile.read(length)
        if self.path.startswith("/unauthorized/"):
            self._json(401, {"error": {"message": "invalid api key"}})
        elif self.path.startswith("/redirect/"):
            self.send_response(302)
            self.send_header("location", "/ok/v1/chat/completions")
            self.send_header("content-length", "0")
            self.end_headers()
        elif self.path.startswith("/missing/"):
            self._json(404, {"error": {"message": "not found"}})
        elif self.path.startswith("/model/"):
            self._json(400, {"error": {"message": "model x not found for sk-test-secret-key-1234"}})
        elif self.path.startswith("/wrong/"):
            self._json(200, {"hello": "world"})
        else:
            self._json(200, {"choices": [{"message": {"role": "assistant", "content": "OK"}}]})

    def _json(self, code: int, value: dict) -> None:
        body = json.dumps(value).encode("utf-8")
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def probe_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_probe_reports_success_and_useful_failures(probe_server):
    ok, message = probe_openai_compatible(f"{probe_server}/ok/v1", "m", "sk-test-secret-key-1234")
    assert ok and "succeeded" in message

    ok, message = probe_openai_compatible(f"{probe_server}/unauthorized/v1", "m", "sk-test-secret-key-1234")
    assert not ok and "API key" in message

    ok, message = probe_openai_compatible(f"{probe_server}/redirect/v1", "m", "sk-test-secret-key-1234")
    assert not ok and "redirected" in message

    ok, message = probe_openai_compatible(f"{probe_server}/missing/v1", "m", "sk-test-secret-key-1234")
    assert not ok and "not found" in message

    ok, message = probe_openai_compatible(f"{probe_server}/model/v1", "m", "sk-test-secret-key-1234")
    assert not ok and "Model ID" in message
    assert "sk-test-secret-key-1234" not in message

    ok, message = probe_openai_compatible(f"{probe_server}/wrong/v1", "m", "sk-test-secret-key-1234")
    assert not ok and "Chat Completions" in message


def test_probe_reports_unreachable_endpoint():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    ok, message = probe_openai_compatible(f"http://127.0.0.1:{port}/v1", "m", "key", timeout=2)
    assert not ok
    assert "could not be reached" in message.lower() or "timed out" in message.lower()
