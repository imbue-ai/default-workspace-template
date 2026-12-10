"""Every app's "not built" page: the page an app's server writes whole, at its pages' routes, while its frontend's
build is missing.

It is one sentence and one ask for every app, from the app's display name and build command, drawn as the shared
in-page failure state by the app contract module's plain-DOM ``mountFailureState``
(``system/libs/workspace_ui/src/app_contract.ts``) and styled by the page kit, whose stylesheet the page links. Both
come from the shell's build output, which every app serves (``APP_CONTRACT_ROUTE``, ``PAGE_KIT_STYLESHEET_ROUTE``), so
the page keeps working while the app's own build is missing. Once a shell frames the page and greets it, the state
offers an agent asked to rebuild the app (the shell toasts a refused ask); while the shell's build is missing too, it
offers only Reload. The page checks the app's health route on its own and reloads once the build is there.
"""

import html
import json
from pathlib import Path
from typing import Final

from flask import Response
from pydantic import Field

from app_manifest.registry import APP_CONTRACT_ROUTE
from app_manifest.registry import SHELL_APP_CONTRACT_PATH
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.pure import pure

# The page kit's stylesheet (``docs/system/design-system.md``, "Plain-HTML apps"), which the shell's frontend build
# writes beside the app contract module, and the route every app serving the not-built page serves it at.
SHELL_PAGE_KIT_STYLESHEET_PATH: Final[Path] = SHELL_APP_CONTRACT_PATH.parent / "workspace_theme.css"
PAGE_KIT_STYLESHEET_ROUTE: Final[str] = "/_static/workspace_theme.css"

NOT_BUILT_POLL_SECONDS: Final[int] = 10
_REBUILD_INSTRUCTION: Final[str] = (
    "Rebuild it so the page comes back, then tell the user what was wrong and what you changed."
)
_REBUILD_ASK_LABEL: Final[str] = "Ask an agent to rebuild it"
_FAILURE_STATE_ROOT_ID: Final[str] = "not-built"


class FrontendBuild(FrozenModel):
    """How an app's frontend is built: the command, and the directory it is run in."""

    command: str = Field(description="The command that builds it")
    directory: str = Field(description="Where the command is run, relative to the repo root")


# Every built-in app's frontend is a package of the npm workspace under system/, built by one command there.
WORKSPACE_FRONTEND_BUILD: Final[FrontendBuild] = FrontendBuild(command="npm run build", directory="system/")


@pure
def script_literal(value: object) -> str:
    """``value`` as JSON a script element can hold: nothing in it can close the element."""
    return json.dumps(value).replace("<", "\\u003c")


@pure
def not_built_sentence(display_name: str) -> str:
    return f"{display_name} isn't available right now."


@pure
def not_built_details(build: FrontendBuild) -> str:
    return f"Its built files are missing. They are rebuilt with {build.command} in {build.directory}."


@pure
def not_built_page_html(display_name: str, build: FrontendBuild, health_path: str) -> str:
    """The page an app serves in place of its own while its frontend is not built: the shared in-page failure state,
    centred in the window, saying what is wrong, with Reload, an agent to rebuild it once a shell greets the page, and the build command
    behind "See details". It asks ``health_path`` (whose answer carries ``is_frontend_built``) every
    ``NOT_BUILT_POLL_SECONDS`` and reloads once the build is there, so a rebuild by any route brings the page back."""
    sentence = not_built_sentence(display_name)
    details = not_built_details(build)
    state = {
        "failure": {
            "message": f"{sentence} It comes back on its own once it is rebuilt.",
            "details": details,
            "isHelpOwed": True,
        },
        "request": {"whatFailed": sentence, "details": details, "instruction": _REBUILD_INSTRUCTION},
        "askLabel": _REBUILD_ASK_LABEL,
        "fillsWindow": True,
    }
    root = script_literal(_FAILURE_STATE_ROOT_ID)
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{html.escape(display_name)}</title>
<link rel="stylesheet" href="{PAGE_KIT_STYLESHEET_ROUTE}"></head>
<body><main id="{_FAILURE_STATE_ROOT_ID}"></main>
<script type="module">
const reload = () => window.location.reload();
const state = {{ ...{script_literal(state)}, action: {{ label: "Reload", onclick: reload }} }};
import({script_literal(APP_CONTRACT_ROUTE)})
  .then(({{ connectToShell, mountFailureState }}) => {{
    let mounted = null;
    const shell = connectToShell({{ onHandshake: () => mounted?.redraw() }});
    mounted = mountFailureState(document.getElementById({root}), shell, state);
  }})
  .catch((error) => {{
    // The shell's build is missing too: say so plainly, with Reload alone.
    console.warn("Could not load the app contract module", error);
    const message = document.createElement("p");
    message.textContent = state.failure.message;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Reload";
    button.addEventListener("click", reload);
    document.getElementById({root}).replaceChildren(message, button);
  }});
setInterval(() => {{
  fetch({script_literal(health_path)}, {{ cache: "no-store" }})
    .then((response) => response.json())
    .then((health) => {{
      if (health.is_frontend_built === true) reload();
    }})
    // The app restarting is the expected way for this to fail, and a moment the page may be arriving: ask again.
    .catch(() => {{}});
}}, {NOT_BUILT_POLL_SECONDS * 1000});
</script>
</body></html>
"""


def page_kit_stylesheet_response() -> Response:
    """The page kit's stylesheet from the shell's build output; a 404 while the shell's frontend is not built."""
    if not SHELL_PAGE_KIT_STYLESHEET_PATH.is_file():
        return Response("the workspace shell's frontend is not built", status=404, mimetype="text/plain")
    return Response(SHELL_PAGE_KIT_STYLESHEET_PATH.read_text(encoding="utf-8"), mimetype="text/css")


def not_built_page_response(display_name: str, build: FrontendBuild, health_path: str) -> Response:
    """``not_built_page_html`` as an answer no cache keeps, so the built page replaces it the moment it exists."""
    return Response(
        not_built_page_html(display_name, build, health_path),
        mimetype="text/html",
        headers={"Cache-Control": "no-store"},
    )
