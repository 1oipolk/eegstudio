"""The tables of the bad-channel census (see ``qc_census.py``): ``out/qc_census/report.md``."""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out" / "qc_census"
CASES = ["T", "p2", "p3", "p4", "p5", "p6"]


def load():
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(OUT.glob("*_*.json"))]


def ssum(x):
    return float(sum(x.values())) if isinstance(x, dict) else float(sum(x))


def h(x):
    return f"{x / 3600:.1f}"


def pc(x, tot, digits=2):
    return "—" if tot <= 0 else f"{100 * x / tot:.{digits}f}"


def main():
    recs = load()
    if not recs:
        print("no results yet")
        return
    lines = []
    w = lines.append
    groups = {"全部": recs, **{c: [r for r in recs if r["case"] == c] for c in CASES}}
    groups = {k: v for k, v in groups.items() if v}

    def tot_time(rs):
        return sum(r["seconds"] for r in rs)

    def tot_chan(rs):
        return sum(r["seconds"] * r["channels"] for r in rs)

    w(f"## 数据\n\n{len(recs)} 条记录，{tot_time(recs) / 3600:.0f} 小时，每条 19 个头皮通道（10-20）；质量检测用默认设置（逐样本限幅、全头事件、公共信号检测副本）。\n")
    # ---------------------------------------------------------------- per channel: flat, clipping
    w("## 1. 单个通道的坏段：占通道时间的比例（%）\n")
    w("通道时间＝通道数×记录时长；各列分别算，彼此可以重叠。“被掩码”是第一轮质量检测里所有会被置零/插值的无效段的并集。\n")
    w("| 病例 | 记录 | 小时 | 通道·小时 | 平波 | 平波后的恢复保持 | 采样落在限幅值上 | 单通道卡住在限幅上（≥0.5 s） | 单通道短限幅（<0.5 s，只标记） | 被掩码（并集） |")
    w("|---|---|---|---|---|---|---|---|---|---|")
    for k, rs in groups.items():
        c = tot_chan(rs)
        w(f"| {k} | {len(rs)} | {tot_time(rs) / 3600:.0f} | {c / 3600:.0f} | {pc(sum(ssum(r['flat']) for r in rs), c)} | {pc(sum(ssum(r['recovery_hold_only']) for r in rs), c)} | "
          f"{pc(sum(ssum(r['clipped_sample_s']) for r in rs), c)} | {pc(sum(ssum(r['stuck']) for r in rs), c)} | {pc(sum(ssum(r['clip_blips']) for r in rs), c)} | {pc(sum(ssum(r['any_mask']) for r in rs), c)} |")
    w("")
    # ---------------------------------------------------------------- whole-head events
    w("## 2. 全头事件（所有通道同时）：占记录时间的比例\n")
    w("限幅事件＝同一个样本上一半以上通道一起限幅（相距不到 1 s 的合并，两端各加 1 s 保持）；共模大摆幅＝所有通道的公共信号（逐点中位数）在 2 s 窗内峰峰值 > 2000 µV。\n")
    w("| 病例 | 限幅事件个数 | 限幅事件 小时（占比 %） | 共模大摆幅 小时（占比 %） | 两者的并集 小时（占比 %） |")
    w("|---|---|---|---|---|")
    for k, rs in groups.items():
        t = tot_time(rs)
        a, b, u = sum(r["clip_episode_s"] for r in rs), sum(r["common_swing_s"] for r in rs), sum(r["either_event_s"] for r in rs)
        w(f"| {k} | {sum(r['clip_episodes'] for r in rs)} | {h(a)}（{pc(a, t, 1)}） | {h(b)}（{pc(b, t, 1)}） | {h(u)}（{pc(u, t, 1)}） |")
    w("")
    # ---------------------------------------------------------------- large after the average reference
    w("## 3. 平均参考之后还有的大波动：占被评估的通道时间的比例（%）\n")
    w("信号先 0.5 Hz 高通，再减去“没被掩码的通道（反相通道除外）”的平均；2 s 一个窗，窗内 |幅值| 最大值超过阈值就算大波动；被掩码的通道窗不评估。“在事件里”＝落在上面的限幅事件或共模大摆幅里的那部分。\n")
    def without_anti(r, key, thr):
        """The seconds of ``key[thr]`` without the channels the quality round found anti-phase in that record (their own signal carries the swing twice after any reference)."""
        keep = [i for i, n in enumerate(r["names"]) if n not in r["anti_phase"]]
        return float(sum(np.array(r[key][thr])[keep]))

    def assessed_without_anti(r):
        keep = [i for i, n in enumerate(r["names"]) if n not in r["anti_phase"]]
        return float(sum(np.array(r["assessed_s"])[keep]))

    w("| 病例 | 被评估 通道·小时 | > 500 µV | > 1000 µV | > 2000 µV | > 1000 µV 的那部分：在事件里 % | 在事件外 % | 在事件外的 > 1000 µV 占通道时间 % | 不算反相通道自己：> 1000 µV |")
    w("|---|---|---|---|---|---|---|---|---|")
    for k, rs in groups.items():
        a = sum(ssum(r["assessed_s"]) for r in rs)
        row = [sum(ssum(r["large_avg_ref_s"][t]) for r in rs) for t in ("500", "1000", "2000")]
        inside = sum(ssum(r["large_avg_ref_in_events_s"]["1000"]) for r in rs)
        outside = row[1] - inside
        big = sum(without_anti(r, "large_avg_ref_s", "1000") for r in rs)
        aa = sum(assessed_without_anti(r) for r in rs)
        w(f"| {k} | {a / 3600:.0f} | {pc(row[0], a)} | {pc(row[1], a)} | {pc(row[2], a)} | {pc(inside, row[1], 0)} | {pc(outside, row[1], 0)} | {pc(outside, a)} | {pc(big, aa)} |")
    w("")
    d = sum(ssum(r["high_amplitude_flag"]) for r in recs)
    w(f"对照：质量检测里“去掉公共信号（各通道按各自的增益）后幅值 > 1000 µV”的可疑标记占通道时间 {pc(d, tot_chan(recs))} %（这是检测副本上的判据，不是平均参考后的）。\n")
    # ---------------------------------------------------------------- the channels
    w("## 4. 各通道（全部记录合计，占该通道时间的 %）\n")
    names = recs[0]["names"]
    w("| 通道 | 平波 | 限幅样本 | 平均参考后 > 1000 µV | 被掩码（并集） |")
    w("|---|---|---|---|---|")
    T = tot_time(recs)
    rows = []
    for i, n in enumerate(names):
        rows.append((n, sum(r["flat"].get(n, 0) for r in recs), sum(r["clipped_sample_s"][r["names"].index(n)] for r in recs if n in r["names"]),
                     sum(r["large_avg_ref_s"]["1000"][r["names"].index(n)] for r in recs if n in r["names"]) / max(sum(r["assessed_s"][r["names"].index(n)] for r in recs if n in r["names"]), 1) * T,
                     sum(r["any_mask"].get(n, 0) for r in recs)))
    for n, f, c, l, m in rows:
        w(f"| {n} | {pc(f, T)} | {pc(c, T)} | {pc(l, T)} | {pc(m, T)} |")
    anti = {}
    for r in recs:
        for n in r["anti_phase"]:
            anti[n] = anti.get(n, 0) + 1
    w("")
    w(f"检出反相通道的记录数（全部）：{anti or '无'}。")
    w("")
    w("| 病例 | 有反相通道的记录 | 其中的通道（记录数） |")
    w("|---|---|---|")
    for k in [c for c in CASES if c in groups]:
        rs = groups[k]
        cnt = {}
        for r in rs:
            for n in r["anti_phase"]:
                cnt[n] = cnt.get(n, 0) + 1
        w(f"| {k} | {sum(1 for r in rs if r['anti_phase'])}/{len(rs)} | {', '.join(f'{n} {v}' for n, v in sorted(cnt.items(), key=lambda kv: -kv[1])) or '—'} |")
    w("")
    # ---------------------------------------------------------------- spread over the records
    w("## 5. 各记录之间差多少（占各自通道时间的 %，分位数）\n")
    w("| 项 | 中位数 | 90 % 分位 | 最大 | 超过 5 % 的记录数 |")
    w("|---|---|---|---|---|")
    def spread(label, fn):
        v = np.array([100 * fn(r) / (r["seconds"] * r["channels"]) for r in recs])
        w(f"| {label} | {np.median(v):.2f} | {np.percentile(v, 90):.2f} | {v.max():.2f} | {(v > 5).sum()} |")
    spread("平波", lambda r: ssum(r["flat"]))
    spread("采样落在限幅值上", lambda r: ssum(r["clipped_sample_s"]))
    spread("被掩码（并集）", lambda r: ssum(r["any_mask"]))
    spread("平均参考后 > 1000 µV", lambda r: ssum(r["large_avg_ref_s"]["1000"]) * (r["seconds"] * r["channels"]) / max(ssum(r["assessed_s"]), 1.0))
    for label, key in (("共模大摆幅（占记录时间）", "common_swing_s"), ("限幅事件（占记录时间）", "clip_episode_s")):
        v = np.array([100 * r[key] / r["seconds"] for r in recs])
        w(f"| {label} | {np.median(v):.2f} | {np.percentile(v, 90):.2f} | {v.max():.2f} | {(v > 5).sum()} |")
    w("")
    # ---------------------------------------------------------------- the worst: the averages above hide them
    w("## 6. 最严重的记录和通道（汇总的平均数会把它们冲淡）\n")
    w("**共模大摆幅占记录时间最多的记录**\n")
    w("| 记录 | 病例 | 共模大摆幅 | 限幅事件 | 两者并集 |")
    w("|---|---|---|---|---|")
    for r in sorted(recs, key=lambda r: -r["common_swing_s"] / r["seconds"])[:8]:
        w(f"| {r['id']} | {r['case']} | {pc(r['common_swing_s'], r['seconds'], 1)} % | {pc(r['clip_episode_s'], r['seconds'], 1)} % | {pc(r['either_event_s'], r['seconds'], 1)} % |")
    over = lambda x: sum(1 for r in recs if r["common_swing_s"] / r["seconds"] >= x)
    w(f"\n共模大摆幅占记录时间 ≥10 % 的记录有 {over(.1)} 条，≥20 % 的有 {over(.2)} 条（共 {len(recs)} 条）。\n")
    w("**某个通道在某条记录里贴着限幅值的时间最多的**（占该记录时间；“卡住”＝连续 ≥0.5 s 贴着限幅，会被置零）\n")
    w("| 记录 | 病例 | 通道 | 采样落在限幅值上 | 卡在限幅上（≥0.5 s） |")
    w("|---|---|---|---|---|")
    rows = []
    for r in recs:
        for i, n in enumerate(r["names"]):
            rows.append((r["clipped_sample_s"][i] / r["seconds"], r["stuck"].get(n, 0) / r["seconds"], r["id"], r["case"], n))
    for c, st, rid, case, n in sorted(rows, reverse=True)[:10]:
        w(f"| {rid} | {case} | {n} | {100 * c:.1f} % | {100 * st:.1f} % |")
    n20 = sum(1 for x in rows if x[0] >= .2)
    w(f"\n某个通道在某条记录里有 ≥20 % 的采样落在限幅值上的情形共 {n20} 个（共 {len(rows)} 个通道·记录），全部在 {sorted({x[3] for x in rows if x[0] >= .2})} 里。\n")
    (OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
