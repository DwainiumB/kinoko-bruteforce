"""Ghost files (.rkg) and the few game constants the search needs.

An input frame is a tuple (buttons, trick, stickX, stickY). Buttons: 1 = accelerate, 2 = brake, 4 = item,
8 = hop/drift. Sticks are -1..1 in steps of 1/7. Frame 0 is the first frame of the intro, so every race has
COUNTDOWN_START_FRAME frames in which inputs do nothing, and control starts at GO_FRAME.
"""

from functools import lru_cache
import os
import struct

import numpy as np

COUNTDOWN_START_FRAME = 172  # RaceManager.cc STAGE_INTRO_DURATION -- charging can't start before this
GO_FRAME = 411               # the same on every course (172 intro + 240 countdown, RaceManager.hh)
_START_BOOST_ENTRIES = [(0.85, 0), (0.88, 10), (0.905, 20), (0.925, 30), (0.94, 45), (0.95, 70)]
_START_BOOST_DELTA_ONE = 0.02
_START_BOOST_DELTA_TWO = 0.002
_START_BOOST_FALLOFF = 0.96


def start_boost_charge(hold_start_frame: float) -> float:
    """The charge value at GO_FRAME if accelerate is held continuously from hold_start_frame
    onward (and not before). Frames before COUNTDOWN_START_FRAME are a no-op either way, since the
    engine doesn't charge until Countdown begins."""
    charge = 0.0
    for frame in range(COUNTDOWN_START_FRAME, GO_FRAME):
        if frame >= hold_start_frame:
            charge += _START_BOOST_DELTA_ONE - (_START_BOOST_DELTA_ONE - _START_BOOST_DELTA_TWO) * charge
        else:
            charge *= _START_BOOST_FALLOFF
        charge = max(0.0, min(1.0, charge))
    return charge


def start_boost_tier(charge: float):
    """Returns (boost_frames, burned_out). boost_frames is 0 if the charge was too low to earn
    anything at all."""
    if charge > _START_BOOST_ENTRIES[-1][0]:
        return 0, True
    prev = 0.0
    for threshold, frames in _START_BOOST_ENTRIES:
        if prev < charge <= threshold:
            return frames, False
        prev = threshold
    return 0, False


@lru_cache(maxsize=1)
def find_best_start_boost_frame():
    """Scans every possible hold-start frame and returns (frame, charge, boost_frames) for the one
    giving the longest boost without burning out."""
    best = (COUNTDOWN_START_FRAME, 0.0, 0)
    for frame in range(COUNTDOWN_START_FRAME, GO_FRAME + 1):
        charge = start_boost_charge(frame)
        boost_frames, burned_out = start_boost_tier(charge)
        if not burned_out and boost_frames > best[2]:
            best = (frame, charge, boost_frames)
    return best


# The game itself sets the hop/drift input, and only while accelerate and brake (B or R) are both held. Any other
# mix cannot come from a controller, is banned in TASes, and is what players call an illegal input:
# https://wiki.mkwtas.com/wiki/Drift_button#Illegal_inputs
def legal(raw):
    """Clear hop/drift wherever accelerate and brake are not both held. raw[..., 0] holds the buttons. Returns raw."""
    buttons = raw[..., 0]
    bad = (buttons & 8 > 0) & (buttons & 3 != 3)
    if bad.any():
        buttons[bad] &= ~8
    return raw


class IllegalInputs(ValueError):
    """The ghost could not have been driven with a controller."""


def _legal_buttons(buttons: int) -> int:
    return buttons & 0xF if buttons & 3 == 3 else buttons & 7


def illegal_frames(frames):
    """Frames, numbered like in the web viewer (GO is 413), where a ghost has inputs no controller can make."""
    return [i + 2 for i, (buttons, trick, x, y) in enumerate(frames)
            if (buttons & 8 and buttons & 3 != 3) or trick > 4 or abs(x) > 1 or abs(y) > 1]


def _stick_raw(x: float) -> int:
    """Stick value -1..1 -> the 0..14 the file stores."""
    return max(0, min(14, round(x * 7 + 7)))


# The .rkg format: https://wiki.tockdom.com/wiki/RKG_(File_Format)

RKG_HEADER_SIZE = 0x88
RKG_INPUT_SECTION_SIZE = 0x2774
RKG_TOTAL_SIZE = 0x2800


def _crc16_xmodem(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def _rle_encode(values, max_duration: int):
    tuples = []
    i, n = 0, len(values)
    while i < n:
        v = values[i]
        j = i + 1
        while j < n and values[j] == v and (j - i) < max_duration:
            j += 1
        tuples.append((v, j - i))
        i = j
    return tuples


def encode_rkg(course: int, character: int, vehicle: int, frames, finish_time_ms: int,
        lap_count: int = 3) -> bytes:
    """frames: one (buttons, trick, stickX, stickY) per engine frame, frame 0 = the start of the intro.

    A ghost's recorded inputs start at the countdown, not at frame 0 (Kinoko only starts reading them in
    RaceManager::calc() -> KPadDirector::startGhostProxies()), so the first COUNTDOWN_START_FRAME frames are left
    out of the file. Lap splits and Mii data are written as zero.
    """
    frames = list(frames)[COUNTDOWN_START_FRAME:]

    face_values = [_legal_buttons(buttons) for buttons, _trick, _x, _y in frames]
    dir_values = [(_stick_raw(x) << 4) | _stick_raw(y) for _buttons, _trick, x, y in frames]
    trick_values = [trick & 0xF for _buttons, trick, _x, _y in frames]

    face_tuples = _rle_encode(face_values, 255)
    dir_tuples = _rle_encode(dir_values, 255)
    trick_tuples = _rle_encode(trick_values, 4095)

    input_body = bytearray()
    input_body += struct.pack(">HHH", len(face_tuples), len(dir_tuples), len(trick_tuples))
    input_body += b"\x00\x00"  # matches readGhostBuffer's stream.skip(2)
    for value, duration in face_tuples:
        input_body += struct.pack(">BB", value, duration)
    for value, duration in dir_tuples:
        input_body += struct.pack(">BB", value, duration)
    for trick_type, duration in trick_tuples:
        high = ((trick_type & 0xF) << 4) | ((duration >> 8) & 0xF)
        low = duration & 0xFF
        input_body += struct.pack(">BB", high, low)

    used_input_bytes = len(input_body)
    if used_input_bytes > RKG_INPUT_SECTION_SIZE:
        raise ValueError(
                f"encoded input ({used_input_bytes} bytes) exceeds the RKG input section "
                f"({RKG_INPUT_SECTION_SIZE} bytes) -- fewer control points or a shorter run "
                "needed")
    input_body += b"\x00" * (RKG_INPUT_SECTION_SIZE - used_input_bytes)

    min_, rem = divmod(max(finish_time_ms, 0), 60000)
    sec, mil = divmod(rem, 1000)

    word1 = ((min_ & 0x7F) << 25) | ((sec & 0x7F) << 18) | ((mil & 0x3FF) << 8) | ((course & 0x3F) << 2)
    # year=1/month=1/day=1 (relative to 2000): an arbitrary but valid date, RawGhostFile::isValid
    # only rejects year>=100/day>=32/month>12, it doesn't check these against anything real.
    word2 = ((vehicle & 0x3F) << 26) | ((character & 0x3F) << 20) | (1 << 13) | (1 << 9) | (1 << 4)
    # ghost type 0, manual drift (matches OnInit's player.driftIsAuto=false), inputSize is only
    # consulted when decompressing -- we write uncompressed data, so this is documentation only.
    word3 = (used_input_bytes & 0xFFFF)

    header = bytearray(RKG_HEADER_SIZE)
    header[0:4] = b"RKGD"
    header[4:8] = struct.pack(">I", word1)
    header[8:12] = struct.pack(">I", word2)
    header[12:16] = struct.pack(">I", word3)
    header[16] = lap_count
    # 0x11-0x1F: 5 lap splits, 3 bytes each -- not read back by Kinoko for physics, left zero.
    header[0x34] = 0xFF  # country: sharing disabled
    header[0x35] = 0xFF  # status: sharing disabled
    header[0x36:0x38] = b"\xFF\xFF"  # location: sharing disabled
    # 0x38-0x3B unknown, 0x3C-0x85 Mii data: left zero.
    crc = _crc16_xmodem(bytes(header[0x3C:0x86]))
    header[0x86:0x88] = struct.pack(">H", crc)

    ghost = bytes(header) + bytes(input_body)
    ghost += b"\x00" * (RKG_TOTAL_SIZE - len(ghost))
    return ghost


def _rle_decode_frames(data: bytes, count: int, trick: bool = False):
    """Inverse of _rle_encode's packing. Expands `count` (value, duration) tuples, each 2 bytes,
    into a flat per-frame list of raw values (see KPadGhostButtonsStream::readFrame)."""
    values = []
    for i in range(count):
        high, low = data[2 * i], data[2 * i + 1]
        if trick:
            value = high >> 4
            duration = ((high & 0xF) << 8) | low
        else:
            value = high
            duration = low
        values.extend([value] * duration)
    return values


def _yaz_decompress(data: bytes) -> bytes:
    """Standard Nintendo Yaz0-family LZ77 decompressor -- also handles the "Yaz1" magic real RKG
    ghost files use for their compressed input section (identical algorithm, just a different magic
    word; confirmed by decompressing a real compressed community ghost and getting a byte stream
    that parses cleanly as the same face/dir/trick RLE-count header _rle_decode_frames expects).
    Header: magic(4) + decompressed size(4, big-endian) + reserved(8), then the LZ-coded payload."""
    if data[:4] not in (b"Yaz0", b"Yaz1"):
        raise ValueError(f"not a Yaz0/Yaz1 buffer (magic: {data[:4]!r})")
    size = struct.unpack_from(">I", data, 4)[0]
    src, dst = 16, bytearray()
    while len(dst) < size:
        flags = data[src]
        src += 1
        for bit in range(8):
            if len(dst) >= size:
                break
            if flags & (0x80 >> bit):
                dst.append(data[src])
                src += 1
                continue
            b1, b2 = data[src], data[src + 1]
            src += 2
            dist = ((b1 & 0xF) << 8 | b2) + 1
            n = b1 >> 4
            if n == 0:
                n = data[src] + 0x12
                src += 1
            else:
                n += 2
            start = len(dst) - dist
            if dist >= n:
                dst += dst[start:start + n]
            else:
                for i in range(n):
                    dst.append(dst[start + i])
    return bytes(dst)


def decode_rkg(path: str):
    """Read an .rkg file, compressed or not. Returns (course, character, vehicle, frames).

    frames is a list of (buttons, trick, stickX, stickY), one per engine frame with frame 0 = the start of the
    intro: the file's own first input is engine frame COUNTDOWN_START_FRAME, and the frames before it are neutral.
    """
    with open(path, "rb") as f:
        return decode_rkg_bytes(f.read(),path)


def decode_rkg_bytes(data, path='<memory>'):
    """Decode the same immutable bytes used as the replay cache key."""
    if data[0:4] != b"RKGD":
        raise ValueError(f"{path} is not an RKG file (missing RKGD magic)")

    word1 = struct.unpack(">I", data[4:8])[0]
    course = (word1 >> 2) & 0x3F

    word2 = struct.unpack(">I", data[8:12])[0]
    vehicle = word2 >> 26
    character = (word2 >> 20) & 0x3F

    if (data[0xC] >> 3) & 1:
        blob_len = struct.unpack_from(">I", data, RKG_HEADER_SIZE)[0]
        blob_start = RKG_HEADER_SIZE + 4
        body = _yaz_decompress(data[blob_start:blob_start + blob_len])
        off = 0
    else:
        body = data
        off = RKG_HEADER_SIZE

    face_count, dir_count, trick_count = struct.unpack(">HHH", body[off:off + 6])
    off += 8  # 3 counts + 2 bytes skipped (matches readGhostBuffer)

    face_values = _rle_decode_frames(body[off:], face_count)
    off += face_count * 2
    dir_values = _rle_decode_frames(body[off:], dir_count)
    off += dir_count * 2
    trick_values = _rle_decode_frames(body[off:], trick_count, trick=True)

    n = max(len(face_values), len(dir_values), len(trick_values))
    frames = [(0, 0, 0.0, 0.0)] * COUNTDOWN_START_FRAME  # Intro: ghost stream isn't read yet
    for i in range(n):
        buttons = face_values[i] if i < len(face_values) else 0
        dir_byte = dir_values[i] if i < len(dir_values) else 0x77  # neutral (raw 7,7)
        trick = trick_values[i] if i < len(trick_values) else 0
        stick_x = ((dir_byte >> 4) - 7) / 7.0
        stick_y = ((dir_byte & 0xF) - 7) / 7.0
        frames.append((buttons, trick, stick_x, stick_y))

    bad = illegal_frames(frames)
    if bad:
        raise IllegalInputs(f"This ghost has illegal inputs on {len(bad)} frame{'s' if len(bad) > 1 else ''} (first on frame {bad[0]}): "
                            "inputs no controller can make, such as a drift without A and B held. It cannot be used.")
    return course, character, vehicle, frames


def read_time(v24):
    """The game's 7-7-10 bit time (minutes, seconds, milliseconds) -> milliseconds."""
    return (v24 >> 17) * 60000 + ((v24 >> 10) & 0x7F) * 1000 + (v24 & 0x3FF)


def parse_rkg(data):
    """Header of an .rkg file (GhostFile::read in Kinoko)."""
    if data[:4] != b"RKGD":
        raise ValueError("not a ghost file (missing RKGD)")
    w1, w2, w3 = struct.unpack_from(">III", data, 4)
    laps = data[0x10]
    lap_times = [read_time(int.from_bytes(data[0x11 + 3 * i:0x14 + 3 * i], "big")) for i in range(min(laps, 5))]
    return {
        "course": (w1 >> 2) & 0x3F,
        "timeMs": read_time(w1 >> 8),
        "vehicle": w2 >> 26,
        "character": (w2 >> 20) & 0x3F,
        "driftAuto": bool((w3 >> 17) & 1),
        "compressed": bool((data[0x0C] >> 3) & 1),
        "laps": laps,
        "lapTimesMs": lap_times,
    }


def load_ghosts(folder, count, offset=0):
    """The first `count` ghosts of a folder by file name (so name them fastest first)."""
    files = sorted(f for f in os.listdir(folder) if f.lower().endswith(".rkg"))[offset:offset + count]
    ghosts = []
    for f in files:
        path = os.path.join(folder, f)
        header = parse_rkg(open(path, "rb").read())
        ghosts.append(dict(name=f, frames=decode_rkg(path)[3], time_ms=header["timeMs"], path=path))
    return ghosts


def snap(v):
    """A stick value rounded to the nearest of the 15 positions the game has."""
    return round(float(v) * 7) / 7


def real_input_end(frames, gap=10, stray=10):
    """Frame count up to the end of an unfinished ghost's real inputs: the first run of >= `gap` empty frames after
    GO that is followed by fewer than `stray` non-empty frames (a work in progress is often cut with a few stray
    presses after its real end)."""
    empty = [f == (0, 0, 0.0, 0.0) for f in frames]
    i = GO_FRAME
    while i < len(frames):
        if empty[i]:
            j = i
            while j < len(frames) and empty[j]:
                j += 1
            if j - i >= gap and sum(1 for k in range(j, len(frames)) if not empty[k]) < stray:
                return i
            i = j
        else:
            i += 1
    return max(k for k, e in enumerate(empty) if not e) + 1


def load_policy(path):
    """A driving policy file (.npz) as the arrays the workers need. See docs/HOW_IT_WORKS.md."""
    d = np.load(path)
    return {k: np.asarray(d[k]) for k in ("mean", "std", "stick_x_vals", "stick_y_vals", "trick_vals", "bit_ids",
                                          "W0", "b0", "W1", "b1", "W2", "b2")}
