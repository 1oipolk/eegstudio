"""The bad-channel study, step 3: what is in the large windows, and is only the middle of a long bad stretch marked? (reads ``out/bc_scan``; -> ``out/bc_scan/study2.md``)"""
import sys
from pathlib import Path

import numpy as np
from scipy.ndimage import label

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bc_study import CASES, load, seconds_cover  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "out" / "bc_scan"


def pc(x, tot, d=1):
    return "—" if tot <= 0 else f"{100 * x / tot:.{d}f}"


def chan_cover(r, kind):
    """(channels, T) bool: the seconds a channel is covered by invalid masks (with lead) / any flag / whole-head event flags"""
    T = r["meta"]["seconds"]
    n = len(r["meta"]["names"])
    out = np.zeros((n, T), bool)
    for m in r["meta"]["masks"] if kind == "mask" else r["meta"]["flags"]:
        if kind == "mask" and m[4] != "invalid":
            continue
        if kind == "flag" and ("common_mode" in m[3] or "clip_episode" in m[3] or "anti_phase" in m[3]):
            continue
        a, b = max(0.0, m[1] - m[5]), min(T, m[2])
        if b > a:
            out[m[0], int(a):int(np.ceil(b))] = True
    return out


def event_cover(r):
    T = r["meta"]["seconds"]
    return seconds_cover([(f[1], f[2]) for f in r["meta"]["flags"] if "common_mode" in f[3] or "clip_episode" in f[3]], T)


def main():
    recs = load()
    L = []
    w = L.append
    by = {c: [r for r in recs if r["case"] == c] for c in CASES}

    # 1. what the large windows are (detection copy A > 1000), per case
    w("## 1. 去掉公共信号后幅值 > 1000 µV 的通道·2 s 窗：被什么标出来了\n")
    w("（反相通道自己不算。“掩码”＝无效掩码；“可疑标记”＝单通道的 high_amplitude/step 等标记；“全头事件”＝共模大摆幅或限幅事件的标记；“都没有”＝没有任何标记）\n")
    w("| 病例 | 窗数 | 掩码 % | 只有可疑标记 % | 只有全头事件 % | 都没有 % | 该病例窗数最多的三个通道（占该病例大窗的 %） |")
    w("|---|---|---|---|---|---|---|")
    for c, rs in by.items():
        tot = nm = nf = ne = nn = 0
        perch = {}
        for r in rs:
            names = r["meta"]["names"]
            keep = np.array([n not in r["meta"]["anti"] for n in names])
            big = r["resid_amax"] > 1000  # (T/2, ch)
            T = r["meta"]["seconds"]
            cm, cf, ce = chan_cover(r, "mask"), chan_cover(r, "flag"), event_cover(r)
            for ch in np.flatnonzero(keep):
                idx = np.flatnonzero(big[:, ch])
                if not len(idx):
                    continue
                s = idx * 2
                mk = cm[ch, s] | cm[ch, np.minimum(s + 1, T - 1)]
                fl = cf[ch, s] | cf[ch, np.minimum(s + 1, T - 1)]
                ev = ce[s] | ce[np.minimum(s + 1, T - 1)]
                tot += len(idx)
                nm += mk.sum()
                nf += (~mk & fl).sum()
                ne += (~mk & ~fl & ev).sum()
                nn += (~mk & ~fl & ~ev).sum()
                perch[names[ch]] = perch.get(names[ch], 0) + len(idx)
        top = sorted(perch.items(), key=lambda kv: -kv[1])[:3]
        w(f"| {c} | {tot} | {pc(nm, tot)} | {pc(nf, tot)} | {pc(ne, tot)} | {pc(nn, tot)} | " + ", ".join(f"{k} {pc(v, tot, 0)} %" for k, v in top) + " |")

    # 2. clipping: per case and the worst channels
    w("\n## 2. 贴着限幅的通道·秒（≥2 个采样）：被哪种标记盖住\n")
    w("| 病例 | 通道·秒 | 单通道卡住（掩码）% | 全头限幅事件里 % | 单通道短限幅（只标记）% | 没有任何标记 % |")
    w("|---|---|---|---|---|---|")
    for c, rs in by.items():
        tot = a = b = d = e = 0
        for r in rs:
            T = r["meta"]["seconds"]
            cm = chan_cover(r, "mask")
            ev = seconds_cover([(f[1], f[2]) for f in r["meta"]["flags"] if "clip_episode" in f[3]], T)
            sat = np.zeros_like(cm)
            for f in r["meta"]["flags"]:
                if f[3] == "saturation":
                    sat[f[0], int(max(0, f[1] - f[5])):int(np.ceil(f[2]))] = True
            clip = (r["clipn"][:T] >= 2).T
            tot += clip.sum()
            a += (clip & cm).sum()
            b += (clip & ~cm & ev[None]).sum()
            d += (clip & ~cm & ~ev[None] & sat).sum()
            e += (clip & ~cm & ~ev[None] & ~sat).sum()
        w(f"| {c} | {tot} | {pc(a, tot)} | {pc(b, tot)} | {pc(d, tot)} | {pc(e, tot)} |")
    rows = []
    for r in recs:
        T = r["meta"]["seconds"]
        cm = chan_cover(r, "mask")
        clip = (r["clipn"][:T] >= 2).T
        for ch, n in enumerate(r["meta"]["names"]):
            if clip[ch].sum() >= 0.05 * T:
                rows.append((clip[ch].mean(), (clip[ch] & cm[ch]).sum() / max(clip[ch].sum(), 1), r["case"], r["id"], n))
    rows.sort(reverse=True)
    w(f"\n某通道在某条记录里 ≥5 % 的秒贴着限幅：{len(rows)} 个通道·记录；其中被掩码盖住的比例的中位数 {100 * np.median([x[1] for x in rows]) if rows else 0:.0f} %。前 12 个：\n")
    w("| 病例 | 记录 | 通道 | 贴限幅的秒占记录 % | 其中被掩码盖住 % |")
    w("|---|---|---|---|---|")
    for f, cv, c, rid, n in rows[:12]:
        w(f"| {c} | {rid} | {n} | {100 * f:.1f} | {100 * cv:.0f} |")
    cnt = {}
    for _, _, c, _, n in rows:
        cnt[(c, n)] = cnt.get((c, n), 0) + 1
    w("\n这些通道·记录按（病例，通道）：" + "；".join(f"{c} {n}×{v}" for (c, n), v in sorted(cnt.items(), key=lambda kv: -kv[1])[:12]) + "。\n")

    for EV in (False, True):
        # 3. long stretches: is only the middle marked?
        w("## 3. 一大段坏信号里只标了中间一小段吗" + ("（把全头事件的标记也算作“标了”）" if EV else "（只算掩码和单通道可疑标记）") + "\n")
        w("对每个通道把“去掉公共信号后 2 s 窗幅值 > 300 µV”的连续窗口当作一段；只看里面含 > 1000 µV 的窗口（核心）的段。算这些段被掩码/可疑标记盖住的部分，并看没被盖住的部分在哪：段的两端还是中间。\n")
        w("| 病例 | 段数 | 段的中位时长 s | 完全没标 % | 只标了一部分 % | 其中：标了中间、两端没标 % | 整段都标了 % | 段的中位覆盖率 % |")
        w("|---|---|---|---|---|---|---|---|")
        for c, rs in {"全部": recs, **by}.items():
            nseg = none = part = mid = full = 0
            dur, cov = [], []
            for r in rs:
                names = r["meta"]["names"]
                T = r["meta"]["seconds"]
                keep = np.array([n not in r["meta"]["anti"] for n in names])
                cm, cf = chan_cover(r, "mask"), chan_cover(r, "flag")
                ce = event_cover(r)
                cc = (cm | cf | ce[None]) if EV else (cm | cf)
                for ch in np.flatnonzero(keep):
                    a = r["resid_amax"][:, ch]
                    lab, n = label(a > 300)
                    if n == 0:
                        continue
                    core_ids = np.unique(lab[a > 1000])
                    for k in core_ids[core_ids > 0]:
                        idx = np.flatnonzero(lab == k)
                        s0, s1 = idx[0] * 2, min(T, idx[-1] * 2 + 2)
                        seg = cc[ch, s0:s1]
                        nseg += 1
                        dur.append(s1 - s0)
                        f = seg.mean()
                        cov.append(f)
                        if f == 0:
                            none += 1
                        elif f >= 0.999:
                            full += 1
                        else:
                            part += 1
                            if not seg[0] and not seg[-1]:
                                mid += 1
            w(f"| {c} | {nseg} | {np.median(dur) if dur else 0:.0f} | {pc(none, nseg, 0)} | {pc(part, nseg, 0)} | {pc(mid, max(part, 1), 0)}（占“只标了一部分”） | {pc(full, nseg, 0)} | {100 * np.median(cov) if cov else 0:.0f} |")

    # 4. flat: the part of flat seconds that is not masked
    w("\n## 4. 平直：没被掩码盖住的平直秒在哪\n")
    w("平直秒＝一秒里 ≥98 % 的采样相邻不变；连续 ≥2 s 的平直应该被掩码盖住（规则 flat ≥2 s）。\n")
    w("| 病例 | 平直秒 | 在 ≥2 s 的连续平直里 % | 其中被掩码盖住 % | 在 <2 s 的短平直里 % |")
    w("|---|---|---|---|---|")
    for c, rs in by.items():
        tot = long_ = longcov = 0
        for r in rs:
            T = r["meta"]["seconds"]
            fs = r["meta"]["fs"]
            cm = chan_cover(r, "mask")
            flat = (r["flatn"][:T] >= 0.98 * fs).T
            for ch in range(flat.shape[0]):
                lab, n = label(flat[ch])
                if n == 0:
                    continue
                sizes = np.bincount(lab.ravel())[1:]
                is_long = np.isin(lab, np.flatnonzero(sizes >= 2) + 1)
                tot += flat[ch].sum()
                long_ += is_long.sum()
                longcov += (is_long & cm[ch]).sum()
        w(f"| {c} | {tot} | {pc(long_, tot)} | {pc(longcov, long_)} | {pc(tot - long_, tot)} |")
    (OUT / "study2.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
