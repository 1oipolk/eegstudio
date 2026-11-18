"""PNT / LOG / CMT parsers on synthetic files (no patient data)."""
import struct

import pytest

from eegstudio.ingest.nk_meta import _PNT_SPECS, read_cmt, read_log, read_pnt

VERSION = b"EEG-2100  V01.00"


def write_log(path, events, bad_time=False):
    buf = bytearray(0x400)
    buf[0:16] = VERSION
    buf[0x91] = 1
    addr = 0x200
    buf[0x92:0x96] = struct.pack("<I", addr)
    buf[addr + 1:addr + 17] = VERSION
    buf[addr + 18] = len(events)
    for i, (text, hms) in enumerate(events):
        o = addr + 20 + i * 45
        buf[o:o + 20] = text.encode("gb18030").ljust(20, b"\x00")
        buf[o + 20:o + 26] = (b"xxxxxx" if bad_time else hms.encode())
    path.write_bytes(bytes(buf))


def write_cmt(path, comments, empty_first=False):
    slots = ([None] if empty_first else []) + comments
    buf = bytearray(0x429 + 0x230 * len(slots))
    buf[0:16] = VERSION
    for i, c in enumerate(slots):
        if c is None:
            continue
        text, stamp = c
        o = 0x429 + i * 0x230
        buf[o + 8:o + 28] = stamp.encode()  # 20 digits; hour/min/sec at [8:14]
        buf[o + 0x30:o + 0x30 + len(text.encode("gb18030"))] = text.encode("gb18030")
    path.write_bytes(bytes(buf))


def write_pnt(path, *, name="Zhang San", birth="2000/01/01", pid="123", start="20251124105255", model="JE-921A", layout=True):
    buf = bytearray(0x1400)
    buf[0:16] = VERSION
    buf[0x40:0x40 + 14] = start.encode()
    buf[0x6F:0x6F + len(model)] = model.encode()
    if layout:
        values = dict(patient_id=pid, name=name, sex="Female", birth_date=birth, comment="private note", protocol="EEG",
                      protocol_comment="10-20", examination="EEG")
        for key, (label_pos, label, value_pos, length) in _PNT_SPECS.items():
            buf[label_pos:label_pos + len(label)] = label
            buf[value_pos:value_pos + len(values[key])] = values[key].encode()
    path.write_bytes(bytes(buf))


def test_log_events_times_and_chinese_text(tmp_path):
    p = tmp_path / "a.LOG"
    # 0xC7 0xB0 (the GBK character for 'front') is also a valid UTF-8 pair; it must still decode as GBK
    write_log(p, [("REC START", "000000"), ("Sezure--on", "010750"), ("RF1前", "023517")])
    ev = read_log(p)
    assert [e["text"] for e in ev] == ["REC START", "Sezure--on", "RF1前"]
    assert [e["time_seconds"] for e in ev] == [0, 4070, 2 * 3600 + 35 * 60 + 17]


def test_log_rejects_bad_header_missing_file_and_bad_time(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_log(tmp_path / "nope.LOG")
    bad = tmp_path / "b.LOG"
    bad.write_bytes(b"NOT AN NK FILE!!" + bytes(0x400))
    with pytest.raises(ValueError, match="not a supported"):
        read_log(bad)
    t = tmp_path / "t.LOG"
    write_log(t, [("x", "000001")], bad_time=True)
    with pytest.raises(ValueError, match="time"):
        read_log(t)


def test_cmt_comments_slots_and_ambiguity(tmp_path):
    p = tmp_path / "a.CMT"
    write_cmt(p, [("右上肢阵挛", "00000000" + "012345" + "000000"), ("咀嚼", "00000000" + "020000" + "000000")])
    c = read_cmt(p)
    assert c["active_count"] == 2 and c["slot_count"] == 2 and c["active_slots_unambiguous"]
    assert [x["text"] for x in c["comments"]] == ["右上肢阵挛", "咀嚼"]
    assert c["comments"][0]["time_seconds"] == 1 * 3600 + 23 * 60 + 45
    q = tmp_path / "b.CMT"
    write_cmt(q, [("x", "00000000" + "000100" + "000000")], empty_first=True)  # an empty slot before a used one
    assert read_cmt(q)["active_slots_unambiguous"] is False
    short = tmp_path / "c.CMT"
    short.write_bytes(VERSION + bytes(10))
    with pytest.raises(ValueError, match="truncated"):
        read_cmt(short)


def test_pnt_keeps_start_and_device_but_no_identity(tmp_path):
    p = tmp_path / "a.PNT"
    write_pnt(p)
    info = read_pnt(p)
    assert info["start_local"] == "2025-11-24T10:52:55" and info["model"] == "JE-921A" and info["protocol_comment"] == "10-20"
    flat = repr(info)
    for secret in ("Zhang", "2000/01/01", "private note", "123", "Female"):
        assert secret not in flat
    assert len(info["patient_key"]) == 20


def test_patient_key_merges_same_person_across_ids_and_separates_people(tmp_path):
    a, b, c = tmp_path / "a.PNT", tmp_path / "b.PNT", tmp_path / "c.PNT"
    write_pnt(a, pid="111")
    write_pnt(b, pid="222")  # same name + birth, different original id -> same person
    write_pnt(c, name="Li Si", pid="111")
    ka, kb, kc = (read_pnt(x)["patient_key"] for x in (a, b, c))
    assert ka == kb != kc
    d = tmp_path / "d.PNT"
    write_pnt(d, name="", birth="", pid="999")  # no name/birth: falls back to the patient id
    assert read_pnt(d)["patient_key"] not in ("", ka)
    e = tmp_path / "e.PNT"
    write_pnt(e, layout=False)  # unknown field layout: still gives start time, no key
    assert read_pnt(e)["patient_key"] == "" and read_pnt(e)["layout_recognised"] is False


def test_pnt_invalid_start_time(tmp_path):
    p = tmp_path / "a.PNT"
    write_pnt(p, start="notatimestamp!")
    with pytest.raises(ValueError, match="start time"):
        read_pnt(p)
