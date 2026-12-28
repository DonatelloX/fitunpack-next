"""Create, read, verify and extract PFS0 containers.

Payloads are opaque bytes: nothing is decrypted, interpreted or modified.
The package uses only the standard library.
"""

from .writer import CreateResult, create, preflight, required_space
from .errors import (
    Cancelled, FormatError, ManifestError, Pfs0Error, ResourceError, SourceError, StateError,
    UsageError, VerificationError,
)
from .extraction import ExtractResult, extract
from .lifecycle import Control
from .manifest import Manifest, ManifestFile, dump_manifest, load_manifest, parse_manifest
from .plan import Plan, SourceFile, plan_create
from .reader import Container, Entry
from .verification import VerifyResult, verify

__version__ = "0.1.0"
__all__ = [
    "Cancelled", "Container", "Control", "CreateResult", "Entry", "ExtractResult", "FormatError",
    "Manifest", "ManifestError", "ManifestFile", "Pfs0Error", "Plan", "ResourceError",
    "SourceError", "SourceFile", "StateError", "UsageError", "VerificationError", "VerifyResult",
    "create", "dump_manifest", "extract", "load_manifest", "parse_manifest", "plan_create",
    "preflight", "required_space", "verify",
]
