"""Step ① of the sEEG branch judges correlation only: the neighbour correlation and the negative gain against the shaft's median (``seeg/quality.py``
``shgain`` / ``shcorr``, ``seeg/assess.py`` ``assess_correlation`` / ``timeline_correlation``). A contact wired the wrong way round is found; a normal one is not; too
little evidence suggests nothing; the saturation / flat limits of the parameter table really change the aids (they were not passed before)."""
import numpy as np

from eegstudio.seeg import assess as asx
from eegstudio.seeg import config as sc
from eegstudio.seeg.quality import Quality, compute_quality
from eegstudio.seeg.record import SeegRecord
from seegfile import contact_names, write_seeg_record

FS = 500.0
NAMES = contact_names()  # A'1-6, B'1-5, H'1-4


def shaft_signal(seconds, seed=0, invert=(), flat=None):
    """Every shaft: a common signal (the shaft's own rhythm and a broad-band part) plus a little noise of each contact; ``invert``: contacts multiplied by -1."""
    rng = np.random.default_rng(seed)
    n = int(seconds * FS)
    t = np.arange(n) / FS
    common = {s: 50 * np.sin(2 * np.pi * (6 + k) * t) + 20 * np.convolve(rng.standard_normal(n), np.ones(5) / 5, "same") for k, s in enumerate("ABH")}
    rows = []
    for nm in NAMES:
        x = common[nm[0]] + 8 * rng.standard_normal(n)
        rows.append((-x if nm in invert else x) + 150.0)
    x = np.array(rows)
    if flat:
        name, a, b = flat
        x[NAMES.index(name), int(a * FS):int(b * FS)] = 150.0
    return x


def test_an_inverted_contact_has_a_negative_gain_and_is_suggested(tmp_path):
    seconds = 300  # 30 segments of 10 s
    d = write_seeg_record(tmp_path / "recs", "R1", fs=FS, seconds=seconds, signal_uv=shaft_signal(seconds, invert=("A'3",)), names=NAMES)
    rec = SeegRecord(d)
    compute_quality(rec, tmp_path / "q")
    q = Quality(tmp_path / "q")
    g, r = q.features["shgain"], q.features["shcorr"]
    i = NAMES.index("A'3")
    assert np.nanmedian(g[i]) < -0.8 and np.nanmedian(r[i]) < -0.8  # the inverted contact
    others = [k for k, n in enumerate(NAMES) if n != "A'3"]
    assert np.nanmin(np.nanmedian(g[others], axis=1)) > 0.7 and np.nanmin(np.nanmedian(r[others], axis=1)) > 0.7  # the rest follow their shaft
    cfg = sc.defaults()
    a = asx.assess_correlation(rec, q, cfg)
    tl = asx.timeline_correlation([a], cfg)
    row = {x["name"]: x for x in tl["contacts"]}
    assert row["A'3"]["neg_share"] > 0.9 and row["A'3"]["candidate"] and "反相" in row["A'3"]["why"]
    assert tl["candidates"] == ["A'3"]  # (its neighbours are not blamed: the gain is against the shaft's median, not against the inverted contact)
    assert all(row[n]["neg_share"] == 0.0 for n in NAMES if n != "A'3")


def test_too_little_evidence_suggests_nothing(tmp_path):
    seconds = 100  # 10 segments: fewer than the 20 a suggestion needs
    d = write_seeg_record(tmp_path / "recs", "R1", fs=FS, seconds=seconds, signal_uv=shaft_signal(seconds, invert=("B'2",)), names=NAMES)
    rec = SeegRecord(d)
    compute_quality(rec, tmp_path / "q")
    tl = asx.timeline_correlation([asx.assess_correlation(rec, Quality(tmp_path / "q"), sc.defaults())], sc.defaults())
    row = {x["name"]: x for x in tl["contacts"]}
    assert row["B'2"]["neg_share"] > 0.9 and row["B'2"]["neg_usable"] < asx.NEG_MIN_SEGMENTS
    assert "反相" not in row["B'2"]["why"]  # (not suggested for a negative gain on 10 segments ...)
    assert "与邻点不相关" in row["B'2"]["why"]  # (... but it does not fit its neighbours either: that criterion holds on its own)


def test_the_saturation_and_flat_limits_of_the_table_reach_the_aids(tmp_path):
    seconds = 60
    d = write_seeg_record(tmp_path / "recs", "R1", fs=FS, seconds=seconds, signal_uv=shaft_signal(seconds, flat=("H'2", 20.0, 21.5)), names=NAMES)
    rec = SeegRecord(d)
    compute_quality(rec, tmp_path / "a")  # default: flat runs of >= 1 s
    compute_quality(rec, tmp_path / "b", flat_min_s=2.0)  # this 1.5 s run is not a flat run any more
    ma, mb = Quality(tmp_path / "a").marks(), Quality(tmp_path / "b").marks()
    i = NAMES.index("H'2")
    assert np.any((ma["row"] == i) & (ma["kind"] == 1)) and not np.any((mb["row"] == i) & (mb["kind"] == 1))
