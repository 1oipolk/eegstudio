"""The bad-channel study, step 2: the questions answered from the scan of ``bc_scan.py`` (read only) -> ``out/bc_scan/study.md``.

    .venv/Scripts/python.exe -X utf8 spikes/bc_study.py

Sections: B the numbers before and after the rules changed; C how much the common-swing threshold matters; D the swing episodes and their edges (a high threshold finds the
middle only); E how many small pieces the bad list has and what merging / dropping does; F the per-channel diagnoses against the signal; G the anti-phase rule against
variants; H the detection copy (common signal taken away per channel) against the literal average reference; I the parameters and their scale.
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.ndimage import distance_transform_edt, label

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out" / "bc_scan"
CASES = ["T", "p2", "p3", "p4", "p5", "p6"]
H = 2000.0  # the swing threshold of the application


def load():
    recs = []
    for f in sorted(OUT.glob("*_*.npz")):
        z = np.load(f)
        case = f.stem.split("_")[0]
        d = {k: z[k] for k in z.files if k != "meta"}
        d.update(case=case, id=f.stem[len(case) + 1:], meta=json.loads(str(z["meta"])))
        for k in ("beta", "resid_amax", "resid_ptp", "avgref_amax"):
            d[k] = d[k].astype(np.float32)
        recs.append(d)
    return recs


def cptp1(r):
    """p-p of the common signal (median of the raw channels) in the 2 s window that starts at each second."""
    return np.maximum(r["medmax"][:-1], r["medmax"][1:]) - np.minimum(r["medmin"][:-1], r["medmin"][1:])


def cover_of(flag, T):
    """seconds covered by the 2 s windows that start at the flagged seconds"""
    c = np.zeros(T + 2, bool)
    for t in np.flatnonzero(flag):
        c[t:t + 2] = True
    return c[:T]


def episodes(cp, hi, lo):
    """Seconds covered by the 2 s windows of a swing episode: the windows above ``hi`` (the core) and, with ``lo`` < ``hi``, every window above ``lo`` that is connected
    to a core (hysteresis). Returns (covered seconds, number of episodes)."""
    T = len(cp) + 1
    core = cp > hi
    if lo < hi:
        lab, n = label(cp > lo)
        keep = np.unique(lab[core])
        keep = keep[keep > 0]
        flag = np.isin(lab, keep)
    else:
        flag = core
    cov = cover_of(flag, T)
    _, n = label(cov)
    return cov, n


def pc(x, tot, d=1):
    return "—" if tot <= 0 else f"{100 * x / tot:.{d}f}"


def groups_of(masks, gap, statuses=("invalid",), use_lead=True):
    rows = sorted(((max(0.0, m[1] - (m[5] if use_lead else 0.0)), m[2], m) for m in masks if m[4] in statuses and m[2] > m[1]), key=lambda x: x[0])
    out = []
    for a, b, m in rows:
        if out and a <= out[-1]["end"] + gap:
            out[-1]["end"] = max(out[-1]["end"], b)
            out[-1]["m"].append(m)
        else:
            out.append(dict(start=a, end=b, m=[m]))
    return out


def seconds_cover(items, T):
    c = np.zeros(T, bool)
    for a, b in items:
        c[max(0, int(a)):min(T, int(np.ceil(b)))] = True
    return c


def main():
    recs = load()
    L = []
    w = L.append
    by = {c: [r for r in recs if r["case"] == c] for c in CASES}
    by = {c: v for c, v in by.items() if v}
    allr = recs
    hours = lambda rs: sum(r["meta"]["seconds"] for r in rs) / 3600
    w(f"数据：{len(recs)} 条记录，{hours(recs):.0f} 小时（{', '.join(f'{c} {len(v)}' for c, v in by.items())}）。\n")

    # ------------------------------------------------------------------ B
    Tr = by.get("T", [])
    if Tr and Tr[0]["meta"].get("old_masks") is not None:
        w("## B. 为什么比以前的比例低：同样的记录，旧规则和现在的规则\n")
        w("test 项目（T）的记录，旧规则＝限幅按 2 s 窗口（≥1 % 的采样贴限幅）判，限幅段掩码置零；现在＝逐样本、全头事件只标记。占通道时间（%）：\n")
        w("| 记录 | 旧规则：限幅掩码 | 现在：单通道卡住的掩码 | 现在：全头限幅事件（占记录时间） | 现在：共模大摆幅（占记录时间，公共信号 p-p>2000） | 旧规则：任一通道被掩码的时间 | 现在：任一通道被掩码的时间 |")
        w("|---|---|---|---|---|---|---|")
        rows = []
        for r in Tr:
            T = r["meta"]["seconds"]
            nch = len(r["meta"]["names"])
            old = r["meta"]["old_masks"]
            sat_old = sum(min(m[2], T) - max(m[1] - m[5], 0) for m in groups_of([m for m in old if "saturation" in m[3]], 0, use_lead=True) for m in [dict(start=m["start"], end=m["end"])] if False) if False else 0
            # per channel union of old saturation masks
            def share(masks, pick):
                tot = 0.0
                for ch in range(nch):
                    iv = sorted((max(0.0, m[1] - m[5]), min(T, m[2])) for m in masks if m[0] == ch and m[4] == "invalid" and pick(m))
                    last = 0.0
                    for a, b in iv:
                        a = max(a, last)
                        if b > a:
                            tot, last = tot + b - a, b
                return tot / (T * nch)
            ep = sorted({(f[1], f[2]) for f in r["meta"]["flags"] if "clip_episode" in f[3]})
            ep_s = seconds_cover(ep, T).sum() / T
            cp = cptp1(r)
            sw = cover_of(cp > H, T).sum() / T
            lane_old = seconds_cover([(max(0.0, m[1] - m[5]), m[2]) for m in old if m[4] in ("invalid",) and "warmup" not in m[3]], T).mean()
            lane_new = seconds_cover([(max(0.0, m[1] - m[5]), m[2]) for m in r["meta"]["masks"] if m[4] in ("invalid",) and "warmup" not in m[3]], T).mean()
            rows.append((r["id"], share(old, lambda m: "saturation" in m[3]), share(r["meta"]["masks"], lambda m: "saturation" in m[3]), ep_s, sw, lane_old, lane_new))
        for r_ in rows[:8]:
            w(f"| {r_[0]} | {100 * r_[1]:.2f} | {100 * r_[2]:.2f} | {100 * r_[3]:.1f} | {100 * r_[4]:.1f} | {100 * r_[5]:.1f} | {100 * r_[6]:.1f} |")
        m = np.mean([x[1:] for x in rows], axis=0) * 100
        w(f"| **T 的平均（{len(rows)} 条）** | {m[0]:.2f} | {m[1]:.2f} | {m[2]:.1f} | {m[3]:.1f} | {m[4]:.1f} | {m[5]:.1f} |\n")

    # ------------------------------------------------------------------ C
    w("## C. 共模大摆幅的阈值：结果对它有多敏感\n")
    thr = (200, 300, 500, 1000, 1500, 2000, 3000, 4000, 6000)
    w("2 s 窗内所有通道的公共信号（逐点中位数）的峰峰值超过阈值的窗口，占时间的百分比：\n")
    w("| 病例 | " + " | ".join(f"> {t}" for t in thr) + " | 安静时的公共信号（中位数 p-p，各记录的 10/50/90 % 分位） |")
    w("|---|" + "---|" * len(thr) + "---|")
    for c, rs in {"全部": allr, **by}.items():
        cp = np.concatenate([cptp1(r) for r in rs])
        base = np.array([np.median(cptp1(r)) for r in rs])
        w(f"| {c} | " + " | ".join(pc((cp > t).sum(), len(cp)) for t in thr) + f" | {np.percentile(base, 10):.0f} / {np.median(base):.0f} / {np.percentile(base, 90):.0f} |")
    cp = np.concatenate([cptp1(r) for r in allr])
    edges = [0, 100, 200, 500, 1000, 2000, 3000, 4000, 6000, 1e9]
    hist = np.histogram(cp, edges)[0]
    w("\n全部记录的公共信号 p-p 分布（占时间 %）：" + "；".join(f"{edges[i]:.0f}–{('∞' if edges[i + 1] > 1e8 else f'{edges[i + 1]:.0f}')} µV：{100 * hist[i] / hist.sum():.2f}" for i in range(len(hist))) + "。\n")
    w("T 里各阈值下的占比（占时间 %）随阈值是否出现台阶、病例间基线是否一致，决定了阈值能不能由数据自适应地定。\n")

    # ------------------------------------------------------------------ D
    w("## D. 共模大摆幅段的边缘：高阈值只标出中间一小段\n")
    w("现在的规则：公共信号 p-p > 2000 µV 的窗口才标。滞回做法：用高阈值（2000）找到核心，再把和核心连着的、超过低阈值的窗口一起并进来。占时间（%）和段的个数（每条 4 小时记录平均）：\n")
    w("| 病例 | 现在（只有 >2000） | 低阈值 1000 | 低阈值 500 | 低阈值 300 |")
    w("|---|---|---|---|---|")
    for c, rs in {"全部": allr, **by}.items():
        cells = []
        for lo in (H, 1000, 500, 300):
            tot = n_ep = 0
            sec = 0
            for r in rs:
                cov, n = episodes(cptp1(r), H, lo)
                tot += cov.sum()
                n_ep += n
                sec += len(cov)
            cells.append(f"{pc(tot, sec)} %，{n_ep / (sec / 14400):.0f} 段")
        w(f"| {c} | " + " | ".join(cells) + " |")
    # the large windows that remain after the average reference: how far from a core
    dist_all = []
    cov_ext = 0
    n_large = 0
    for r in allr:
        T = r["meta"]["seconds"]
        cp = cptp1(r)
        core, _ = episodes(cp, H, H)
        ext, _ = episodes(cp, H, 500)
        big = r["avgref_amax"] > 1000
        keep = np.array([n not in r["meta"]["anti"] for n in r["meta"]["names"]])
        win = big[:, keep].any(axis=1)  # a window in which some (non anti-phase) channel is large after the average reference
        idx = np.flatnonzero(win)
        sec_of = np.minimum(idx * 2, T - 1)
        inside = core[sec_of] | core[np.minimum(sec_of + 1, T - 1)]
        out_idx = sec_of[~inside]
        n_large += len(idx)
        if len(out_idx):
            d = distance_transform_edt(~core) if core.any() else np.full(T, 1e9)
            dist_all += list(d[out_idx])
            cov_ext += int((ext[out_idx] | ext[np.minimum(out_idx + 1, T - 1)]).sum())
    dist_all = np.array(dist_all)
    if len(dist_all):
        w(f"\n平均参考之后有通道 > 1000 µV 的 2 s 窗（反相通道不算）共 {n_large} 个；其中不在核心里的 {len(dist_all)} 个，离最近的核心 ≤5 s 的占 {100 * (dist_all <= 5).mean():.0f} %，≤10 s {100 * (dist_all <= 10).mean():.0f} %，≤30 s {100 * (dist_all <= 30).mean():.0f} %，≤60 s {100 * (dist_all <= 60).mean():.0f} %，更远 {100 * (dist_all > 60).mean():.0f} %；落在低阈值 500 的滞回段里的占 {100 * cov_ext / len(dist_all):.0f} %。\n")

    # ------------------------------------------------------------------ E
    w("## E. 坏道清单里的小段：个数，合并和丢弃的效果\n")
    w("坏道清单＝所有通道的无效掩码按时间合并（相隔不超过“合并间隔”的并成一行，现在是 1 s）。每条 4 小时记录的行数：\n")
    gaps = (0, 1, 5, 15, 60)
    w("| 病例 | " + " | ".join(f"合并间隔 {g} s" for g in gaps) + " | 现在（1 s）的行里：<2 s 的占比 | <5 s 的占比 | <5 s 的行占掩码时间 % |")
    w("|---|" + "---|" * (len(gaps) + 3))
    for c, rs in {"全部": allr, **by}.items():
        cells = []
        for g in gaps:
            n = sum(len(groups_of(r["meta"]["masks"], g)) for r in rs)
            cells.append(f"{n / (hours(rs) / 4):.0f}")
        rows = [x for r in rs for x in groups_of(r["meta"]["masks"], 1.0)]
        dur = np.array([x["end"] - x["start"] for x in rows]) if rows else np.array([0.0])
        tot = dur.sum()
        w(f"| {c} | " + " | ".join(cells) + f" | {100 * (dur < 2).mean():.0f} % | {100 * (dur < 5).mean():.0f} % | {pc(dur[dur < 5].sum(), tot)} |")
    kinds = {"只有平直": 0, "含限幅（卡住）": 0, "只是平直后的恢复保持": 0, "其它": 0}
    for r in allr:
        for x in groups_of(r["meta"]["masks"], 1.0):
            rs_ = {k for m in x["m"] for k in m[3].split(";")}
            if "saturation" in rs_:
                kinds["含限幅（卡住）"] += 1
            elif "flat" in rs_:
                kinds["只有平直"] += 1
            elif rs_ <= {"recovery_hold"}:
                kinds["只是平直后的恢复保持"] += 1
            else:
                kinds["其它"] += 1
    w("\n现在的行（合并间隔 1 s）按原因分：" + "；".join(f"{k} {v}" for k, v in kinds.items()) + "。\n")

    # the suspect flags (what the bad lane draws besides the masks)
    w("\n**可疑标记（flags）**：每条 4 小时记录里，各原因的标记个数、中位时长、<2 s 的占比；“相隔 ≤g s 合并后”是把同一通道同一原因相邻的标记并起来后的个数：\n")
    w("| 原因 | 个数/记录 | 中位时长 s | <2 s 占比 | 合并 g=2 s 后 | g=10 s | g=30 s | 占通道时间 % |")
    w("|---|---|---|---|---|---|---|---|")
    reasons = {}
    for r in allr:
        for f in r["meta"]["flags"]:
            reasons.setdefault(f[3], []).append((id(r), f[0], max(0.0, f[1] - f[5]), f[2]))
    chtime = sum(r["meta"]["seconds"] * len(r["meta"]["names"]) for r in allr)
    for k, v in sorted(reasons.items(), key=lambda kv: -len(kv[1])):
        dur = np.array([b - a for _, _, a, b in v])
        def merged(g):
            n = 0
            last = {}
            for key, ch, a, b in sorted(v, key=lambda x: (x[0], x[1], x[2])):
                p = last.get((key, ch))
                if p is None or a > p + g:
                    n += 1
                last[(key, ch)] = max(b, p if p is not None and a <= p + g else b)
            return n
        per = hours(allr) / 4
        w(f"| {k} | {len(v) / per:.0f} | {np.median(dur):.1f} | {100 * (dur < 2).mean():.0f} % | {merged(2) / per:.0f} | {merged(10) / per:.0f} | {merged(30) / per:.0f} | {pc(dur.sum(), chtime, 2)} |")

    # ------------------------------------------------------------------ F
    w("## F. 单通道的诊断和信号对不对得上：有没有只标了一大段里的中间一小段\n")
    cover_flat = tot_flat = 0
    cl_mask = cl_ep = cl_blip = cl_none = tot_clip = 0
    for r in allr:
        T = r["meta"]["seconds"]
        nch = len(r["meta"]["names"])
        fs = r["meta"]["fs"]
        ep = seconds_cover([(f[1], f[2]) for f in r["meta"]["flags"] if "clip_episode" in f[3]], T)
        for ch in range(nch):
            mk = lambda pick: seconds_cover([(max(0.0, m[1] - m[5]), m[2]) for m in r["meta"]["masks"] if m[0] == ch and m[4] == "invalid" and pick(m)], T)
            flat_sec = r["flatn"][:T, ch] >= 0.98 * fs
            tot_flat += flat_sec.sum()
            cover_flat += (flat_sec & mk(lambda m: True)).sum()
            clip_sec = r["clipn"][:T, ch] >= 2
            tot_clip += clip_sec.sum()
            m_ = mk(lambda m: "saturation" in m[3])
            bl = seconds_cover([(max(0.0, f[1] - f[5]), f[2]) for f in r["meta"]["flags"] if f[0] == ch and f[3] == "saturation"], T)
            cl_mask += (clip_sec & m_).sum()
            cl_ep += (clip_sec & ~m_ & ep).sum()
            cl_blip += (clip_sec & ~m_ & ~ep & bl).sum()
            cl_none += (clip_sec & ~m_ & ~ep & ~bl).sum()
    w(f"- **平直**：信号里整秒都是平的（≥98 % 的采样相邻不变）的通道·秒共 {tot_flat}，其中被无效掩码盖住的 {pc(cover_flat, tot_flat, 1)} %。")
    w(f"- **限幅**：有 ≥2 个采样贴着限幅的通道·秒共 {tot_clip}：被“卡住”的掩码盖住 {pc(cl_mask, tot_clip, 1)} %，在全头限幅事件里（只标记）{pc(cl_ep, tot_clip, 1)} %，是单通道短限幅（只标记）{pc(cl_blip, tot_clip, 1)} %，**没有任何标记 {pc(cl_none, tot_clip, 1)} %**。")
    # the residual amplitude: cores and how far an elevated stretch reaches
    core_s = ext_s = {300: 0, 500: 0}
    cores = 0
    ext_len = {300: 0, 500: 0}
    runs = {300: 0, 500: 0}
    core_flagged = 0
    for r in allr:
        T2 = r["resid_amax"].shape[0]
        for ch in range(r["resid_amax"].shape[1]):
            a = r["resid_amax"][:, ch]
            core = a > 1000
            cores += core.sum()
            for lo in (300, 500):
                lab, n = label(a > lo)
                keep = np.unique(lab[core])
                keep = keep[keep > 0]
                ext_len[lo] += np.isin(lab, keep).sum()
                runs[lo] += len(keep)
    _, n_core_runs = None, None
    w(f"- **去掉公共信号后的大幅值**（通道自己的残余 > 1000 µV 的 2 s 窗，共 {cores} 个）：把和它连着的、超过 500 µV 的窗口也算进来是 {ext_len[500]} 个窗口（{ext_len[500] / max(cores, 1):.1f} 倍），超过 300 µV 的是 {ext_len[300]} 个（{ext_len[300] / max(cores, 1):.1f} 倍）；也就是说一段大幅值的两侧通常还有一段仍然明显偏大、但没标出来。\n")

    # ------------------------------------------------------------------ G
    w("## G. 反相通道的判据：和几种变体比\n")
    def evidence(r, ch):
        m = r["cptp_hp"] >= 500
        b = r["beta"][m, ch]
        return len(b), (float(np.median(b)) if len(b) else np.nan), (float((b < -0.5).mean()) if len(b) else np.nan), b
    rules = {"现在：≥5 个摆动窗口且增益中位数 < −0.5": lambda n, med, fr: n >= 5 and med < -0.5,
             "≥20 个窗口且 ≥80 % 的窗口增益 < −0.5": lambda n, med, fr: n >= 20 and fr >= 0.8,
             "≥60 个窗口且 ≥90 % 的窗口增益 < −0.5": lambda n, med, fr: n >= 60 and fr >= 0.9}
    w("摆动窗口＝公共信号（高通后）p-p ≥ 500 µV 的 2 s 窗。每个病例：检出至少一个反相通道的记录数 / 记录数，以及“偏离这个病例的惯常反相通道”的检出数（疑似误检）。惯常反相通道＝按第二条规则在这个病例里 ≥50 % 的记录都检出的通道。\n")
    w("| 病例 | 惯常反相通道 | " + " | ".join(f"{k}：有检出的记录 / 疑似误检的检出" for k in rules) + " | 摆动窗口数的中位数（每条记录） |")
    w("|---|---|" + "---|" * len(rules) + "---|")
    for c, rs in by.items():
        names = rs[0]["meta"]["names"]
        ev = {(i, ch): evidence(r, ch)[:3] for i, r in enumerate(rs) for ch in range(len(names))}
        r2 = list(rules.values())[1]
        usual = [ch for ch in range(len(names)) if np.mean([r2(*ev[(i, ch)]) for i in range(len(rs))]) >= 0.5]
        cells = []
        for fn in rules.values():
            rec_hit = sum(1 for i in range(len(rs)) if any(fn(*ev[(i, ch)]) for ch in range(len(names))))
            stray = sum(1 for i in range(len(rs)) for ch in range(len(names)) if fn(*ev[(i, ch)]) and ch not in usual)
            cells.append(f"{rec_hit}/{len(rs)}，{stray}")
        nwin = np.median([(r["cptp_hp"] >= 500).sum() for r in rs])
        w(f"| {c} | {', '.join(names[i] for i in usual) or '—'} | " + " | ".join(cells) + f" | {nwin:.0f} |")
    good = np.concatenate([evidence(r, ch)[3] for r in allr for ch in range(len(r["meta"]["names"])) if r["meta"]["names"][ch] not in ("C3", "C4")])
    w(f"\n对照：不是 C3、C4 的通道在摆动窗口里的增益（所有记录）：5 / 25 / 50 / 75 / 95 % 分位 = " + " / ".join(f"{x:.2f}" for x in np.percentile(good, [5, 25, 50, 75, 95])) + "。\n")

    # ------------------------------------------------------------------ H
    w("## H. 检测副本（逐通道按增益去掉公共信号）和字面的“平均参考”：标出的是不是同一批\n")
    w("2 s 窗，通道的幅值 > 1000 µV：A＝检测副本（去掉公共信号 × 各自增益），B＝平均参考（不含反相通道）。通道·窗的个数，反相通道自己不算：\n")
    w("| 病例 | 两者都大 | 只有 A | 只有 B | A 占通道时间 % | B 占通道时间 % |")
    w("|---|---|---|---|---|---|")
    for c, rs in {"全部": allr, **by}.items():
        both = onlyA = onlyB = tot = 0
        for r in rs:
            keep = np.array([n not in r["meta"]["anti"] for n in r["meta"]["names"]])
            A = (r["resid_amax"] > 1000)[:, keep]
            B = (r["avgref_amax"] > 1000)[:, keep]
            both += (A & B).sum()
            onlyA += (A & ~B).sum()
            onlyB += (~A & B).sum()
            tot += A.size
        w(f"| {c} | {both} | {onlyA} | {onlyB} | {pc(both + onlyA, tot, 2)} | {pc(both + onlyB, tot, 2)} |")
    # ------------------------------------------------------------------ I
    w("\n## I. 各参数和数据的尺度\n")
    gains = sorted({round(r["meta"]["gain"], 6) for r in allr})
    levels = sorted({r["meta"]["level"] for r in allr})
    w(f"- 每个记录的 ADC 步长（µV/计数）：{gains}，各通道相同的记录 {sum(r['meta']['gains_equal'] for r in allr)}/{len(allr)}。平直容差现在是 0.05 µV，约为半个步长（{gains[0] / 2:.3f}）。")
    w(f"- 估出的限幅值（计数）：{levels}（逐记录估计；32767 是没有观察到限幅时的后备值）。")
    base = np.array([np.median(r["resid_amax"]) for r in allr])
    w(f"- 去掉公共信号后，通道的 2 s 窗最大幅值的中位数（各记录的 10 / 50 / 90 / 最大）：{np.percentile(base, 10):.0f} / {np.median(base):.0f} / {np.percentile(base, 90):.0f} / {base.max():.0f} µV；1000 µV 的阈值是它的中位数的 {1000 / np.median(base):.0f} 倍（最安静到最吵的记录：{1000 / base.max():.0f}–{1000 / base.min():.0f} 倍）。")
    cp_base = np.array([np.median(cptp1(r)) for r in allr])
    w(f"- 公共信号的 2 s p-p 的中位数（各记录的 10 / 50 / 90 / 最大）：{np.percentile(cp_base, 10):.0f} / {np.median(cp_base):.0f} / {np.percentile(cp_base, 90):.0f} / {cp_base.max():.0f} µV；2000 µV 是它的中位数的 {2000 / np.median(cp_base):.0f} 倍。")
    (OUT / "study.md").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
