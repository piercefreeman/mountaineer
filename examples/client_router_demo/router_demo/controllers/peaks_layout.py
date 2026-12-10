from mountaineer import LayoutControllerBase, RenderBase
from router_demo.data import PEAKS, Peak


class PeaksLayoutRender(RenderBase):
    peaks: list[Peak]


class PeaksLayoutController(LayoutControllerBase):
    """
    A nested layout shared by every /peaks page. Moving between peaks keeps it
    (and its filter box) mounted; leaving /peaks unmounts it.
    """

    view_path = "/app/peaks/layout.tsx"

    def render(self) -> PeaksLayoutRender:
        return PeaksLayoutRender(peaks=PEAKS)
