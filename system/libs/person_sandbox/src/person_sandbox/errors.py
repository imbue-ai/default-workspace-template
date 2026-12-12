"""Every error the person sandbox raises, under one base so an app can catch them together."""


class PersonSandboxError(Exception):
    """Base error for everything in the person_sandbox library."""


class IdentityError(PersonSandboxError, ValueError):
    """The identity header is present but names nobody this app can file data under. Answer 400 or 403."""


class VisitingAgentError(IdentityError):
    """The request comes from a visiting agent (a grant, no account) and the app did not opt in to agents."""


class NotOwnerError(PersonSandboxError, PermissionError):
    """An owner-only action was asked for by someone other than the workspace's owner. Answer 403."""


class InvalidNameError(PersonSandboxError, ValueError):
    """A person key, document name or app label is not a safe single path component."""


class SealError(PersonSandboxError, ValueError):
    """Sealed data could not be opened: wrong key, wrong person, wrong app, unknown format, or damaged."""


class MasterKeyError(PersonSandboxError):
    """The app's master key file exists but is not a usable key."""
