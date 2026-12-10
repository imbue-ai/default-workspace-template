"""What the hosted web client's own page may call in a shared workspace, from its own origin.

The web client is a page of another origin than the workspace's (``SHARE_CHROME_ORIGIN``). It calls two things
itself, with the workspace's session cookie: the workspace routes an internal app serves (``/api/workspace/...``),
and the gateway's own routes for visiting agents (``/_agent/...``). For exactly those requests the gateway does
three things a browser needs before a page of another origin may send a request and read its answer:

- caddy answers the browser's permission check (``OPTIONS``) itself, so it never reaches the app, whose request
  guard refuses every request of another origin;
- caddy adds the web client's origin and the credentials allowance to every answer of an app or of the auth step,
  a refusal included, so the page can tell a lapsed session (401) from a workspace it cannot reach. The loading
  page that stands in for an app whose port refuses the connection carries neither, and reads as the latter;
- ``/_auth/verify`` marks the identity it stamps on a workspace route's request, which is the word the app's request
  guard admits the request on (``workspace_layout.identity``).

A program that is not a browser can send any ``Origin`` and gains nothing: it holds no session, and the mark is set
only on a request whose session the gateway accepted. A client cannot set the mark either, since caddy strips the
identity header from every request that arrives.

The page calls one more origin: the machine origin, which carries its signed requests to the doorway that serves the
workspace. It is the registry's ``machine`` row, which the workspace's boot writes, and it differs from an app's
origin in three ways. Only the owner's session opens it: ``/_auth/verify`` refuses a visitor and a visiting agent
there, whatever their grant. Caddy answers the browser's permission check for every path of it, with the headers a
signed request carries. And every answer names the three headers the page verifies an answer by, which a browser
otherwise hides from a page of another origin. It serves no workspace route, so it gets no mark.

Every account the browser signs in to on the web client shares the one partition the frame's session cookie is kept
in, so that cookie says nothing about which account the page is now showing. The page therefore names its account on
every address it loads in a frame (``EXPECTED_USER_ID_PARAMETER``). A page load whose session is not that account's
is sent through the broker again, which signs in whoever the connector's session is, the page's account; one whose
session is that account's is sent on to the same address without the parameter. Neither admits anything: the
address the page lands on is verified as any other.
"""

from urllib.parse import unquote

# The workspace routes, on whichever internal app serves them. ``system/test_web_client_routes.py`` holds this and
# the constants below to what the shell serves and its request guard reads.
WEB_CLIENT_ROUTE_PATH_PREFIX = "/api/workspace/"

# The gateway's own routes for visiting agents, on the auth label.
AGENT_ROUTE_PATH_PREFIX = "/_agent/"

# The field of ``X-Imbue-Identity`` that says the web client's page sent the request.
WEB_CLIENT_MARK_FIELD = "is_from_web_client"

# What caddy answers the browser's permission check with: the methods the routes use, and the one header a JSON
# request adds that a browser asks permission for.
WEB_CLIENT_ALLOWED_METHODS = "GET, POST, PUT, PATCH, DELETE"
WEB_CLIENT_ALLOWED_HEADERS = "Content-Type"
# How long a browser may keep the answer, so each call does not cost a second request.
WEB_CLIENT_PREFLIGHT_MAX_AGE_SECONDS = 600

# The name of the registry row that is the machine origin (``app_registration.forward_port.MACHINE_ORIGIN_NAME``,
# held equal by ``system/test_web_client_routes.py``).
MACHINE_ORIGIN_APP_NAME = "machine"
# What caddy answers the permission check for the machine origin with: the two methods the doorway's signed listener
# takes, and the headers of a signed request that a browser asks permission for.
MACHINE_ORIGIN_ALLOWED_METHODS = "GET, POST"
MACHINE_ORIGIN_ALLOWED_HEADERS = (
    "Content-Type, Content-Digest, Signature, Signature-Input, X-Exec-Audience, X-Exec-Public-Key"
)
# The headers of an answer that carry its signature, which the page reads to verify it.
MACHINE_ORIGIN_EXPOSED_HEADERS = "Content-Digest, Signature, Signature-Input"

# The query parameter the web client names its account with on an address it loads in a frame
# (``EXPECTED_USER_ID_PARAMETER`` in the mngr repo's apps/minds/frontend/src/platform/web/workspace/expectedUser.ts).
EXPECTED_USER_ID_PARAMETER = "imbue_expected_user_id"


def split_expected_user_id(
    # The path and query of the request being verified, as caddy forwards it.
    forwarded_uri: str,
) -> tuple[str | None, str]:
    """The account the web client named on the address (None when it named none), and the address without it.

    Every other part of the query is kept byte for byte, so the address the page is sent on to is the one it asked
    for."""
    path, separator, query = forwarded_uri.partition("?")
    if not separator:
        return None, forwarded_uri
    expected_user_id: str | None = None
    kept_parts: list[str] = []
    for part in query.split("&"):
        name, _, value = part.partition("=")
        if unquote(name) == EXPECTED_USER_ID_PARAMETER:
            expected_user_id = unquote(value) or expected_user_id
        else:
            kept_parts.append(part)
    if expected_user_id is None:
        return None, forwarded_uri
    return expected_user_id, f"{path}?{'&'.join(kept_parts)}" if kept_parts else path


def is_web_client_route_request(
    chrome_origin: str,
    origin_header: str | None,
    # The path and query of the request being verified, as caddy forwards it.
    forwarded_uri: str,
    is_app_internal: bool,
) -> bool:
    """Whether a request is one the web client's page sent to a workspace route: it names the web client's origin,
    its path is under the workspace routes, and the app it is for is an internal one."""
    if not chrome_origin or origin_header != chrome_origin or not is_app_internal:
        return False
    return forwarded_uri.split("?", 1)[0].startswith(WEB_CLIENT_ROUTE_PATH_PREFIX)
