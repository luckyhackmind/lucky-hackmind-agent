"""Loads YAML settings and environment variables (secrets).

Secrets are only ever read from the environment. Locally, a `.env` file in the
project root is loaded for convenience (it is git-ignored).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines; never overrides real env vars."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if value[:1] in ('"', "'") and value[-1:] == value[:1]:
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].split("\t#", 1)[0].strip()  # inline comment
        if key and key not in os.environ:
            os.environ[key] = value


TRUE_WORDS = {"1", "true", "yes", "on"}
FALSE_WORDS = {"0", "false", "no", "off"}


def _env_bool(name: str, default: bool) -> bool:
    """Only an explicit yes/no word changes the default. Anything unclear keeps
    the safe default (so a typo in DRY_RUN can never switch on live posting)."""
    val = (os.environ.get(name) or "").strip().lower()
    if default:
        return val not in FALSE_WORDS
    return val in TRUE_WORDS


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@dataclass
class Config:
    root: Path
    settings: dict[str, Any]
    sources: dict[str, Any]
    curriculum: dict[str, Any]
    dry_run: bool = True
    approval_mode: bool = True
    env: dict[str, str] = field(default_factory=dict)

    # ---- convenience accessors -------------------------------------------
    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.settings
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def secret(self, name: str, required: bool = False) -> str | None:
        value = os.environ.get(name, "").strip() or None
        if required and not value:
            raise MissingSecret(name)
        return value

    def platform_enabled(self, name: str) -> bool:
        return bool(self.get(f"platforms.{name}.enabled", False))

    @property
    def state_dir(self) -> Path:
        return self.root / "state"

    @property
    def output_dir(self) -> Path:
        return self.root / "output"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def cards_dir(self) -> Path:
        return self.root / self.get("hosting.cards_dir", "docs/cards")

    def pages_base_url(self) -> str:
        """Public base URL for hosted images (GitHub Pages by default)."""
        configured = (self.get("hosting.pages_base_url") or "").strip()
        if configured:
            return configured.rstrip("/")
        env_override = os.environ.get("PAGES_BASE_URL", "").strip()
        if env_override:
            return env_override.rstrip("/")
        repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        if "/" not in repo:
            return ""
        owner, name = repo.split("/", 1)
        owner_l = owner.lower()
        if name.lower() == f"{owner_l}.github.io":
            return f"https://{owner_l}.github.io"
        return f"https://{owner_l}.github.io/{name}"

    def card_public_url(self, date_str: str) -> str:
        base = self.pages_base_url()
        # cards_dir is "docs/cards" -> served at "<base>/cards/<file>"
        rel = self.get("hosting.cards_dir", "docs/cards")
        served = rel.split("/", 1)[1] if rel.startswith("docs/") else rel
        return f"{base}/{served}/{date_str}.jpg" if base else ""


    def video_public_url(self, name: str) -> str:
        """Videos are served from GitHub Pages at <base>/videos/<name>.mp4 (not kept in git)."""
        base = self.pages_base_url()
        return f"{base}/videos/{name}.mp4" if base else ""


class MissingSecret(RuntimeError):
    def __init__(self, name: str):
        super().__init__(f"Missing required secret/environment variable: {name}")
        self.name = name


def load_config(root: Path | None = None) -> Config:
    root = root or ROOT
    load_dotenv(root / ".env")
    settings = _read_yaml(root / "config" / "settings.yaml")
    sources = _read_yaml(root / "config" / "sources.yaml")
    curriculum = _read_yaml(root / "config" / "curriculum.yaml")
    return Config(
        root=root,
        settings=settings,
        sources=sources,
        curriculum=curriculum,
        dry_run=_env_bool("DRY_RUN", bool(settings.get("dry_run", True))),
        approval_mode=_env_bool("APPROVAL_MODE", bool(settings.get("approval_mode", True))),
    )
