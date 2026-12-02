"""The latchkey plugins the image carries, for the services latchkey does not build in.

Spotify, Garmin Connect and Strava are plugins: an ES module package each under ``<LATCHKEY_DIRECTORY>/plugins/``,
which latchkey loads as it starts. Without them a sign-in to one of those services ends in ``Unknown service``, and
with one it cannot load latchkey refuses to start at all.

Both the pins and the installer are ``imbue.mngr_latchkey.service_plugins``'s, from the mngr commit this library's
lock names, so the image carries exactly what the desktop and a workspace's machine install and this template holds
no copy of the commits. The image build fetches the plugins once, into the install directory; the boot script links
them into each sandbox's latchkey directory, so no sign-in waits on a download.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

import click
from imbue.mngr_latchkey.service_plugins import (
    ServicePlugin,
    ServicePluginError,
    install_service_plugin,
    plugins_dir,
)

from auth_sandbox.errors import ImageBuildError


def install_image_plugins(
    directory: Path,
    plugins: Sequence[ServicePlugin],
    fetch_archive: Callable[[ServicePlugin], bytes],
) -> Path:
    """Fetch each plugin at its pinned commit into ``directory``'s ``plugins/``, and answer that directory.

    A gateway skips a plugin it cannot fetch and tries again at its next start. An image is built once, so here the
    first one that cannot be installed ends the build.

    Raises:
        ImageBuildError: when a plugin cannot be fetched, unpacked or moved into place.
    """
    for plugin in plugins:
        try:
            install_service_plugin(directory, plugin, fetch_archive)
        except ServicePluginError as e:
            raise ImageBuildError(str(e)) from e
    return plugins_dir(directory)


def build_install_plugins_command(
    plugins: Sequence[ServicePlugin],
    fetch_archive: Callable[[ServicePlugin], bytes],
) -> click.Command:
    """The image build's plugin installer over the given pins and network, so a test runs it with neither."""

    @click.command()
    @click.argument("directory", type=click.Path(path_type=Path))
    def install_plugins_command(directory: Path) -> None:
        """Fetch the pinned latchkey plugins into DIRECTORY's plugins/ (run at image build, not in a live
        sandbox)."""
        try:
            installed = install_image_plugins(directory, plugins, fetch_archive)
        except ImageBuildError as e:
            raise click.ClickException(str(e)) from e
        for plugin in plugins:
            click.echo(
                f"latchkey plugin {plugin.name} at {plugin.commit} in {installed}"
            )

    return install_plugins_command
