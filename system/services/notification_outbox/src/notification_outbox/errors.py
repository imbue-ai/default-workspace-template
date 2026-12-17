class NotificationOutboxError(Exception):
    """Base error for everything in the notification_outbox package."""


class OutboxStoreError(NotificationOutboxError, OSError):
    """An outbox file cannot be written or deleted."""


class InvalidOutboxRequestError(NotificationOutboxError, ValueError):
    """A request the service will never accept: an id that breaks the connector's id rule, or a field the service
    reads that is missing or malformed."""
