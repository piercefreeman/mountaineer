from datetime import datetime

from fastapi import Request

from mountaineer import LayoutControllerBase, RenderBase, sideeffect


class RootLayoutRender(RenderBase):
    current_path: str
    rendered_at: str
    render_count: int
    summits_logged: int


class RootLayoutController(LayoutControllerBase):
    """
    The app shell. Its render() runs on every navigation, so the data it shows
    changes, but the component itself stays mounted on the client.
    """

    view_path = "/app/layout.tsx"

    def __init__(self):
        super().__init__()
        self.render_count = 0
        self.summits_logged = 0

    def render(self, request: Request) -> RootLayoutRender:
        self.render_count += 1
        return RootLayoutRender(
            current_path=request.url.path,
            rendered_at=datetime.now().strftime("%H:%M:%S.%f")[:-3],
            render_count=self.render_count,
            summits_logged=self.summits_logged,
        )

    @sideeffect
    async def log_summit(self) -> None:
        self.summits_logged += 1
