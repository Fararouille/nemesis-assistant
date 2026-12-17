"""NEMESIS configuration contract — shared by every module.

All runtime data (config.json, memory.json, notes, screenshots, models,
logs) lives under DATA_DIR, which defaults to ``<project>/data``. Override
with the NEMESIS_DATA environment variable.

Every other module imports AppConfig / constants from here, so DO NOT
rename fields without updating all consumers.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("NEMESIS_DATA", str(PROJECT_DIR / "data")))
MODELS_DIR = DATA_DIR / "models"
LOGS_DIR = DATA_DIR / "logs"
SCREENSHOTS_DIR = DATA_DIR / "screenshots"
TMP_DIR = DATA_DIR / "tmp"

CONFIG_FILE = DATA_DIR / "config.json"
MEMORY_FILE = DATA_DIR / "memory.json"
NOTES_FILE = DATA_DIR / "notes.txt"
CLIPBOARD_FILE = DATA_DIR / "clipboard.json"
CHAT_FILE = DATA_DIR / "chat.json"

APP_NAME = "NEMESIS"
APP_VERSION = "1.0.0"
DEFAULT_WAKE_WORD = "nemesis"
DEFAULT_HOTKEY = "ctrl+alt+n"  # documented fallback activation
DEFAULT_MODEL = "nemotron:3.5b-instruction-fast"  # Nemotron 3.5 Lightning free version
OLLAMA_BASE_URL = "http://localhost:11434"

# "big Pickle" is a selectable Ollama model the user pulls with
# `ollama pull big-pickle`, then picks in Settings > Brain > Model.
BIG_PICKLE_MODEL = "big-pickle"

# Known/suggested Ollama models offered as quick presets in the settings UIs.
KNOWN_MODELS: tuple[str, ...] = (
    "nemotron:3.5b-instruction-fast",
    "qwen2.5:7b-instruct",
    "deepseek-coder-v2",
    BIG_PICKLE_MODEL,
)


def ensure_dirs() -> None:
    """Create every runtime directory that the app needs."""
    for d in (DATA_DIR, MODELS_DIR, LOGS_DIR, SCREENSHOTS_DIR, TMP_DIR):
        d.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------
@dataclass
class VoiceConfig:
    wake_enabled: bool = True
    wake_word: str = DEFAULT_WAKE_WORD
    wake_sensitivity: float = 1.0  # mic gain multiplier (0.5..2.0)
    hotkey: str = DEFAULT_HOTKEY
    stt_engine: str = "auto"  # auto | google | vosk
    tts_engine: str = "auto"  # auto | edge | sapi
    tts_voice: str = ""       # "" = engine default (e.g. "Aria", "David")
    tts_rate: float = 1.0     # 0.5..2.0 speech speed multiplier
    voice_output: bool = True
    language: str = "en-US"
    mic_device: str = ""  # "" = auto-pick a physical mic; else index or name substring


@dataclass
class BrainConfig:
    backend: str = "ollama"   # ollama | openai_compatible | none
    model: str = "nemotron:3.5b-instruction-fast"
    base_url: str = "http://localhost:11434/v1"
    api_key: str = ""
    temperature: float = 0.7
    max_tokens: int = 2048
    ollama_autostart: bool = True   # spawn `ollama serve` if not running
    system_prompt_extra: str = ""


@dataclass
class AppConfig:
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    brain: BrainConfig = field(default_factory=BrainConfig)
    learn_mode: bool = True
    greeting_enabled: bool = True
    confirm_dangerous: bool = True
    max_chat_history: int = 40
    accent_color: str = "#8B5CF6"
    theme: str = "dark_violet"
    show_chat_timestamps: bool = True
    deezer_arl: str = ""  # Deezer 'arl' cookie for direct playlist downloads (optional)
    tmdb_api_key: str = ""  # TheMovieDB v3 API key for the Movies & Shows app (optional)


# ---------------------------------------------------------------------------
# Load / save
# ---------------------------------------------------------------------------
def load_config() -> AppConfig:
    """Load config.json into an AppConfig. Missing keys fall back to defaults."""
    cfg = AppConfig()
    if not CONFIG_FILE.exists():
        return cfg
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return cfg
    _merge(cfg, raw)
    return cfg


def _merge(cfg: AppConfig, raw: dict[str, Any]) -> None:
    """Recursively apply only keys that exist on the dataclasses."""
    for section_name, section_obj in (
        ("voice", cfg.voice),
        ("brain", cfg.brain),
    ):
        raw_section = raw.get(section_name)
        if not isinstance(raw_section, dict):
            continue
        for key, value in raw_section.items():
            if hasattr(section_obj, key) and not key.startswith("_"):
                try:
                    setattr(section_obj, key, value)
                except (TypeError, ValueError):
                    pass
    for key, value in raw.items():
        if key in ("voice", "brain"):
            continue
        if hasattr(cfg, key) and not key.startswith("_"):
            try:
                setattr(cfg, key, value)
            except (TypeError, ValueError):
                pass


def save_config(cfg: AppConfig) -> None:
    """Persist the current config to config.json."""
    ensure_dirs()
    payload = asdict(cfg)
    CONFIG_FILE.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def reset_config() -> AppConfig:
    """Restore default configuration and write it to disk."""
    cfg = AppConfig()
    save_config(cfg)
    return cfg


def config_to_dict(cfg: AppConfig) -> dict[str, Any]:
    return asdict(cfg)
