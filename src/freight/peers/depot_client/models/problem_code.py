from enum import StrEnum


class ProblemCode(StrEnum):
    INTERNAL = "internal"
    INVALID = "invalid"
    MISDIRECTED = "misdirected"
    NOT_FOUND = "not_found"
    REFUSED = "refused"
    TIMEOUT = "timeout"
    TOO_LARGE = "too_large"
    UNAVAILABLE = "unavailable"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"

    def __str__(self) -> str:
        return str(self.value)
