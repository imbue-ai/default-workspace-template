class CaretakerError(Exception):
    """Base error for everything in the caretaker package."""


class CaretakerStateError(CaretakerError):
    """The Caretaker's state file cannot be read as one, or cannot be written."""


class UnknownRecordError(CaretakerError):
    """A command named a finding or a pass the state holds no record of."""


class QuietHoursError(CaretakerError):
    """Quiet hours cannot be changed: the hours are not a range of the day, or the workspace has no settings yet."""


class UpdateNotWantedError(CaretakerError):
    """An update was asked for in a workspace that neither updates itself nor has one scheduled."""
