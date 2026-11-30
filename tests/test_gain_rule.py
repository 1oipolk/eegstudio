"""The uV-per-count rule of Nihon Kohden EEG-1200A files (M0 of the sEEG branch): the gain word at header offset 0x1820 decides it,
the sensitivity code does not. Synthetic files only (no patient data); the real-file evidence is in PLAN_SEEG.md section 0."""
import json
import struct

import numpy as np
import pytest

from eegstudio.ingest import extract as ex
from eegstudio.ingest.gain_fix import fix_gain
from eegstudio.ingest.nk import GAIN_FROM_WORD, GAIN_RULE_VERSION, NkRecording, read_header
from eegstudio.ingest.plan import confirm_all_defaults, survey
from eegstudio.ingest.scalp_record import ScalpRecord
from nkfile import SEEG_SCALP_LAYOUT
from test_nk import write_nk
from test_nk_meta import write_cmt, write_log, write_pnt


def write_1200a(folder, stem, names, gain_word, *, fs=200, samples=1500, seed=5, code=0x0510):
    """<stem>.EEG in the EEG-1200A layout (extended block holds rate, channel count and electrode numbers) + .21E/.PNT/.LOG/.CMT sidecars."""
    folder.mkdir(parents=True, exist_ok=True)
    n = len(names)
    rng = np.random.default_rng(seed)
    words = rng.integers(0, 65536, size=(samples, n + 1), dtype=np.uint16)
    ca, da, ext, block2, block3 = 0x1900, 0x1A00, 0x1C00, 0x2000, 0x2400
    start = block3 + 72 + n * 10
    buf = bytearray(start)
    buf[0:16] = b"EEG-1200A V01.00"
    buf[0x91] = 1
    buf[0x92:0x96] = struct.pack("<I", ca)
    buf[ca + 17] = 1
    buf[ca + 18:ca + 22] = struct.pack("<I", da)
    buf[da + 0x1A:da + 0x1C] = struct.pack("<H", fs)
    buf[0x1820:0x1822] = struct.pack("<H", gain_word)
    buf[0x03EE:0x03F2] = struct.pack("<I", ext)
    buf[ext + 18:ext + 22] = struct.pack("<I", block2)
    buf[block2 + 20:block2 + 24] = struct.pack("<I", block3)
    buf[block3 + 40:block3 + 42] = struct.pack("<H", fs)
    buf[block3 + 68:block3 + 70] = struct.pack("<H", n)
    for i in range(n):
        o = block3 + 72 + i * 10
        buf[o:o + 2] = struct.pack("<H", i)
        buf[o + 8:o + 10] = struct.pack("<H", code)
    (folder / f"{stem}.EEG").write_bytes(bytes(buf) + words.tobytes())
    (folder / f"{stem}.21E").write_text("[ELECTRODE]\n" + "\n".join(f"{i}={name}" for i, name in enumerate(names)) + "\n", encoding="utf-8")
    write_pnt(folder / f"{stem}.PNT", model="JE-120A/225A")
    write_log(folder / f"{stem}.LOG", [("REC START", "000000")])
    write_cmt(folder / f"{stem}.CMT", [("comment", "00000000" + "000100" + "000000")])
    return words


@pytest.mark.parametrize("word,gain", [(512, 0.09765625), (128, 0.390625)])
def test_the_gain_word_decides_the_gain(tmp_path, word, gain):
    words = write_1200a(tmp_path, "R", ["Fp1", "A'1", "A'2"], word)
    h = read_header(tmp_path / "R.EEG")
    assert h.gain_word == word and h.sensitivity_codes == (0x0510,) * 3
    assert [h.uv_per_count(i) for i in range(3)] == [gain] * 3 == [GAIN_FROM_WORD[word]] * 3
    with NkRecording(tmp_path / "R.EEG") as r:
        np.testing.assert_allclose(r.read_uv(0, 20, [1])[0], (words[:20, 1].astype(np.float64) - 32768) * gain, rtol=1e-6)


def test_an_unknown_word_a_dc_input_or_another_code_gives_no_gain_not_a_guess(tmp_path):
    write_1200a(tmp_path, "U", ["Fp1", "A'1"], 300)
    h = read_header(tmp_path / "U.EEG")
    assert h.uv_per_count(0) is None and h.uv_per_count(1) is None
    with NkRecording(tmp_path / "U.EEG") as r:
        r.read_adc(0, 10)  # counts are still readable
        with pytest.raises(ValueError, match="no verified gain"):
            r.read_uv(0, 10)
    write_1200a(tmp_path, "D", ["Fp1", "DC01", "$A1", "dc16"], 512)
    h = read_header(tmp_path / "D.EEG")
    assert h.uv_per_count(0) == 0.09765625 and [h.uv_per_count(i) for i in (1, 2, 3)] == [None] * 3  # DC-type inputs: another scale in the converter
    write_1200a(tmp_path, "C", ["Fp1"], 512, code=0x0999)
    assert read_header(tmp_path / "C.EEG").uv_per_count(0) is None


def test_other_header_versions_keep_the_legacy_rule(tmp_path):
    write_nk(tmp_path / "L.EEG")  # EEG-2100 V01.00, code 0x0510
    h = read_header(tmp_path / "L.EEG")
    assert h.gain_word is None and h.uv_per_count(0) == 100.0 / 1024.0


def _extract(tmp_path, word):
    src = tmp_path / "src"
    write_1200a(src, "S198", SEEG_SCALP_LAYOUT, word)
    plan = survey(src)
    confirm_all_defaults(plan, by="tester")
    out = ex.extract_record(plan.records[0], plan, tmp_path / "out")
    return src, out


def test_extraction_records_the_rule_and_the_right_gain(tmp_path):
    _, out = _extract(tmp_path, 128)
    with ScalpRecord(out) as s:
        assert s.meta["gain_rule"] == GAIN_RULE_VERSION and s.meta["gain_word"] == 128
        assert {c["uv_per_count"] for c in s.channels} == {0.390625}
        assert {c["uv_per_count"] for c in s.seeg_registry["contacts"]} == {0.390625}
        np.testing.assert_allclose(s.read_uv(5, 15, ["Fz"])[0], s.read_digital(5, 15, ["Fz"])[0] * 0.390625)


def _make_old(out):
    """What an extraction of the old program left: gains 0.09765625 everywhere and no gain_rule."""
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    for c in meta["channels"]:
        c["uv_per_count"] = 0.09765625
    meta.pop("gain_rule"), meta.pop("gain_word")
    (out / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    reg = json.loads((out / "seeg_registry.json").read_text(encoding="utf-8"))
    for c in reg["contacts"]:
        c["uv_per_count"] = 0.09765625
    (out / "seeg_registry.json").write_text(json.dumps(reg), encoding="utf-8")


def test_the_fix_corrects_old_records_once_and_only_from_the_source_header(tmp_path):
    src, out = _extract(tmp_path, 128)
    _make_old(out)
    dry = fix_gain(out.parent, src, dry_run=True)
    assert dry["S198"].startswith("fixed") and json.loads((out / "meta.json").read_text(encoding="utf-8"))["channels"][0]["uv_per_count"] == 0.09765625  # nothing written
    res = fix_gain(out.parent, src)
    assert res["S198"].startswith("fixed: [0.09765625] -> [0.390625]")
    with ScalpRecord(out) as s:
        assert {c["uv_per_count"] for c in s.channels} == {0.390625} and s.meta["gain_rule"] == GAIN_RULE_VERSION
        assert s.meta["gain_fix"]["old"] == [0.09765625] and s.meta["gain_fix"]["new"] == [0.390625]
        assert {c["uv_per_count"] for c in s.seeg_registry["contacts"]} == {0.390625}
        assert (s.meta["extraction"]["signal_sha256"]) and s.read_digital(0, 10).dtype == np.int16  # the counts were not touched
    assert fix_gain(out.parent, src)["S198"].startswith("skipped: already")


def test_the_fix_does_not_guess_when_the_source_is_missing_or_different(tmp_path):
    src, out = _extract(tmp_path, 128)
    _make_old(out)
    empty = tmp_path / "elsewhere"
    empty.mkdir()
    assert "not found" in fix_gain(out.parent, empty)["S198"]
    other = tmp_path / "other"
    write_1200a(other, "S198", SEEG_SCALP_LAYOUT, 128, samples=900)  # same name, other length
    assert "differs" in fix_gain(out.parent, other)["S198"] or "not found" in fix_gain(out.parent, other)["S198"]
    assert json.loads((out / "meta.json").read_text(encoding="utf-8"))["channels"][0]["uv_per_count"] == 0.09765625  # still untouched


def test_the_quality_key_contains_the_gains(tmp_path):
    from eegstudio.pipeline.session import PrepSession
    from test_session import FakeRecord

    a, b = FakeRecord(), FakeRecord()
    for c in b.channels:
        c["uv_per_count"] = 0.390625
    ka = PrepSession(a, tmp_path / "wa").qc_key()
    kb = PrepSession(b, tmp_path / "wb").qc_key()
    assert ka != kb  # same signal counts, other gain: every uV value (and so every quality decision) differs
