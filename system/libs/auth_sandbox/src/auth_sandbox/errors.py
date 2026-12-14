"""The auth sandbox library's exceptions."""


class AuthSandboxError(Exception):
    """Base of everything this library raises."""


class MissingMaterialError(AuthSandboxError, FileNotFoundError):
    """A material the sign-in needs is missing or unusable: a file the service writes before it starts one (the
    session's key or settings), or the ``latchkey`` binary itself."""


class LatchkeyCommandError(AuthSandboxError, RuntimeError):
    """A ``latchkey`` invocation failed; the message carries what it printed, never a key."""


class SessionError(AuthSandboxError, ValueError):
    """The session a caller sent, or the settings the service kept from it, is not what the sign-in expects."""


class SignInRequestError(AuthSandboxError, ValueError):
    """The body that starts a sign-in is not the object the service expects."""


class RequestBodyError(AuthSandboxError, ValueError):
    """A request's body is not one its route takes; the message names why and never the body."""


class RegistrationRefusedError(AuthSandboxError, ValueError):
    """A service the workspace's machine says it registered is not one a registration could have made."""


class BrowserWindowError(AuthSandboxError, RuntimeError):
    """The sign-in browser's window could not be looked for or reached on the display."""


class ClaimFileError(AuthSandboxError, ValueError):
    """The connector's claim file is not the JSON object the claim watcher expects."""


class ServiceConfigurationError(AuthSandboxError, ValueError):
    """The sandbox's service was started without a setting it needs, or with one of another shape."""


class ServeError(AuthSandboxError, RuntimeError):
    """The sandbox's service could not serve where it was told to."""


class ImageBuildError(AuthSandboxError, RuntimeError):
    """A step of the sandbox image build failed inside the build sandbox."""
