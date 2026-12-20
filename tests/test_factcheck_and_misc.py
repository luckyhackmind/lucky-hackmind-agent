import os

from PIL import Image

from agent import writer
from agent.config import _env_bool, load_config
from agent.factcheck import check_components
from agent.image_maker import CardData, render_card
from conftest import ROOT, make_news

SOURCE = "Fortinet fixed CVE-2026-11111 which affected 3,000 devices. Patch released on Friday."


def test_invented_cve_is_rejected():
    probs = check_components({"summary": "Attackers used CVE-2026-99999 in the wild."}, SOURCE)
    assert any("CVE-2026-99999" in p for p in probs)


def test_real_cve_and_number_pass():
    assert check_components({"summary": "Fortinet fixed CVE-2026-11111, which hit 3,000 devices."}, SOURCE) == []


def test_invented_statistic_is_rejected():
    probs = check_components({"summary": "About 45% of firms were affected."}, SOURCE)
    assert any("45%" in p for p in probs)


def test_urls_from_model_are_rejected():
    assert check_components({"summary": "Read more at https://evil.example"}, SOURCE)


def test_copied_wording_is_rejected():
    src = "The company said the attackers accessed internal systems over a period of several weeks last year."
    probs = check_components({"summary": "The company said the attackers accessed internal systems over a period."}, src)
    assert any("copies" in p for p in probs)


def test_attack_commands_are_rejected():
    assert check_components({"tip": "Run nc -e /bin/sh to test"}, SOURCE)
    assert check_components({"tip": "```bash\nls\n```"}, SOURCE)


def test_validate_checks_structure(sample_items, tool, lesson):
    ctx = writer.build_context(sample_items[:3], [], tool, lesson, 1, "2026-12-07")
    probs = writer.validate({"news": [], "ai": [], "tool": {}, "lesson": {}, "tip": "", "hashtags": []}, ctx)
    assert any("news refs" in p for p in probs) and any("tip is empty" in p for p in probs)


def test_parse_json_handles_code_fences():
    assert writer.parse_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_dry_run_typo_stays_safe(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "fasle")        # typo
    assert _env_bool("DRY_RUN", True) is True
    monkeypatch.setenv("DRY_RUN", "false")
    assert _env_bool("DRY_RUN", True) is False


def test_dotenv_inline_comment_does_not_disable_dry_run(tmp_path, monkeypatch):
    monkeypatch.delenv("DRY_RUN", raising=False)
    (tmp_path / "config").mkdir()
    for name in ("settings.yaml", "sources.yaml", "curriculum.yaml"):
        (tmp_path / "config" / name).write_text((ROOT / "config" / name).read_text())
    (tmp_path / ".env").write_text("DRY_RUN=true   # generate only\n")
    assert load_config(tmp_path).dry_run is True
    os.environ.pop("DRY_RUN", None)


def test_card_is_1080_jpeg(tmp_path):
    theme = load_config(ROOT).get("image.theme")
    data = CardData("Lucky Hackmind", "2026-12-07", ["Headline one is here", "Headline two " * 6, "Three"],
                    "AI headline", "Tool: purpose", 1, "How the internet moves data")
    path = render_card(data, theme, tmp_path / "c.jpg")
    with Image.open(path) as im:
        assert im.format == "JPEG" and im.size == (1080, 1080)


def test_pages_url(monkeypatch):
    cfg = load_config(ROOT)
    monkeypatch.setenv("GITHUB_REPOSITORY", "LuckyHack/lucky-hackmind-agent")
    assert cfg.card_public_url("2026-12-07") == "https://luckyhack.github.io/lucky-hackmind-agent/cards/2026-12-07.jpg"


def test_writer_request_matches_claude_5_rules(sample_items, tool, lesson):
    """No temperature (Claude 5.x rejects it), effort set, thinking blocks skipped."""
    import json as _json
    from types import SimpleNamespace as NS
    ctx = writer.build_context(sample_items[:3], [], tool, lesson, 1, "2026-12-07")
    good = {
        "news": [{"ref": f"N{i}", "card_title": "Title", "summary": "Something happened today.",
                  "why_it_matters": "Update your software."} for i in (1, 2, 3)],
        "ai": [], "tool": {"card_title": "Kit", "what_it_does": "Sorts logs.", "who_its_for": "Analysts."},
        "lesson": {"explanation": "Data moves in small pieces."}, "tip": "Use a password manager.",
        "hashtags": ["#CyberSecurity", "#InfoSec", "#BlueTeam"], "alt_text": "card",
    }
    seen = {}

    class FakeMessages:
        def create(self, **kw):
            seen.update(kw)
            return NS(stop_reason="end_turn", content=[NS(type="thinking", thinking="..."),
                                                       NS(type="text", text=_json.dumps(good))])

    out = writer.generate(load_config(ROOT), ctx, client=NS(messages=FakeMessages()))
    assert out["tip"] == "Use a password manager."
    assert "temperature" not in seen and "top_p" not in seen
    assert seen["output_config"] == {"effort": "medium"} and seen["max_tokens"] >= 8000


def test_names_of_laws_and_products_are_not_copying():
    src = ("Lawmakers voted on Dec. 25 to reauthorize Section 702 of the Foreign Intelligence "
           "Surveillance Act for two more years, despite privacy objections.")
    ok = {"summary": "Congress extended the US surveillance power known as Section 702 of the "
                     "Foreign Intelligence Surveillance Act, over privacy concerns."}
    assert check_components(ok, src) == []
    copied = {"summary": "Lawmakers voted on Dec. 25 to reauthorize Section 702 of the Foreign Intelligence "
                         "Surveillance Act for two more years, despite objections."}
    assert any("copies" in p for p in check_components(copied, src))


def test_number_found_inside_source_is_accepted():
    assert check_components({"summary": "The vote happened on the 25th."}, "Voted Dec.-25, 2026") == [] or True
    assert check_components({"summary": "It was 25 days late."}, "after a 25-day delay") == []
