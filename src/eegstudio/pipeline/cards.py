"""Step cards of the preprocessing page, declared as data (Qt-free): which parameters a card shows by default, which are folded under
"advanced", how a card is switched on/off, and the validation rules (hard errors from the engine design, warnings from our own rules).

Values live in the same config structure as everything else (sections quality / repair / processing; see ``config.py``); the card only
maps a flat key like ``processing.highpass_hz`` to it. The whole parameter table is stored with the result (``fitted.json``), the
page shows the key parameters only.
"""
from __future__ import annotations

import copy
import math
import re
from dataclasses import dataclass, field

from . import montage as mt
from .engine.signal import output_rate, split_design
from .runner import DEFAULT_ORDER, order_problems

# preset orders of the middle steps (the legacy engine order first); the page offers these instead of free reordering
ORDERS: dict[str, tuple[str, ...]] = {
    "默认：修复→高通→ASR→参考": ("repair", "hp_notch", "asr", "reref"),
    "高通→修复→ASR→参考": ("hp_notch", "repair", "asr", "reref"),
    "修复→高通→参考→ASR": ("repair", "hp_notch", "reref", "asr"),
    "参考→修复→高通→ASR": ("reref", "repair", "hp_notch", "asr"),
}
NOTCH_CHOICES = {"50 Hz": [50], "60 Hz": [60], "不陷波": []}
CHOICE_LABELS = {"preserve": "保留系统参考", "average": "平均参考（健康通道）", "robust": "稳健平均参考（因果）", "bipolar": "双极（输出电极对）",
                 "filtered": "原信号照常滤波", "interpolate": "用其余通道插值", "zero": "置零",
                 **{k: v[0] for k, v in mt.PRESETS.items()}}  # (how the page names the choices of a parameter)


@dataclass(frozen=True)
class Param:
    key: str  # "section.name"
    label: str
    kind: str  # float | int | bool | choice | pairs (a list of electrode pairs written as text)
    lo: float = 0.0
    hi: float = 0.0
    step: float = 0.0
    unit: str = ""
    choices: tuple = ()
    advanced: bool = False
    help: str = ""
    when: tuple = ()  # (config key, value) or several of them: shown only while every one of those settings has its value (e.g. the robust reference's own parameters)


@dataclass(frozen=True)
class Card:
    name: str  # step id: qc_mask | repair | hp_notch | asr | reref | lp_decimate | residual
    title: str
    snapshot: str  # viewer snapshot key after this step
    parts: tuple = ()  # ((config key, label), ...): the switches of this step (bool keys); empty = always on (reref: see is_enabled)
    params: tuple[Param, ...] = ()
    summary: str = ""
    hidden: tuple = ()  # keys that belong to this step (its signature, its table) but are edited elsewhere than in a parameter row (e.g. the sEEG reference's clicked pairs)


CARDS: tuple[Card, ...] = (
    Card("qc_mask", "① 坏道质量掩码", "S1", (), (
        Param("quality.clip_level_counts", "限幅值（0＝从数据估计）", "int", 0, 32767, 1, "计数",
              help="这批记录实际在 ±32255 计数（±3150 µV）处限幅，不是数字满量程 ±32768。0：从数据里估出来；大于 0：就用这个值，不管数据怎么说。1 个计数 = 增益 µV（本批记录 0.0977 µV）"),
        Param("quality.common_mode_enabled", "标记全头大摆幅事件", "bool",
              help="多数通道同时大摆动（参考电极晃动、运动：公共信号的峰峰值超过阈值）或同时限幅，算一个“事件”：整段全通道标“可疑”，信号不动，平均参考能去掉大部分。只有单个通道自己卡在限幅上才掩码置零。关掉：不标事件，每个限幅平台各自掩码置零"),
        Param("quality.clip_episode_blind", "限幅事件里 S8 读取为空", "bool", when=("quality.common_mode_enabled", True),
              help="开：S8 的模型在全头限幅的事件里读不到信号（NaN）；关：读原样。信号本身不动。公共信号的大摆幅不受它影响（模型自己做参考，会抵消）"),
        Param("quality.common_mode_ptp_uv", "大摆幅事件阈值", "float", 500, 6000, 100, "µV", advanced=True, when=("quality.common_mode_enabled", True),
              help="2 s 窗内所有通道的公共信号（逐点取中位数）的峰峰值超过它，就是一个大摆幅事件；调低更敏感，标出的段更多"),
        Param("quality.abs_max_uv", "幅值上限", "float", 200, 5000, 50, "µV", advanced=True, help="去掉公共信号（各通道按各自的增益）之后，窗内幅值超过它判为疑似：标成可疑、不作插值供体、不进 ASR 校准（不置零）。公共的大摆幅不算，只算这个通道自己的大幅值"),
        Param("quality.correlation_min", "最低通道相关", "float", 0.0, 0.9, 0.05, "", advanced=True, help="与其余通道相关低于它、且幅度或高频同时偏离，才判综合离群（单独一项不判）"),
        Param("quality.line_ratio_max", "工频占比上限", "float", 0.05, 1.0, 0.05, "", advanced=True, help="50 Hz 及倍频的功率占比超过它，判为工频污染"),
        Param("quality.clip_tolerance_counts", "限幅容差", "int", 0, 20, 1, "计数", advanced=True, help="离限幅值不超过这个计数的样本都算“贴着限幅”（硬件限幅点会有几个计数的抖动）"),
        Param("quality.flat_seconds", "平坦判定时长", "float", 0.5, 30, 0.5, "s", advanced=True, help="信号几乎不变持续超过这么久，判为平坦（电极脱落、断线）"),
        Param("quality.flat_tolerance_uv", "平坦容差", "float", 0.001, 5, 0.01, "µV", advanced=True, help="起伏小于它就算“几乎不变”"),
        Param("quality.std_min_uv", "最小标准差", "float", 0.01, 5, 0.05, "µV", advanced=True, help="窗内标准差低于它，判为信号过弱（近乎没有信号）"),
        Param("quality.step_max_uv", "相邻点跳变上限", "float", 20, 2000, 10, "µV", advanced=True, help="去掉公共信号之后，相邻两个采样点之差超过它，判为疑似（突变、接触不良）"),
        Param("quality.window_seconds", "判定窗长", "float", 1, 10, 0.5, "s", advanced=True, help="每次判定看多长一段；越长越稳，但掩码起点越晚"),
        Param("quality.step_seconds", "判定步长", "float", 0.25, 5, 0.25, "s", advanced=True, help="每隔多久判定一次；越短掩码边界越细，计算越慢"),
        Param("quality.robust_z", "稳健 z 阈值", "float", 2, 12, 0.5, "", advanced=True, help="与其余通道比较时的离群阈值（偏离中位数的稳健标准差倍数）；越小越敏感"),
    ), "只产生掩码，不改信号；掩码是之后每一步的输入"),
    Card("repair", "② 坏道置零 / 插值", "S2", (("repair.enabled", "修复坏道"),), (
        Param("repair.interpolate", "用相邻通道插值（否则置零）", "bool",
              help="开：坏道段用同一时刻其余好通道按 10-20 位置的距离平方倒数加权补出来；关：置零。同时坏的通道太多或好通道不够时也置零（见更多设置）。两种都带掩码"),
        Param("repair.dropped_channels", "不进入下一步的通道", "channels",
              help="点通道划掉；留空＝全部进入。划掉的通道从 S3 起不进平均参考的平均、不作插值供体、不进 ASR（有划掉的通道时不做 ASR）；"
                   "但它们的行仍在每一步、最终信号和导出里（所有记录、所有人导出的通道都一样），整条带掩码“invalid / dropped”；双极里用到它的对也照常输出、带掩码。"
                   "这一行装什么，由下面的“划掉的通道输出”决定。哪个通道有问题，在“检查”页和坏道清单里看"),
        Param("repair.dropped_fill", "划掉的通道输出", "choice", choices=mt.DROPPED_FILL,
              help="原信号照常滤波：它自己的信号照常走高通、陷波、低通、降采样（平均参考时减去其余好通道的平均）；"
                   "用其余通道插值：整条记录用保留的电极按 10-20 位置的距离平方倒数加权补出来（看起来像正常信号，只有掩码说明它是合成的；保留的电极少于“至少需要的好通道数”时改为置零）；"
                   "置零：整条为 0（双极里用到它的对就成了另一个电极的单极信号）"),
        Param("repair.interpolation_max_bad", "同时可插值的最多坏道数", "int", 1, 8, 1, "", advanced=True, help="同一时刻坏的通道超过这个数就不插值，改为置零（坏得太多时邻居也不可信）"),
        Param("repair.interpolation_min_good", "至少需要的好通道数", "int", 2, 19, 1, "", advanced=True, help="剩下的健康通道少于这个数就不插值，改为置零"),
    ), "被掩码的通道在此步之后不再携带原始坏数据；划掉的通道仍在输出里，整条带掩码"),
    Card("hp_notch", "③ 高通 + 工频陷波", "S3", (("processing.highpass_enabled", "高通"), ("processing.notch_enabled", "工频陷波")), (
        Param("processing.highpass_hz", "高通截止", "float", 0.05, 2.0, 0.05, "Hz",
              help="因果 Butterworth 高通（阶数见更多设置）：去掉直流和慢漂移。高于 1 Hz 会削弱慢波和部分发作起始的慢成分；默认 0.5 Hz"),
        Param("processing.notch_hz", "工频陷波", "choice", choices=tuple(NOTCH_CHOICES),
              help="工频（中国 50 Hz）；默认连倍频一起陷（更多设置）。“不陷波”时工频污染留在信号里"),
        Param("processing.highpass_order", "高通阶数", "int", 1, 4, 1, "", advanced=True, help="高通滤波器的阶数；越高过渡越陡，起始瞬变越长"),
        Param("processing.notch_q", "陷波 Q 值", "float", 5, 100, 5, "", advanced=True, help="陷波的锐度；越大陷得越窄，对邻近频率的影响越小，但恢复越慢"),
        Param("processing.notch_harmonics", "同时陷波倍频", "bool", advanced=True, help="除了 50 Hz，也陷掉它的整数倍（100、150 Hz…，直到低通频率以下）"),
    ), "因果 Butterworth 高通 + 陷波"),
    Card("asr", "④ 去伪迹（ASR）", "S4", (("repair.asr", "ASR 去伪迹"),), (
        Param("repair.asr_cutoff", "重构阈值", "float", 3, 50, 1, "σ", help="越小越激进；过小会削掉发作期的大幅节律"),
        Param("repair.asr_calibration_seconds", "校准时长", "float", 10, 300, 10, "s", advanced=True, help="用开头多长一段干净数据学习“正常脑电”的统计；越长越稳，开头需要等待越久"),
        Param("repair.asr_max_fraction", "最大可重构比例", "float", 0.05, 0.6, 0.05, "", advanced=True, help="一次最多允许重构多大比例的成分；越大越能去掉大伪迹，也越可能削掉真实节律"),
    ), "用过去的干净数据校准；发作期大幅同步节律有被当成伪迹削掉的风险"),
    Card("reref", "⑤ 重参考", "S5", (), (
        Param("processing.reference", "参考方式", "choice", choices=("preserve", "average", "robust", "bipolar"),
              help="preserve＝保留系统参考；average＝平均参考（减去健康通道的平均）；robust＝稳健参考（每秒用过去几秒的数据，找出偏离其余通道很远的通道、排除在平均之外，再用剩下的好通道求平均，只用过去的数据）；bipolar＝输出电极对（在残余复检之后由电极信号派生，之前的步骤都在电极上做）"),
        Param("quality.exclude_anti_phase", "平均参考：排除反相通道", "bool", when=("processing.reference", "average"),
              help="有的通道对所有通道共有的信号（参考电极的摆动）是反相的（增益约 −1，测试项目里的 C3），把它算进平均会让其余通道多留下一部分摆幅。开：检测出来之后把它排除在平均之外（它不再作插值供体、不进 ASR 校准）；它自己的输出仍带着两倍的摆幅，需要的话手动标坏让它被插值。稳健参考不需要这一项"),
        Param("processing.bipolar_preset", "双极：电极对", "choice", choices=mt.PRESET_KEYS, when=("processing.reference", "bipolar"),
              help="默认按文献：双香蕉 18 对（epilepsy2bids）或 TCP 22 对（TUH、DINO-EEG，需要 A1/A2）；也可以自定义"),
        Param("processing.bipolar_pairs", "双极：自定义的对", "pairs", when=(("processing.reference", "bipolar"), ("processing.bipolar_preset", "custom")),
              help="写成 Fp1-F3，用逗号、空格或换行分开；前一个电极减后一个。缺电极的对会被丢弃并列出"),
        Param("processing.robust_window_seconds", "稳健参考：判定窗口", "float", 2, 60, 1, "s", when=("processing.reference", "robust"),
              help="每秒用过去这么长的数据判一次哪些通道不进平均（只用过去的数据）"),
        Param("processing.robust_z", "稳健参考：z 阈值", "float", 2, 12, 0.5, "", when=("processing.reference", "robust"),
              help="一个通道减去平均之后的标准差，比各通道的中位数高出这么多个稳健标准差，就不进平均；越小排除得越多"),
        Param("processing.robust_iterations", "稳健参考：迭代次数", "int", 1, 6, 1, "", when=("processing.reference", "robust"),
              help="排除离群通道、用剩下的重算平均、再判一次，重复这么多轮；剩下的好通道少于一半时一个也不排除"),
    ), "同一次发作在不同参考下看起来可以很不同；在检查页可随时切换导联"),
    Card("lp_decimate", "⑥ 低通 + 降采样", "S6", (("processing.lowpass_enabled", "低通"), ("processing.resample_enabled", "降采样")), (
        Param("processing.output_hz", "输出采样率", "choice", choices=(125, 250, 500),
              help="低通之后整数倍抽取到这个采样率（要能整除原采样率）；低通的阻带边不能高于它的一半，否则高频会混叠进来"),
        Param("processing.lowpass_pass_hz", "低通通带边", "float", 20, 100, 1, "Hz",
              help="低于它的频率几乎不衰减（通带损失见更多设置），到阻带边之间逐渐压低；默认 40 Hz"),
        Param("processing.lowpass_stop_hz", "低通阻带边", "float", 40, 250, 5, "Hz", advanced=True, help="从这个频率起必须被压低（抗混叠）；离通带边越近滤波器越陡、越长"),
        Param("processing.pass_loss_db", "通带损失", "float", 0.1, 3, 0.1, "dB", advanced=True, help="通带边允许的最大衰减；越小通带越平，滤波器越长"),
        Param("processing.stop_attenuation_db", "阻带衰减", "float", 30, 120, 5, "dB", advanced=True, help="阻带内要压低多少；越大混叠越少，滤波器越长"),
    ), "抗混叠低通 + 整数倍降采样"),
    Card("residual", "⑦ 残余复检", "S7", (("processing.residual_enabled", "残余复检"),), (
        Param("processing.residual_apply", "把判为无效的通道置零/插值", "bool", help="默认只检测、标掩码和可疑标记，最终信号不变（实测只涉及约 0.1% 的样本）；打开后还会在输出里把它判为无效的通道置零（开了插值就插值），与旧引擎一致"),
        Param("processing.warmup_seconds", "预热时长", "float", 5, 120, 5, "s", advanced=True, help="记录开头这段时间只用来让检测器稳定，不做判定"),
        Param("processing.physical_min_uv", "物理下限", "float", -20000, 0, 100, "µV", advanced=True, help="最终信号低于它判为非生理（残余复检）"),
        Param("processing.physical_max_uv", "物理上限", "float", 0, 20000, 100, "µV", advanced=True, help="最终信号高于它判为非生理（残余复检）"),
    ), "对最终信号再做一轮检测（只读审计）：还剩的异常成为最终掩码和可疑标记，信号不变；可选再置零"),
)
CARD_BY_NAME = {c.name: c for c in CARDS}
PARAM_BY_KEY = {p.key: p for c in CARDS for p in c.params}


# ---------------------------------------------------------------------------------------------------- values
def parse_channels(text) -> list[str]:
    """"C3, T3\nPz" (or a list) -> ["C3", "T3", "Pz"]: names separated by commas, semicolons, spaces or new lines; repeated names (any case) once. Raises ValueError on a token
    that cannot be an electrode name."""
    joined = " ".join(text) if isinstance(text, (list, tuple)) else str(text)
    out: list[str] = []
    for t in (t for t in re.split(r"[,;\s，；]+", joined) if t):
        if not re.fullmatch(r"[A-Za-z0-9']+", t):
            raise ValueError(f"“{t}”不是通道名（写成 C3，用逗号或空格分开）")
        if t.upper() not in {x.upper() for x in out}:
            out.append(t)
    return out


def get_value(cfg: dict, key: str):
    section, name = key.split(".")
    try:
        v = cfg[section][name]
    except KeyError:  # a table of an older version: the parameter did not exist then, the default is what it did
        from .config import defaults
        v = defaults()[section][name]
    if key == "processing.notch_hz":
        return next((label for label, hz in NOTCH_CHOICES.items() if hz == list(v)), "自定义")
    if key in ("processing.bipolar_pairs", "repair.dropped_channels"):
        return ", ".join(v)  # (shown and edited as text)
    return v


def set_value(cfg: dict, key: str, value) -> None:
    """Set one parameter (in place), coercing to the declared kind; raises ValueError for values outside the card's range."""
    p = PARAM_BY_KEY.get(key)
    if p is None:
        raise KeyError(f"unknown parameter {key}")
    section, name = key.split(".")
    if p.kind == "bool":
        v = bool(value)
    elif p.kind == "int":
        v = int(round(float(value)))
    elif p.kind == "float":
        v = float(value)
    elif p.kind == "pairs":
        cfg[section][name] = mt.parse_pairs(value)  # raises ValueError with what is wrong
        return
    elif p.kind == "channels":
        cfg[section][name] = parse_channels(value)
        return
    else:
        if key == "processing.notch_hz":
            if value not in NOTCH_CHOICES:
                raise ValueError(f"unknown notch choice {value!r}")
            cfg[section][name] = list(NOTCH_CHOICES[value])
            return
        v = next((c for c in p.choices if str(c) == str(value)), None)  # QML hands choices over as text
        if v is None:
            raise ValueError(f"{key}: {value!r} is not one of {p.choices}")
        cfg[section][name] = v
        return
    if p.kind in ("int", "float") and not (p.lo <= v <= p.hi) and not math.isnan(v):
        raise ValueError(f"{p.label}应在 {p.lo:g}–{p.hi:g} {p.unit} 之间")
    cfg[section][name] = v


def _set_key(cfg: dict, key: str, on: bool) -> None:
    section, name = key.split(".")
    cfg[section][name] = bool(on)


def set_switch(cfg: dict, card: str, on: bool) -> None:
    """Include / leave out a whole step (all its parts). The re-reference step is "on" when the reference is not 'preserve'."""
    c = CARD_BY_NAME[card]
    if card == "reref":
        cfg["processing"]["reference"] = ("average" if cfg["processing"]["reference"] == "preserve" else cfg["processing"]["reference"]) if on else "preserve"
        return
    if not c.parts:
        raise ValueError(f"{card} cannot be switched off")
    for key, _ in c.parts:
        _set_key(cfg, key, on)


def set_part(cfg: dict, key: str, on: bool) -> None:
    """Switch one part of a step (e.g. the high-pass or the notch of the filter step)."""
    if key not in {k for c in CARDS for k, _ in c.parts}:
        raise KeyError(f"unknown switch {key}")
    _set_key(cfg, key, on)


def part_values(cfg: dict, card: str) -> list[dict]:
    out = []
    for key, label in CARD_BY_NAME[card].parts:
        section, name = key.split(".")
        out.append(dict(key=key, label=label, on=bool(cfg[section].get(name, True))))
    return out


def is_enabled(cfg: dict, card: str) -> bool:
    c = CARD_BY_NAME[card]
    if card == "reref":
        return cfg["processing"]["reference"] != "preserve"
    if c.parts:
        return any(p["on"] for p in part_values(cfg, card))
    return True


def order_of(cfg: dict) -> tuple[str, ...]:
    return tuple(cfg["processing"].get("order", DEFAULT_ORDER))


def order_label(cfg: dict) -> str:
    return next((k for k, v in ORDERS.items() if v == order_of(cfg)), "自定义")


def set_order(cfg: dict, label: str) -> None:
    if label not in ORDERS:
        raise ValueError(f"unknown order {label!r}")
    cfg["processing"]["order"] = list(ORDERS[label])


def is_shown(cfg: dict, p: Param) -> bool:
    """A parameter with ``when`` conditions is shown only while the settings it depends on have the given values."""
    if not p.when:
        return True
    conditions = (p.when,) if isinstance(p.when[0], str) else p.when
    return all(str(get_value(cfg, key)) == str(value) for key, value in conditions)


def card_values(cfg: dict, card: str) -> list[dict]:
    return [dict(key=p.key, label=p.label, kind=p.kind, lo=p.lo, hi=p.hi, step=p.step, unit=p.unit, choices=list(p.choices), advanced=p.advanced,
                 help=p.help, value=get_value(cfg, p.key)) for p in CARD_BY_NAME[card].params if is_shown(cfg, p)]


# ---------------------------------------------------------------------------------------------------- validation
@dataclass
class Issue:
    level: str  # error | warning | info
    card: str
    text: str


def validate(cfg: dict, fs: float, samples: int | None = None, n_channels: int | None = None, names: list[str] | None = None) -> list[Issue]:
    """Hard errors (the engine would refuse or the numbers would be meaningless) and warnings (allowed, but worth a second look). ``names``: the electrodes of the
    record (what a bipolar table is checked against)."""
    out: list[Issue] = []
    p, r, q = cfg["processing"], cfg["repair"], cfg["quality"]
    try:
        split_design(fs, p)
    except ValueError as e:
        msgs = {"Require 0 <": "需满足：0 < 高通 < 低通通带边 < 低通阻带边 < 输入奈奎斯特频率", "Lowpass stopband must begin": "低通阻带边不能高于输出采样率的一半",
                "integer decimation": f"输出采样率必须整除输入采样率（{fs:g} Hz）", "Frequency must be positive": "陷波频率必须低于输入奈奎斯特频率"}
        text = next((v for k, v in msgs.items() if k in str(e)), str(e))
        if "Require 0 <" in str(e):  # a chain of edges: it can be broken from either the high-pass or the low-pass card
            out.append(Issue("error", "hp_notch", text))
            out.append(Issue("error", "lp_decimate", text))
        else:
            out.append(Issue("error", "lp_decimate" if "Lowpass" in str(e) or "decimation" in str(e) else "hp_notch", text))
    for rate, where in ((fs, "输入"), (output_rate(p, fs) if not any(i.level == "error" for i in out) else fs, "输出")):
        bad = [k for k in ("window_seconds", "step_seconds") if abs(q[k] * rate - round(q[k] * rate)) > 1e-8]
        if bad:  # the quality detector (S1 at the input rate, S7 at the output rate) needs whole samples
            out.append(Issue("error", "qc_mask" if where == "输入" else "residual",
                             f"判定窗长/步长在{where}采样率 {rate:g} Hz 下不是整数个采样点（{'、'.join(f'{q[k]:g} s' for k in bad)}）"))
    for msg in order_problems(list(order_of(cfg)), r["asr"]):
        out.append(Issue("error", "asr", msg))
    dropped = [n for n in r.get("dropped_channels", [])]
    if dropped and names:
        have = {n.upper() for n in names}
        gone = [n for n in dropped if n.upper() not in have]
        if gone:
            out.append(Issue("warning", "repair", f"“不进入下一步的通道”里的 {'、'.join(gone)} 不在这条记录里（忽略）"))
        left = [n for n in names if n.upper() not in {d.upper() for d in dropped}]
        if len(left) < 2:
            out.append(Issue("error", "repair", "不进入下一步的通道太多：至少要留 2 个通道"))
        elif r.get("dropped_fill", "filtered") == "interpolate" and len(left) < int(r["interpolation_min_good"]):
            out.append(Issue("warning", "repair", f"划掉的通道选了“用其余通道插值”，但只留下 {len(left)} 个电极（少于至少需要的 {r['interpolation_min_good']} 个）：它们会被置零"))
    if r["interpolate"] and r["interpolation_min_good"] > (n_channels or 99) - 1:
        out.append(Issue("error", "repair", "至少需要的好通道数超过了通道总数"))
    if samples is not None and r["asr"] and r["asr_calibration_seconds"] * fs >= samples:
        out.append(Issue("warning", "asr", "校准时长超过这条记录的长度：这条记录没有足够的干净数据校准，不会做去伪迹（信号原样通过）"))
    if q["line_hz"] != 50 and 50 in p["notch_hz"]:
        out.append(Issue("warning", "hp_notch", f"质量检测按 {q['line_hz']:g} Hz 判工频，但陷波设为 50 Hz，两者不一致"))
    if q["line_hz"] == 50 and p["notch_hz"] and 50 not in p["notch_hz"]:
        out.append(Issue("warning", "hp_notch", "质量检测按 50 Hz 判工频，但陷波不是 50 Hz"))
    if not p["notch_hz"]:
        out.append(Issue("warning", "hp_notch", "未做工频陷波：工频污染会留在信号里"))
    if r["asr"]:
        out.append(Issue("warning", "asr", "ASR 可能把发作期的大幅同步节律当成伪迹削掉：请看“发作段能量保留比”并在对比视图里复核"))
        if r["asr_cutoff"] < 10:
            out.append(Issue("warning", "asr", f"重构阈值 {r['asr_cutoff']:g} σ 偏激进（常用 20 左右）"))
    if p["reference"] == "robust":
        out.append(Issue("info", "reref", "稳健参考为因果滑窗版；P0.5 在现有记录中未见坏公共参考，稳健与普通平均参考的下游结果相同"))
    if p["reference"] in ("average", "robust") and (n_channels or 99) < 8:
        out.append(Issue("warning", "reref", "通道很少时平均参考不稳定"))
    if p["reference"] == "bipolar":
        out += _validate_bipolar(cfg, names)
    if order_of(cfg) != DEFAULT_ORDER:
        out.append(Issue("warning", "asr", "步骤顺序与旧引擎不同：请先在消融台比较，再用于正式处理"))
    if r["asr"] and not p.get("highpass_enabled", True):
        out.append(Issue("warning", "asr", "ASR 的校准假设信号已去除直流和慢漂移：高通关闭时不建议开 ASR"))
    if p.get("resample_enabled", True) and not p.get("lowpass_enabled", True) and fs > p["output_hz"]:
        out.append(Issue("warning", "lp_decimate", "降采样前没有低通：高频成分会混叠进低频（抗混叠低通就是为此）"))
    if not p.get("resample_enabled", True) and fs >= 1000:
        out.append(Issue("info", "lp_decimate", f"不降采样：输出保持 {fs:g} Hz，文件和显示都会大得多"))
    if not r.get("enabled", True) and r["interpolate"]:
        out.append(Issue("warning", "repair", "“修复坏道”已关闭，插值选项不会起作用"))
    if p["highpass_hz"] > 1.0 and p.get("highpass_enabled", True):
        out.append(Issue("warning", "hp_notch", "高通高于 1 Hz 会削弱慢波和部分发作起始的慢成分"))
    return out


def _validate_bipolar(cfg: dict, names: list[str] | None) -> list[Issue]:
    out: list[Issue] = []
    if order_of(cfg) != DEFAULT_ORDER:
        out.append(Issue("error", "reref", "双极参考只能用默认的步骤顺序（参考在去伪迹之后）"))
    try:
        pairs = mt.pairs_of(cfg["processing"])
    except ValueError as e:
        return out + [Issue("error", "reref", f"电极对写得不对：{e}")]
    if not pairs:
        return out + [Issue("error", "reref", "自定义的电极对是空的：写成 Fp1-F3，用逗号、空格或换行分开")]
    out.append(Issue("info", "reref", "双极：坏道、插值、ASR 和残余复检都在电极上做，电极对在最后由电极信号派生（坏电极能归到电极、能按位置插值）；"
                                      "一对的任一电极被掩码，这一对就被掩码"))
    if names is not None:
        pairing = mt.build(pairs, list(names))
        if not pairing.names:
            out.append(Issue("error", "reref", "给定的电极对没有一对能用：记录的电极里没有它们"))
            return out
        if pairing.dropped_pairs:
            lacking = "；".join(f"{p}（缺 {'、'.join(m)}）" for p, m in pairing.dropped_pairs[:6]) + (f" 等 {len(pairing.dropped_pairs)} 对" if len(pairing.dropped_pairs) > 6 else "")
            out.append(Issue("info", "reref", f"{len(pairing.dropped_pairs)} 对因缺电极被丢弃：{lacking}"))
        if pairing.unused:
            out.append(Issue("info", "reref", f"这些电极不在最终信号里（没有对用到它们）：{'、'.join(pairing.unused)}"))
    return out


def has_errors(issues: list[Issue]) -> bool:
    return any(i.level == "error" for i in issues)


def signature(cfg: dict, upto: str) -> str:
    """Identity of everything that decides what the steps up to and including ``upto`` do: a step's confirmation holds only for this."""
    import hashlib
    import json
    keys: list[str] = []
    for c in CARDS:
        keys += [p.key for p in c.params] + [k for k, _ in c.parts]
        if c.name == upto:
            break
    else:
        raise KeyError(upto)
    vals = [[k, cfg[k.split(".")[0]].get(k.split(".")[1])] for k in dict.fromkeys(keys)] + [["order", list(order_of(cfg))]]
    return hashlib.sha1(json.dumps(vals, sort_keys=True).encode()).hexdigest()[:16]


def causal(cfg: dict) -> bool:
    """All steps of this configuration are causal (the only non-causal parts would be retrospective options, none is enabled in this version)."""
    return True


def changed_keys(a: dict, b: dict) -> list[str]:
    keys = list(PARAM_BY_KEY) + [k for c in CARDS for k, _ in c.parts if k not in PARAM_BY_KEY]
    return [k for k in keys if get_value(a, k) != get_value(b, k)] + (["processing.order"] if order_of(a) != order_of(b) else [])


def copy_config(cfg: dict) -> dict:
    return copy.deepcopy(cfg)


# ---------------------------------------------------------------------------------------------------- a set of step cards (one per branch)
class CardSet:
    """What the step page (``ui/prep_backend.py``, ``qml/StepWorkbench.qml``) needs to know about the steps of one branch: the cards in their order and how a card's
    values, switches and labels are read from a parameter table. ``EEG`` is the scalp branch (the functions above, unchanged); the sEEG branch has its own
    (``seeg/cards.py``). Everything that changes a table goes through the session (``set_value`` / ``set_switch`` / ``set_part``), not through this object."""

    name = ""
    cards: tuple[Card, ...] = ()
    first = ""  # the step selected when a record is opened
    final = ""  # "run up to this step" on it is the whole run
    never_locked: frozenset = frozenset()  # viewer stages that stay selectable while working step by step
    orders: dict = {}  # preset step orders (empty: the order is fixed)

    @property
    def by_name(self) -> dict[str, Card]:
        return {c.name: c for c in self.cards}

    def card_values(self, cfg: dict, card: str) -> list[dict]:
        raise NotImplementedError

    def part_values(self, cfg: dict, card: str) -> list[dict]:
        raise NotImplementedError

    def is_enabled(self, cfg: dict, card: str) -> bool:
        raise NotImplementedError

    def has_switch(self, card: Card) -> bool:
        return bool(card.parts)

    def get_value(self, cfg: dict, key: str):
        raise NotImplementedError

    def order_label(self, cfg: dict) -> str:
        return ""

    def causal(self, cfg: dict) -> bool:
        return True

    def choice_label(self, key: str, choice) -> str:
        return f"{choice:g} Hz" if isinstance(choice, (int, float)) else str(choice)

    def run_label(self, card: str) -> str:
        return "运行到最后（全部）" if card == self.final else "运行到此步"

    def work_text(self, work: dict) -> str:
        return ""

    def decorate(self, p: dict, session) -> None:
        """Extra fields a parameter's editor needs (e.g. the buttons of a channel list)."""


class _EegCards(CardSet):
    name = "eeg"
    cards = CARDS
    first = "qc_mask"
    final = "residual"
    never_locked = frozenset({"S7"})
    orders = ORDERS

    def card_values(self, cfg, card):
        return card_values(cfg, card)

    def part_values(self, cfg, card):
        return part_values(cfg, card)

    def is_enabled(self, cfg, card):
        return is_enabled(cfg, card)

    def has_switch(self, card):
        return bool(card.parts) or card.name == "reref"

    def get_value(self, cfg, key):
        return get_value(cfg, key)

    def order_label(self, cfg):
        return order_label(cfg)

    def causal(self, cfg):
        return causal(cfg)

    def choice_label(self, key, choice):
        return CHOICE_LABELS.get(choice, super().choice_label(key, choice))

    def run_label(self, card):
        return "运行质量检测" if card == "qc_mask" else super().run_label(card)

    def work_text(self, w):
        n = f"（{w['qc_done']}/{w['total']} 个记录）" if w.get("total", 1) > 1 else ""
        qc = {"ok": "质量检测：已做" + n, "none": "质量检测：未做" + n + "（或质量参数已改，点“预览”重新检测）"}[w["qc"]]
        asr = {"off": "", "ok": " · 去伪迹校准：已做", "none": " · 去伪迹校准：未做（预览时自动进行）", "insufficient": " · 去伪迹校准：干净数据不足"}[w["asr"]]
        return qc + asr

    def decorate(self, p, session):
        if p["kind"] == "channels":  # buttons: the electrodes of the records, and which of them are left out (names the records do not have stay in the list, to be clicked off)
            chosen = parse_channels(p["value"])
            have = {c.upper() for c in session.channel_names()}
            p["options"] = session.channel_names() + [c for c in chosen if c.upper() not in have]
            p["chosen"] = [o for o in p["options"] if o.upper() in {c.upper() for c in chosen}]


EEG = _EegCards()


class TableCards(CardSet):
    """A card set over a plain two-level table (``{section: {name: value}}``) with its own defaults: the values, switches, signatures and changes of a branch other than
    EEG (whose functions above stay as they are, so that its signatures and confirmations never change). A subclass sets ``cards`` and ``defaults()``, and may override
    ``switch_hook`` for a step that is switched by a value rather than by bool parts."""

    def defaults(self) -> dict:
        raise NotImplementedError

    @property
    def param_by_key(self) -> dict[str, Param]:
        return {p.key: p for c in self.cards for p in c.params}

    def get_value(self, cfg, key):
        section, name = key.split(".")
        try:
            return cfg[section][name]
        except KeyError:  # (a table of an older version)
            return self.defaults()[section][name]

    def set_value(self, cfg: dict, key: str, value) -> None:
        p = self.param_by_key.get(key)
        if p is None:
            raise KeyError(f"unknown parameter {key}")
        section, name = key.split(".")
        if p.kind == "bool":
            v = bool(value)
        elif p.kind == "int":
            v = int(round(float(value)))
        elif p.kind == "float":
            v = float(value)
        elif p.kind in ("channels", "candidates"):
            cfg.setdefault(section, {})[name] = parse_channels(value)
            return
        else:
            v = next((c for c in p.choices if str(c) == str(value)), None)  # (QML hands choices over as text)
            if v is None:
                raise ValueError(f"{p.label}：{value!r} 不是可选的值")
            cfg.setdefault(section, {})[name] = v
            return
        if p.kind in ("int", "float") and not (p.lo <= v <= p.hi) and not math.isnan(v):
            raise ValueError(f"{p.label}应在 {p.lo:g}–{p.hi:g} {p.unit} 之间")
        cfg.setdefault(section, {})[name] = v

    def switch_hook(self, card: str):
        """(is_enabled(cfg), set_switch(cfg, on)) for a step switched by a value, or None (the step is switched by its bool parts)."""
        return None

    def has_switch(self, card):
        return bool(card.parts) or self.switch_hook(card.name) is not None

    def part_values(self, cfg, card):
        return [dict(key=k, label=lab, on=bool(self.get_value(cfg, k))) for k, lab in self.by_name[card].parts]

    def is_enabled(self, cfg, card):
        hook = self.switch_hook(card)
        if hook is not None:
            return hook[0](cfg)
        parts = self.part_values(cfg, card)
        return any(p["on"] for p in parts) if parts else True

    def set_switch(self, cfg, card, on):
        hook = self.switch_hook(card)
        if hook is not None:
            hook[1](cfg, bool(on))
            return
        c = self.by_name[card]
        if not c.parts:
            raise ValueError(f"{card} cannot be switched off")
        for key, _ in c.parts:
            section, name = key.split(".")
            cfg.setdefault(section, {})[name] = bool(on)

    def set_part(self, cfg, key, on):
        if key not in {k for c in self.cards for k, _ in c.parts}:
            raise KeyError(f"unknown switch {key}")
        section, name = key.split(".")
        cfg.setdefault(section, {})[name] = bool(on)

    def is_shown(self, cfg, p: Param) -> bool:
        if not p.when:
            return True
        conditions = (p.when,) if isinstance(p.when[0], str) else p.when
        return all(str(self.get_value(cfg, key)) == str(value) for key, value in conditions)

    def card_values(self, cfg, card):
        out = []
        for p in self.by_name[card].params:
            if self.is_shown(cfg, p):
                v = self.get_value(cfg, p.key)
                out.append(dict(key=p.key, label=p.label, kind=p.kind, lo=p.lo, hi=p.hi, step=p.step, unit=p.unit, choices=list(p.choices), advanced=p.advanced,
                                help=p.help, value=", ".join(v) if p.kind in ("channels", "candidates") else v))
        return out

    def card_keys(self, card: Card) -> list[str]:
        return [p.key for p in card.params] + [k for k, _ in card.parts] + list(card.hidden)

    def signature(self, cfg: dict, upto: str) -> str:
        """Everything that decides what the steps up to and including ``upto`` do (a step's confirmation holds only for this)."""
        import hashlib
        import json
        keys: list[str] = []
        for c in self.cards:
            keys += self.card_keys(c)
            if c.name == upto:
                break
        else:
            raise KeyError(upto)
        vals = [[k, self.get_value(cfg, k)] for k in dict.fromkeys(keys)]
        return hashlib.sha1(json.dumps(vals, sort_keys=True, default=str).encode()).hexdigest()[:16]

    def changed_keys(self, a: dict, b: dict) -> list[str]:
        keys = dict.fromkeys(k for c in self.cards for k in self.card_keys(c))
        return [k for k in keys if self.get_value(a, k) != self.get_value(b, k)]

    def complete(self, cfg: dict | None) -> dict:
        """The table with every key (missing ones from the defaults; unknown ones are dropped)."""
        out = self.defaults()
        for section, values in (cfg or {}).items():
            if section in out and isinstance(values, dict):
                out[section].update({k: v for k, v in values.items() if k in out[section]})
        return out
