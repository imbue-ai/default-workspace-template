class AppManifestError(Exception):
    """Base error for everything in the app_manifest library."""


class InvalidManifestValueError(AppManifestError, ValueError):
    """A manifest or registry value does not satisfy its rule."""


class PageTemplateFieldError(AppManifestError, ValueError):
    """A message cannot fill a page template: a field it names is missing, not a string, or leaves no rooted path."""


class PolicySourceError(AppManifestError, ValueError):
    """A URL cannot name a Content-Security-Policy source: it has no scheme or host to take an origin from."""


class ManifestLoadError(AppManifestError):
    """An app.toml file cannot be read, parsed, or validated."""


class RegistryReadError(AppManifestError):
    """The registry file cannot be read or parsed at all (a bad row is skipped instead)."""


class ScopeComputationError(AppManifestError):
    """A creation's footprint cannot be computed: a git command failed, a config it reads is
    unparseable, the branch did not fork from the lead ref it is judged against, or a pass scope
    file cannot be read back."""


class SuiteSelectionError(AppManifestError):
    """The suite selection cannot be computed: a file it reads cannot be read or parsed, a
    guard it lists is not tracked by git, a diff selection would miss the working tree's
    uncommitted changes, or a pass scope file has no fork point or no longer describes HEAD."""


class CriticalReachError(AppManifestError):
    """Which critical apps a change reaches cannot be told: a manifest that might be critical does
    not load, or a program file or command that runs a critical app cannot be read."""


class AppRegistrationError(AppManifestError):
    """The registration script could not upsert the app's row: it is missing, failed, or did not finish."""


class RecordLoadError(AppManifestError, ValueError):
    """An app record that cannot be read: it is not TOML, or not the record's shape."""


class AppRecordNotFoundError(AppManifestError, KeyError):
    """No app record answers to the given name."""

    def __str__(self) -> str:
        # A KeyError's own text is the repr of its argument, which would put the message in quotes.
        return str(self.args[0]) if self.args else ""


class FrontendPreparationError(AppManifestError):
    """The npm workspace could not be installed or built: npm or git failed, or a package manifest cannot be read."""
