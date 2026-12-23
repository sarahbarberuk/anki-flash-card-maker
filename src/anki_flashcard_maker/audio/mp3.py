"""Whether some bytes are an MP3 file, by following its frames from start to end (D46)."""

from __future__ import annotations

_KBITS_V1 = (32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_KBITS_V2 = (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_HERTZ = (44100, 48000, 32000)
# The header's version bits → what the MPEG-1 sample rates are divided by; 1 is reserved.
_RATE_DIVISOR = {3: 1, 2: 2, 0: 4}


def _frame_size(header: bytes) -> int | None:
    """The length in bytes of the layer III frame this header starts, or None if it is not one."""
    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return None
    version, layer = header[1] >> 3 & 3, header[1] >> 1 & 3
    bitrate, rate, padding = header[2] >> 4, header[2] >> 2 & 3, header[2] >> 1 & 1
    if version not in _RATE_DIVISOR or layer != 1 or not 1 <= bitrate <= 14 or rate == 3:
        return None
    kbits = (_KBITS_V1 if version == 3 else _KBITS_V2)[bitrate - 1]
    hertz = _HERTZ[rate] // _RATE_DIVISOR[version]
    return (144 if version == 3 else 72) * kbits * 1000 // hertz + padding


def is_mp3(data: bytes) -> bool:
    """At least two whole frames, with nothing else but an ID3 tag before or after them."""
    pos = 0
    if data.startswith(b"ID3") and len(data) >= 10:
        a, b, c, d = data[6:10]
        pos = 10 + (a << 21 | b << 14 | c << 7 | d)
    frames = 0
    while pos < len(data) and not (len(data) - pos == 128 and data.startswith(b"TAG", pos)):
        size = _frame_size(data[pos : pos + 4])
        if size is None or pos + size > len(data):
            return False
        pos += size
        frames += 1
    return frames >= 2
