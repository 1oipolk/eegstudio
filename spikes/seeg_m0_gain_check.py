"""M0 of the sEEG branch (PLAN_SEEG.md): does our direct NK read agree with the official converter on an sEEG file, and is the gain 100/1024 uV per count?

The vendor backend is run exactly the way the old program runs it (prep/src/eegprep/convert.py): headless, on a *staged copy* of the record's files
(the vendor reader rewrites .EEG.fst caches, so it is never pointed at the source), output EDF.

    python -I -X utf8 spikes/seeg_m0_gain_check.py convert <record .EEG> <output dir>
    python -I -X utf8 spikes/seeg_m0_gain_check.py compare <record .EEG> <output dir>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ingest.nk import NkRecording  # noqa: E402

BACKEND = ROOT.parent / "NihonSup" / "ConversionManager" / "BESA EEG Converter" / "BESA EEG Converter.exe"


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 24):
            h.update(chunk)
    return h.hexdigest()


def resolve_record(value: str) -> Path:
    """A path, or a record id of out/ingest/plan_5-6.json (the folder, which can contain a patient's name, is never printed)."""
    p = Path(value)
    if p.exists():
        return p.resolve()
    plan = json.loads((ROOT / "out/ingest/plan_5-6.json").read_text(encoding="utf-8"))
    return Path(next(r["path"] for r in plan["records"] if r["id"] == value)).resolve()


def cmd_convert(a):
    src = resolve_record(a.record)  # absolute: the backend runs in its own folder
    out = Path(a.outdir).resolve()
    work = out / "work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    # staged copy of every file that belongs to the record (same stem)
    for p in src.parent.iterdir():
        if p.is_file() and p.name.casefold().startswith(src.stem.casefold() + "."):
            shutil.copy2(p, work / p.name)
    staged = work / src.name
    dst = out / "converted.partial.edf"
    if dst.exists():
        dst.unlink()
    args = [str(BACKEND), f"/SrcFile:{staged}", f"/DstFile:{dst}", "/Format:EDF", "/NoPatAll", "/NoAdditionalInfo", "/BlockLengthInMilliSecs:1000"]
    (out / "converter.command.json").write_text(json.dumps(dict(executable=str(BACKEND), executable_sha256=sha(BACKEND), arguments=args), indent=1), encoding="utf-8")
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    t0 = time.time()
    with open(out / "converter.stdout.log", "wb") as o, open(out / "converter.stderr.log", "wb") as e:
        p = subprocess.Popen(args, cwd=BACKEND.parent, startupinfo=si, creationflags=subprocess.CREATE_NO_WINDOW, stdout=o, stderr=e)
        while p.poll() is None:
            if time.time() - t0 > a.timeout:
                p.terminate()
                raise SystemExit(f"timeout after {a.timeout} s")
            time.sleep(0.5)
    print("exit code", p.returncode, "seconds", round(time.time() - t0, 1), "edf exists", dst.exists(), dst.stat().st_size if dst.exists() else None)
    if dst.exists() and p.returncode == 0:
        dst.replace(out / "converted.edf")
    shutil.rmtree(work, ignore_errors=True)  # the staged copy is not needed any more


def read_edf_header(path: Path):
    with open(path, "rb") as f:
        h = f.read(256)
        ns = int(h[252:256])
        sh = f.read(256 * ns)
    nrec = int(h[236:244])
    dur = float(h[244:252])

    def field(off, n):  # signal header is stored field by field
        return [sh[off + i * n: off + (i + 1) * n].decode("latin-1").strip() for i in range(ns)]

    labels = field(0, 16)
    off = 16 * ns
    transducer = field(off, 80); off += 80 * ns
    dim = field(off, 8); off += 8 * ns
    pmin = [float(x) for x in field(off, 8)]; off += 8 * ns
    pmax = [float(x) for x in field(off, 8)]; off += 8 * ns
    dmin = [int(x) for x in field(off, 8)]; off += 8 * ns
    dmax = [int(x) for x in field(off, 8)]; off += 8 * ns
    prefilter = field(off, 80); off += 80 * ns
    nsamp = [int(x) for x in field(off, 8)]
    return dict(ns=ns, nrec=nrec, dur=dur, header_bytes=256 + 256 * ns, labels=labels, dim=dim, pmin=pmin, pmax=pmax, dmin=dmin, dmax=dmax, nsamp=nsamp,
                prefilter=prefilter, reserved=h[192:236].decode("latin-1").strip())


def cmd_compare(a):
    src = resolve_record(a.record)  # absolute: the backend runs in its own folder
    out = Path(a.outdir).resolve()
    edf = out / "converted.edf"
    H = read_edf_header(edf)
    res = dict(edf=dict(signals=H["ns"], records=H["nrec"], record_seconds=H["dur"], reserved=H["reserved"], units=sorted(set(H["dim"])),
                        samples_per_record=sorted(set(H["nsamp"])), first_labels=H["labels"][:6], last_labels=H["labels"][-6:]))
    with NkRecording(src) as rec:
        names = list(rec.header.channel_names)
        res["nk"] = dict(channels=rec.header.n_channels, samples=rec.samples, fs=rec.fs, seconds=rec.samples / rec.fs)
        rec_size = sum(H["nsamp"])
        raw = np.memmap(edf, dtype="<i2", mode="r", offset=H["header_bytes"], shape=(H["nrec"], rec_size))
        ann = [i for i, l in enumerate(H["labels"]) if "annotation" in l.lower()]
        sig = [i for i in range(H["ns"]) if i not in ann]
        res["edf"]["annotation_signals"] = len(ann)
        res["edf"]["data_signals"] = len(sig)
        starts = np.cumsum([0] + H["nsamp"])
        # label correspondence: the converter writes 'POL <name>'; compare after stripping
        def norm(s):
            s = s.strip()
            return s[4:] if s.upper().startswith("POL ") else s
        by_label = {}
        for i in sig:
            by_label.setdefault(norm(H["labels"][i]), []).append(i)
        match = [(c, by_label.get(names[c].strip(), [])) for c in range(rec.header.n_channels)]
        res["label_match"] = dict(nk_channels=len(names), matched_one_to_one=sum(1 for _, v in match if len(v) == 1), unmatched=[names[c] for c, v in match if not v][:15],
                                  duplicated=[names[c] for c, v in match if len(v) > 1][:15])
        # by position as a fallback
        n_common = min(len(sig), rec.header.n_channels)
        n_samples = min(rec.samples, H["nrec"] * H["nsamp"][sig[0]])
        res["compared_seconds"] = n_samples / rec.fs
        bad_ch, total_bad, scales, rule_bad, dc = [], 0, [], [], []
        ns_ = H["nsamp"][sig[0]]
        assert len({H["nsamp"][i] for i in sig}) == 1, "signals with different samples per record are not handled"
        per_chunk = max(1, round(60 / H["dur"]))  # EDF records per 60 s chunk: read every column once per chunk, not once per channel
        bad_counts = np.zeros(n_common, np.int64)
        lo = np.zeros(n_common, np.int32)
        hi = np.zeros(n_common, np.int32)
        for r0 in range(0, H["nrec"], per_chunk):
            r1 = min(H["nrec"], r0 + per_chunk)
            a_, b_ = r0 * ns_, min(rec.samples, r1 * ns_)
            if b_ <= a_:
                break
            ours = rec.read_adc(a_, b_, list(range(n_common))).astype(np.int32)
            block = np.asarray(raw[r0:r1])
            for c in range(n_common):
                i = sig[c]
                theirs = block[:, starts[i]:starts[i] + ns_].reshape(-1)[: b_ - a_].astype(np.int32)
                diff = ours[c] - theirs
                nb = int(np.count_nonzero(diff))
                if nb:
                    bad_counts[c] += nb
                    lo[c], hi[c] = min(lo[c], diff.min()), max(hi[c], diff.max())
        for c in range(n_common):
            i = sig[c]
            if bad_counts[c]:
                bad_ch.append((names[c], int(bad_counts[c]), int(lo[c]), int(hi[c])))
                total_bad += int(bad_counts[c])
            gain = (H["pmax"][i] - H["pmin"][i]) / (H["dmax"][i] - H["dmin"][i])
            rule = rec.header.uv_per_count(c)
            if rule is None:
                dc.append((names[c], round(gain, 4)))
            else:
                scales.append(gain)
                if abs(gain - rule) / rule > 1e-4:
                    rule_bad.append((names[c], gain, rule))
        scales = np.array(scales)
        res["gain_word"] = rec.header.gain_word
        res["rule_gain_uV_per_count"] = rec.header.uv_per_count(0)
        res["channels_with_rule_gain"] = len(scales)
        res["channels_where_rule_differs_from_converter"] = rule_bad[:10]
        res["channels_without_rule"] = dc[:20]
        res["calibration_uV_per_count"] = dict(min=float(scales.min()), max=float(scales.max()), median=float(np.median(scales)), rule=rec.header.uv_per_count(0))
        res["calibration_dims"] = sorted(set(H["dim"][i] for i in sig))
        res["channels_compared_by_position"] = n_common
        res["channels_with_any_difference"] = len(bad_ch)
        res["total_differing_samples"] = total_bad
        res["examples"] = bad_ch[:8]
        res["header_calibration_example"] = dict(label=H["labels"][sig[0]], pmin=H["pmin"][sig[0]], pmax=H["pmax"][sig[0]], dmin=H["dmin"][sig[0]], dmax=H["dmax"][sig[0]])
    (out / "m0_compare.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, indent=1, ensure_ascii=False))


def cmd_batch(a):
    """convert + compare every record id, keep only the small result files (the EDF and the staged copy are deleted after each)."""
    rows = []
    for rid in a.ids:
        out = Path(a.outdir).resolve() / rid
        out.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        try:
            cmd_convert(argparse.Namespace(record=rid, outdir=str(out), timeout=a.timeout))
            cmd_compare(argparse.Namespace(record=rid, outdir=str(out)))
            r = json.loads((out / "m0_compare.json").read_text(encoding="utf-8"))
            rows.append(dict(id=rid, channels=r["channels_compared_by_position"], seconds=r["compared_seconds"], differing_samples=r["total_differing_samples"],
                             gain_word=r["gain_word"], rule=r["rule_gain_uV_per_count"], converter_median=r["calibration_uV_per_count"]["median"],
                             rule_differs=len(r["channels_where_rule_differs_from_converter"]), no_rule=len(r["channels_without_rule"]), took_s=round(time.time() - t0)))
        except BaseException as e:  # noqa: BLE001
            rows.append(dict(id=rid, error=f"{type(e).__name__}: {e}"))
        finally:
            (out / "converted.edf").unlink(missing_ok=True)
        print(rows[-1], flush=True)
    (Path(a.outdir) / "m0c_summary.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("convert")
    c.add_argument("record")
    c.add_argument("outdir")
    c.add_argument("--timeout", type=float, default=1800)
    c.set_defaults(fn=cmd_convert)
    d = sub.add_parser("compare")
    d.add_argument("record")
    d.add_argument("outdir")
    d.set_defaults(fn=cmd_compare)
    bt = sub.add_parser("batch")
    bt.add_argument("outdir")
    bt.add_argument("ids", nargs="+")
    bt.add_argument("--timeout", type=float, default=1800)
    bt.set_defaults(fn=cmd_batch)
    args = ap.parse_args()
    args.fn(args)
