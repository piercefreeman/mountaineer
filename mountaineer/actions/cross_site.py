from typing import Iterable

from fastapi import HTTPException, Request
from starlette.status import HTTP_403_FORBIDDEN


def reject_cross_site_requests(trusted_origins: Iterable[str] = ()):
    """
    Builds a route dependency that refuses requests a browser sent on behalf of
    another site.

    Actions are POSTs that the browser attaches the user's cookies to, and one
    whose parameters all fit in the query string needs no body. Any page on the
    web can submit a form to such a URL, so without this check another site
    could run actions as whoever is signed in.

    Browsers say where a request comes from in `Sec-Fetch-Site` and, for the
    ones that predate it, `Origin`. A request with neither didn't come from a
    browser (a script, a test client, another server) and carries no borrowed
    cookies, so it passes.

    :param trusted_origins: Other origins that may call actions, such as
        `https://admin.example.com`.

    """
    trusted = {origin.rstrip("/").lower() for origin in trusted_origins}

    def check(request: Request) -> None:
        origin = request.headers.get("origin")
        if origin is not None and origin.lower() in trusted:
            return

        fetch_site = request.headers.get("sec-fetch-site")
        if fetch_site is not None:
            # "none" is a request the user made themselves, like typing a URL.
            # "same-site" is refused along with "cross-site": a sibling
            # subdomain is another origin, and not always a friendly one.
            if fetch_site.lower() in ("same-origin", "none"):
                return
        elif origin is None:
            return
        elif _host(origin) == request.headers.get("host", "").lower():
            # Only the host is compared. A proxy that terminates TLS leaves the
            # app seeing http for a page the browser loaded over https.
            return

        raise HTTPException(
            status_code=HTTP_403_FORBIDDEN,
            detail="Cross-site requests to actions are not allowed",
        )

    return check


def _host(origin: str) -> str | None:
    """
    The host and port of an `Origin` header, in the form the `Host` header
    uses. None for an opaque origin ("null"), which matches no host.

    """
    scheme, separator, host = origin.partition("://")
    if not separator or not scheme or not host:
        return None
    return host.lower()
