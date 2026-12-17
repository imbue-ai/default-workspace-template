"""The seen routes (``seen.py``): the chats whose finished turn the requester has not seen, which the chat list marks
done, and the requester's pick of a chat in the list, which is their seeing it."""

from typing import Final

from flask import Flask
from flask import Response
from pydantic import Field

from imbue.app_sdk.api_schema import RouteModels
from imbue.app_sdk.api_schema import RouteTable
from imbue.app_sdk.identity import is_owner_participant
from imbue.app_sdk.identity import participant_key_of
from imbue.app_sdk.routes import error_response
from imbue.app_sdk.routes import model_response
from imbue.chat.identity import request_identity
from imbue.chat.mentions_endpoints import requester_mention_keys
from imbue.chat.models import OkResponse
from imbue.chat.primitives import AGENT_ID_PATTERN
from imbue.chat.primitives import ChatId
from imbue.chat.seen import Viewer
from imbue.chat.state import get_state
from imbue.imbue_common.frozen_model import FrozenModel

UNSEEN_CHATS_ROUTE: Final[str] = "/api/chats/unseen"
CHAT_SEEN_ROUTE: Final[str] = "/api/chats/<chat_id>/seen"
# The same route as the API schema spells a path parameter.
CHAT_SEEN_SCHEMA_PATH: Final[str] = "/api/chats/{chat_id}/seen"


class UnseenChatsResponse(FrozenModel):
    """What ``GET /api/chats/unseen`` answers: the requester's chats with a finished turn they have not seen."""

    chat_ids: tuple[ChatId, ...] = Field(description="The chats, in chat id order")


def requester_viewer() -> Viewer:
    """The person the current request comes from, as their seeing of chats is kept."""
    identity = request_identity()
    return Viewer(
        key=participant_key_of(identity),
        read_keys=requester_mention_keys(),
        is_owner=is_owner_participant(identity),
    )


def note_seen_by(viewer: Viewer, chat_id: ChatId, is_read_told: bool) -> None:
    """``viewer`` has seen the chat: its finished turn and what mentioned them in it are no longer unseen, and the
    Imbue Studio app is told the owner read it with ``is_read_told`` or when that took something off what they had
    not seen."""
    state = get_state()
    is_mention_newly_seen = state.mentions.clear_for(viewer.read_keys, chat_id)
    if is_mention_newly_seen:
        state.broadcaster.broadcast_mentions_updated()
    state.agent_manager.note_chat_seen(chat_id, viewer, is_read_told or is_mention_newly_seen)


def _unseen_chats() -> Response:
    """``GET /api/chats/unseen``: the requester's chats whose latest finished turn they have not seen."""
    return model_response(UnseenChatsResponse(chat_ids=get_state().agent_manager.unseen_chat_ids(requester_viewer())))


def _chat_seen(chat_id: str) -> Response:
    """``POST /api/chats/<chat_id>/seen``: the requester picked the chat in the list; 400 for an id of the wrong
    shape."""
    if not AGENT_ID_PATTERN.fullmatch(chat_id):
        return error_response(f"{chat_id!r} is not a chat id", 400)
    note_seen_by(requester_viewer(), ChatId(chat_id), is_read_told=True)
    return model_response(OkResponse())


ROUTE_TABLE: Final[RouteTable] = {
    ("GET", UNSEEN_CHATS_ROUTE): RouteModels(response_model=UnseenChatsResponse),
    ("POST", CHAT_SEEN_SCHEMA_PATH): RouteModels(response_model=OkResponse),
}


def register_routes(application: Flask) -> None:
    application.add_url_rule(UNSEEN_CHATS_ROUTE, view_func=_unseen_chats, methods=["GET"])
    application.add_url_rule(CHAT_SEEN_ROUTE, view_func=_chat_seen, methods=["POST"])
