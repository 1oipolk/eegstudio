"""P27: annotated figures of the first-round bad-channel rules (docs/p27_bad_channel_parameters.md). Every curve and every interval comes from the real engine run
over the mock records of ``p27_mock.py``; the thresholds are read from ``default.toml``.

    PYTHONPATH=src ../prep/.venv/Scripts/python.exe -X utf8 spikes/p27_bad_channel_figs.py [fig1 fig2 ...]
"""
from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402
from scipy import signal  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
import p27_mock as M  # noqa: E402
from eegstudio.pipeline.masks import annotated  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "docs" / "p27_figures"
OUT.mkdir(parents=True, exist_ok=True)
Q = M.make_config(M.NAMES)["quality"]  # the application's default thresholds

plt.rcParams.update({"font.family": ["Microsoft YaHei", "DejaVu Sans"], "axes.unicode_minus": False, "font.size": 10, "axes.spines.top": False,
                     "axes.spines.right": False, "axes.titlesize": 11, "axes.titleweight": "bold", "figure.dpi": 100, "savefig.dpi": 150})
INK, MUTED = "#222222", "#6b6b6b"
SIG = "#34495e"  # the signal
THR = "#0072b2"  # a threshold / a parameter
MASK = "#c0392b"  # mask: invalid, zeroed / interpolated
FLAG = "#e69f00"  # flag: suspect, the signal is kept
GOOD = "#2e8b57"
BOX = dict(fc="white", ec="none", alpha=0.75, pad=1.2)


# ------------------------------------------------------------------------------------------------ annotation helpers
def dim_h(ax, x0, x1, y, text, color=INK, dy=0.0, size=9, va="bottom", **kw):
    """A horizontal dimension: a double-headed arrow from x0 to x1 at height y with its label."""
    ax.annotate("", xy=(x1, y), xytext=(x0, y), arrowprops=dict(arrowstyle="<->", color=color, lw=1.2, shrinkA=0, shrinkB=0), annotation_clip=False, **kw)
    ax.text((x0 + x1) / 2, y + dy, text, ha="center", va=va, color=color, fontsize=size, fontweight="bold", clip_on=False, bbox=BOX)


def dim_v(ax, x, y0, y1, text, color=INK, dx=0.0, size=9, ha="left"):
    ax.annotate("", xy=(x, y1), xytext=(x, y0), arrowprops=dict(arrowstyle="<->", color=color, lw=1.2, shrinkA=0, shrinkB=0), annotation_clip=False)
    ax.text(x + dx, (y0 + y1) / 2, text, ha=ha, va="center", color=color, fontsize=size, fontweight="bold", clip_on=False, bbox=BOX)


def note(ax, x, y, text, color=INK, size=9, ha="left", va="center", arrow_to=None, **kw):
    if arrow_to is not None:
        ax.annotate(text, xy=arrow_to, xytext=(x, y), ha=ha, va=va, color=color, fontsize=size, annotation_clip=False,
                    arrowprops=dict(arrowstyle="-|>", color=color, lw=1.0, shrinkA=2, shrinkB=2), **kw)
    else:
        ax.text(x, y, text, ha=ha, va=va, color=color, fontsize=size, clip_on=False, bbox=BOX, **kw)


def vline(ax, x, color=MUTED, ls=":", lw=1.0, **kw):
    ax.axvline(x, color=color, ls=ls, lw=lw, **kw)


def hline(ax, y, label=None, color=THR, x=None, size=9, ls="--"):
    ax.axhline(y, color=color, ls=ls, lw=1.2)
    if label:
        ax.text(ax.get_xlim()[1] if x is None else x, y, label, color=color, fontsize=size, ha="right", va="bottom", fontweight="bold")


def span(ax, a, b, color, alpha=0.18, label=None, ymin=0, ymax=1):
    ax.axvspan(a, b, ymin=ymin, ymax=ymax, color=color, alpha=alpha, lw=0, label=label)


def title(fig, text, sub=None):
    fig.text(0.01, 0.995, text, ha="left", va="top", fontsize=14, fontweight="bold", color=INK)
    if sub:
        fig.text(0.01, 0.962, sub, ha="left", va="top", fontsize=9.5, color=MUTED)


def save(fig, name):
    p = OUT / name
    fig.savefig(p, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("wrote", p)


def shown(items):
    """The intervals as the application shows them (a mask reaches back by its lead): (start, end, gate_start)."""
    return [(r["start"], r["end"], r.get("gate_start", r["start"])) for r in annotated(items)]


def merged(rows, gap=1e-6):
    """Rows of one kind (consecutive 1 s updates) as intervals."""
    out = []
    for a, b in sorted(rows):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def only(items, channel=None, reason=None):
    return [r for r in items if (channel is None or r["channel"] == channel) and (reason is None or reason in r["reason"].split(";"))]


# ------------------------------------------------------------------------------------------------ fig 0: the two rounds
def fig0():
    fig, ax = plt.subplots(figsize=(14, 7.6))
    ax.set_xlim(0, 14.4)
    ax.set_ylim(0, 7.6)
    ax.axis("off")
    title(fig, "第一轮质量检测：哪些规则在哪个信号上判、判了以后做什么", "颜色与产品里一致：红＝掩码（无效，置零/插值），琥珀＝可疑标记（信号保留），灰＝只影响校准/平均参考")

    def box(x, y, w, h, head, lines, color):
        ax.add_patch(Rectangle((x, y), w, h, fc="white", ec=color, lw=2))
        ax.text(x + 0.15, y + h - 0.15, head, fontsize=11, fontweight="bold", color=color, va="top")
        ax.text(x + 0.15, y + h - 0.6, "\n".join(lines), fontsize=9, color=INK, va="top", linespacing=1.6)

    ax.add_patch(Rectangle((0.2, 3.3), 1.6, 1.2, fc="#eef1f4", ec=SIG, lw=2))
    ax.text(1.0, 3.9, "原始记录\n500 Hz\n每通道 µV", ha="center", va="center", fontsize=11, fontweight="bold", color=SIG)
    for y in (5.85, 1.6):
        ax.annotate("", xy=(2.4, y), xytext=(1.8, 3.9), arrowprops=dict(arrowstyle="-|>", color=MUTED, lw=1.5))
    W = 3.8
    xs = (2.4, 6.4, 10.4)
    ax.text(2.4, 7.4, "第一轮 A：原始信号（不滤波）上判", fontsize=11, fontweight="bold", color=INK)
    box(xs[0], 5.2, W, 1.95, "① 平直", ["相邻采样差 ≤ 0.05 µV 连续 ≥ 2 s", "→ 掩码（红）", "解除前再保持 3 个更新（3 s）"], MASK)
    box(xs[1], 5.2, W, 1.95, "② 单通道限幅", ["采样贴在限幅值（±3150 µV，3 计数内）", "连续 ≥ 0.5 s 卡住 → 掩码（红）", "更短 → 只标记（琥珀）"], MASK)
    box(xs[2], 5.2, W, 1.95, "③ 非有限值", ["NaN / Inf → 掩码（红）", "（转换失败、读盘错误）"], MASK)
    ax.text(2.4, 4.9, "全头事件：所有通道同时受影响，信号保留，只标记", fontsize=10.5, fontweight="bold", color=INK)
    box(xs[0], 3.05, W, 1.65, "④ 共模大摆幅", ["公共信号（各通道逐点中位数）", "2 s 窗内峰峰值 > 2000 µV", "→ 全部通道标琥珀"], FLAG)
    box(xs[1], 3.05, W, 1.65, "⑤ 全头限幅事件", ["≥ 一半通道在同一样本限幅", "→ 全部通道标琥珀", "（相距 < 1 s 合并，末尾再延 1 s）"], FLAG)
    ax.text(2.4, 2.75, "第一轮 B：检测副本上判（0.5 Hz 高通 + 50 Hz 陷波，再按各通道增益去掉公共信号；真实信号不动）", fontsize=10.5, fontweight="bold", color=INK)
    box(xs[0], 0.15, W, 2.35, "⑥ 幅值 / 跳变", ["2 s 窗内 |x| 最大 > 1000 µV → 高幅", "相邻采样最大跳变 > 200 µV → 跳变", "高幅单独成立 → 琥珀"], FLAG)
    box(xs[1], 0.15, W, 2.35, "⑦ 形态异常", ["std < 0.1 µV；工频占比 > 0.3；", "对数 std 或高频比的稳健 z > 5", "且（相关 < 0.4 或另一项也异常）", "→ 只进“校准排除”（灰）"], MUTED)
    box(xs[2], 0.15, W, 2.35, "⑧ 反相通道", ["通道对公共信号的增益 < −0.5", "（公共信号 ≥ 500 µV 摆动的窗里，", "至少 5 个，取中位数）", "→ 不进平均参考的平均、不作供体"], MUTED)
    save(fig, "fig0_overview.png")


# ------------------------------------------------------------------------------------------------ fig 1: flat
def fig1():
    x = M.quantize(M.background(16, 1))
    i = M.NAMES.index("C3")
    t0, t1 = 5.3, 10.0  # a flat start that is not on the 1 s grid, as in real life
    a, b = int(round(t0 * M.FS)), int(round(t1 * M.FS))
    x[i, a:b] = x[i, a]
    qc, _ = M.run(x)
    flat_rows = only(qc.masks, "C3", "flat")
    hold_rows = only(qc.masks, "C3", "recovery_hold")
    first = (annotated(flat_rows)[0]["start"],)
    gate, flat_end, hold_end = flat_rows[0]["start"], flat_rows[-1]["end"], hold_rows[-1]["end"]
    t = np.arange(x.shape[1]) / M.FS
    fig = plt.figure(figsize=(13, 9.6))
    gs = fig.add_gridspec(2, 2, height_ratios=[1.7, 1], hspace=0.38, wspace=0.2)
    ax = fig.add_subplot(gs[0, :])
    title(fig, "平直：电极脱落 / 线缆断开", f"参数：flat_tolerance_uv = {Q['flat_tolerance_uv']} µV，flat_seconds = {Q['flat_seconds']} s，step_seconds = {Q['step_seconds']} s（决策间隔），recovery_updates = {Q['recovery_updates']}")
    ax.plot(t, x[i], color=SIG, lw=0.8)
    ax.set_xlim(0, 16)
    ax.set_ylim(-120, 135)
    ax.set_yticks([-50, 0, 50])
    ax.set_xlabel("时间 / s")
    ax.set_ylabel("C3 / µV")
    span(ax, first[0], flat_end, MASK, 0.16)
    span(ax, flat_end, hold_end, MASK, 0.07)
    for xx in (t0, t0 + Q["flat_seconds"]):
        ax.plot([xx, xx], [-60, 112], color=MUTED, ls=":", lw=1)
    ax.plot([gate, gate], [-100, 112], color=MASK, lw=1.6)
    # the dimensions
    dim_h(ax, t0, t1, 70, f"实际平直 {t1 - t0:.1f} s（从 {t0} s 到 {t1} s）", SIG, dy=4)
    dim_h(ax, t0, t0 + Q["flat_seconds"], 95, f"flat_seconds = {Q['flat_seconds']:.0f} s：平直够长，判定成立（{t0 + Q['flat_seconds']:.1f} s）", THR, dy=4)
    dim_h(ax, t0 + Q["flat_seconds"], gate, 118, f"等下一次更新 {gate - t0 - Q['flat_seconds']:.1f} s（更新间隔 {Q['step_seconds']} s）", MUTED, dy=4)
    dim_h(ax, first[0], gate, -72, f"lead：显示的掩码回溯 {gate - first[0]:.1f} s，到平直起点", MASK, dy=-4, va="top")
    dim_h(ax, gate, flat_end, -100, f"门控：从决策点 {gate:.1f} s 起处理不再信任此通道", MASK, dy=-4, va="top")
    dim_h(ax, flat_end, hold_end, -72, f"恢复保持 {Q['recovery_updates']} 个更新\n（连续无问题才解除）", MASK, dy=-4, va="top")
    ax.text(gate + 0.08, 112, "决策点", color=MASK, fontsize=9, fontweight="bold", va="center")
    ax.text(0.2, 112, "深红＝掩码（平直）  浅红＝恢复保持", color=MASK, fontsize=9, va="center")

    axz = fig.add_subplot(gs[1, 0])
    lo, hi = a - 8, a + 8
    s = np.arange(lo, hi)
    axz.step(s, x[i, lo:hi], where="post", color=SIG, lw=1.0)
    axz.plot(s, x[i, lo:hi], "o", color=SIG, ms=4)
    v = x[i, a]
    axz.axhspan(v - Q["flat_tolerance_uv"], v + Q["flat_tolerance_uv"], color=THR, alpha=0.25, lw=0)
    vline(axz, a - 0.5, color=MASK, ls="-")
    axz.set_ylim(-1, 24)
    axz.set_title("放大：平直起点附近的 16 个样本")
    axz.set_xlabel("样本序号（500 Hz，每个样本 2 ms）")
    axz.set_ylabel("µV")
    axz.text(a - 0.9, 22.3, "红线左：正常 EEG，相邻样本差几 µV，远大于 0.05", color=SIG, fontsize=9, ha="right", va="center")
    axz.text(a + 0.2, 12, "红线右：平直\n相邻样本差 = 0\n（蓝带 = ±0.05 µV 容差）", color=MASK, fontsize=9, ha="left", va="center", fontweight="bold")

    axs = fig.add_subplot(gs[1, 1])
    z = np.arange(8)
    base = x[i, a]
    vals = base + np.array([0, 0, 0, 1, 0, 0, -1, 0]) * M.GAIN
    axs.step(z, vals, where="post", color=SIG, lw=1.0)
    axs.plot(z, vals, "o", color=SIG, ms=5)
    axs.axhline(base, color=MUTED, lw=0.6)
    axs.axhspan(base - Q["flat_tolerance_uv"], base + Q["flat_tolerance_uv"], color=THR, alpha=0.25, lw=0)
    dim_v(axs, 3.5, base, base + M.GAIN, "", INK)
    axs.text(4.25, base + 0.14, f"← 1 个 ADC 步长 = {M.GAIN:.4f} µV", color=INK, fontsize=9, fontweight="bold", va="center")
    dim_v(axs, -0.6, base - Q["flat_tolerance_uv"], base + Q["flat_tolerance_uv"], "", THR)
    axs.text(-0.4, base + 0.17, f"容差带 ±{Q['flat_tolerance_uv']} µV（蓝）= 半个步长", color=THR, fontsize=9, fontweight="bold", va="center")
    axs.set_xlim(-1.2, 8)
    axs.set_ylim(base - 0.2, base + 0.24)
    axs.set_title("放大：为什么容差取 0.05 µV（半个 ADC 步长）")
    axs.set_xlabel("样本序号")
    axs.set_ylabel("µV")
    axs.text(7.8, base - 0.17, "差一个计数（0.0977）> 0.05，就不算平直；\n所以“平直”＝ 相邻样本的数字完全相同", color=INK, fontsize=9, ha="right", va="bottom")
    save(fig, "fig1_flat.png")


# ------------------------------------------------------------------------------------------------ fig 2: a channel stuck at the rail
def _clip_items(x, hold=None):
    """The plateaus the real ClipTracker finds on the record (before the whole-head episodes / stuck-run rules)."""
    from eegstudio.pipeline.engine.channel_quality import ClipTracker, estimate_clip_limits

    limits, info = estimate_clip_limits(lambda a, b: x[:, a:b], x.shape[1], M.FS, M.adc_limits([M.GAIN] * len(x)), tolerance_counts=int(Q["clip_tolerance_counts"]))
    ct = ClipTracker(M.FS, M.NAMES[: len(x)], limits, Q["clip_hold_seconds"] if hold is None else hold, Q["clip_min_samples"], Q["clip_episode_fraction"], Q["clip_episode_hold_seconds"])
    ct.feed(x)
    return ct, ct.finish(), limits, info


def fig2():
    x, meta = M.stuck_clip()
    qc, _ = M.run(x)
    ct, found, limits, info = _clip_items(x)
    i = M.NAMES.index("Cz")
    t = np.arange(x.shape[1]) / M.FS
    lvl = info["level_uv"]
    mask = only(qc.masks, "Cz", "saturation")[0]
    flag = only(qc.flags, "Cz", "saturation")[0]
    mask_shown = annotated([mask])[0]
    pl = [r for r in found if r["channel"] == "Cz"]
    run = [r for r in pl if r["start"] > 6]
    fig = plt.figure(figsize=(13, 9.4))
    gs = fig.add_gridspec(2, 2, height_ratios=[1.5, 1], hspace=0.5, wspace=0.22)
    ax = fig.add_subplot(gs[0, :])
    title(fig, "限幅：单个通道贴在限幅值上", f"参数：限幅值 ±{lvl:.0f} µV（{info['level_counts']} 计数，从记录里估计），clip_tolerance_counts = {Q['clip_tolerance_counts']}，clip_min_samples = {Q['clip_min_samples']}，clip_hold_seconds = {Q['clip_hold_seconds']} s，clip_channel_min_seconds = {Q['clip_channel_min_seconds']} s，合并间隔 {Q['clip_episode_hold_seconds']} s")
    ax.plot(t, x[i], color=SIG, lw=0.8)
    ax.set_xlim(0, 16)
    ax.set_ylim(-5600, 6800)
    ax.set_xlabel("时间 / s")
    ax.set_ylabel("Cz / µV")
    for s_ in (1, -1):
        ax.axhline(s_ * lvl, color=THR, ls="--", lw=1.2)
    ax.text(15.9, lvl + 90, f"限幅值 +{lvl:.0f} µV", color=THR, fontsize=9, fontweight="bold", ha="right", va="bottom")
    dim_v(ax, 0.6, 0, lvl, f"{lvl:.0f} µV\n（{info['level_counts']} 计数）", THR, dx=0.12)
    for r in pl:
        ax.plot([r["start"], r["end"]], [lvl, lvl], color=FLAG, lw=4, solid_capstyle="butt")
    span(ax, flag["start"], flag["end"], FLAG, 0.3)
    span(ax, mask_shown["start"], mask_shown["end"], MASK, 0.16)
    ax.plot([mask["start"]] * 2, [-5000, 6000], color=MASK, lw=1.6)
    note(ax, 3.15, 6150, f"短限幅 {flag['end'] - flag['start']:.2f} s < {Q['clip_channel_min_seconds']} s\n→ 只标记（琥珀），信号保留", FLAG, ha="center", va="bottom", fontweight="bold")
    dim_h(ax, mask_shown["start"], mask["start"], 4900, f"lead {Q['clip_channel_min_seconds']} s", MASK, dy=80)
    dim_h(ax, mask_shown["start"], mask["end"], 5900, f"连续卡住 {mask['end'] - mask_shown['start']:.1f} s ≥ {Q['clip_channel_min_seconds']} s → 掩码（红）", MASK, dy=80)
    note(ax, mask["end"] + 0.25, -1500, f"门控从 {mask['start']:.2f} s 起\n（卡住起点 {mask_shown['start']:.2f} s\n+ {Q['clip_channel_min_seconds']} s：到这时才\n知道它是卡住的；\n显示的掩码回溯到起点）", MASK, va="center")
    gap = run[1]["start"] - run[0]["end"]
    dim_h(ax, run[0]["end"], run[1]["start"], 3800, "", MUTED)
    note(ax, 6.8, 4350, f"平台间隔 {gap:.2f} s < {Q['clip_episode_hold_seconds']} s → 并成同一次卡住", MUTED, ha="right", va="bottom", arrow_to=((run[0]["end"] + run[1]["start"]) / 2, 3850))
    note(ax, 0.2, -4600, "琥珀粗线 = 每个“平台”（≥ 2 个连续限幅样本 + 后延 0.1 s）", FLAG)

    # zoom 1: one plateau
    p0 = run[0]
    axz = fig.add_subplot(gs[1, 0])
    lo, hi = int((p0["start"] - 0.12) * M.FS), int((p0["end"] + 0.12) * M.FS)
    s = t[lo:hi]
    axz.plot(s, x[i, lo:hi], "o-", color=SIG, ms=2.5, lw=0.8)
    axz.axhline(lvl, color=THR, ls="--", lw=1.2)
    axz.set_ylim(300, lvl + 1050)
    a_ = p0["start"]
    last_clip = p0["end"] - Q["clip_hold_seconds"]
    axz.plot([a_, p0["end"]], [lvl + 150, lvl + 150], color=FLAG, lw=4, solid_capstyle="butt")
    dim_h(axz, a_, last_clip, lvl + 240, f"平台 {1000 * (last_clip - a_):.0f} ms\n（{round((last_clip - a_) * M.FS)} 个样本 ≥ 2）", INK, dy=10, size=8.5)
    axz.text(p0["end"] + 0.02, lvl + 330, f"琥珀条 = 平台 + 后延 {Q['clip_hold_seconds']} s", color=FLAG, fontsize=8.5, fontweight="bold", va="center")
    axz.set_xlim(a_ - 0.12, p0["end"] + 0.12)
    axz.set_title("放大：一个平台")
    axz.set_xlabel("时间 / s")
    axz.set_ylabel("µV")

    # zoom 2: the tolerance
    axt = fig.add_subplot(gs[1, 1])
    k = int(round(((p0["start"] + p0["end"] - Q["clip_hold_seconds"]) / 2) * M.FS))
    z0 = k - 7
    ss = np.arange(z0, z0 + 14)
    axt.plot(ss, x[i, z0:z0 + 14], "o", color=SIG, ms=5)
    hi_ = limits[0][1]
    tol = limits[0][2]
    axt.axhline(hi_, color=THR, ls="--", lw=1.2)
    axt.axhspan(hi_ - tol, hi_ + 6 * M.GAIN, color=THR, alpha=0.2, lw=0)
    axt.set_ylim(hi_ - 6 * M.GAIN, hi_ + 6 * M.GAIN)
    axt.ticklabel_format(useOffset=False, style="plain")
    dim_v(axt, z0 + 1, hi_ - tol, hi_, "", THR)
    axt.text(z0 + 1.4, hi_ - tol / 2, f"容差 {Q['clip_tolerance_counts']} 计数 = {tol:.2f} µV", color=THR, fontsize=9, fontweight="bold", va="center")
    axt.text(z0 + 13.3, hi_ + 1.3 * M.GAIN, f"限幅值 {hi_:.1f} µV", color=THR, fontsize=9, fontweight="bold", ha="right")
    axt.set_title(f"放大：样本落进蓝带（限幅值以下 {Q['clip_tolerance_counts']} 个计数内）就算“贴着限幅”")
    axt.set_xlabel("样本序号")
    axt.set_ylabel("µV")
    save(fig, "fig2_clip_stuck.png")


# ------------------------------------------------------------------------------------------------ fig 3: whole-head swing (common mode)
def fig3():
    x, meta = M.head_swing(1800)
    qc, _ = M.run(x)
    thr = Q["common_mode_ptp_uv"]
    fs = M.FS
    t = np.arange(x.shape[1]) / fs
    common = np.median(x, axis=0)
    rows = only(qc.flags, "Cz", "common_mode")
    decisions = np.arange(2.0, x.shape[1] / fs + 1e-9, Q["step_seconds"])
    ptp = np.array([np.ptp(common[int(round((d - 2) * fs)):int(round(d * fs))]) for d in decisions])
    flagged = {round(r["start"], 3) for r in rows}
    assert {round(float(d), 3) for d, p in zip(decisions, ptp) if p > thr} == flagged, "the figure's rule must give the engine's decisions"
    d1 = min(flagged)
    w = common[int(round((d1 - 2) * fs)):int(round(d1 * fs))]
    far = np.flatnonzero(np.abs(w - np.median(w)) > thr / 4)
    t_lead = d1 - (len(w) - far[0]) / fs
    flag_shown = annotated(rows)
    f0, f1 = min(r["start"] for r in flag_shown), max(r["end"] for r in flag_shown)
    fig = plt.figure(figsize=(13, 8.4))
    gs = fig.add_gridspec(2, 1, height_ratios=[1.6, 1], hspace=0.42)
    ax = fig.add_subplot(gs[0])
    title(fig, "共模大摆幅：所有通道一起摆（参考电极 / 大幅度动作）", f"参数：common_mode_ptp_uv = {thr} µV，窗口 {Q['window_seconds']} s，更新间隔 {Q['step_seconds']} s；公共信号 = 各通道逐点取中位数")
    for ch in ("Fp1", "Cz", "O2"):
        ax.plot(t, x[M.NAMES.index(ch)], lw=0.5, color="#b8c2cc")
    ax.plot(t, common, lw=1.3, color=SIG)
    ax.text(0.3, 1450, "灰：Fp1 / Cz / O2（每个通道都带着这个摆动）", color=MUTED, fontsize=9)
    ax.text(0.3, 1150, "深：公共信号（中位数）", color=SIG, fontsize=9, fontweight="bold")
    ax.set_xlim(0, 18)
    ax.set_ylim(-3600, 2600)
    ax.set_xlabel("时间 / s")
    ax.set_ylabel("µV")
    span(ax, f0, f1, FLAG, 0.22)
    ax.add_patch(Rectangle((d1 - 2, w.min()), 2, np.ptp(w), fill=False, ec=INK, lw=1.4, ls="-"))
    xr = d1 + 0.15
    dim_v(ax, xr, w.min(), w.max(), f"实测 p-p = {np.ptp(w):.0f} µV", INK, dx=0.15)
    dim_v(ax, xr + 0.1 + 2.2, w.min(), w.min() + thr, f"阈值 {thr} µV", THR, dx=0.15)
    ax.plot([xr, xr + 2.3], [w.min() + thr] * 2, color=THR, ls="--", lw=1)
    dim_h(ax, d1 - 2, d1, w.min() - 330, f"窗口 {Q['window_seconds']} s（到决策点 {d1:.0f} s）", INK, dy=-30, va="top")
    ax.plot([t_lead, t_lead], [-3000, 2200], color=MUTED, ls=":", lw=1.2)
    note(ax, t_lead - 0.1, -3100, f"{t_lead:.2f} s：公共信号第一次偏离中位数\n> 阈值/4 = {thr / 4:.0f} µV；标记回溯到这里（lead）", MUTED, ha="right", va="center")
    note(ax, f1 - 0.1, 2250, f"琥珀 = 共模大摆幅标记（{f0:.1f}–{f1:.1f} s，全部通道，信号保留）", FLAG, ha="right", va="center", fontweight="bold")
    ax2 = fig.add_subplot(gs[1])
    colors = [FLAG if p > thr else "#b8c2cc" for p in ptp]
    ax2.bar(decisions, ptp, width=0.8, color=colors, align="edge")
    ax2.axhline(thr, color=THR, ls="--", lw=1.2)
    ax2.text(0.3, thr + 60, f"阈值 {thr} µV", color=THR, fontsize=9, fontweight="bold")
    ax2.set_xlim(0, 18)
    ax2.set_xlabel("决策时间 / s（每 1 s 一次，窗口 2 s，相邻窗口重叠）")
    ax2.set_ylabel("窗口内公共信号 p-p / µV")
    ax2.set_title("每次更新的 p-p：超过阈值的更新 → 琥珀")
    save(fig, "fig3_common_swing.png")


# ------------------------------------------------------------------------------------------------ fig 4: whole-head clip episode
def fig4():
    x, meta = M.head_swing(4500)
    ct, found, limits, info = _clip_items(x)
    fs = M.FS
    t = np.arange(x.shape[1]) / fs
    lo, hi = ct.lo, ct.hi
    clip = (x <= lo[:, None]) | (x >= hi[:, None])
    count = clip.sum(axis=0)
    need = ct.need
    ep = ct.episodes[0]
    runs = np.flatnonzero(np.diff(np.r_[0, (count >= need).astype(int), 0]))
    starts, ends = runs[::2] / fs, runs[1::2] / fs
    gap_max = float(np.max(starts[1:] - ends[:-1]))
    lvl = info["level_uv"]
    fig = plt.figure(figsize=(13, 8.6))
    gs = fig.add_gridspec(2, 1, height_ratios=[1.3, 1], hspace=0.4)
    ax = fig.add_subplot(gs[0])
    title(fig, "全头限幅事件：一半以上通道在同一个样本限幅", f"参数：clip_episode_fraction = {Q['clip_episode_fraction']}（{len(x)} 个通道中至少 {need} 个），clip_episode_hold_seconds = {Q['clip_episode_hold_seconds']} s，限幅值 ±{lvl:.0f} µV")
    for k in range(len(x)):
        ax.plot(t, x[k], lw=0.5, color="#b8c2cc")
    ax.plot(t, x[M.NAMES.index("Cz")], lw=1.0, color=SIG)
    for s_ in (1, -1):
        ax.axhline(s_ * lvl, color=THR, ls="--", lw=1.2)
    ax.text(17.9, lvl + 80, f"限幅值 ±{lvl:.0f} µV", color=THR, fontsize=9, fontweight="bold", ha="right", va="bottom")
    ax.set_xlim(0, 18)
    ax.set_ylim(-4600, 4600)
    ax.set_ylabel("µV（19 个通道叠加）")
    ax.text(0.3, -3900, "灰：19 个通道，深：Cz（每个通道都被同一个摆动推到限幅）", color=MUTED, fontsize=9)
    span(ax, ep[0], ep[1], FLAG, 0.22)
    ax2 = fig.add_subplot(gs[1], sharex=ax)
    ax2.fill_between(t, count, step="mid", color=SIG, alpha=0.7, lw=0)
    ax2.axhline(need, color=THR, ls="--", lw=1.2)
    ax2.text(0.3, need + 0.5, f"至少 {need} 个通道同时限幅（{Q['clip_episode_fraction']} × {len(x)} 向上取整）", color=THR, fontsize=9, fontweight="bold")
    ax2.set_ylim(0, len(x) + 4)
    ax2.set_ylabel("同一样本限幅的通道数")
    ax2.set_xlabel("时间 / s")
    span(ax2, ep[0], ep[1], FLAG, 0.22)
    top = len(x) + 2.2
    dim_h(ax2, starts[0], ends[-1], top, f"满足“≥ {need} 个通道”的片段：{starts[0]:.2f}–{ends[-1]:.2f} s", SIG, dy=0.2)
    dim_h(ax2, ends[-1], ep[1], top - 3.2, f"末尾后延 {Q['clip_episode_hold_seconds']} s", FLAG, dy=0.2)
    dim_h(ax2, ends[0], starts[1], need + 4.3, f"片段间隔 ≤ {gap_max:.2f} s < {Q['clip_episode_hold_seconds']} s → 并成一个事件", MUTED, dy=0.2)
    note(ax2, ep[1] + 0.2, need - 3.6, f"事件 {ep[0]:.2f}–{ep[1]:.2f} s（{ep[1] - ep[0]:.2f} s）\n琥珀 = 全头限幅事件；事件内的\n单通道限幅不再单独算掩码", FLAG, va="center", fontweight="bold")
    save(fig, "fig4_clip_episode.png")


# ------------------------------------------------------------------------------------------------ fig 5: amplitude / jump on the detection copy
def _diag_rows(x):
    from eegstudio.pipeline.runner import diagnostic_detector, adc_limits

    cfg = M.make_config(M.NAMES)
    d = diagnostic_detector(M.FS, M.NAMES[: len(x)], cfg, adc_limits([M.GAIN] * len(x)))
    return d, d.feed(x)


def _copy_window(d, filt, k_end):
    """The detection copy of the window that ends at sample k_end, the way CausalQuality._decide makes it: every channel minus (its own gain x the common signal)."""
    w = int(round(Q["window_seconds"] * M.FS))
    f = filt[:, k_end - w:k_end]
    common = np.median(f, axis=0)
    cc = common - common.mean()
    sc = f - f.mean(axis=1, keepdims=True)
    beta = sc @ cc / float(cc @ cc)
    return sc - beta[:, None] * cc[None], sc, beta


def fig5():
    x, meta = M.own_artifact()
    d, rows = _diag_rows(x)
    fs = M.FS
    t = np.arange(x.shape[1]) / fs
    filt = signal.sosfilt(d.sos, x, axis=1)  # the 0.5 Hz high-pass + notches of the detector (continuous, as in the engine)
    cols = [("T3", (3, 9), "自己的伪迹：T3 一个电极 1 s 的大波动", "amp"),
            ("F4", (7, 12), "自己的跳变：F4 一个采样跳 320 µV（电极突然松动）", "step"),
            ("Cz", (10, 19), "公共摆动：所有通道一起摆 1800 µV（参考的问题，不是通道的）", "amp")]
    fig, axes = plt.subplots(3, 3, figsize=(15, 9.4), gridspec_kw=dict(hspace=0.5, wspace=0.28))
    title(fig, "幅值 / 跳变：在“检测副本”上判（0.5 Hz 高通 + 50 Hz 陷波，再按各通道增益去掉公共信号）", f"参数：abs_max_uv = {Q['abs_max_uv']} µV（2 s 窗内 |x| 最大），step_max_uv = {Q['step_max_uv']} µV（相邻采样最大跳变）；真实信号不动，只在副本上量")
    for c, (ch, (a, b), head, kind) in enumerate(cols):
        i = M.NAMES.index(ch)
        ax0, ax1, ax2 = axes[:, c]
        s0, s1 = int(a * fs), int(b * fs)
        ax0.plot(t[s0:s1], x[i, s0:s1], color=SIG, lw=0.7)
        ax0.set_title(head, fontsize=9.5, loc="left")
        ax0.set_ylabel(f"{ch} 原始 / µV")
        ax0.set_xlim(a, b)
        # the copy, window by window (the same copy the engine judges at each update)
        ds, copy_amp, copy_step, raw_amp = [], [], [], []
        for r in [r for r in rows if r["channel"] == ch and a + 2 <= r["start"] <= b]:
            k_end = int(round(r["start"] * fs))
            cp, sc, beta = _copy_window(d, filt, k_end)
            assert abs(np.max(np.abs(cp[i])) - r["abs_max_uv"]) < 1e-6 * max(1, r["abs_max_uv"]), "the figure's copy must be the engine's copy"
            ds.append(r["start"])
            copy_amp.append(np.max(np.abs(cp[i])))
            copy_step.append(np.max(np.abs(np.diff(cp[i]))))
            raw_amp.append(np.max(np.abs(sc[i])))
        # draw the copy of the last window of each update as one continuous trace: the copy of the window ending at each decision, at its last second
        trace = np.full(x.shape[1], np.nan)
        for dd in np.arange(a + 2, b + 1e-9, 1.0):
            cp, _, _ = _copy_window(d, filt, int(round(dd * fs)))
            trace[int((dd - 1) * fs):int(dd * fs)] = cp[i][-int(fs):]
        ax1.plot(t[s0:s1], trace[s0:s1], color=SIG, lw=0.7)
        ax1.set_ylabel(f"{ch} 副本 / µV")
        ax1.set_xlim(a, b)
        ymax = max(1500, np.nanmax(np.abs(trace[s0:s1])) * 1.15, np.nanmax(np.abs(x[i, s0:s1])) * 1.1)
        for ax_ in (ax0, ax1):
            ax_.set_ylim(-ymax, ymax)
        for s_ in (1, -1):
            ax0.axhline(s_ * Q["abs_max_uv"], color=THR, ls="--", lw=1)
            ax1.axhline(s_ * Q["abs_max_uv"], color=THR, ls="--", lw=1)
        ax1.text(b - 0.05, Q["abs_max_uv"] + 40, f"±{Q['abs_max_uv']} µV", color=THR, fontsize=8.5, fontweight="bold", ha="right", va="bottom")
        if kind == "amp":
            vals, thr, lab = copy_amp, Q["abs_max_uv"], "窗内 |x| 最大 / µV"
        else:
            vals, thr, lab = copy_step, Q["step_max_uv"], "窗内最大相邻跳变 / µV"
        cols_ = [FLAG if v > thr else "#b8c2cc" for v in vals]
        ax2.bar(ds, vals, width=0.8, align="edge", color=cols_)
        if kind == "amp" and c == 2:
            ax2.plot([dd + 0.4 for dd in ds], raw_amp, "o", color=MASK, ms=4, label="不去公共信号时的 |x| 最大（原始信号）")
            ax2.legend(loc="center left", fontsize=8, frameon=False)
        ax2.axhline(thr, color=THR, ls="--", lw=1.2)
        ax2.text(b - 0.05, thr, f"阈值 {thr} µV", color=THR, fontsize=8.5, fontweight="bold", ha="right", va="bottom")
        ax2.set_xlim(a, b)
        ax2.set_ylabel(lab)
        ax2.set_xlabel("决策时间 / s（条 = 它前面 2 s 的窗）")
    save(fig, "fig5_amplitude_step.png")


# ------------------------------------------------------------------------------------------------ fig 6: anti-phase channel
def fig6():
    x, meta = M.anti_phase()
    d, rows = _diag_rows(x)
    fs = M.FS
    t = np.arange(x.shape[1]) / fs
    i4, iz = M.NAMES.index("C4"), M.NAMES.index("Cz")
    g4, gz = d.gains[i4], d.gains[iz]
    common = np.median(x, axis=0)
    t_since = d.anti_since["C4"]
    fig = plt.figure(figsize=(14, 8.2))
    gs = fig.add_gridspec(2, 2, height_ratios=[1, 1.1], hspace=0.5, wspace=0.22)
    title(fig, "反相通道：通道把公共信号“倒着”记录（增益 ≈ −1）", "参数：公共信号 p-p ≥ common_mode_ptp_uv / 4 = 500 µV 的窗才拿来量增益；至少 5 个窗；增益中位数 < −0.5")
    ax = fig.add_subplot(gs[0, :])
    s0, s1 = int(2 * fs), int(8 * fs)
    ax.plot(t[s0:s1], common[s0:s1], color=SIG, lw=1.6, label="公共信号（各通道中位数）")
    ax.plot(t[s0:s1], x[iz, s0:s1], color="#8aa0b4", lw=0.8, label="Cz（增益 ≈ +1）")
    ax.plot(t[s0:s1], x[i4, s0:s1], color=MASK, lw=0.9, label="C4（增益 ≈ −1：与公共信号镜像）")
    ax.set_xlim(2, 8)
    ax.set_ylim(-700, 700)
    ax.set_xlabel("时间 / s")
    ax.set_ylabel("µV")
    ax.legend(loc="upper right", ncol=3, fontsize=8.5, frameon=False)
    dim_v(ax, 3.25, -400, 400, "公共信号 p-p ≈ 800 µV\n（≥ 500 → 这个窗可用）", INK, dx=0.1)
    # scatter of one window
    k_end = int(round(10 * fs))
    w = int(round(Q["window_seconds"] * fs))
    f = signal.sosfilt(d.sos, x, axis=1)[:, k_end - w:k_end]
    cm = np.median(f, axis=0)
    cc = cm - cm.mean()
    axs = fig.add_subplot(gs[1, 0])
    for ch, col, mk in (("Cz", "#8aa0b4", "o"), ("C4", MASK, "o")):
        yy = f[M.NAMES.index(ch)] - f[M.NAMES.index(ch)].mean()
        beta = float(yy @ cc / (cc @ cc))
        axs.scatter(cc[::5], yy[::5], s=8, color=col, alpha=0.7)
        xs = np.array([cc.min(), cc.max()])
        axs.plot(xs, beta * xs, color=col, lw=1.6)
        axs.text(0.97, 0.20 if beta > 0 else 0.12, f"{ch}：增益 = {beta:+.2f}", color=col, fontsize=10, fontweight="bold", ha="right", va="center", transform=axs.transAxes)
    axs.axhline(0, color=MUTED, lw=0.5)
    axs.axvline(0, color=MUTED, lw=0.5)
    axs.set_xlabel("公共信号 / µV（去均值）")
    axs.set_ylabel("通道 / µV（去均值）")
    axs.set_title("一个窗（8–10 s）：通道对公共信号的最小二乘斜率 = 增益")
    # gains per window
    axg = fig.add_subplot(gs[1, 1])
    n = np.arange(1, len(g4) + 1)
    axg.plot(n, gz, "o-", color="#8aa0b4", ms=4, lw=0.8, label="Cz")
    axg.plot(n, g4, "o-", color=MASK, ms=4, lw=0.8, label="C4")
    axg.axhline(-0.5, color=THR, ls="--", lw=1.2)
    axg.text(n[-1], -0.5 + 0.06, "判据：增益中位数 < −0.5", color=THR, fontsize=9, fontweight="bold", ha="right", va="bottom")
    axg.axvline(5, color=MUTED, ls=":", lw=1.2)
    axg.text(5.15, 0.55, f"第 5 个窗：证据够了\n→ {t_since:.0f} s 起判反相", color=INK, fontsize=9, fontweight="bold", ha="left", va="center")
    axg.set_ylim(-1.5, 1.5)
    axg.set_xlabel("第几个可用窗（公共信号摆动 ≥ 500 µV 的更新，1 s 一个）")
    axg.set_ylabel("增益")
    axg.set_title("每个可用窗里的增益")
    axg.legend(loc="center right", fontsize=8.5, frameon=False)
    save(fig, "fig6_anti_phase.png")


# ------------------------------------------------------------------------------------------------ fig 7: the shape rules
def fig7():
    x, meta = M.soft_rules()
    d, rows = _diag_rows(x)
    fs = M.FS
    at = 10.0
    cur = {r["channel"]: r for r in rows if abs(r["start"] - at) < 1e-9}
    names = M.NAMES
    fig = plt.figure(figsize=(15, 9.2))
    gs = fig.add_gridspec(2, 3, hspace=0.5, wspace=0.3, height_ratios=[1, 1.1])
    title(fig, "形态异常（只进“校准排除”，不置零、不显示红/琥珀）：低幅、工频、孤立噪声", f"参数：std_min_uv = {Q['std_min_uv']} µV；line_ratio_max = {Q['line_ratio_max']}（{Q['line_hz']} Hz 及谐波 ±{Q['line_halfwidth_hz']} Hz 的功率 / 1–{Q['line_max_hz']} Hz 总功率）；robust_z = {Q['robust_z']}，correlation_min = {Q['correlation_min']}")
    t = np.arange(x.shape[1]) / fs
    s0, s1 = int((at - 2) * fs), int(at * fs)
    # (a) low std
    ax = fig.add_subplot(gs[0, 0])
    i = names.index("Fp2")
    ax.plot(t[s0:s1], x[names.index("Cz"), s0:s1], color="#b8c2cc", lw=0.7, label="Cz（正常）")
    ax.plot(t[s0:s1], x[i, s0:s1], color=MASK, lw=1.2, label="Fp2")
    ax.set_title(f"低幅：Fp2 std = {cur['Fp2']['std_uv']:.3f} µV < {Q['std_min_uv']} µV", fontsize=10, loc="left")
    ax.set_xlabel("时间 / s")
    ax.set_ylabel("µV")
    ax.legend(loc="upper right", fontsize=8.5, frameon=False)
    ax.annotate("", xy=(s1 / fs - 0.05, 0.0), xytext=(s1 / fs - 0.05, 0.0))
    ax.text(at - 1.95, -33, "Fp2 在 2 s 里只在两个计数间跳\n（不是“完全平直”，平直规则抓不到）", color=MASK, fontsize=8.5, va="center")
    ax.set_ylim(-45, 45)
    # (b) line noise PSD
    ax = fig.add_subplot(gs[0, 1])
    filt = signal.sosfilt(d.sos, x, axis=1)[:, s0:s1]
    j = names.index("F8")
    f_, p_ = signal.welch(filt[j], fs, nperseg=int(2 * fs))
    f2, p2 = signal.welch(filt[names.index("Cz")], fs, nperseg=int(2 * fs))
    band = (f_ >= 1) & (f_ <= Q["line_max_hz"])
    ax.semilogy(f_[band], p_[band], color=MASK, lw=1.3, label="F8")
    ax.semilogy(f2[band], p2[band], color="#b8c2cc", lw=1.0, label="Cz（正常）")
    for hz in (50, 100):
        ax.axvspan(hz - Q["line_halfwidth_hz"], hz + Q["line_halfwidth_hz"], color=THR, alpha=0.2, lw=0)
    ax.axvline(50.7, color=MASK, ls=":", lw=1)
    ax.set_xlabel("频率 / Hz（检测副本，已经过 50 Hz 陷波）")
    ax.set_ylabel("功率谱密度")
    ax.set_title(f"工频：F8 工频占比 = {cur['F8']['line_ratio']:.2f} > {Q['line_ratio_max']}", fontsize=10, loc="left")
    ax.text(50 - Q["line_halfwidth_hz"] - 1, ax.get_ylim()[1] * 0.5, f"蓝带 = {Q['line_hz']} Hz ± {Q['line_halfwidth_hz']} Hz\n（及 100 Hz 谐波）", color=THR, fontsize=8.5, ha="right", va="top", fontweight="bold")
    ax.text(51.2, ax.get_ylim()[1] * 0.12, "漂到 50.7 Hz 的工频：\n陷波器（半宽 ≈ 0.8 Hz）\n压不掉它", color=MASK, fontsize=8.5, ha="left", va="top")
    ax.legend(loc="lower left", fontsize=8.5, frameon=False)
    # (c) what the notch does
    ax = fig.add_subplot(gs[0, 2])
    z_ = np.array([cur[n]["robust_deviation_z"] for n in names])
    cols = [MASK if abs(v) > Q["robust_z"] and n != "Fp2" else "#b8c2cc" for v, n in zip(z_, names)]
    ax.barh(range(len(names)), z_, color=cols)
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names, fontsize=8)
    ax.axvline(Q["robust_z"], color=THR, ls="--", lw=1.2)
    ax.axvline(0, color=MUTED, lw=0.6)
    ax.set_xlim(-12, 12)
    ax.text(Q["robust_z"] + 0.2, len(names) - 0.6, f"z = {Q['robust_z']}", color=THR, fontsize=9, fontweight="bold")
    ax.set_xlabel("对数 std 的稳健 z（相对其它通道）")
    ax.set_title("孤立噪声：O1 的 std 远高于其它通道", fontsize=10, loc="left")
    ax.invert_yaxis()
    # (d) correlation + hf
    ax = fig.add_subplot(gs[1, 0])
    cr = np.array([cur[n]["correlation"] for n in names])
    ax.barh(range(len(names)), cr, color=[MASK if (n == "O1") else "#b8c2cc" for n in names])
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names, fontsize=8)
    ax.axvline(Q["correlation_min"], color=THR, ls="--", lw=1.2)
    ax.text(Q["correlation_min"] + 0.01, len(names) - 0.6, f"correlation_min = {Q['correlation_min']}", color=THR, fontsize=9, fontweight="bold")
    ax.set_xlabel("与其它通道的相关（90 % 分位）")
    ax.set_title("O1 与别的通道几乎不相关（0.05）", fontsize=10, loc="left")
    ax.invert_yaxis()
    ax = fig.add_subplot(gs[1, 1])
    hz_ = np.array([cur[n]["hf_z"] for n in names])
    ax.barh(range(len(names)), hz_, color=[MASK if (n in ("O1", "Fp2")) else "#b8c2cc" for n in names])
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names, fontsize=8)
    ax.axvline(Q["robust_z"], color=THR, ls="--", lw=1.2)
    ax.set_xlabel("高频比的稳健 z（逐点差分 std / std）")
    ax.set_title("高频成分比例异常", fontsize=10, loc="left")
    ax.invert_yaxis()
    ax = fig.add_subplot(gs[1, 2])
    ax.axis("off")
    ax.text(0, 1, "组合判据（composite_outlier）：", fontsize=10, fontweight="bold", va="top")
    ax.text(0, 0.88, "A = 对数 std 的 z > 5\nB = 高频比的 z > 5\nC = 相关 < 0.4\n\n（A 且（B 或 C））或（B 且 C）→ 异常\n\n同一个窗里这三个通道的结果：", fontsize=9.5, va="top", linespacing=1.6)
    lines = []
    for n in ("Fp2", "F8", "O1", "Cz"):
        r = cur[n]
        lines.append(f"{n:>3}：{r['reasons'] or '（无）'}")
    ax.text(0, 0.28, "\n".join(lines), fontsize=9.5, va="top", family=["Microsoft YaHei"], linespacing=1.6)
    save(fig, "fig7_shape_rules.png")


#FIG8#


if __name__ == "__main__":
    want = sys.argv[1:] or [f"fig{k}" for k in range(8)]
    for w in want:
        globals()[w]()
