"""States and classes shared by the codec registry, the variants and the planner."""


class Status:
    """Evidence behind a codec variant, or the state of a method for one backend."""

    # Evidence, weakest first. A level never implies the ones after it.
    UNKNOWN = UNKNOWN_FORMAT = "UNKNOWN_FORMAT"  # neither the name nor the payload points to a known format
    UNKNOWN_ALIAS = "UNKNOWN_ALIAS"  # the name resembles a family, but no decoder takes it
    KNOWN_FAMILY_UNVALIDATED = "KNOWN_FAMILY_UNVALIDATED"  # a decoder takes the name; payload not read
    RECOGNIZED = "RECOGNIZED"  # known family, stream profile not established
    FRAMING_VALIDATED = "FRAMING_VALIDATED"  # the container parses; records were not decoded
    PARTIALLY_IMPLEMENTED = "PARTIALLY_IMPLEMENTED"  # some record kinds have no decoder
    DECODER_UNAVAILABLE = "DECODER_UNAVAILABLE"  # the backend has no decoder for this method
    FIXTURE_UNAVAILABLE = "FIXTURE_UNAVAILABLE"  # a decoder exists without independent evidence
    SYNTHETICALLY_VALIDATED = "SYNTHETICALLY_VALIDATED"
    REAL_SAMPLE_VALIDATED = "REAL_SAMPLE_VALIDATED"
    SUPPORTED = "SUPPORTED"
    UNSUPPORTED = "UNSUPPORTED"
    # Results of the planner for one backend and installation.
    DECODER_VALIDATION_PENDING = "DECODER_VALIDATION_PENDING"
    SUPPORTED_WITH_PROFILE = "SUPPORTED_WITH_PROFILE"
    FRAMING_UNSUPPORTED = "FRAMING_UNSUPPORTED"  # known container that the backend cannot parse
    UNSUPPORTED_VERSION = "UNSUPPORTED_VERSION"  # known format, in a version without a decoder
    UNSUPPORTED_SUBCODEC = "UNSUPPORTED_SUBCODEC"  # some records of the payload have no decoder
    EXPERIMENTAL = "EXPERIMENTAL"  # the payload was read and decoders exist; not proven on real archives
    MISSING_DEPENDENCY = "MISSING_DEPENDENCY"  # a decoder exists but is not installed here


class Transformation:
    """What a method does to the data. Being keyed is not evidence of protection."""

    COMPRESSION = "COMPRESSION"
    LOSSLESS = "LOSSLESS_TRANSFORMATION"
    PARAMETERIZED = "PARAMETERIZED_TRANSFORMATION"
    CRYPTOGRAPHIC = "CRYPTOGRAPHIC_TRANSFORMATION"
    # Only when the protective purpose is documented.
    PROTECTED = "PROTECTED_TRANSFORMATION"
    UNKNOWN = "UNKNOWN_TRANSFORMATION"


KEYED = frozenset({Transformation.CRYPTOGRAPHIC, Transformation.PROTECTED})


def names(kind):
    return {value for name, value in vars(kind).items() if not name.startswith("_")}
