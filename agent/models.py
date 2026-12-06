"""Plain data classes shared across the agent."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class NewsItem:
    title: str
    url: str
    source: str
    published: datetime
    summary: str = ""            # RSS description, used as CONTEXT only (never posted)
    category: str = "news"       # news | advisory | kev | ai
    weight: float = 1.0
    cves: list[str] = field(default_factory=list)
    in_kev: bool = False
    score: float = 0.0
    also_covered_by: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["published"] = self.published.isoformat()
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "NewsItem":
        d = dict(d)
        d["published"] = datetime.fromisoformat(d["published"])
        return cls(**d)


@dataclass
class ToolItem:
    name: str
    full_name: str
    url: str
    description: str
    stars: int
    license: str
    topics: list[str] = field(default_factory=list)
    language: str = ""
    created_at: str = ""
    pushed_at: str = ""
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ToolItem":
        return cls(**d)


@dataclass
class Lesson:
    day: int
    index: int
    module: str
    title: str
    concept: str
    resource_name: str
    resource_url: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Lesson":
        return cls(**d)


@dataclass
class PublishResult:
    platform: str
    ok: bool
    post_id: str = ""
    url: str = ""
    error: str = ""
    skipped: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
