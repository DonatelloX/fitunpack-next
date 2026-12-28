"""Errors raised by the PFS0 library."""


class Pfs0Error(Exception):
    """Base of every error reported by this package."""


class UsageError(Pfs0Error):
    """The request itself is not valid."""


class FormatError(Pfs0Error):
    """A container breaks the PFS0 structure."""


class SourceError(Pfs0Error):
    """A source file cannot be packed, or changed while it was read."""


class ManifestError(Pfs0Error):
    """A manifest is malformed."""


class VerificationError(Pfs0Error):
    """Data does not match its recorded size or hash."""


class ResourceError(Pfs0Error):
    """Disk space, file size or memory limits do not allow the operation."""


class StateError(Pfs0Error):
    """Existing output, partial data or a lock prevents the operation."""


class Cancelled(Pfs0Error):
    """The caller asked to stop. Partial data can be resumed."""
