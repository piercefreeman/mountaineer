from fastapi import Request

from mountaineer import LayoutControllerBase, RenderBase
from router_demo.data import PEAKS, Peak


class PeaksLayoutRender(RenderBase):
    peaks: list[Peak]
    active_slug: str | None


class PeaksLayoutController(LayoutControllerBase):
    """
    A nested layout shared by every /peaks page. Moving between peaks keeps it
    (and its filter box) mounted; leaving /peaks unmounts it.
    """

    view_path = "/app/peaks/layout.tsx"

    def render(self, request: Request) -> PeaksLayoutRender:
        parts = request.url.path.strip("/").split("/")
        return PeaksLayoutRender(
            peaks=PEAKS,
            active_slug=parts[1] if len(parts) > 1 else None,
        )
