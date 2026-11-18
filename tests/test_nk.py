"""NK reader on a synthetic minimal file (legacy header branch). No patient data."""
import struct

import numpy as np
import pytest

from eegstudio.ingest.nk import NkRecording, UV_PER_COUNT, read_header

FS, N_CH, SAMPLES = 100, 4, 1000
INDICES = [0, 1, 18, 21]  # FP1, FP2, PZ, PG2 in the default NK table


def write_nk(path, code=0x0510, version=b"EEG-2100  V01.00"):
    rng = np.random.default_rng(7)
    words = rng.integers(0, 65536, size=(SAMPLES, N_CH + 1), dtype=np.uint16)
    ca, da = 0x1900, 0x1A00
    start = da + 0x27 + N_CH * 10
    buf = bytearray(start)
    buf[0:16] = version
    buf[0x17FE] = 1
    buf[0x91] = 1
    buf[0x92:0x96] = struct.pack("<I", ca)
    buf[ca + 17] = 1
    buf[ca + 18:ca + 22] = struct.pack("<I", da)
    buf[da + 0x1A:da + 0x1C] = struct.pack("<H", FS)
    buf[da + 0x1C:da + 0x20] = struct.pack("<I", SAMPLES * 10 // FS)  # duration in 0.1 s units
    buf[da + 0x26] = N_CH
    for i, idx in enumerate(INDICES):
        o = da + 0x27 + i * 10
        buf[o] = idx
        buf[o + 8:o + 10] = struct.pack("<H", code)
    path.write_bytes(bytes(buf) + words.tobytes())
    return words


def test_header_fields(tmp_path):
    p = tmp_path / "a.EEG"
    write_nk(p)
    h = read_header(p)
    assert (h.n_channels, h.n_samples, h.fs, h.words_per_sample) == (N_CH, SAMPLES, FS, N_CH + 1)
    assert h.channel_names == ("FP1", "FP2", "PZ", "PG2")  # NK default table, no .21E present
    assert h.sensitivity_codes == (0x0510,) * N_CH
    assert h.duration == SAMPLES / FS


def test_adc_is_word_minus_32768_and_event_word_is_excluded(tmp_path):
    p = tmp_path / "a.EEG"
    words = write_nk(p)
    with NkRecording(p) as r:
        got = r.read_adc(0, SAMPLES)
        assert got.shape == (N_CH, SAMPLES) and got.dtype == np.int16
        np.testing.assert_array_equal(got, (words[:, :N_CH].astype(np.int32) - 32768).T)
        sub = r.read_adc(10, 30, [3, 1])
        np.testing.assert_array_equal(sub, (words[10:30][:, [3, 1]].astype(np.int32) - 32768).T)
        with pytest.raises(IndexError):
            r.read_adc(0, 10, [N_CH])  # the event word is not a signal channel


def test_uv_scaling_and_unknown_code_is_refused(tmp_path):
    p = tmp_path / "a.EEG"
    words = write_nk(p)
    with NkRecording(p) as r:
        uv = r.read_uv(0, 50, [0])[0]
        np.testing.assert_allclose(uv, (words[:50, 0].astype(np.float64) - 32768) * UV_PER_COUNT[0x0510], rtol=1e-6)
    q = tmp_path / "b.EEG"
    write_nk(q, code=0x0999)
    with NkRecording(q) as r:
        r.read_adc(0, 10)  # raw counts are still available
        with pytest.raises(ValueError, match="sensitivity code"):
            r.read_uv(0, 10)


def test_ranges_are_clipped_and_chunks_reassemble(tmp_path):
    p = tmp_path / "a.EEG"
    write_nk(p)
    with NkRecording(p) as r:
        assert r.read_adc(SAMPLES + 5, SAMPLES + 9).shape == (N_CH, 0)
        assert r.read_adc(-20, 5).shape == (N_CH, 5)
        parts = [a for _, a in r.iter_chunks(None, chunk_samples=333)]
        assert sum(a.shape[1] for a in parts) == SAMPLES
        np.testing.assert_array_equal(np.concatenate(parts, axis=1), r.read_adc(0, SAMPLES))


def test_rejects_unknown_header_version(tmp_path):
    p = tmp_path / "a.EEG"
    write_nk(p, version=b"NOT-AN-NK-FILE!!!")
    with pytest.raises(ValueError, match="not a supported"):
        read_header(p)
