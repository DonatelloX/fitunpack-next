"""Registration of additional, authorized stage decoders.

A registered decoder handles one method of the native pipeline. It needs a
declared license, and for a keyed transformation the authorization under which
it may be used. Registration happens only in code: nothing is loaded from the
archive, the installer or the environment.
"""

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Callable

from .status import KEYED, Status, Transformation, names

AUTOMATIC = frozenset({
    Status.SYNTHETICALLY_VALIDATED, Status.REAL_SAMPLE_VALIDATED, Status.SUPPORTED,
})
_REGISTERED = {}
local_decoders = ContextVar("local_decoders", default=None)


@dataclass(frozen=True)
class StageBackend:
    backend_id: str
    method: str  # Exact method string, parameters included.
    format_version: str
    transformation: str
    license: str
    validation_status: str
    # decode(source, offset, length, target) writes the decoded stage to target.
    decode: Callable
    # Returns a reason when a dependency is missing, otherwise None.
    missing: Callable = lambda: None
    authorization: str = ""
    declared_program: str = ""


def validate(backend):
    """Check that the decoder can be added without replacing a built-in."""
    from .compatibility import CODECS

    codec = CODECS.get(backend.method.split(":", 1)[0])
    if codec and "native" in codec.supported_backends or backend.method in _REGISTERED:
        raise ValueError(f"{backend.method} already has a decoder")
    if not backend.license:
        raise ValueError(f"{backend.backend_id}: a license is required")
    if backend.transformation not in names(Transformation):
        raise ValueError(f"{backend.backend_id}: unknown transformation class")
    if codec and codec.transformation in KEYED and backend.transformation not in KEYED:
        raise ValueError(f"{backend.method} is registered as {codec.transformation}")
    if backend.transformation == Transformation.PROTECTED:
        raise ValueError(f"{backend.backend_id}: protected transformations are out of scope")
    if backend.transformation in KEYED and not backend.authorization:
        raise ValueError(f"{backend.backend_id}: a keyed transformation requires an authorization")
    if backend.validation_status not in names(Status):
        raise ValueError(f"{backend.backend_id}: unknown validation status")


def register(backend):
    """Add a decoder for library callers."""
    validate(backend)
    _REGISTERED[backend.method] = backend


def unregister(method):
    _REGISTERED.pop(method, None)


def find(method):
    return _REGISTERED.get(method) or (local_decoders.get() or {}).get(method)


def assess(backend):
    """Return the planner state and a description."""
    missing = backend.missing()
    if missing:
        return Status.MISSING_DEPENDENCY, missing
    if backend.validation_status == Status.DECODER_VALIDATION_PENDING and backend.declared_program:
        return backend.validation_status, f"{backend.backend_id}: payload checked during extraction"
    if backend.validation_status not in AUTOMATIC:
        return backend.validation_status, f"{backend.backend_id} is not validated"
    return Status.SUPPORTED, f"{backend.backend_id} ({backend.license})"
