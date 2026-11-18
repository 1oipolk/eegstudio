"""Sidecar files of an NK recording: ``.PNT`` (start time, device), ``.LOG`` (event log) and ``.CMT`` (comments).

Parsers are ported from ``transferSoft/selected/survey_disk.py``. Privacy: nothing identifying (name, birth date, patient id, sex,
free comment) is returned or stored; only the start time, the device model, protocol names and an opaque hash key that groups
sessions of one patient (name + birth date, else patient id; NOT the old catalog's key, which cannot be reproduced) are kept.
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
from datetime import datetime
from pathlib import Path

from .nk import VALID_HEADERS
from .nk import _decode as _decode_header


def _decode(data: bytes) -> str:
    """Like nk._decode but GB18030 is tried BEFORE UTF-8: a GBK pair such as 0xC7 0xB0 (the character for 'front') is also valid UTF-8
    and would be misread as U+01F0. The recordings come from Chinese hospitals (the old converter config says gb18030)."""
    end = next((i for i in range(0, len(data) - 1, 2) if data[i] == 0 and data[i + 1] == 0), len(data))
    sig = data[:end]
    bom_le, bom_be = bytes([0xFF, 0xFE]), bytes([0xFE, 0xFF])
    if data.startswith((bom_le, bom_be)) or (len(sig) >= 4 and sig[1::2].count(0) >= max(2, (len(sig[1::2]) * 4) // 5)):
        return _decode_header(data)
    for enc in ("gb18030", "utf-8", "shift_jis", "latin1"):
        try:
            return data.decode(enc).rstrip(chr(0)).strip()
        except UnicodeDecodeError:
            continue
    return ""


def _raw(stream, offset: int, size: int) -> bytes:
    stream.seek(offset)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(f"file too short at offset {offset} (+{size})")
    return data


def _u8(s, o): return _raw(s, o, 1)[0]
def _u32(s, o): return struct.unpack("<I", _raw(s, o, 4))[0]


def _field(data: bytes, offset: int, size: int) -> str:
    return _decode(data[offset:offset + size]) if len(data) >= offset else ""


_PNT_SPECS = {
    "patient_id": (0x5FE, b"ID", 0x604, 12), "name": (0x628, b"Name", 0x62E, 22), "sex": (0x644, b"Sex", 0x64A, 8),
    "birth_date": (0x652, b"Date of Birth", 0x660, 12), "comment": (0xB32, b"Comment", 0xB3C, 162),
    "protocol": (0x11C2, b"ProtocolName", 0x11E2, 14), "protocol_comment": (0x127A, b"ProtocolComment", 0x129A, 14),
    "examination": (0x1332, b"Examination", 0x1352, 14),
}


def read_pnt(path: Path) -> dict:
    """Start time (ISO local), device model, protocol names and a pseudonymous patient key. No identifying fields."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"missing PNT file for {path.stem}")
    data = path.read_bytes()
    if _decode(data[:16]) not in VALID_HEADERS:
        raise ValueError("not a supported PNT header")
    start = _field(data, 0x40, 14)
    if not re.fullmatch(r"\d{14}", start):
        raise ValueError("invalid PNT start time")
    start_local = datetime.strptime(start, "%Y%m%d%H%M%S").isoformat()
    values, layout_ok = {}, True
    for key, (label_pos, label, value_pos, length) in _PNT_SPECS.items():
        if data[label_pos:label_pos + len(label)] != label:
            layout_ok = False
            break
        values[key] = _field(data, value_pos, length)
    identity = ""
    if layout_ok:  # same person under different original ids is merged by name + birth date; id is the fallback
        if values["name"].strip() and values["birth_date"].strip():
            identity = "nb\0" + values["name"].casefold() + "\0" + values["birth_date"].casefold()
        elif values["patient_id"].strip():
            identity = "id\0" + values["patient_id"].casefold()
    return dict(start_local=start_local, model=_field(data, 0x6F, 18),
                protocol=values.get("protocol", ""), protocol_comment=values.get("protocol_comment", ""),
                examination=values.get("examination", ""),
                patient_key=hashlib.sha256(identity.encode("utf8")).hexdigest()[:20] if identity else "", layout_recognised=layout_ok)


def _log_block(stream, block_index: int, version: str, *, strict: bool = False) -> list[bytes]:
    size = stream.seek(0, os.SEEK_END)
    invalid = block_index < 0 or 0x92 + block_index * 20 + 4 > size
    address = 0 if invalid else _u32(stream, 0x92 + block_index * 20)
    if not address or address + 20 > size:
        if strict:
            raise ValueError(f"LOG block {block_index}: invalid address")
        return []
    if _decode(_raw(stream, address + 1, 16)) != version:
        if strict:
            raise ValueError(f"LOG block {block_index}: version mismatch")
        return []
    count = _u8(stream, address + 18)
    if address + 20 + count * 45 > size:
        raise ValueError(f"LOG block {block_index} is truncated")
    return [_raw(stream, address + 20 + i * 45, 45) for i in range(count)]


def read_log(path: Path) -> list[dict]:
    """Event log: ``[{text, time_seconds}]``, seconds since the recording start."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"missing LOG file for {path.stem}")
    with path.open("rb") as stream:
        version = _decode(_raw(stream, 0, 16))
        if version not in VALID_HEADERS:
            raise ValueError("not a supported LOG header")
        n_blocks = _u8(stream, 0x91)
        if n_blocks > 43:
            raise ValueError(f"invalid LOG block count {n_blocks}")
        events = []
        for index in range(n_blocks):
            normal = _log_block(stream, index, version, strict=True)
            sub = _log_block(stream, index + 22, version) if n_blocks <= 21 else []
            if sub and len(sub) != len(normal):
                sub = []
            for i, raw in enumerate(normal):
                description = raw[:20]
                try:
                    h, m, s = (int(raw[a:b]) for a, b in ((20, 22), (22, 24), (24, 26)))
                except ValueError as exc:
                    raise ValueError("invalid LOG event time") from exc
                onset = h * 3600 + m * 60 + s
                if sub:
                    description += sub[i][:20]
                    frac = sub[i][24:30]
                    if frac.isdigit():
                        onset += int(frac) / 1_000_000
                text = _decode(description).strip()
                if text:
                    events.append({"text": text, "time_seconds": onset})
        return events


def read_cmt(path: Path) -> dict:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"missing CMT file for {path.stem}")
    data = path.read_bytes()
    if _decode(data[:16]) not in VALID_HEADERS:
        raise ValueError("not a supported CMT header")
    if len(data) < 0x429:
        raise ValueError("CMT file is truncated")
    payload = len(data) - 0x429
    if payload % 0x230:
        raise ValueError("CMT length is not a whole number of comment slots")
    comments, empty = [], []
    for slot in range(payload // 0x230):
        start = 0x429 + slot * 0x230
        text = _decode(data[start + 0x30:start + 0x30 + 384])
        if not text:
            empty.append(slot)
            continue
        m = re.search(rb"\d{20}", data[start:start + 0x30])
        raw_time = m.group().decode("ascii") if m else ""
        seconds = None
        if re.fullmatch(r"\d{20}", raw_time):
            h, mi, s = (int(raw_time[a:b]) for a, b in ((8, 10), (10, 12), (12, 14)))
            seconds = h * 3600 + mi * 60 + s
        comments.append({"text": text, "slot": slot, "time_raw": raw_time, "time_seconds": seconds})
    ambiguous = bool(empty and comments and min(empty) < max(c["slot"] for c in comments))
    return {"active_count": len(comments), "slot_count": payload // 0x230, "comments": comments, "active_slots_unambiguous": not ambiguous}
