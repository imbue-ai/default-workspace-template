class AppErrorScanError(Exception):
    """Base class for the survey's errors."""


class SurveyPartError(AppErrorScanError):
    """One part of the survey could not run; the message says why."""
