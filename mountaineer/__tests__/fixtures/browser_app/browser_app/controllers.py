from mountaineer import ControllerBase, LayoutControllerBase, Metadata, RenderBase


class RootLayoutRender(RenderBase):
    app_name: str


class RootLayoutController(LayoutControllerBase):
    view_path = "/app/layout.tsx"

    def render(self) -> RootLayoutRender:
        return RootLayoutRender(app_name="Browser fixture")


class ItemsLayoutRender(RenderBase):
    item_count: int


class ItemsLayoutController(LayoutControllerBase):
    view_path = "/app/items/layout.tsx"

    def render(self) -> ItemsLayoutRender:
        return ItemsLayoutRender(item_count=4)


class HomeRender(RenderBase):
    greeting: str


class HomeController(ControllerBase):
    url = "/"
    view_path = "/app/home/page.tsx"

    def render(self) -> HomeRender:
        return HomeRender(greeting="hello", metadata=Metadata(title="Home"))


class ItemRender(RenderBase):
    item_id: int


class ItemController(ControllerBase):
    url = "/items/{item_id}"
    view_path = "/app/items/item/page.tsx"

    def render(self, item_id: int) -> ItemRender:
        return ItemRender(item_id=item_id, metadata=Metadata(title=f"Item {item_id}"))
