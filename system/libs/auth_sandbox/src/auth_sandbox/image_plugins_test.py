from pathlib import Path

import pytest
from click.testing import CliRunner
from imbue.mngr_latchkey.service_plugins import (
    INSTALLED_COMMIT_STAMP_FILENAME,
    KNOWN_SERVICE_PLUGINS,
    PLUGINS_DIR_NAME,
    installed_plugin_commit,
)

from auth_sandbox.cli import install_plugins_command
from auth_sandbox.errors import ImageBuildError
from auth_sandbox.image_plugins import (
    build_install_plugins_command,
    install_image_plugins,
)
from auth_sandbox.mock_latchkey_test import FakePluginHost, example_plugin


def test_install_image_plugins_lands_each_plugin_under_the_directorys_plugins_at_its_pinned_commit(
    tmp_path: Path,
) -> None:
    plugins = (example_plugin(), example_plugin())
    host = FakePluginHost()

    installed = install_image_plugins(tmp_path, plugins, host.fetch_archive)

    assert installed == tmp_path / PLUGINS_DIR_NAME
    assert sorted(entry.name for entry in installed.iterdir()) == sorted(
        plugin.name for plugin in plugins
    )
    for plugin in plugins:
        # The repository's files, without the directory GitHub's tarball wraps them in.
        assert plugin.name in (installed / plugin.name / "index.js").read_text()
        assert installed_plugin_commit(tmp_path, plugin.name) == plugin.commit
    assert host.fetched_plugin_names == [plugin.name for plugin in plugins]


def test_install_image_plugins_ends_at_the_first_plugin_it_cannot_fetch(
    tmp_path: Path,
) -> None:
    first, unreachable, last = example_plugin(), example_plugin(), example_plugin()
    host = FakePluginHost(unreachable_plugin_names=(unreachable.name,))

    with pytest.raises(ImageBuildError, match=unreachable.name):
        install_image_plugins(tmp_path, (first, unreachable, last), host.fetch_archive)

    assert host.fetched_plugin_names == [first.name, unreachable.name]
    assert [entry.name for entry in (tmp_path / PLUGINS_DIR_NAME).iterdir()] == [
        first.name
    ]


def test_the_install_command_names_what_it_installed_and_fails_when_a_plugin_is_missing(
    tmp_path: Path,
) -> None:
    plugin = example_plugin()
    installed = CliRunner().invoke(
        build_install_plugins_command((plugin,), FakePluginHost().fetch_archive),
        [str(tmp_path / "reachable")],
    )
    assert installed.exit_code == 0, installed.output
    assert installed.output == (
        f"latchkey plugin {plugin.name} at {plugin.commit}"
        f" in {tmp_path / 'reachable' / PLUGINS_DIR_NAME}\n"
    )
    assert (tmp_path / "reachable" / PLUGINS_DIR_NAME / plugin.name).is_dir()

    failed = CliRunner().invoke(
        build_install_plugins_command(
            (plugin,),
            FakePluginHost(unreachable_plugin_names=(plugin.name,)).fetch_archive,
        ),
        [str(tmp_path / "unreachable")],
    )
    assert failed.exit_code == 1
    assert f"Failed to download latchkey plugin {plugin.name}" in failed.output
    assert not (tmp_path / "unreachable" / PLUGINS_DIR_NAME / plugin.name).exists()


def test_the_images_installer_installs_the_plugins_its_mngr_latchkey_pins(
    tmp_path: Path,
) -> None:
    assert len(KNOWN_SERVICE_PLUGINS) > 0
    # Every pinned plugin already at its commit, so the real installer has nothing to download: what it then
    # reports is the set of pins it was built over.
    for plugin in KNOWN_SERVICE_PLUGINS:
        stamp = (
            tmp_path / PLUGINS_DIR_NAME / plugin.name / INSTALLED_COMMIT_STAMP_FILENAME
        )
        stamp.parent.mkdir(parents=True)
        stamp.write_text(plugin.commit + "\n")

    result = CliRunner().invoke(install_plugins_command, [str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        f"latchkey plugin {plugin.name} at {plugin.commit} in {tmp_path / PLUGINS_DIR_NAME}"
        for plugin in KNOWN_SERVICE_PLUGINS
    ]
