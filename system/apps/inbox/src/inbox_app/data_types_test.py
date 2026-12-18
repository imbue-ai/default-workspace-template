from datetime import datetime
from datetime import timedelta
from datetime import timezone

from inbox_app.data_types import DismissalView
from inbox_app.data_types import EntryView


def test_answered_times_are_utc_with_microseconds_even_when_whole() -> None:
    entry = EntryView(
        notification_id="a",
        chat_id="",
        title="",
        message="m",
        destination=None,
        sent_at=datetime(2026, 12, 17, 11, 0, tzinfo=timezone(timedelta(hours=1))),
        stored_at=datetime(2026, 12, 17, 10, 0, 1, 20311, tzinfo=timezone.utc),
        viewed_at=None,
    )
    answered = entry.model_dump(mode="json")
    assert answered["sent_at"] == "2026-12-17T10:00:00.000000Z"
    assert answered["stored_at"] == "2026-12-17T10:00:01.020311Z"
    assert answered["viewed_at"] is None
    dismissal = DismissalView(notification_id="r", dismissed_at=datetime(2026, 12, 17, 10, 2, tzinfo=timezone.utc))
    assert dismissal.model_dump(mode="json")["dismissed_at"] == "2026-12-17T10:02:00.000000Z"
