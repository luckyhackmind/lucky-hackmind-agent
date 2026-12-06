"""Learning Pathway: one lesson per published day, never repeated."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import Lesson


def flatten(curriculum: dict[str, Any]) -> list[Lesson]:
    lessons: list[Lesson] = []
    for module in curriculum.get("modules", []):
        for raw in module.get("lessons", []):
            idx = len(lessons)
            res = raw.get("resource") or {}
            lessons.append(Lesson(
                day=idx + 1,
                index=idx,
                module=module.get("name", ""),
                title=raw["title"],
                concept=raw.get("concept", ""),
                resource_name=res.get("name", ""),
                resource_url=res.get("url", ""),
            ))
    return lessons


class Progress:
    """state/curriculum_progress.json

    next_index only moves forward, and only after a successful publish, so a
    failed or unapproved day re-uses the same lesson next time.
    """

    def __init__(self, path: Path, data: dict[str, Any] | None = None):
        self.path = path
        self.data = data or {"next_index": 0, "cycle": 1, "history": []}

    @classmethod
    def load(cls, path: Path) -> "Progress":
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return cls(path, json.loads(path.read_text(encoding="utf-8")))
        return cls(path)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")

    @property
    def next_index(self) -> int:
        return int(self.data.get("next_index", 0))

    def current(self, lessons: list[Lesson], loop: bool = False) -> Lesson | None:
        idx = self.next_index
        if idx >= len(lessons):
            if not loop or not lessons:
                return None
            idx = idx % len(lessons)
        return lessons[idx]

    def remaining(self, lessons: list[Lesson]) -> int:
        return max(0, len(lessons) - self.next_index)

    def already_advanced_on(self, date: str) -> bool:
        return any(h.get("date") == date for h in self.data.get("history", []))

    def advance(self, lesson: Lesson, date: str, drafted_at_index: int) -> bool:
        """Mark lesson as posted.

        Safe on re-runs: does nothing if this date was already recorded, or if
        progress has moved on since the draft was made (never goes backwards,
        never skips a lesson).
        """
        if self.already_advanced_on(date) or drafted_at_index != self.next_index:
            return False
        self.data.setdefault("history", []).append(
            {"date": date, "day": self.next_index + 1, "title": lesson.title})
        self.data["next_index"] = self.next_index + 1
        return True

    def day_number(self) -> int:
        """Day N shown in posts (keeps counting up even when looping)."""
        return self.next_index + 1
