from abc import ABC
from abc import abstractmethod
from collections.abc import Sequence
from enum import auto
from pathlib import Path

from imbue.imbue_common.enums import LowerCaseStrEnum
from imbue.imbue_common.frozen_model import FrozenModel
from imbue.imbue_common.mutable_model import MutableModel
from pydantic import Field

from app_manifest.manifest import EnvironmentNote


class CreatedRepository(FrozenModel):
    """A GitHub repository the runtime created."""

    url: str = Field(description="The repository's https://github.com/<owner>/<repo> URL")
    lockdown_problem: str = Field(
        default="", description="Why closing the repository to outside contributions did not take, if it did not"
    )
    topic_problem: str = Field(default="", description="Why the repository's topic was not set, if it was not")


class SecretScan(FrozenModel):
    """What the secret scan made of a directory."""

    findings: tuple[str, ...] = Field(
        default=(), description="Each finding, with the scanner, the rule, and the file; never the value"
    )
    failure: str = Field(default="", description="Why the scan could not be run to the end, if it could not")


class FirstChatHandoverResult(LowerCaseStrEnum):
    """What became of a turn and a first message left for the workspace's first chat."""

    # The first chat is open and nobody has sent to it: it has the turn and will send the message.
    TAKEN = auto()
    # The first chat is not open yet: the chat app keeps both and opens the chat on them.
    KEPT = auto()
    # Somebody has sent to the first chat, or the workspace has none and is owed none: nothing was left.
    NOT_TAKEN = auto()
    # The chat app could not be connected to, or was not ready, for as long as it was waited for.
    UNREACHABLE = auto()
    # The chat app was reached and gave no answer the installer knows: it refused, or the request was cut off.
    FAILED = auto()


class FirstChatHandover(FrozenModel):
    """What the chat app made of a turn and a first message left for the workspace's first chat."""

    result: FirstChatHandoverResult = Field(description="What became of them")
    chat_id: str = Field(default="", description="The first chat's id when it took them, else empty")
    detail: str = Field(
        default="", description="Why the chat app was not reached or what it answered instead, else empty"
    )


class WorkspaceRuntimeInterface(MutableModel, ABC):
    """The running workspace around the repository, as far as the installer touches it: supervisord, the app
    registry, the repository's history, and the workspace's GitHub account."""

    repo_root: Path = Field(frozen=True, description="The workspace repo's root")

    @abstractmethod
    def reload_programs(self) -> str | None:
        """Have supervisord pick up the program files as they are now, stopping the programs whose file is gone
        and starting new ones; the reason when it could not, None when it did."""

    @abstractmethod
    def wait_for_port(self, port: int) -> bool:
        """Whether something answered on the loopback port before the runtime's patience ran out."""

    @abstractmethod
    def install_environment(self, environment: EnvironmentNote) -> tuple[str, ...]:
        """Install the system packages and global tools an app declares; the ones that could not be installed,
        each with the reason."""

    @abstractmethod
    def hand_over_to_first_chat(self, turn_text: str, first_message: str) -> FirstChatHandover:
        """Leave an assistant turn and a message to send as the user's own with the chat app, for the
        workspace's first chat; what became of them. A chat app that cannot be reached or refuses is a result,
        never raised."""

    @abstractmethod
    def restart_programs(self, programs: Sequence[str]) -> str | None:
        """Restart the named supervisord programs; the reason when it could not, None when it did."""

    @abstractmethod
    def relock_app(self, worktree: Path, package: str) -> str | None:
        """Make the lock of the Python app at ``system/apps/<package>`` of ``worktree`` again from its project;
        the reason when it could not, None when it did or the app has no project."""

    @abstractmethod
    def verify_app(self, worktree: Path, package: str) -> str | None:
        """Run the checks of the app at ``system/apps/<package>`` of ``worktree`` (its environment syncs from its
        lock and its tests pass); why they fail, None when they pass or the app has none."""

    @abstractmethod
    def free_disk_bytes(self, directory: Path) -> int:
        """How many bytes the disk holding ``directory`` can still take."""

    @abstractmethod
    def has_recent_backup(self) -> bool:
        """Whether the workspace's backup holds a recent restore point."""

    @abstractmethod
    def remove_registry_row(self, name: str) -> str | None:
        """Remove the app's row from the app registry; the reason when it could not, None when it did."""

    @abstractmethod
    def commit_paths(self, relative_paths: Sequence[str], message: str) -> str | None:
        """Commit the working-tree state of exactly these paths under the installer's own author; the reason when
        it could not, None when it did or when there was nothing to commit."""

    @abstractmethod
    def delete_ref(self, ref: str) -> str | None:
        """Delete a local ref of the repository if it exists; the reason when it could not, None when the ref is
        gone."""

    @abstractmethod
    def create_private_repository(self, name: str, description: str) -> CreatedRepository:
        """Create the private repository ``name`` under the workspace's GitHub account and close it to outside
        contributions. Raises DevRepositoryError when it is not created; a name the account already uses is one
        such case, and the message says so."""

    @abstractmethod
    def create_published_repository(self, name: str, description: str, is_private: bool) -> CreatedRepository:
        """Create the repository ``name`` under the workspace's GitHub account, private or public as asked,
        close it to outside contributions, and give it the topic published apps are found by. Raises
        PublishedNameTakenError when the account already has a repository of that name, and PublishError when it
        is not created for any other reason."""

    @abstractmethod
    def make_published_repository_public(self, repo_url: str) -> None:
        """Make the repository at ``repo_url`` public. Raises PublishError when it is not public afterwards."""

    @abstractmethod
    def scan_secrets(self, directory: Path) -> SecretScan:
        """Run the workspace's secret scan, the one a template publish runs, over ``directory``."""

    @abstractmethod
    def check_lock(self, directory: Path) -> str | None:
        """Whether the lock of the Python project at ``directory`` is what its project calls for, checked there
        and nowhere else; why it is not, None when it is."""
