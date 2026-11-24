"""Loads journeys.yaml. Edit the YAML and restart the app (or call reload()) to apply changes."""
from functools import lru_cache
from pathlib import Path

import yaml

PATH = Path(__file__).with_name("journeys.yaml")


@lru_cache(maxsize=1)
def config() -> dict:
    with open(PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def reload():
    config.cache_clear()
    return config()


def text(path: str, **values) -> str:
    """text('journeys.eligible.otp_sent', masked_mobile=...) -> filled string."""
    node = config()
    for key in path.split("."):
        node = node[key]
    if isinstance(node, dict):
        node = node["text"]
    return " ".join(str(node).split()).format(**values)


def buttons(path: str) -> list[dict]:
    node = config()
    for key in path.split("."):
        node = node[key]
    return node["buttons"]


def setting(name: str):
    if name == "portal_base_url":
        from flask import current_app
        return current_app.config["PUBLIC_BASE_URL"] + "/portal"
    return config()["settings"][name]


def service_name(code: str) -> str:
    return config()["services"][code]["name"]
