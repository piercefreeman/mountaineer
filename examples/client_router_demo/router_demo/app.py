from fastapi.responses import HTMLResponse

from mountaineer import AppController, LinkAttribute, Metadata
from router_demo.config import AppConfig
from router_demo.controllers.pages import (
    HomeController,
    JournalController,
    PeakController,
    PeaksOverviewController,
)
from router_demo.controllers.peaks_layout import PeaksLayoutController
from router_demo.controllers.root_layout import RootLayoutController

controller = AppController(
    global_metadata=Metadata(
        links=[LinkAttribute(rel="stylesheet", href="/static/app_main.css")]
    ),
    config=AppConfig(),
)
controller.register(RootLayoutController())
controller.register(PeaksLayoutController())
controller.register(HomeController())
controller.register(PeaksOverviewController())
controller.register(PeakController())
controller.register(JournalController())


@controller.app.get("/logout", response_class=HTMLResponse)
def logout() -> str:
    # A plain FastAPI route, not a page. The router never prefetches or
    # intercepts it, so its side effect only runs when the user clicks.
    return (
        "<body style='font-family:system-ui;padding:3rem'>"
        "<h1>Plain FastAPI route</h1>"
        "<p>This is a full page load: the router left this link to the browser.</p>"
        "<a href='/'>Back to Basecamp</a></body>"
    )
