from pathlib import Path

from browser_app.config import AppConfig
from browser_app.controllers import (
    HomeController,
    ItemController,
    ItemsLayoutController,
    RootLayoutController,
)
from mountaineer import AppController

controller = AppController(
    view_root=Path(__file__).parent / "views",
    config=AppConfig(),
)
controller.register(RootLayoutController())
controller.register(ItemsLayoutController())
controller.register(HomeController())
controller.register(ItemController())
