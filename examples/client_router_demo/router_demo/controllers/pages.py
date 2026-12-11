import asyncio

from fastapi import HTTPException
from pydantic import BaseModel

from mountaineer import ControllerBase, Metadata, RenderBase
from router_demo.data import PEAKS, PEAKS_BY_SLUG, Peak

# Each peak page waits this long on the server, so the difference between a
# prefetched click and a cold one is easy to see.
PEAK_LATENCY_SECONDS = 0.4


class HomeRender(RenderBase):
    peak_count: int
    first_peak: str


class HomeController(ControllerBase):
    url = "/"
    view_path = "/app/home/page.tsx"

    def render(self) -> HomeRender:
        return HomeRender(
            peak_count=len(PEAKS),
            first_peak=PEAKS[0].slug,
            metadata=Metadata(title="Basecamp"),
        )


class PeaksOverviewRender(RenderBase):
    total_elevation_m: int
    highest: Peak


class PeaksOverviewController(ControllerBase):
    url = "/peaks"
    view_path = "/app/peaks/overview/page.tsx"

    def render(self) -> PeaksOverviewRender:
        return PeaksOverviewRender(
            total_elevation_m=sum(peak.elevation_m for peak in PEAKS),
            highest=max(PEAKS, key=lambda peak: peak.elevation_m),
            metadata=Metadata(title="Peaks · Basecamp"),
        )


class PeakRender(RenderBase):
    peak: Peak
    previous_slug: str
    next_slug: str
    server_latency_ms: int


class PeakController(ControllerBase):
    url = "/peaks/{slug}"
    view_path = "/app/peaks/peak/page.tsx"

    async def render(self, slug: str) -> PeakRender:
        peak = PEAKS_BY_SLUG.get(slug)
        if peak is None:
            raise HTTPException(status_code=404, detail="No such peak")

        await asyncio.sleep(PEAK_LATENCY_SECONDS)

        index = PEAKS.index(peak)
        return PeakRender(
            peak=peak,
            previous_slug=PEAKS[index - 1].slug,
            next_slug=PEAKS[(index + 1) % len(PEAKS)].slug,
            server_latency_ms=int(PEAK_LATENCY_SECONDS * 1000),
            metadata=Metadata(title=f"{peak.name} · Basecamp"),
        )


class JournalEntry(BaseModel):
    peak_slug: str
    peak_name: str
    season: str
    note: str


ENTRIES = [
    ("rainier", "summer", "Disappointment Cleaver, roped up by 1am."),
    ("matterhorn", "summer", "Hörnli ridge. Fixed ropes busier than expected."),
    ("kilimanjaro", "winter", "Machame route, slow and steady on summit night."),
    ("denali", "spring", "Three days pinned at 14 camp waiting on wind."),
    ("eiger", "winter", "Mittellegi ridge in deep snow, turned around at the hut."),
    ("aconcagua", "winter", "Normal route, the Canaleta was all scree."),
]


class JournalRender(RenderBase):
    season: str | None
    seasons: list[str]
    entries: list[JournalEntry]


class JournalController(ControllerBase):
    url = "/journal"
    view_path = "/app/journal/page.tsx"

    def render(self, season: str | None = None) -> JournalRender:
        return JournalRender(
            season=season,
            seasons=sorted({entry[1] for entry in ENTRIES}),
            entries=[
                JournalEntry(
                    peak_slug=slug,
                    peak_name=PEAKS_BY_SLUG[slug].name,
                    season=entry_season,
                    note=note,
                )
                for slug, entry_season, note in ENTRIES
                if season is None or entry_season == season
            ],
            metadata=Metadata(title="Journal · Basecamp"),
        )
