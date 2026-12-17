from collections.abc import Callable
from collections.abc import Sequence

from pydantic import Field

from agent_memory.notes import NoteFiles


class AgentWritingNoteFiles(NoteFiles):
    """Note files whose index an agent writes while the library rewrites it: after the n-th rewrite attempt read the
    index, and before it replaced it, the agent writes the n-th of ``index_texts_written``."""

    index_texts_written: tuple[str, ...] = Field(
        frozen=True, description="What the agent writes the index to, one per rewrite attempt, in order"
    )
    attempts: int = Field(default=0, description="How many rewrite attempts read the index")

    def rewrite_index(self, transform: Callable[[Sequence[str]], list[str]]) -> None:
        def transform_while_the_agent_writes(lines: Sequence[str]) -> list[str]:
            if self.attempts < len(self.index_texts_written):
                self.index_path.write_text(self.index_texts_written[self.attempts])
            self.attempts = self.attempts + 1
            return transform(lines)

        super().rewrite_index(transform_while_the_agent_writes)
