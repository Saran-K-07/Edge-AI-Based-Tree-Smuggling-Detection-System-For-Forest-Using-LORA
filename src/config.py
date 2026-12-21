"""Configuration loading with defaults and deep merge.

Paths in the config are resolved relative to the repository root, so the node
behaves the same whether it is launched from cron, systemd, or a shell.
"""
from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace

import yaml

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS: dict = {
    "lora": {
        "enabled": True,
        "frequency_mhz": 433.0,
        "spreading_factor": 9,
        "bandwidth_khz": 125,
        "coding_rate": 5,
        "tx_power_dbm": 17,
        "preamble": 8,
        "sync_word": 0x12,
        "cs_pin": "CE0",
        "reset_pin": "D25",
    },
    "camera": {
        "index": 0,
        "width": 640,
        "height": 480,
        "rotation": 0,
        "fps": 10,
        "motion_threshold": 6.0,
    },
    "detector": {
        "model_path": "models/tree_smuggling.tflite",
        "labels_path": "models/labels.txt",
        "input_size": 128,
        "threshold": 0.70,
        "high_confidence": 0.90,
        "alert_classes": ["logging"],
        "vote_window_s": 30,
        "min_votes": 3,
    },
    "sensors": {
        "simulate_interval_s": 30,
        "debug": False,
        "fusion_delay_s": 0.8,
        "trigger_cooldown_s": 30,
        "vibration": {
            "pin": "D17",
            "active_low": True,
            "debounce_ms": 5,
            "threshold": 8,
            "active_ratio_threshold": 0.15,
            "windows": 2,
            "cooldown_s": 60,
        },
        "sound": {
            "pin": "D27",
            "active_high": True,
            "ratio_threshold": 0.35,
            "windows": 2,
            "cooldown_s": 60,
        },
    },
    "link": {
        "ack_timeout_s": 12.0,
        "retries": 5,
        "heartbeat_interval_s": 900,
    },
    "alerts": {
        "webhook_url": "",
        "cooldown_s": 180,
        "alert_unconfirmed": False,
    },
    "vision": {
        "periodic_interval_s": 15,
        "burst_frames": 4,
        "burst_spacing_s": 0.7,
    },
    "storage": {
        "db_path": "data/events.db",
        "snapshot_dir": "data/events",
    },
    "dashboard": {"enabled": True, "host": "0.0.0.0", "port": 5000},
    "node": {"node_id": "N1"},
    "simulate": {"lora": False, "vision": False, "sensors": False},
}


def _merge(base: dict, override: dict) -> dict:
    """Recursively merge override into a copy of base."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _to_namespace(value):
    if isinstance(value, dict):
        return SimpleNamespace(
            **{k: _to_namespace(v) for k, v in value.items()}
        )
    return value


def load_config(path: str | Path = "config.yaml") -> SimpleNamespace:
    """Load config.yaml over the defaults and return attribute access."""
    data = copy.deepcopy(DEFAULTS)
    cfg_path = Path(path)
    if not cfg_path.is_absolute():
        cfg_path = ROOT / cfg_path

    if cfg_path.exists():
        loaded = yaml.safe_load(cfg_path.read_text()) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{cfg_path} must contain a YAML mapping")
        data = _merge(data, loaded)
    else:
        print(f"[config] {cfg_path} not found, using built-in defaults")

    cfg = _to_namespace(data)
    cfg.root = ROOT
    return cfg


def resolve(path: str | Path) -> Path:
    """Resolve a config path relative to the repository root."""
    p = Path(path).expanduser()
    return p if p.is_absolute() else (ROOT / p)
