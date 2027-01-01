from mountaineer.controller import ControllerBase


class LayoutControllerBase(ControllerBase):
    """
    Base class for layouts. Layout controllers are used to generate the HTML that wrap
    a regular view controller. They support all actions that a regular controller
    does (@sideeffect and @passthrough).

    Their limitations:
    - Their render() body only runs when a page is loaded, not for the sideeffects of
        that page. A permission check that should cover both has to be a dependency
        of render(), like `user: User = Depends(require_admin)`. Sensitive pages should
        declare that dependency themselves too, so they don't rely on their layout.
    - The current page Request is not supported within render()
    - Sideeffect updates to the layout don't affect the page state, and vice-versa
    - Layout controllers can't be mounted as a URL route

    """

    async def _generate_html(self, *args, global_metadata, **kwargs):
        raise NotImplementedError

    def _generate_ssr_html(self, server_data) -> str:
        raise NotImplementedError
