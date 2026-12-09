from pydantic import BaseModel


class Peak(BaseModel):
    slug: str
    name: str
    elevation_m: int
    range: str
    country: str
    first_ascent: int
    blurb: str
    hue: int


PEAKS = [
    Peak(
        slug="everest",
        name="Everest",
        elevation_m=8849,
        range="Mahalangur Himal",
        country="Nepal / China",
        first_ascent=1953,
        blurb="The highest point above sea level, climbed most often from the South Col.",
        hue=210,
    ),
    Peak(
        slug="k2",
        name="K2",
        elevation_m=8611,
        range="Karakoram",
        country="Pakistan / China",
        first_ascent=1954,
        blurb="Steeper and colder than Everest, with weather that turns in hours.",
        hue=260,
    ),
    Peak(
        slug="denali",
        name="Denali",
        elevation_m=6190,
        range="Alaska Range",
        country="United States",
        first_ascent=1913,
        blurb="A huge base-to-summit rise, far enough north that the air is thin for its height.",
        hue=190,
    ),
    Peak(
        slug="aconcagua",
        name="Aconcagua",
        elevation_m=6961,
        range="Andes",
        country="Argentina",
        first_ascent=1897,
        blurb="The highest peak outside Asia, mostly a long walk at altitude.",
        hue=25,
    ),
    Peak(
        slug="matterhorn",
        name="Matterhorn",
        elevation_m=4478,
        range="Pennine Alps",
        country="Switzerland / Italy",
        first_ascent=1865,
        blurb="Four faces, four ridges, and the most recognizable outline in the Alps.",
        hue=340,
    ),
    Peak(
        slug="kilimanjaro",
        name="Kilimanjaro",
        elevation_m=5895,
        range="Eastern Rift",
        country="Tanzania",
        first_ascent=1889,
        blurb="A free-standing volcano you can walk up, through five climate zones.",
        hue=45,
    ),
    Peak(
        slug="eiger",
        name="Eiger",
        elevation_m=3967,
        range="Bernese Alps",
        country="Switzerland",
        first_ascent=1858,
        blurb="Its north face was the last great Alpine problem of the 1930s.",
        hue=150,
    ),
    Peak(
        slug="rainier",
        name="Mount Rainier",
        elevation_m=4392,
        range="Cascades",
        country="United States",
        first_ascent=1870,
        blurb="A glaciated volcano that serves as a training ground for bigger trips.",
        hue=280,
    ),
]

PEAKS_BY_SLUG = {peak.slug: peak for peak in PEAKS}
