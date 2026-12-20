"""Indian phone numbers: normalise to E.164 (Kipps matches contacts on the exact string) and mask for logs."""

import re

_NON_DIGITS = re.compile(r"\D")
_COUNTRY_CODE = "91"
_LOCAL_LENGTH = 10
_MOBILE_FIRST_DIGITS = "6789"
_VISIBLE_TAIL = 4


class InvalidPhoneError(ValueError):
    """The input is not a valid Indian mobile number."""


def normalise_in(raw: str) -> str:
    """Return the number as +91XXXXXXXXXX, or raise InvalidPhoneError."""
    text = (raw or "").strip()
    digits = _NON_DIGITS.sub("", text)
    if text.startswith("+") and not digits.startswith(_COUNTRY_CODE):
        raise InvalidPhoneError("only Indian (+91) numbers are supported")
    if len(digits) == _LOCAL_LENGTH + 2 and digits.startswith(_COUNTRY_CODE):
        digits = digits[2:]
    elif len(digits) == _LOCAL_LENGTH + 1 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) != _LOCAL_LENGTH or digits[0] not in _MOBILE_FIRST_DIGITS:
        raise InvalidPhoneError("not a 10-digit Indian mobile number")
    return f"+{_COUNTRY_CODE}{digits}"


def mask(e164: str) -> str:
    """+919876544459 -> +91******4459. Never log a full number."""
    if len(e164) <= 3 + _VISIBLE_TAIL:
        return "*" * len(e164)
    hidden = len(e164) - 3 - _VISIBLE_TAIL
    return f"{e164[:3]}{'*' * hidden}{e164[-_VISIBLE_TAIL:]}"
