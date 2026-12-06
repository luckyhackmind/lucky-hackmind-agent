import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.models import Lesson, NewsItem, ToolItem  # noqa: E402

NOW = datetime(2026, 12, 6, 23, 47, tzinfo=timezone.utc)


def make_news(title, url="https://example.com/a", source="BleepingComputer", hours_ago=2, summary="", **kw):
    return NewsItem(title=title, url=url, source=source, published=NOW - timedelta(hours=hours_ago),
                    summary=summary, **kw)


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def sample_items():
    return [
        make_news("Fortinet patches actively exploited FortiOS flaw CVE-2026-11111",
                  "https://www.bleepingcomputer.com/news/security/fortinet-flaw/?utm_source=rss",
                  summary="Fortinet released fixes for a zero-day that attackers exploited.", cves=["CVE-2026-11111"]),
        make_news("Retailer confirms data breach affecting customers", "https://therecord.media/retailer-breach",
                  source="The Record", summary="A retailer said stolen data included names."),
        make_news("Webinar: how to choose a SIEM", "https://www.securityweek.com/webinar-siem", source="SecurityWeek"),
        make_news("New phishing trend targets students", "https://krebsonsecurity.com/phishing", source="Krebs on Security"),
    ]


@pytest.fixture
def tool():
    return ToolItem(name="DefendKit", full_name="example/defendkit", url="https://github.com/example/defendkit",
                    description="Open-source log triage helper for blue teams.", stars=2400, license="MIT",
                    topics=["blue-team"], language="Python", created_at="2026-10-01T00:00:00Z")


@pytest.fixture
def lesson():
    return Lesson(day=1, index=0, module="Networking Basics", title="How the internet moves data",
                  concept="Packets and routers.", resource_name="Cloudflare Learning",
                  resource_url="https://www.cloudflare.com/learning/network-layer/how-does-the-internet-work/")
