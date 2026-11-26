"""The report of the model-against-doctor comparison: tables for ``docs/p24_model_vs_doctor.md`` and a per-unit CSV (read only).

    .venv/Scripts/python.exe -X utf8 spikes/mvd_report.py            -> out/model_vs_doctor/report.md, units.csv
"""
import csv
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "spikes"))
from mvd_analyze import CASES, DEFAULT, OUT, SETTINGS, TAUS, auc, auc_ci, coverage_share, doctor_units, evaluate, gap, pct, window_scores  # noqa: E402

TAU_MAIN = 300
MERGE = 300.0  # doctor units closer than this (seconds) are one episode (the p5 "Sa" marks come every 40 s or so for half an hour); 0 = not merged
KINDS = {"span": "起止成对", "start": "只有起点", "end": "只有终点"}


def scans_of(detector):
    f = OUT / f"{detector}_scans.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def main():
    units, dur = doctor_units(MERGE)
    raw_units, _ = doctor_units(0.0)
    detectors = [d for d in ("EventNet", "DINO-EEG") if scans_of(d)]
    lines = []
    w = lines.append
    scans = {d: scans_of(d) for d in detectors}
    # ---------------------------------------------------------------- data
    hours = {c: sum(v for (cc, _), v in dur.items() if cc == c) / 3600 for c in CASES}
    allu = [u for us in units.values() for u in us]
    w("## 数据与医生标记\n")
    w(f"医生标记单位：相距不到 {MERGE:g} s 的合并成一段（从第一个的起点到最后一个的终点；成对的、只有起点的、只有终点的都一样）。表里“合并后”的列是下面所有表用的；“合并前”是原来的候选个数。\n")
    w("| 病例 | 记录数 | 小时 | 合并前的单位 | 合并后的单位（成对 / 只有起点 / 只有终点） | 有标记的记录数 |")
    w("|---|---|---|---|---|---|")
    for c in CASES:
        us = [u for (cc, _), x in units.items() if cc == c for u in x]
        n = sum(1 for (cc, _), x in units.items() if cc == c)
        w(f"| {c} | {n} | {hours[c]:.0f} | {sum(len(x) for (cc, _), x in raw_units.items() if cc == c)} | {len(us)}（{sum(u.kind == 'span' for u in us)} / {sum(u.kind == 'start' for u in us)} / {sum(u.kind == 'end' for u in us)}） | "
          f"{sum(1 for (cc, _), x in units.items() if cc == c and x)} |")
    w(f"| 合计 | {len(units)} | {sum(hours.values()):.0f} | {sum(len(x) for x in raw_units.values())} | {len(allu)}（{sum(u.kind == 'span' for u in allu)} / {sum(u.kind == 'start' for u in allu)} / {sum(u.kind == 'end' for u in allu)}） | "
      f"{sum(1 for x in units.values() if x)} |\n")
    # ---------------------------------------------------------------- main tables
    results, rows_default, events_default = {}, {}, {}
    for d in detectors:
        w(f"## {d}\n")
        evals = []
        for thr, minch in SETTINGS[d]:
            r, rows, ev = evaluate(d, thr, minch, scans[d], units, dur)
            results[(d, thr, minch)] = r
            evals.append((thr, minch, r))
            if (thr, minch) == DEFAULT[d]:
                rows_default[d], events_default[d] = rows, ev
        w("医生标记有多少被模型事件“找到”（括号里：标记放在记录的随机位置也会被找到的比例）：\n")
        w("| 阈值/最少通道 | 事件数 | 每 24 h | " + " | ".join(f"容差 {t} s" for t in TAUS) + " |")
        w("|---|---|---|" + "---|" * len(TAUS))
        for thr, minch, r in evals:
            mark = " ★" if (thr, minch) == DEFAULT[d] else ""
            w(f"| {thr}/{minch}{mark} | {r['events']} | {r['per24']:.1f} | " + " | ".join(f"{pct(r[f'recall_{t}'])}（{pct(r[f'chance_recall_{t}'])}）" for t in TAUS) + " |")
        w("\n模型事件有多少在医生标记附近（括号里：事件放在随机位置也会落在标记附近的比例）：\n")
        w("| 阈值/最少通道 | " + " | ".join(f"容差 {t} s" for t in TAUS) + " |")
        w("|---|" + "---|" * len(TAUS))
        for thr, minch, r in evals:
            mark = " ★" if (thr, minch) == DEFAULT[d] else ""
            w(f"| {thr}/{minch}{mark} | " + " | ".join(f"{pct(r[f'precision_{t}'])}（{pct(r[f'chance_{t}'])}）" for t in TAUS) + " |")
        w("")
    w("找到＝有模型事件落在容差以内；精确＝有医生标记落在容差以内的模型事件占比（下界：医生没标的不算对）。括号里的数是“随机基线”：召回的基线是每个医生标记所在的记录里，离某个模型事件不超过容差的时间占比（事件很多时随便放一个标记也会被找到）；精确的基线是整段记录时间里离某个医生标记不超过容差的占比（乱报的检测器的精确度）。★＝默认设置。\n")
    # ---------------------------------------------------------------- by kind and by case, delays
    # ---------------------------------------------------------------- without a threshold: how well the best score near a doctor mark separates it from elsewhere
    for d in detectors:
        w(f"## {d}：不设阈值，医生标记附近的最高分和随机位置的最高分能分开吗\n")
        w("取每个医生标记单位附近（容差内）模型给出的最高分，和同样长度的窗口放在离所有医生标记都超过 2 倍容差的随机位置上的最高分比较；AUC＝标记处的分数高于随机位置的概率（0.5＝分不开，1＝完全分开），括号里是 90% 自助区间。\n")
        w("| 容差 | 全部 | " + " | ".join(CASES) + " |")
        w("|---|---|" + "---|" * len(CASES))
        for tau in (0, 60, 300):
            pos, neg = window_scores(d, scans[d], units, dur, float(tau))
            lo, hi = auc_ci([x for _, x in pos], [x for _, x in neg])
            cells = []
            for c in CASES:
                pc, nc = [x for k, x in pos if k == c], [x for k, x in neg if k == c]
                cells.append(f"{auc(pc, nc):.2f}（{len(pc)}）" if len(pc) and len(nc) else "—")
            w(f"| {tau} s | {auc([x for _, x in pos], [x for _, x in neg]):.2f}（{lo:.2f}–{hi:.2f}；{len(pos)} 个标记、{len(neg)} 个随机窗口） | " + " | ".join(cells) + " |")
        w("")
    for d in detectors:
        rows = rows_default[d]
        thr, minch = DEFAULT[d]
        w(f"## {d} 默认设置（{thr}/{minch}）：按医生标记的类型、按病例、延迟\n")
        w("| 医生标记单位 | 个数 | " + " | ".join(f"容差 {t} s 召回" for t in TAUS) + " |")
        w("|---|---|" + "---|" * len(TAUS))
        for k, name in KINDS.items():
            sel = [g for u, g, _ in rows if u.kind == k]
            w(f"| {name} | {len(sel)} | " + " | ".join(pct(np.mean([g <= t for g in sel])) if sel else "—" for t in TAUS) + " |")
        w("")
        w(f"| 病例 | 医生单位 | 找到（容差 {TAU_MAIN} s；括号：随机基线） | 模型事件 | 精确（括号：随机基线） | 事件/24 h |")
        w("|---|---|---|---|---|---|")
        for c in CASES:
            sel = [g for u, g, _ in rows if u.case == c]
            evs = [(s, e) for (cc, rid), es in events_default[d].items() if cc == c for s, e, _ in es]
            hit, cov_u, cov_t = 0, [], 0.0
            for (cc, rid), es in events_default[d].items():
                if cc != c:
                    continue
                for s, e, _ in es:
                    hit += any(gap(u.a, u.b, s, e) <= TAU_MAIN for u in units[(cc, rid)])
                span = [type("E", (), dict(a=s, b=e)) for s, e, _ in es]
                cov_u += [coverage_share(span, dur[(cc, rid)], TAU_MAIN) / dur[(cc, rid)]] * len(units[(cc, rid)])
                cov_t += coverage_share(units[(cc, rid)], dur[(cc, rid)], TAU_MAIN)
            w(f"| {c} | {len(sel)} | {pct(np.mean([g <= TAU_MAIN for g in sel])) if sel else '—'}（{pct(np.mean(cov_u)) if cov_u else '—'}） | {len(evs)} | "
              f"{pct(hit / len(evs)) if evs else '—'}（{pct(cov_t / (hours[c] * 3600))}） | {len(evs) / hours[c] * 24:.1f} |")
        w("")
        delays = np.array([dl for u, g, dl in rows if g <= TAU_MAIN and not np.isnan(dl)])
        if len(delays):
            q = np.percentile(delays, [10, 25, 50, 75, 90])
            w(f"匹配上的单位（容差 {TAU_MAIN} s）里，模型事件起点减医生标记时间（秒；负＝模型更早）：10/25/50/75/90 % 分位 = " + " / ".join(f"{x:.0f}" for x in q) + f"；模型更早的占 {100 * np.mean(delays < 0):.0f}%。\n")
    # ---------------------------------------------------------------- two models together
    if len(detectors) == 2:
        a, b = detectors
        w("## 两个模型合起来看（默认设置，容差 %d s）\n" % TAU_MAIN)
        ka = {(u.case, u.rid, u.a, u.b, u.text): g for u, g, _ in rows_default[a]}
        kb = {(u.case, u.rid, u.a, u.b, u.text): g for u, g, _ in rows_default[b]}
        both = [(ka[k] <= TAU_MAIN, kb[k] <= TAU_MAIN) for k in ka if k in kb]
        n = len(both)
        w(f"医生单位 {n} 个：两个模型都命中 {sum(x and y for x, y in both)}，只有 {a} {sum(x and not y for x, y in both)}，只有 {b} {sum(y and not x for x, y in both)}，都没有 {sum(not x and not y for x, y in both)}。\n")
        agree = 0
        tot = 0
        for key, ea in events_default[a].items():
            eb = events_default[b].get(key, [])
            for s, e, _ in ea:
                tot += 1
                agree += any(gap(s, e, s2, e2) <= TAU_MAIN for s2, e2, _ in eb)
        w(f"{a} 的 {tot} 个事件里有 {agree} 个（{100 * agree / max(tot, 1):.0f}%）在 {TAU_MAIN} s 以内有 {b} 的事件。\n")
    # ---------------------------------------------------------------- merged against not merged
    w("## 合并前后对照（默认设置）\n")
    w("| 模型 | 医生单位 | 重叠：找到（随机） | ±30 s：找到（随机） | ±300 s：找到（随机） | 精确 重叠 / ±300 s（随机） |")
    w("|---|---|---|---|---|---|")
    for d in detectors:
        thr, minch = DEFAULT[d]
        for label, us in (("合并前", raw_units), (f"合并（{MERGE:g} s）", units)):
            r, rows, _ = evaluate(d, thr, minch, scans[d], us, dur)
            w(f"| {d} {thr}/{minch} {label} | {r['units']} | {pct(r['recall_0'])}（{pct(r['chance_recall_0'])}） | {pct(r['recall_30'])}（{pct(r['chance_recall_30'])}） | "
              f"{pct(r['recall_300'])}（{pct(r['chance_recall_300'])}） | {pct(r['precision_0'])}（{pct(r['chance_0'])}） / {pct(r['precision_300'])}（{pct(r['chance_300'])}） |")
    w("")
    (OUT / "report.md").write_text("\n".join(lines), encoding="utf-8")
    # ---------------------------------------------------------------- the CSV of every doctor unit
    with open(OUT / "units.csv", "w", encoding="utf-8-sig", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["case", "record", "kind", "start_s", "end_s", "text", "uncertain"] + [f"{d}_gap_s" for d in detectors] + [f"{d}_delay_s" for d in detectors])
        by = {d: {(u.case, u.rid, u.a, u.b, u.text): (g, dl) for u, g, dl in rows_default[d]} for d in detectors}
        for (c, rid), us in units.items():
            for u in us:
                k = (u.case, u.rid, u.a, u.b, u.text)
                if not all(k in by[d] for d in detectors):
                    continue
                wr.writerow([c, rid, u.kind, f"{u.a:.1f}", f"{u.b:.1f}", u.text, int(u.uncertain)] + [("" if np.isinf(by[d][k][0]) else f"{by[d][k][0]:.0f}") for d in detectors]
                            + [("" if np.isnan(by[d][k][1]) else f"{by[d][k][1]:.0f}") for d in detectors])
    print("\n".join(lines))


if __name__ == "__main__":
    main()
