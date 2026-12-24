"""Non-secret settings for the Freefall Windows companion."""

from __future__ import annotations

import json
import os
import secrets
import tempfile
from dataclasses import asdict, dataclass, field
from typing import Iterable

from . import paths
from .custom_providers import CUSTOM_PROVIDER_ID, CustomProvider, normalize_custom_providers
from .winenv import read_user_env

PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
UNLIMITED_RUNTIME_SECONDS = 315_360_000  # 10-year practical infinity for "No time limit"


def new_pairing_code() -> str:
    return "".join(secrets.choice(PAIR_ALPHABET) for _ in range(10))


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    env_var: str
    default_model: str
    local: bool = False


PROVIDERS: tuple[Provider, ...] = (
    Provider("deepseek", "DeepSeek", "DEEPSEEK_API_KEY", "deepseek-flash"),
    Provider("openai", "OpenAI", "OPENAI_API_KEY", "gpt-6-luna"),
    Provider("openrouter", "OpenRouter", "OPENROUTER_API_KEY", "anthropic/claude-haiku-5.5"),
    Provider("anthropic", "Anthropic", "ANTHROPIC_API_KEY", "claude-haiku-5-5"),
    Provider("gemini", "Google Gemini", "GEMINI_API_KEY", "gemini-3.1-flash-lite"),
    Provider("ollama", "Local (Ollama)", "", "qwen3-vl:4b-instruct", local=True),
    Provider(CUSTOM_PROVIDER_ID, "Custom API Provider", "", ""),
)
PROVIDER_BY_ID = {p.id: p for p in PROVIDERS}

MODES: tuple[tuple[str, str, str], ...] = (
    ("dry-run", "Dry-run", "Shows the steps and clicks nothing."),
    ("background", "Background", "Works inside the target app. Your pointer stays put."),
    ("drive", "Drive", "Uses your real mouse and keyboard. Esc twice stops everything."),
    ("guide", "Guide", "Answers, points and draws on screen. Never clicks or types."),
)
VALID_MODES = {m[0] for m in MODES}
HOTKEY_DEFAULT = "ctrl+space"
VOICE_ASR_VENDOR = "deepseek"
VOICE_ASR_ENV = "DEEPSEEK_API_KEY"
VOICE_ASR_LABEL = "DeepSeek"


def provider_for(vendor: str) -> Provider:
    known = PROVIDER_BY_ID.get(vendor)
    if known:
        return known
    env = f"{vendor.upper().replace('-', '_')}_API_KEY" if vendor else ""
    return Provider(vendor, vendor or "Unknown", env, "")


def parse_spec(spec: str) -> tuple[str, str]:
    vendor, _, model = (spec or "").partition(":")
    return vendor.strip(), model.strip()


@dataclass
class Settings:
    provider: str = "deepseek"
    model: str = "deepseek-flash"
    mode: str = "dry-run"
    target_app: str = ""  # blank = the last active app before Freefall
    hotkey: str = HOTKEY_DEFAULT
    speak_replies: bool = False
    microphone: str = ""  # blank = system default; otherwise a sounddevice index or name
    display: int = 0  # 0 = automatic (target window, else the pointer's display)
    task_timeout_s: int = 180
    unlimited_runtime: bool = True
    unlimited_turns: bool = True
    fast_mode: bool = True
    show_overlay: bool = True
    drive_allowed: bool = False
    auto_approve: bool = False
    show_launcher: bool = True
    launcher_x: int = -1
    launcher_y: int = -1
    phone_access: bool = False
    phone_port: int = 8787
    phone_code: str = ""
    phone_token: str = ""
    onboarded: bool = False
    accepted: list[str] = field(default_factory=list)
    custom_providers: list[CustomProvider] = field(default_factory=list)
    custom_provider_id: str = ""

    @property
    def info(self) -> Provider:
        if self.provider == CUSTOM_PROVIDER_ID:
            custom = self.active_custom_provider
            if custom is not None:
                return Provider(custom.id, custom.name, custom.env_var, custom.model)
        return provider_for(self.provider)

    @property
    def spec(self) -> str:
        if self.provider == CUSTOM_PROVIDER_ID:
            custom = self.active_custom_provider
            if custom is not None:
                custom_model = self.model.strip() or custom.model
                return f"{custom.id}:{custom_model}" if custom_model else custom.id
        model = self.model.strip() or self.info.default_model
        return f"{self.provider}:{model}" if model else self.provider

    @property
    def label(self) -> str:
        return self.info.label

    @property
    def model_label(self) -> str:
        return self.model.strip() or self.info.default_model

    def provider_key_present(self) -> bool:
        if self.info.local:
            return True
        return bool(read_user_env(self.info.env_var))

    @property
    def runtime_limit_s(self) -> int:
        """The numeric budget sent to the brain and Rust client.

        "No time limit" needs a positive budget on both interfaces; ten years
        is effectively unlimited while keeping the timeout arithmetic safe.
        """
        return UNLIMITED_RUNTIME_SECONDS if self.unlimited_runtime else int(self.task_timeout_s)

    def custom_provider_by_id(self, provider_id: str) -> CustomProvider | None:
        return next((item for item in self.custom_providers if item.id == provider_id), None)

    @property
    def active_custom_provider(self) -> CustomProvider | None:
        if self.provider != CUSTOM_PROVIDER_ID:
            return None
        return self.custom_provider_by_id(self.custom_provider_id)

    @property
    def uses_hosted_safety(self) -> bool:
        """The fast decision model runs on the planner's provider.

        The provider already receives the screen for planning, so keeping the
        safety check there adds no new recipient. Without a key (or with a
        local planner) the offline heuristic is used instead.
        """
        return not self.fast_mode and not self.info.local and self.provider_key_present()

    @property
    def decider_spec(self) -> str:
        return f"structured:{self.spec}" if self.uses_hosted_safety else "local"

    def asr_key_present(self) -> bool:
        return bool(read_user_env(VOICE_ASR_ENV))

    def consent_key(self, *, voice: bool) -> str:
        key = f"{self.spec}"
        if voice:
            key += f"|voice={VOICE_ASR_VENDOR}:asr"
        return key

    def has_consent(self, *, voice: bool) -> bool:
        return self.consent_key(voice=voice) in self.accepted

    def accept_consent(self, *, voice: bool) -> None:
        key = self.consent_key(voice=voice)
        if key not in self.accepted:
            self.accepted.append(key)
            # Keep the file short: older recipient sets do not matter anymore.
            self.accepted = self.accepted[-20:]

    def reset_consent(self) -> None:
        self.accepted.clear()

    def ensure_phone_credentials(self) -> bool:
        """Create the local pairing code/token if they are missing."""
        changed = False
        if not self.phone_code:
            self.phone_code = new_pairing_code()
            changed = True
        if not self.phone_token:
            self.phone_token = secrets.token_urlsafe(32)
            changed = True
        return changed

    def rotate_phone_credentials(self) -> None:
        """Invalidate every already-paired phone."""
        self.phone_code = new_pairing_code()
        self.phone_token = secrets.token_urlsafe(32)

    def sanitized(self) -> "Settings":
        self.custom_providers = normalize_custom_providers(self.custom_providers)
        custom_ids = {item.id for item in self.custom_providers}
        if self.custom_provider_id not in custom_ids:
            self.custom_provider_id = (
                self.custom_providers[0].id if self.custom_providers and self.provider == CUSTOM_PROVIDER_ID else ""
            )
        if self.provider == CUSTOM_PROVIDER_ID:
            custom = self.active_custom_provider
            if custom is None:
                self.provider = "deepseek"
                self.model = "deepseek-flash"
            else:
                self.model = custom.model
        if self.mode not in VALID_MODES:
            self.mode = "dry-run"
        if self.mode == "drive" and not self.drive_allowed:
            self.mode = "dry-run"
        if self.provider not in PROVIDER_BY_ID:
            known = [p for p in PROVIDERS if p.id == self.provider]
            if not known:
                self.provider = "deepseek"
                if not self.model:
                    self.model = "deepseek-flash"
        if not self.model.strip():
            self.model = provider_for(self.provider).default_model
        self.task_timeout_s = max(10, min(int(self.task_timeout_s or 180), 900))
        self.unlimited_runtime = bool(self.unlimited_runtime)
        self.hotkey = (self.hotkey or HOTKEY_DEFAULT).strip().lower()
        self.target_app = (self.target_app or "").strip()
        try:
            self.launcher_x = int(self.launcher_x)
            self.launcher_y = int(self.launcher_y)
        except (TypeError, ValueError):
            self.launcher_x = -1
            self.launcher_y = -1
        try:
            self.phone_port = max(1024, min(int(self.phone_port or 8787), 65535))
        except (TypeError, ValueError):
            self.phone_port = 8787
        self.phone_code = "".join(ch for ch in str(self.phone_code or "").upper() if ch in PAIR_ALPHABET)
        if len(self.phone_code) < 8:
            self.phone_code = ""
        self.phone_token = str(self.phone_token or "").strip()
        self.microphone = str(self.microphone or "").strip()
        try:
            self.display = max(0, int(self.display or 0))
        except (TypeError, ValueError):
            self.display = 0
        return self

    def forget_custom_consents(self, vendor_ids: Iterable[str]) -> None:
        """Remove consent for custom endpoints that were deleted or changed."""
        ids = {str(item) for item in vendor_ids if item}
        if not ids:
            return
        self.accepted = [
            item
            for item in self.accepted
            if not (
                isinstance(item, str)
                and any(item.startswith(f"{vendor}:") or item == vendor for vendor in ids)
            )
        ]


def default_settings() -> Settings:
    settings = Settings()
    spec = read_user_env("FREEFALL_PROVIDER") or ""
    vendor, model = parse_spec(spec)
    if vendor in PROVIDER_BY_ID and vendor:
        settings.provider = vendor
        settings.model = model or PROVIDER_BY_ID[vendor].default_model
    return settings.sanitized()


def load_settings() -> Settings:
    path = paths.config_path()
    if not path.is_file():
        return default_settings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return default_settings()
        allowed = set(Settings.__dataclass_fields__)
        settings = Settings(**{k: v for k, v in data.items() if k in allowed})
        return settings.sanitized()
    except (OSError, ValueError, TypeError):
        return default_settings()


def save_settings(settings: Settings) -> None:
    path = paths.config_path()
    text = json.dumps(asdict(settings.sanitized()), indent=2, ensure_ascii=False) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=".windows-gui-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


# ------------------------------------------------------------------------ history
def load_history(limit: int = 20) -> list[dict]:
    path = paths.history_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)][:limit]
    except (OSError, ValueError):
        pass
    return []


def add_history(entry: dict, limit: int = 20) -> list[dict]:
    rows = [entry, *load_history(limit)]
    rows = rows[:limit]
    path = paths.history_path()
    try:
        fd, temporary = tempfile.mkstemp(prefix=".windows-gui-", suffix=".json", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, indent=2, ensure_ascii=False)
        os.replace(temporary, path)
    except OSError:
        pass
    return rows
