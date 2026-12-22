"""Base-36, PACK10, CRC-16, GSM-7 length and HMAC tag."""
import binascii
import hashlib
import hmac
import math

from .taxonomy import TAXONOMY

_DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSM7_BASIC = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?"
    "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_GSM7_EXTENSION = frozenset("^{}\\[~]|€")
_LAT_MAX = 180 * 100_000
_LON_MAX = 360 * 100_000


def base36_encode(value: int, width: int = 1) -> str:
    if value < 0:
        raise ValueError("base36 values cannot be negative")
    out = ""
    while value:
        value, digit = divmod(value, 36)
        out = _DIGITS[digit] + out
    return out.rjust(width, "0")


def base36_decode(token: str) -> int:
    """Strict: uppercase only. int(x, 36) alone also accepts spaces, signs and underscores."""
    if not token or any(ch not in _DIGITS for ch in token):
        raise ValueError(f"not base36: {token!r}")
    return int(token, 36)


def crc16(text: str) -> str:
    """CRC-16/CCITT-FALSE as 4 uppercase hex characters."""
    return f"{binascii.crc_hqx(text.encode('utf-8'), 0xFFFF):04X}"


def gsm7_septets(text: str) -> int:
    """Septets needed to send `text`. Raises ValueError if it does not fit GSM-7."""
    total = 0
    for ch in text:
        if ch in _GSM7_BASIC:
            total += 1
        elif ch in _GSM7_EXTENSION:
            total += 2
        else:
            raise ValueError(f"not a GSM-7 character: {ch!r}")
    return total


def hmac_tag(body: str, key: str) -> str:
    """6-character truncated HMAC-SHA256 of the frame before the HMAC field."""
    digest = hmac.new(key.encode("utf-8"), body.encode("utf-8"), hashlib.sha256).digest()
    return base36_encode(int.from_bytes(digest[:7], "big") % 36**6, 6)


def pack10_encode(lat: float, lon: float, accuracy: str = "") -> str:
    """`accuracy` is an optional accuracy_m_buckets code, e.g. "3" for 10 m."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"coordinates out of range: {lat}, {lon}")
    if accuracy and accuracy not in TAXONOMY["accuracy_m_buckets"]:
        raise ValueError(f"unknown accuracy bucket: {accuracy!r}")
    # floor(x + 0.5) matches Kotlin's roundToInt; Python's round() does not on ties.
    lat_offset = math.floor((lat + 90) * 100_000 + 0.5)
    lon_offset = math.floor((lon + 180) * 100_000 + 0.5)
    return base36_encode(lat_offset, 5) + base36_encode(lon_offset, 5) + accuracy


def pack10_decode(token: str) -> tuple[float, float, int | None]:
    """Returns (lat, lon, accuracy_m). accuracy_m is None when it was not sent."""
    if len(token) not in (10, 11):
        raise ValueError("PACK10 needs 10 or 11 characters")
    lat_offset, lon_offset = base36_decode(token[:5]), base36_decode(token[5:10])
    if lat_offset > _LAT_MAX or lon_offset > _LON_MAX:
        raise ValueError("PACK10 coordinates out of range")
    accuracy = None
    if len(token) == 11:
        buckets = TAXONOMY["accuracy_m_buckets"]
        if token[10] not in buckets:
            raise ValueError("unknown accuracy bucket")
        accuracy = buckets[token[10]]
    return round(lat_offset / 100_000 - 90, 5), round(lon_offset / 100_000 - 180, 5), accuracy
