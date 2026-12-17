from __future__ import annotations

from packages.kernel.decision_hub_kernel.ports.sources import SourceConnector, SourceManifest

from .adapter import Fetcher, OfficialFeedSource
from .calendar import CalendarFetcher, OfficialCalendarSource
from .html_calendar import HtmlCalendarFetcher, OfficialHtmlCalendarSource

OFFICIAL_SOURCE_CONFIG = {
    "fed-press": (
        "https://www.federalreserve.gov/feeds/press_all.xml",
        "official",
        "federalreserve.gov",
    ),
    "fed-speeches": (
        "https://www.federalreserve.gov/feeds/speeches.xml",
        "official",
        "federalreserve.gov",
    ),
    "bls-releases": (
        "https://www.bls.gov/feed/bls_latest.rss",
        "official",
        "bls.gov",
    ),
    # BEA moved its release feed under apps.bea.gov.  The former
    # www.bea.gov/news/rss.xml endpoint returns 404 and would permanently
    # poison Operations health even though the official feed is available.
    "bea-news": ("https://apps.bea.gov/rss/rss.xml", "official", "bea.gov"),
}


def official_source_presets(
    fetcher: Fetcher | None = None,
    calendar_fetcher: CalendarFetcher | None = None,
    html_calendar_fetcher: HtmlCalendarFetcher | None = None,
    *,
    include_calendar: bool = True,
) -> list[SourceConnector]:
    sources: list[SourceConnector] = [
        OfficialFeedSource(
            SourceManifest(
                source_id=source_id,
                source_type="official_feed",
                version="official-feed.v2",
                capabilities=("poll", "rss", "revision", "catchup"),
                authority_level=authority,
                poll_interval_seconds=60,
                max_batch=10,
                allowed_domains=(domain,),
            ),
            endpoint,
            fetcher=fetcher,
            include_document_body=True,
            document_fetcher=fetcher,
            bootstrap_latest=True,
        )
        for source_id, (endpoint, authority, domain) in OFFICIAL_SOURCE_CONFIG.items()
    ]
    if include_calendar:
        sources.append(
            OfficialCalendarSource(
                SourceManifest(
                    source_id="bls-calendar",
                    source_type="official_feed",
                    version="official-calendar.v2",
                    capabilities=("poll", "calendar", "revision"),
                    authority_level="official",
                    poll_interval_seconds=900,
                    max_batch=100,
                    allowed_domains=("bls.gov",),
                ),
                "https://www.bls.gov/schedule/news_release/bls.ics",
                fetcher=calendar_fetcher,
                source_timezone="America/New_York",
            )
        )
        for source_id, endpoint, domain, family, title in (
            (
                "fed-calendar",
                "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
                "federalreserve.gov",
                "fomc",
                "Federal Open Market Committee meeting",
            ),
            (
                "ecb-calendar",
                "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html",
                "ecb.europa.eu",
                "ecb_policy",
                "ECB Governing Council monetary policy meeting",
            ),
            (
                "boj-calendar",
                "https://www.boj.or.jp/en/mopo/mpmsche_minu/",
                "boj.or.jp",
                "boj_mpm",
                "Bank of Japan Monetary Policy Meeting",
            ),
        ):
            sources.append(
                OfficialHtmlCalendarSource(
                    SourceManifest(
                        source_id=source_id,
                        source_type="official_feed",
                        version=(
                            "official-html-calendar.v2.1"
                            if source_id == "ecb-calendar"
                            else "official-html-calendar.v2"
                        ),
                        capabilities=(
                            "poll",
                            "calendar",
                            "revision",
                            "http",
                        ),
                        authority_level="official",
                        poll_interval_seconds=21_600,
                        max_batch=100,
                        allowed_domains=(domain,),
                    ),
                    endpoint,
                    family=family,
                    event_title=title,
                    source_timezone={
                        "fed-calendar": "America/New_York",
                        "ecb-calendar": "Europe/Berlin",
                        "boj-calendar": "Asia/Tokyo",
                    }[source_id],
                    fetcher=html_calendar_fetcher,
                )
            )
    return sources
