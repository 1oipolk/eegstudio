"""The steps of the sEEG branch's preprocessing page, declared as data (Qt-free), one card per page of the step workbench (the same page as the EEG branch's:
``ui/prep_backend.py`` + ``qml/StepWorkbench.qml``). The table is ``seeg/config.py``'s.

Order (and why it differs from the EEG branch's): ① stimulation comes first because the assessment leaves the stimulation windows out of the contacts' faults;
② the assessment runs over the whole patient timeline; ③ contacts bad for a large share of it are removed (for every record of the patient, with per-record exceptions;
in effect only once the person confirms the step); ④ the short bad stretches left on the other contacts are handled; ⑤ ⑥ filter; ⑦ the reference comes after the
low-pass and the decimation, as the chain computes it (a stretch kept out of the reference changes the average over time: the reference does not commute with the filters,
and the final output must stay the one chain's); ⑧ the HFO band from the original signal; ⑨ an audit of the final signal.
"""
from __future__ import annotations

from ..pipeline.cards import Card, Issue, Param, TableCards
from . import config as sc
from . import marks
from .process import FILTER_TEXT, HFO_FILTERS, MAIN_FILTERS, ProcessParams, causality

STIM_HANDLING_CHOICES = ("keep", "exclude", "zero", "hold", "neighbours", "linear")
STRETCH_CHOICES = ("exclude", "neighbours", "zero", "keep")  # the four the person chose for short bad stretches (older tables may still hold hold / linear)
CAUSAL_TAG = {"causal": "因果", "range": "值因果·范围事后定", "noncausal": "非因果"}
CHOICE_LABELS = {
    # handling of marked stretches
    "keep": "只标出（信号和参考都不改）", "exclude": "标出·不进参考（信号保留）", "zero": "置零并移出参考", "hold": "保持上一个值", "neighbours": "同轴邻点插值",
    "linear": "线性插值（两端之间的直线）",
    # reach of a stimulation
    "marked": "被刺激的触点（及窗口内限幅/平直的）", "near2": "同轴 ±2 个触点", "all": "全部触点",
    # filters
    **{k: FILTER_TEXT[k] for k in ("iir", "iir_zp", "fir", "fir_causal")},
    # reference
    "bipolar": "双极（同轴相邻）", "average": "平均", "laplacian": "Laplacian（减同轴两邻点的平均）", "monopolar": "单极（原样）", "shaft": "同轴", "global": "全部触点",
    # HFO
    "ripple": "涟波 80–240 Hz", "fast_ripple": "快涟波 250–490 Hz", "custom": "自定义",
}
CHOICE_CAUSALITY = {**{k: marks.CAUSALITY.get(k, "causal") for k in STIM_HANDLING_CHOICES}, "iir": "causal", "iir_zp": "noncausal", "fir": "noncausal", "fir_causal": "causal"}


def _p(*a, **k):
    return Param(*a, **k)


CARDS: tuple[Card, ...] = (
    Card("s_stim", "① 电刺激段", "S1", (), (
        _p("stim.scope", "影响范围", "choice", choices=marks.STIM_SCOPE,
           help="刺激窗口内要处理哪些触点：被刺激的两个触点（加上窗口内限幅或平直的触点）、同一根电极轴上它们两侧各 2 个、或全部触点。实测被刺激的一对 ~95 % 限幅，同轴 ±2 有 15–50 % 超过 3 倍标准差"),
        _p("stim.handling", "处理方法", "choice", choices=STIM_HANDLING_CHOICES,
           help="只标出：信号不变，导出的掩码表里写 kept；标出·不进参考：信号保留可看，这段时间不进平均，含它的双极对 / Laplacian 行这段带掩码；置零：输出恒为 0 并移出参考；"
                "保持 / 邻点 / 线性：改写这一段的原始信号（线性用到段后的采样，非因果）"),
        _p("stim.margin_before_s", "刺激开始前算进窗口", "float", 0, 10, 0.5, "s", advanced=True, help="日志里的“Stim Start”标记前这么久也算刺激窗口（标记与真正开始有偏差）"),
        _p("stim.margin_after_s", "刺激结束后算进窗口", "float", 0, 30, 0.5, "s", advanced=True, help="“Stim Stop”之后这么久也算刺激窗口（放大器恢复、刺激后放电）"),
        _p("stim.open_s", "只有一个标记时的窗口", "float", 1, 120, 1, "s", advanced=True, help="只有开始或只有结束标记的刺激：从标记起（或到标记为止）这么长"),
    ), "电刺激的时刻来自记录的日志（Stim Start / Stop），不用计算；刺激段不算触点故障（下一步的评估把它们排除在外）"),
    Card("s_assess", "② 质量评估（全时间线）", "S2", (), (
        _p("quality.z_limit", "离群阈值（稳健 z）", "float", 3, 12, 0.5, "",
           help="每个时间窗里，一个触点的某项特征（标准差、高频、50 Hz、谱斜率、与同轴邻点的相关）偏离全部触点中位数多少个稳健标准差算离群；越小越敏感"),
        _p("quality.min_soft", "至少几项同时离群才算坏", "int", 1, 5, 1, "",
           help="只看幅度会把发作期的触点当成坏的（发作时幅度可以是平时的 8 倍，但和邻点高度相关）：要求至少这么多项特征同时离群"),
        _p("quality.nbcorr_alone", "与邻点不相关单独就算坏", "bool", help="与同轴邻点的相关单独离群（低）就算这个窗口坏：断线、接触不良的触点和邻点不像"),
        _p("quality.fine_s", "短时检查的窗长", "choice", choices=(0.5, 1.0, 2.0), advanced=True,
           help="除了 10 s 一段的谱特征，再用这么长的窗看跳变、相对自身基线的幅度和邻点相关，短的突发坏段才标得准（改了要重新计算辅助）"),
        _p("quality.jump_z", "短时跳变阈值", "float", 4, 20, 0.5, "", advanced=True, help="短窗内相邻采样之差相对这个触点自己全程中位数的倍数（稳健 z）超过它，且与邻点不相关，算短时坏段"),
        _p("quality.rail_count", "限幅计数", "int", 30000, 32767, 1, "计数", advanced=True, help="|采样值| 达到它算贴着限幅（改了要重新计算辅助）"),
        _p("quality.rail_gap_s", "限幅段合并间隔", "float", 0, 2, 0.05, "s", advanced=True),
        _p("quality.rail_min_samples", "限幅段最少采样数", "int", 1, 100, 1, "", advanced=True),
        _p("quality.flat_min_s", "平直判定时长", "float", 0.2, 10, 0.1, "s", advanced=True, help="采样值完全不变持续这么久算平直（断线）"),
    ), "在这个病人所有记录上逐触点、逐时间窗评估；硬故障（限幅、平直）精确到采样点，软异常要多项特征同时离群；结果是每个触点在整条时间线上的“坏时间占比”和每一段坏段"),
    Card("s_contacts", "③ 坏触点（整段剔除）", "S3", (), (
        _p("contacts.bad_share_max", "坏时间占比上限", "float", 0.05, 1.0, 0.05, "",
           help="整条时间线上坏的时间超过这个比例的触点自动列入剔除（可以逐个取消）。没有坏触点的真值：这是工程选择，请结合时频图判断"),
        _p("contacts.hard_share_max", "硬故障占比上限", "float", 0.0, 1.0, 0.01, "", help="限幅或平直的时间超过这个比例的触点也列入剔除"),
        _p("contacts.keep", "列入剔除的触点", "candidates", help="勾着的会被剔除（这个病人的所有记录里都去掉）；点一下取消，再点一下恢复"),
    ), "超过阈值的触点自动列入，你可以逐个取消或手动加；确认这一步时才生效（记下你的姓名），某个记录可以单独例外", ("contacts.extra", "contacts.exceptions")),
    Card("s_stretch", "④ 短时坏段", "S4", (), (
        _p("stretch.handling", "处理方法", "choice", choices=STRETCH_CHOICES,
           help="标出·不进参考：原信号不改（可以看），这段时间不进平均，含它的双极对和 Laplacian 行这段带掩码；邻点插值：用同轴相邻的好触点估这一段；置零：输出恒为 0 并移出参考；"
                "只标出：信号和参考都不改，只在导出的掩码表里"),
        _p("stretch.ref_pad_s", "移出参考时两侧多留", "float", 0, 5, 0.1, "s", advanced=True, help="滤波器会把坏段的影响拖到两侧：移出参考的时间比坏段两侧各多这么久"),
        _p("stretch.merge_gap_s", "坏段合并间隔", "float", 0, 10, 0.5, "s", advanced=True, help="同一触点上相隔不到这么久的两个坏段合成一个"),
    ), "剔除坏触点之后，剩下触点上的坏段；在查看器里逐段看，可以“不是坏段”，也可以自己框选标出"),
    Card("s_hp", "⑤ 高通 + 陷波", "S5", (("filter.highpass_enabled", "高通"), ("filter.notch_enabled", "陷波")), (
        _p("filter.highpass_hz", "高通截止", "float", 0.05, 5, 0.05, "Hz"),
        _p("filter.main_filter", "滤波器", "choice", choices=MAIN_FILTERS,
           help="因果 IIR：只用过去的采样，棘波略晚；零相位 IIR：前后各滤一遍，无延迟，用到将来；线性相位 FIR：延迟事后拿掉，用到几秒的将来。这里选的也用于 ⑥ 的低通"),
        _p("filter.notch_hz", "陷波频率", "choice", choices=(50, 60)),
        _p("filter.notch_harmonics", "同时陷倍频", "bool", advanced=True),
    ), "默认不陷波：这批数据的触点上没有 50 Hz（工频比由质量评估给出）；这一步的阶段只供显示（FIR 链里高通在降采样之后，最终结果由完整的链算出）"),
    Card("s_lp", "⑥ 低通 + 降采样", "S6", (), (
        _p("filter.lowpass_hz", "低通截止", "float", 20, 990, 5, "Hz"),
        _p("filter.out_fs", "输出采样率", "choice", choices=(250, 500, 1000, 2000)),
    ), "抗混叠低通 + 整数倍降采样；滤波器类型跟 ⑤ 一样"),
    Card("s_ref", "⑦ 重参考", "S7", (), (
        _p("reference.kind", "参考方式", "choice", choices=("bipolar", "average", "laplacian", "monopolar"),
           help="双极：同轴相邻相减；平均：减去全部（或同轴）好触点的平均；Laplacian：减同轴两邻点的平均（轴的两端和被剔除触点旁边的没有行）；单极：原样。配对和分组可以在右边点触点修改"),
        _p("reference.scope", "平均的范围", "choice", choices=("shaft", "global"), when=("reference.kind", "average")),
    ), "剔除的触点不进任何参考；“不进参考”的坏段在那段时间不进平均", ("reference.pairs", "reference.groups")),
    Card("s_hfo", "⑧ HFO 支路", "S8", (("hfo.enabled", "HFO 支路"),), (
        _p("hfo.preset", "频带", "choice", choices=sc.HFO_CHOICES),
        _p("hfo.lo", "下限", "float", 20, 900, 5, "Hz", when=("hfo.preset", "custom")),
        _p("hfo.hi", "上限", "float", 40, 990, 5, "Hz", when=("hfo.preset", "custom")),
        _p("hfo.filter", "滤波器", "choice", choices=HFO_FILTERS),
        _p("hfo.out_fs", "输出采样率", "choice", choices=(1000, 2000)),
    ), "从原信号另走一个带通，存盘，通道数翻倍，在查看器里单独的阶段看"),
    Card("s_audit", "⑨ 残余复检", "S7", (("audit.enabled", "残余复检"),), (
        _p("audit.z_limit", "离群阈值", "float", 3, 40, 0.5, ""),
    ), "对最终信号再查一遍（只标出，不改信号）：某一秒里一行既远高于同一时刻的其他行、又远高于它自己的常态；前面已标出的段不再列；默认关"),
)


class SeegCards(TableCards):
    name = "seeg"
    cards = CARDS
    first = "s_stim"
    final = "s_audit"
    never_locked = frozenset({"S7", "S8"})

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
        return {"s_assess": "运行质量评估（全部记录）", "s_contacts": "列出要剔除的触点"}.get(card, super().run_label(card))

    def work_text(self, w):
        n = f"（{w.get('qc_done', 0)}/{w.get('total', 1)} 个记录）" if w.get("total", 1) > 1 else ""
        return {"ok": "质量评估：已做" + n, "none": "质量评估：未做" + n + "（点“运行质量评估”）"}.get(w.get("qc", "none"), "") + \
               (" · 剔除的触点：" + ("已确认" if w.get("contacts") == "confirmed" else "未确认（后面的步骤不剔除任何触点）") if "contacts" in w else "")

    def decorate(self, p, session):
        if p["kind"] == "candidates":  # the contacts listed for removal: every candidate of the assessment plus those added by hand; ticked = removed
            rows = session.contact_candidates() if hasattr(session, "contact_candidates") else []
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
    card_of = [("输出采样率", "s_lp"), ("低通", "s_lp"), ("高通", "s_hp"), ("陷波", "s_hp"), ("FIR 的低通", "s_lp"), ("FIR 高通", "s_hp"), ("主频带滤波器", "s_hp"),
               ("HFO", "s_hfo"), ("自定义 HFO", "s_hfo"), ("stim_", "s_stim"), ("bad_handling", "s_stretch")]
    for msg in p.problems(fs):
        card = next((c for k, c in card_of if msg.startswith(k) or k in msg[:12]), "s_lp")
        out.append(Issue("error", card, msg))
    st = cfg["stretch"]["handling"]
    if st not in STRETCH_CHOICES:
        out.append(Issue("warning", "s_stretch", f"这张表里短时坏段的处理是旧的“{marks.HANDLING_TEXT.get(st, st)}”（这一版只提供四种）：可以照旧用，也可以换成下面的一种"))
    if cfg["stim"]["handling"] == "linear" or st == "linear":
        out.append(Issue("info", "s_stim" if cfg["stim"]["handling"] == "linear" else "s_stretch", "线性插值用到段结束后的采样：非因果"))
    c = causality(p)
    if not c["causal"]:
        bad = [i["part"] for i in c["items"] if i["kind"] in ("range", "noncausal")]
        out.append(Issue("info", "s_ref", "这套参数不是严格因果的：" + "、".join(bad)))
    if cfg["reference"]["kind"] == "average" and contacts is not None and len(contacts) < 8:
        out.append(Issue("warning", "s_ref", "触点很少时平均参考不稳定"))
    if cfg["filter"]["notch_enabled"] and cfg["filter"]["notch_hz"] * 2 > float(cfg["filter"]["lowpass_hz"]) and cfg["filter"]["notch_harmonics"]:
        out.append(Issue("info", "s_hp", "倍频在低通以上的不陷（已被低通压掉）"))
    if cfg["contacts"]["bad_share_max"] < cfg["contacts"]["hard_share_max"]:
        out.append(Issue("warning", "s_contacts", "坏时间占比上限比硬故障占比上限还低：硬故障的阈值不起作用"))
    return out
