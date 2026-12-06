import yaml

from agent.curriculum import Progress, flatten
from conftest import ROOT

CURRICULUM = yaml.safe_load((ROOT / "config" / "curriculum.yaml").read_text())


def test_curriculum_is_well_formed():
    lessons = flatten(CURRICULUM)
    assert len(lessons) >= 60
    assert [l.day for l in lessons] == list(range(1, len(lessons) + 1))
    for l in lessons:
        assert l.title and l.concept and l.resource_name
        assert l.resource_url.startswith(("https://", "http://"))
    assert lessons[0].module == "Networking Basics"


def test_progress_advances_once_per_day(tmp_path):
    lessons = flatten(CURRICULUM)
    p = Progress(tmp_path / "p.json")
    first = p.current(lessons)
    assert first.day == 1
    assert p.advance(first, "2026-12-07", drafted_at_index=0)
    assert not p.advance(first, "2026-12-07", drafted_at_index=0)   # re-run same day
    assert p.current(lessons).day == 2


def test_progress_never_repeats_after_reload(tmp_path):
    lessons = flatten(CURRICULUM)
    path = tmp_path / "p.json"
    p = Progress(path)
    seen = []
    for i, date in enumerate(["2026-12-07", "2026-12-08", "2026-12-09"]):
        p = Progress.load(path)
        lesson = p.current(lessons)
        seen.append(lesson.title)
        assert p.advance(lesson, date, drafted_at_index=i)
        p.save()
    assert len(set(seen)) == 3
    assert Progress.load(path).next_index == 3


def test_stale_draft_does_not_advance(tmp_path):
    lessons = flatten(CURRICULUM)
    p = Progress(tmp_path / "p.json", {"next_index": 5, "history": []})
    assert not p.advance(lessons[3], "2026-12-07", drafted_at_index=3)
    assert p.next_index == 5


def test_end_of_curriculum(tmp_path):
    lessons = flatten(CURRICULUM)
    p = Progress(tmp_path / "p.json", {"next_index": len(lessons), "history": []})
    assert p.current(lessons, loop=False) is None
    assert p.current(lessons, loop=True).index == 0
    assert p.remaining(lessons) == 0
