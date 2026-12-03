"""The apps and skills a change can be listed under, and which of them a changed file belongs to (the Changes spec,
section 5, "Only commits that change something the user owns" and "Which app").

An app is a directory under ``system/apps/`` with an ``app.toml``; it is the user's (the Apps group) when it has a
record under ``system/config/apps/``, else a built-in Studio app (the Studio group). A skill is a directory under
``.agents/skills/``. Studio-wide changes (the workspace's look, its shared UI) go under ``studio``.
"""

import re
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Final

from imbue.imbue_common.frozen_model import FrozenModel
from pydantic import Field

from user_changes.errors import UnknownAppError
from user_changes.notes import STUDIO_APP_ID

APPS_DIR: Final[str] = "system/apps"
APP_RECORDS_DIR: Final[str] = "system/config/apps"
SKILLS_DIR: Final[str] = ".agents/skills"
STUDIO_NAME: Final[str] = "Studio"
# Files shared by the whole workspace whose change the user notices everywhere: the look and the shared UI.
STUDIO_WIDE_PREFIXES: Final[tuple[str, ...]] = (
    "system/libs/workspace_themes/",
    "system/libs/workspace_ui/",
)
# A test or a fixture changes nothing a user notices.
_TEST_FILE: Final[re.Pattern[str]] = re.compile(
    r"(^|/)(test_[^/]*\.py|[^/]*_test\.py|conftest\.py|[^/]*\.test\.ts|testing/[^/]*|tests?/.*)$"
)


class AppGroup(StrEnum):
    APPS = "Apps"
    SKILLS = "Skills"
    STUDIO = "Studio"


class AppInfo(FrozenModel):
    """One entry of the app list."""

    app_id: str = Field(description="app:<name>, skill:<name>, or studio")
    name: str = Field(description="Its display name")
    group: AppGroup = Field(description="The group it is listed in")
    is_removed: bool = Field(
        default=False, description="Whether it no longer exists in the workspace"
    )
    icon_path: str | None = Field(
        default=None,
        description="Its icon file, relative to the checkout, when its manifest names one that exists",
    )


def _read_app_toml(path: Path) -> dict[str, object]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def humanize(name: str) -> str:
    words = name.replace("_", " ").replace("-", " ").strip()
    return words[:1].upper() + words[1:] if words else name


class AppCatalog(FrozenModel):
    """The apps and skills the workspace has now, by id, and which app directory holds each app."""

    apps: dict[str, AppInfo] = Field(
        description="Every current app, skill and Studio, by id"
    )
    app_id_by_dir: dict[str, str] = Field(
        description="The app id each directory under system/apps holds"
    )

    def info(self, app_id: str, recorded_name: str | None = None) -> AppInfo:
        """The entry for an id; for one that no longer exists, an entry under its recorded name."""
        known = self.apps.get(app_id)
        if known is not None:
            return known
        kind, _sep, bare = app_id.partition(":")
        group = AppGroup.SKILLS if kind == "skill" else AppGroup.APPS
        return AppInfo(
            app_id=app_id,
            name=recorded_name or humanize(bare or app_id),
            group=group,
            is_removed=True,
        )

    def require(self, app_id: str) -> AppInfo:
        """The entry for an id the workspace has; UnknownAppError otherwise."""
        known = self.apps.get(app_id)
        if known is None:
            choices = ", ".join(sorted(self.apps))
            raise UnknownAppError(
                f"There is no app or skill {app_id!r} in this workspace. Known ids: {choices}"
            )
        return known

    def app_ids_for_path(self, path: str) -> tuple[str, ...]:
        """The app or skill a changed file belongs to; studio for a Studio-wide file; nothing for anything else."""
        if _TEST_FILE.search(path):
            return ()
        parts = path.split("/")
        if path.startswith(APPS_DIR + "/") and len(parts) >= 4:
            directory = parts[2]
            return (self.app_id_by_dir.get(directory, f"app:{directory}"),)
        if path.startswith(SKILLS_DIR + "/") and len(parts) >= 4:
            return (f"skill:{parts[2]}",)
        if path.startswith(STUDIO_WIDE_PREFIXES):
            return (STUDIO_APP_ID,)
        return ()


def load_catalog(repo: Path) -> AppCatalog:
    """The apps and skills the checkout at ``repo`` has now."""
    apps: dict[str, AppInfo] = {}
    app_id_by_dir: dict[str, str] = {}
    records_dir = repo / APP_RECORDS_DIR
    apps_dir = repo / APPS_DIR
    if apps_dir.is_dir():
        for manifest in sorted(apps_dir.glob("*/app.toml")):
            data = _read_app_toml(manifest)
            name = str(data.get("name") or manifest.parent.name)
            display = str(data.get("display_name") or humanize(name))
            is_users = (records_dir / f"{name}.toml").is_file()
            app_id = f"app:{name}"
            icon_name = data.get("icon")
            icon_file = (
                manifest.parent / str(icon_name)
                if isinstance(icon_name, str) and icon_name
                else None
            )
            apps[app_id] = AppInfo(
                app_id=app_id,
                name=display,
                group=AppGroup.APPS if is_users else AppGroup.STUDIO,
                icon_path=str(icon_file.relative_to(repo))
                if icon_file is not None and icon_file.is_file()
                else None,
            )
            app_id_by_dir[manifest.parent.name] = app_id
    skills_dir = repo / SKILLS_DIR
    if skills_dir.is_dir():
        for skill in sorted(skills_dir.iterdir()):
            if (skill / "SKILL.md").is_file():
                app_id = f"skill:{skill.name}"
                apps[app_id] = AppInfo(
                    app_id=app_id, name=humanize(skill.name), group=AppGroup.SKILLS
                )
    apps[STUDIO_APP_ID] = AppInfo(
        app_id=STUDIO_APP_ID, name=STUDIO_NAME, group=AppGroup.STUDIO
    )
    return AppCatalog(apps=apps, app_id_by_dir=app_id_by_dir)
