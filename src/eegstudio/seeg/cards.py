"""The steps of the sEEG branch's preprocessing page, declared as data (Qt-free), one card per page of the step workbench (the same page as the EEG branch's:
``ui/prep_backend.py`` + ``qml/StepWorkbench.qml``). The table is ``seeg/config.py``'s.

Four steps since 2026-12-07 (``prep/PLAN_SEEG.md``, the third round; the residual audit of the final signal was dropped the same day): ① the correlation: the neighbour correlation and the negative gain against the shaft's median,
over the whole patient timeline; the contacts over the thresholds are only SUGGESTED, the person ticks the ones removed; ② the bad stretches and bad contacts: saturation
/ flat, short bursts, several features out together, the stimulation; a table of each contact's bad-time share, suggestions over the thresholds, contacts removed by hand
or (a switch) by the threshold; every stretch handled as mask / zero / interpolation, each keeping its mask; ③ every filter: the main band (high-pass, notch, low-pass
and its decimation) and the HFO band (band-pass and its decimation); ④ the reference, after all filters (measured: docs/p31_seeg_order.md; the reference with masked
stretches does not commute with the filters, and at the raw rate it spreads more artefact). The removals of ① and ② are in force once their step is confirmed.
"""
from __future__ import annotations

from ..pipeline.cards import Card, Issue, Param, TableCards
from . import config as sc
from . import marks
from .process import FILTER_TEXT, HFO_FILTERS, MAIN_FILTERS, ProcessParams, causality

STIM_HANDLING_CHOICES = STRETCH_CHOICES = sc.HANDLINGS  # 掩码 / 置零 / 插值 (2026-12-07: mask is the default, and zero / interpolation keep the mask too)
CAUSAL_TAG = {"causal": "因果", "range": "值因果·范围事后定", "noncausal": "非因果"}
CHOICE_LABELS = {
    # handling of marked stretches
    "exclude": "掩码（信号保留，不进平均参考）", "zero": "置零（输出为 0，不进参考，带掩码）", "neighbours": "插值（同轴相邻触点，带掩码）",
    "keep": "只标出（旧）", "hold": "保持上一个值（旧）", "linear": "线性插值（旧）",
    # reach of a stimulation
    "marked": "被刺激的触点（及窗口内限幅/平直的）", "near2": "同轴 ±2 个触点", "all": "全部触点",
    # filters
    **{k: FILTER_TEXT[k] for k in ("iir", "iir_zp", "fir", "fir_causal")},
    # reference
    "bipolar": "双极（同轴相邻）", "average": "平均", "laplacian": "Laplacian（减同轴两邻点的平均）", "monopolar": "单极（原样）", "shaft": "同轴", "global": "全部触点",
    # HFO
    "ripple": "涟波 80–240 Hz", "fast_ripple": "快涟波 250–490 Hz", "custom": "自定义",
}
CHOICE_CAUSALITY = {**{k: marks.CAUSALITY.get(k, "causal") for k in (*STIM_HANDLING_CHOICES, "keep", "hold", "linear")}, "iir": "causal", "iir_zp": "noncausal", "fir": "noncausal",
                    "fir_causal": "causal"}


def _p(*a, **k):
    return Param(*a, **k)


CARDS: tuple[Card, ...] = (
    Card("s_corr", "① 相关性与坏触点", "S1", (), (
        _p("correlation.z_limit", "与邻点不相关：离群阈值（稳健 z）", "float", 3, 12, 0.5, "",
           help="每个 10 s 段里，一个触点与同轴最像的邻点的相关，比全部触点的中位数低多少个稳健标准差算离群（只在那个邻点自己没问题时才算这个触点的）"),
        _p("correlation.share_max", "建议剔除：不相关的时间超过", "float", 0.05, 1.0, 0.05, "", help="整条时间线上与邻点不相关的时间超过这个比例的触点列为建议（不会替你勾上）"),
        _p("correlation.neg_share", "建议剔除：反相（负增益）的段超过", "float", 0.3, 1.0, 0.05, "", advanced=True,
           help="一个段算反相：触点对同轴中位数的增益 < −0.5 且相关 < −0.5（接反的触点）。占可用段的比例超过它列为建议；不提供“乘 −1 翻转”：数据证实不了它只是接反"),
        _p("correlation.neg_min_segments", "反相：至少要有的可用段", "int", 5, 500, 5, "", advanced=True, help="证据太少时一个尖峰就能让增益变成很大的负数（P26 的教训）"),
        _p("correlation.auto", "按阈值自动勾选", "bool", help="打开后，超过阈值的建议自动勾上（仍要确认这一步才生效，留痕写“按阈值”）；默认关：由你看时频图后勾"),
        _p("contacts.remove_corr", "剔除的触点（第 ① 步）", "candidates", help="勾上的触点在这个病人的所有记录里去掉（确认这一步时生效）；建议的排在前面；也可以勾任何一个触点"),
    ), "在这个病人所有记录上只看相关：与同轴邻点不相关、对同轴中位数反相（负增益）；超过阈值的列为建议，由你看全记录的粗时频图后勾选；确认这一步时，勾上的触点在所有记录里去掉"
       "（记下你的姓名），某个记录可以单独例外", ("contacts.exceptions",)),
    Card("s_bad", "② 坏段与坏道", "S2", (), (
        _p("quality.z_limit", "多项特征离群：阈值（稳健 z）", "float", 3, 12, 0.5, "", help="每个 10 s 段里，幅度（标准差或高频，算一项）、50 Hz、谱斜率偏离全部触点中位数多少个稳健标准差算离群（与邻点的相关归第 ① 步）"),
        _p("quality.min_soft", "至少几项同时离群才算坏段", "int", 1, 3, 1, "",
           help="只看幅度会把发作期的触点当成坏的（发作时幅度可以是平时的 8 倍，但和邻点高度相关）：要求至少这么多项特征同时离群"),
        _p("quality.jump_z", "短时突发：跳变阈值", "float", 4, 20, 0.5, "", help="短窗内相邻采样之差（或幅度）相对这个触点自己全程中位数的倍数（稳健 z）超过它，且与邻点不相关，算短时坏段"),
        _p("quality.nbcorr_stretch", "与邻点不相关的段也算坏段", "bool", advanced=True,
           help="打开后，10 s 段里与同轴邻点的相关离群（低）也算一项，而且单独就够把这个段算坏段（只在至少一个邻点自己正常时才算这个触点的）；这是 2026-12-07 之前的做法。"
                "默认关：与邻点不相关归第 ① 步，按整条触点判断"),
        _p("quality.fine_s", "短时突发：窗长", "choice", choices=(0.5, 1.0, 2.0), advanced=True,
           help="短时突发按多长的窗来判：越短越能抓住很短的突发，也越容易误报。改了要重新计算辅助（开发集约 7 分钟）"),
        _p("quality.rail_count", "限幅计数", "int", 30000, 32767, 1, "计数", advanced=True, help="|采样值| 达到它算贴着限幅（改了要重新计算辅助）"),
        _p("quality.rail_gap_s", "限幅段合并间隔", "float", 0, 2, 0.05, "s", advanced=True,
           help="两段贴着限幅的采样相隔不到这么久就合成一段（一次饱和不碎成很多小段）。改了要重新计算辅助"),
        _p("quality.rail_min_samples", "限幅段最少采样数", "int", 1, 100, 1, "", advanced=True,
           help="连续贴着限幅至少这么多个采样才算一段饱和；单个采样的尖峰（如电刺激的脉冲）不算。改了要重新计算辅助"),
        _p("quality.flat_min_s", "平直判定时长", "float", 0.2, 10, 0.1, "s", advanced=True, help="采样值完全不变持续这么久算平直（断线；改了要重新计算辅助）"),
        _p("stim.scope", "电刺激：影响范围", "choice", choices=marks.STIM_SCOPE,
           help="刺激窗口内要处理哪些触点：被刺激的两个触点（加上窗口内限幅或平直的触点）、同轴两侧各 2 个、或全部触点。实测被刺激的一对 ~95 % 限幅，同轴 ±2 有 15–50 % 超过 3 倍标准差"),
        _p("stim.handling", "电刺激：处理方法", "choice", choices=STIM_HANDLING_CHOICES,
           help="掩码：信号不改，这段时间不进平均参考；置零：输出恒为 0、不进参考；插值：用同轴相邻的好触点估这一段（两侧都没有可用的邻点时置零）。三种都在导出里带掩码"),
        _p("stretch.handling", "坏段：处理方法", "choice", choices=STRETCH_CHOICES,
           help="和电刺激一样的三种：掩码（信号不改，这段时间不进平均参考）、置零（输出为 0）、插值（同轴前后两个触点补，两侧都不可用时置零）。三种都带掩码"),
        _p("stim.margin_before_s", "刺激开始前算进窗口", "float", 0, 10, 0.5, "s", advanced=True, help="日志里的“Stim Start”标记前这么久也算刺激窗口（标记与真正开始有偏差）"),
        _p("stim.margin_after_s", "刺激结束后算进窗口", "float", 0, 30, 0.5, "s", advanced=True, help="“Stim Stop”之后这么久也算刺激窗口（放大器恢复、刺激后放电）"),
        _p("stim.open_s", "只有一个标记时的窗口", "float", 1, 120, 1, "s", advanced=True, help="只有开始或只有结束标记的刺激：从标记起（或到标记为止）这么长"),
        _p("stretch.ref_pad_s", "不进参考时两侧多留", "float", 0, 5, 0.1, "s", advanced=True, help="滤波器会把坏段的影响拖到两侧：不进参考的时间比坏段两侧各多这么久（掩码也跟着）"),
        _p("stretch.merge_gap_s", "坏段合并间隔", "float", 0, 10, 0.5, "s", advanced=True, help="同一触点上相隔不到这么久的两个坏段合成一个"),
        _p("contacts.bad_share_max", "建议剔除：坏段占比超过", "float", 0.05, 1.0, 0.05, "",
           help="整条时间线上处于坏段的时间超过这个比例的触点列为建议（刺激和全部触点同时的时间不算）。没有坏触点的真值：这是工程选择"),
        _p("contacts.hard_share_max", "建议剔除：硬故障占比超过", "float", 0.0, 1.0, 0.01, "",
           help="限幅或平直（硬故障）的时间超过这个比例的触点也列为建议；硬故障里没有脑电，所以门槛比坏段占比低（默认 5 %）"),
        _p("contacts.auto_bad", "按阈值自动勾选", "bool", help="打开后，超过阈值的建议自动勾上（仍要确认这一步才生效，留痕写“按阈值”）；默认关"),
        _p("contacts.remove_bad", "剔除的触点（第 ② 步）", "candidates", help="勾上的触点在这个病人的所有记录里去掉（确认这一步时生效）；可以勾任何一个触点（手动整条删）"),
    ), "硬故障到采样点、短时突发、多项特征同时离群、全部触点同时、电刺激；运行后列出每个触点处于坏段的时间占比，超过阈值的列为建议；电刺激和坏段各选掩码 / 置零 / 插值，"
       "都带掩码；在查看器里逐段看（可以“不是坏段”，也可以自己框选标出）"),
    Card("s_filter", "③ 滤波（主频带＋HFO）", "S3", (("filter.highpass_enabled", "高通"), ("filter.notch_enabled", "陷波"), ("hfo.enabled", "HFO 频带")), (
        _p("filter.highpass_hz", "主频带：高通截止", "float", 0.05, 5, 0.05, "Hz",
           help="高通的截止频率（-3 dB 点）：去掉直流和慢漂移。越高基线越平，但慢波和发作起始的慢成分也会被削弱；默认 0.5 Hz"),
        _p("filter.lowpass_hz", "主频带：低通截止", "float", 20, 990, 5, "Hz",
           help="主频带的上限（-3 dB 点），也是降采样前的抗混叠低通，要低于输出采样率的一半。更高的频率看 HFO 频带；默认 120 Hz"),
        _p("filter.out_fs", "主频带：输出采样率", "choice", choices=(250, 500, 1000, 2000), help="低通之后整数倍降采样（降采样紧跟它的抗混叠低通）"),
        _p("filter.main_filter", "主频带：滤波器", "choice", choices=MAIN_FILTERS,
           help="因果 IIR：只用过去的采样，棘波略晚；零相位 IIR：前后各滤一遍，无延迟，用到将来；线性相位 FIR：延迟事后拿掉，用到几秒的将来"),
        _p("filter.notch_hz", "陷波频率", "choice", choices=(50, 60),
           help="工频（中国 50 Hz）。陷波默认不开（卡片上方的“陷波”开关）：这批数据的触点上测不到 50 Hz 峰；个别触点工频污染重时再打开"),
        _p("filter.notch_harmonics", "同时陷倍频", "bool", advanced=True,
           help="除了工频本身，也陷 2 倍、3 倍……（100、150 Hz……，直到采样率的一半）；只陷基频时，倍频还留在信号里"),
        _p("hfo.preset", "HFO：频带", "choice", choices=sc.HFO_CHOICES,
           help="涟波 80–240 Hz、快涟波 250–490 Hz（FIR 的阻带边 70 / 250 Hz、240 / 500 Hz，取自多中心 HFO 检测协议的摘要），或自定义上下限"),
        _p("hfo.lo", "HFO：下限", "float", 20, 900, 5, "Hz", when=("hfo.preset", "custom"), help="自定义 HFO 带通的下限"),
        _p("hfo.hi", "HFO：上限", "float", 40, 990, 5, "Hz", when=("hfo.preset", "custom"), help="自定义 HFO 带通的上限，要低于 HFO 输出采样率的一半"),
        _p("hfo.filter", "HFO：滤波器", "choice", choices=HFO_FILTERS,
           help="因果 FIR（默认）：等纹波线性相位，只用过去的采样，延迟保留（输出比信号晚约半个滤波器长度）；线性相位 FIR：同一个滤波器，延迟事后拿掉（用到将来）；"
                "Butterworth：4 阶高通＋4 阶低通，因果；零相位 Butterworth：前后各滤一次。滤波会把尖锐的瞬变变成假的涟波（Bénar 2010 建议用 FIR），看 HFO 时要对照原始波形"),
        _p("hfo.out_fs", "HFO：输出采样率", "choice", choices=(1000, 2000), help="涟波至少要 512–1024 Hz（Landré 2018）"),
    ), "所有滤波在一起：主频带（高通、默认不开的陷波、低通 + 降采样）和 HFO 频带（从同一个坏段处理后的信号另走带通 + 降采样）。查看器里 S3 是主频带、S4 是 HFO（都在参考前；运行前按需算，“运行到此步”后整段存盘），"
       "④ 的 S5、S6 是参考后的两个频带。"
       "默认不陷波：这批数据的触点上没有 50 Hz"),
    Card("s_ref", "④ 重参考", "S5", (), (
        _p("reference.kind", "参考方式", "choice", choices=("bipolar", "average", "laplacian", "monopolar"),
           help="双极：同轴相邻相减；平均：减去全部（或同轴）好触点的平均；Laplacian：减同轴两邻点的平均（轴的两端和被剔除触点旁边的没有行）；单极：原样。配对和分组可以在右边点触点修改"),
        _p("reference.scope", "平均的范围", "choice", choices=("shaft", "global"), when=("reference.kind", "average"),
           help="同轴：每根电极轴减去它自己的好触点的平均；全部：减去所有好触点的平均（不同脑区的信号混在一起）。被剔除的触点、被掩码的段不进平均"),
    ), "在全部滤波之后，对主频带和 HFO 各做一次同样的参考；剔除的触点不进任何参考；掩码、置零和插值的段在那段时间都不进平均（量过：放在原始采样率上做，伪迹扩散更多）",
        ("reference.pairs", "reference.groups")),
)


class SeegCards(TableCards):
    name = "seeg"
    cards = CARDS
    first = "s_corr"
    final = "s_ref"
    never_locked = frozenset({"S5", "S6"})
    companions = {"S3": ("S4",)}  # (step 3's HFO band is locked with its main band)

    def defaults(self):
        return sc.defaults()

    def switch_hook(self, card):
        if card == "s_ref":  # on = a reference other than "as recorded"
            def on(cfg):
                return self.get_value(cfg, "reference.kind") != "monopolar"

            def set_on(cfg, v):
                cfg["reference"]["kind"] = ("bipolar" if cfg["reference"]["kind"] == "monopolar" else cfg["reference"]["kind"]) if v else "monopolar"
            return on, set_on
        return None

    def choice_label(self, key, choice):
        text = CHOICE_LABELS.get(choice)
        if text is None:
            return f"{choice:g} Hz" if isinstance(choice, (int, float)) else str(choice)
        tag = CAUSAL_TAG.get(CHOICE_CAUSALITY.get(choice, ""), "") if key in ("stim.handling", "stretch.handling", "filter.main_filter", "hfo.filter") else ""
        return text + (f"（{tag}）" if tag else "")

    def causal(self, cfg):
        return causality(sc.to_params(cfg))["causal"]

    def run_label(self, card):
        return {"s_corr": "运行相关性评估（全部记录）", "s_bad": "运行坏段评估（全部记录）"}.get(card, super().run_label(card))

    def work_text(self, w):
        n = f"（{w.get('qc_done', 0)}/{w.get('total', 1)} 个记录）" if w.get("total", 1) > 1 else ""
        return {"ok": "质量评估：已做" + n, "none": "质量评估：未做" + n + "（点“运行质量评估”）"}.get(w.get("qc", "none"), "") + \
               (" · 剔除的触点：" + ("已确认" if w.get("contacts") == "confirmed" else "未确认（后面的步骤不剔除任何触点）") if "contacts" in w else "")

    def decorate(self, p, session):
        if p["kind"] == "candidates":  # the contacts listed for removal: every candidate of the assessment plus those added by hand; ticked = removed
            rows = session.contact_candidates("corr" if p["key"] == "contacts.remove_corr" else "bad") if hasattr(session, "contact_candidates") else []
            p["rows"] = rows
            p["options"] = [r["name"] for r in rows]
            p["chosen"] = [r["name"] for r in rows if r["removed"]]


SEEG = SeegCards()


def validate(cfg: dict, fs: float, *, contacts: list[str] | None = None) -> list[Issue]:
    """Errors (the chain would refuse or the numbers mean nothing) and warnings, each on the card where it is set."""
    out: list[Issue] = []
    try:
        p = sc.to_params(cfg)
    except (ValueError, KeyError, TypeError) as e:
        return [Issue("error", "s_ref", f"参数表有错：{e}")]
    card_of = [("stim_", "s_bad"), ("bad_handling", "s_bad")]  # (every other problem of the chain is a filter's: step ③)
    for msg in p.problems(fs):
        card = next((c for k, c in card_of if msg.startswith(k) or k in msg[:12]), "s_filter")
        out.append(Issue("error", card, msg))
    for what, h in (("电刺激", cfg["stim"]["handling"]), ("坏段", cfg["stretch"]["handling"])):
        if h not in STRETCH_CHOICES:
            out.append(Issue("warning", "s_bad", f"{what}的处理是旧的“{marks.HANDLING_TEXT.get(h, h)}”：这一版只有掩码 / 置零 / 插值，请选一种"))
    c = causality(p)
    if not c["causal"]:
        bad = [i["part"] for i in c["items"] if i["kind"] in ("range", "noncausal")]
        out.append(Issue("info", "s_ref", "这套参数不是严格因果的：" + "、".join(bad)))
    if cfg["reference"]["kind"] == "average" and contacts is not None and len(contacts) < 8:
        out.append(Issue("warning", "s_ref", "触点很少时平均参考不稳定"))
    if cfg["filter"]["notch_enabled"] and cfg["filter"]["notch_hz"] * 2 > float(cfg["filter"]["lowpass_hz"]) and cfg["filter"]["notch_harmonics"]:
        out.append(Issue("info", "s_filter", "倍频在低通以上的不陷（已被低通压掉）"))
    if cfg["contacts"]["bad_share_max"] < cfg["contacts"]["hard_share_max"]:
        out.append(Issue("warning", "s_bad", "坏段占比上限比硬故障占比上限还低：硬故障的阈值不起作用"))
    return out
