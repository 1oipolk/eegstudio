"""The viewer's cached pyramids are mapped from their .npz files, not read (a 4 h record at 198 contacts: 1.5-1.9 GB per record). The mapped values are the file's own,
bit for bit; small members are read; a cache that another builder wrote first (and that is mapped) stays; the single record and the timeline share one cache."""
import numpy as np

from eegstudio.viewer_core.envelope import MinMaxPyramid
from eegstudio.viewer_core.source import ArraySource, load_levels, npz_arrays, save_levels


def test_mapped_arrays_are_the_files_own(tmp_path, monkeypatch):
    import eegstudio.viewer_core.source as source
    monkeypatch.setattr(source, "MMAP_MIN_BYTES", 1000)  # (map even these small test arrays)
    rng = np.random.default_rng(0)
    a = (rng.normal(size=(7, 5000)) * 1000).astype(np.int16)
    b = rng.normal(size=(3, 4001)).astype(np.float32)
    f = np.asfortranarray(rng.normal(size=(50, 40)))
    p = tmp_path / "x.npz"
    np.savez(p, a=a, b=b, f=f, blocks=np.array([16, 64]), samples=np.int64(12345), empty=np.zeros((0, 4), np.float32))
    got = npz_arrays(p)
    with np.load(p) as z:
        for k in z.files:
            assert got[k].dtype == z[k].dtype and got[k].shape == z[k].shape
            np.testing.assert_array_equal(got[k], z[k])
    assert isinstance(got["a"], np.memmap) and isinstance(got["b"], np.memmap) and not isinstance(got["blocks"], np.memmap)
    assert int(got["samples"]) == 12345


def test_a_source_reads_the_same_envelopes_from_a_mapped_cache(tmp_path, monkeypatch):
    import eegstudio.viewer_core.source as source
    monkeypatch.setattr(source, "MMAP_MIN_BYTES", 1000)
    x = np.random.default_rng(1).normal(size=(5, 200_000)).astype(np.float32)
    cache = tmp_path / "pyramid_main.npz"
    first = ArraySource("S5", "x", list("abcde"), 500.0, x, first_block=16, cache=cache)  # builds and writes it
    again = ArraySource("S5", "x", list("abcde"), 500.0, x, first_block=16, cache=cache)  # maps it
    assert any(isinstance(lo, np.memmap) for _, lo, _ in again.pyr.levels[1:])
    for t0, t1, px in ((0.0, 400.0, 800), (10.0, 70.0, 900), (100.0, 101.0, 700)):
        for u, v in zip(first.envelope(t0, t1, px), again.envelope(t0, t1, px)):
            np.testing.assert_array_equal(u, v)


def test_a_cache_written_first_by_another_builder_stays(tmp_path):
    x = np.random.default_rng(2).normal(size=(3, 50_000)).astype(np.float32)
    pyr = MinMaxPyramid(x, 500.0, first_block=16)
    p = tmp_path / "pyramid_x.npz"
    save_levels(p, pyr)
    held = load_levels(p)  # (mapped by a source: on Windows the file cannot be replaced now)
    save_levels(p, pyr)  # a second builder of the same pyramid: no error, nothing half written
    assert [b for b, _, _ in load_levels(p)] == [b for b, _, _ in held]
    assert not list(tmp_path.glob("*.tmp.npz"))
    del held
