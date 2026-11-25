"""Manual-check items of the preprocessing page (Qt-free).

Each card gets a few items computed from the result (``report.json``, ``quality.json``, ``fitted.json``) and, for the ASR card, from short
on-demand previews around labelled spans. An item is ``ok`` / ``info`` (nothing to decide) or ``review`` (a person must look and confirm).
Confirmations are stored beside the result with the person's name and the result they refer to; a new run with different parameters
makes older confirmations stale.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from scipy import signal as sps

from .engine.signal import notch_frequencies, split_design
from .engine.signal import output_rate
from .masks import annotated
from .runner import Fitted, preview


@dataclass
class Item:
    id: str
    card: str
    title: str
    value: str
    status: str  # ok | info | review
    detail: str = ""


def result_id(fitted: dict | Fitted) -> str:
    """Short id of the processing that produced a result: its full parameter table and fitted masks."""
    d = fitted.to_json() if isinstance(fitted, Fitted) else fitted
    return hashlib.sha1(json.dumps([d["config"], d["masks"], d["asr"]], sort_keys=True).encode()).hexdigest()[:12]


def _channel_seconds(rows: list[dict], names: list[str], hard=("invalid", "unknown")) -> np.ndarray:
    sec = np.zeros(len(names))
    for m in rows:
        if m.get("status", "invalid") in hard and m.get("channel") in names:
            sec[names.index(m["channel"])] += m["end"] - m["start"]
    return sec


def _pct(x: float) -> str:
    return f"{100 * x:.1f} %"


def _top(names, values, n=4, fmt=lambda v: f"{v:.0f}") -> str:
    order = np.argsort(values)[::-1][:n]
    return "、".join(f"{names[i]} {fmt(values[i])}" for i in order if values[i] > 0) or "无"


# ---------------------------------------------------------------------------------------------------- filter responses
def _gain_db(sos: np.ndarray, fs: float, freqs) -> np.ndarray:
    _, h = sps.sosfreqz(sos, worN=np.asarray(freqs, float), fs=fs)
    return 20 * np.log10(np.maximum(np.abs(h), 1e-12))


def filter_response(fitted: Fitted) -> dict:
    """Gains (dB) of the high-pass+notch stage and of the anti-alias low-pass at the frequencies that matter for EEG."""
    p, fs = fitted.config["processing"], fitted.fs
    pre, post, factor, settling = split_design(fs, p)
    f_hp = [0.1, p["highpass_hz"], 1.0, 4.0, 10.0, 30.0]
    notches = notch_frequencies(fs, p)
    hp_on = p.get("highpass_enabled", True) and len(pre) > 0
    out = dict(highpass={f: float(g) for f, g in zip(f_hp, _gain_db(pre, fs, f_hp))} if hp_on else {},
               notch={f: float(g) for f, g in zip(notches, _gain_db(pre, fs, notches))} if notches else {},
               lowpass={f: float(g) for f, g in zip([10.0, p["lowpass_pass_hz"], p["lowpass_stop_hz"]], _gain_db(post, fs, [10.0, p["lowpass_pass_hz"], p["lowpass_stop_hz"]]))} if len(post) else {},
               settling=settling, factor=factor, output_nyquist=output_rate(p, fs) / 2)
    return out


# ---------------------------------------------------------------------------------------------------- ASR retention
def asr_retention(read, samples: int, fitted: Fitted, windows: list[tuple[float, float]], controls: list[tuple[float, float]], max_len: float = 60.0) -> dict:
    """RMS(after ASR)/RMS(before ASR) per window, taken from on-demand previews of S3 (input of ASR) and S4 (its output).
    1 means the span was left alone; windows are cut to ``max_len`` s around their centre."""
    def ratio(t0, t1):
        c = (t0 + t1) / 2
        t0, t1 = max(0.0, c - min(t1 - t0, max_len) / 2), min(samples / fitted.fs, c + min(t1 - t0, max_len) / 2)
        got = preview(read, samples, fitted, t0, t1, keys=("S3", "S4"))
        before = np.sqrt(np.mean(got["S3"] ** 2, axis=1))
        after = np.sqrt(np.mean(got["S4"] ** 2, axis=1))
        ok = before > 1e-6
        return float(np.sqrt(np.mean(after[ok] ** 2)) / np.sqrt(np.mean(before[ok] ** 2))) if ok.any() else float("nan")
    return dict(events=[ratio(*w) for w in windows], controls=[ratio(*w) for w in controls])


def pick_controls(duration: float, avoid: list[tuple[float, float]], masks: list[dict], n: int = 5, length: float = 60.0, seed: int = 0) -> list[tuple[float, float]]:
    """Windows away from every labelled span (and from masks) to serve as the control for the retention ratio."""
    rng = np.random.default_rng(seed)
    out = []
    bad = [(m["start"], m["end"]) for m in masks if m.get("status", "invalid") in ("invalid", "unknown")] + list(avoid)
    for _ in range(400):
        if len(out) >= n or duration < 4 * length:
            break
        a = float(rng.uniform(length, duration - 2 * length))
        if all(a + length < s - length or a > e + length for s, e in bad):
            out.append((a, a + length))
    return out


# ---------------------------------------------------------------------------------------------------- items
def _clip_rule(q: dict, clip: dict) -> str:
    """How the clip level is used (a sentence for the item's detail): per sample (plateaus, and what is done with them) or the old 2 s window rule."""
    tol = clip.get("tolerance_counts", 3)
    if not q.get("clip_per_sample", True):
        return f"饱和按旧的窗口规则判（2 s 窗内 ≥ {100 * q.get('saturation_fraction', .01):.0f} % 的样本在 ±{tol} 计数内）。"
    policy = "episode" if q.get("common_mode_enabled", True) else q.get("clip_policy", "zero")
    what = ("保留信号，只标成“可疑”（不置零）" if policy == "flag" else
            f"多数（≥ {100 * q.get('clip_episode_fraction', .5):.0f} %）通道同时限幅是全头事件：整段全通道标“可疑”、信号不动" + ("，S8 在其中读取为空" if q.get("clip_episode_blind", True) else "，S8 照读") + "；只有单个通道的限幅才掩码并置零/插值"
            if policy == "episode" else "掩码并置零/插值")
    return (f"逐样本判：连续 ≥ {q.get('clip_min_samples', 2)} 个样本在 ±{tol} 计数内就是限幅平台，平台之后再保持 {q.get('clip_hold_seconds', 0.1):g} s，相近的并成一段；{what}。")


def compute_items(fitted: Fitted, report: dict, quality: dict, duration: float, *, asr_ratios: dict | None = None, label_count: int = 0) -> list[Item]:
    names, cfg = fitted.names, fitted.config
    n = len(names)
    items: list[Item] = []

    # ---- masks
    sec = _channel_seconds(annotated(fitted.masks), names)  # (what the person sees: the masks from where their evidence starts)
    share = sec / duration
    worst = float(share.max()) if n else 0.0
    items.append(Item("qc.share", "qc_mask", "各通道被掩码的时间比例", f"最高 {_pct(worst)}", "review" if worst > 0.2 or (share > 0.1).sum() >= 3 else "ok",
                      "排名：" + _top(names, share * 100, fmt=lambda v: f"{v:.1f} %")))
    k = np.zeros(int(duration) + 2)
    for m in fitted.masks:
        if m.get("status", "invalid") in ("invalid", "unknown") and m.get("channel") in names:
            k[int(m["start"]): int(np.ceil(m["end"]))] += 1
    many = float((k[: int(duration)] >= max(3, n // 4)).mean()) if duration > 1 else 0.0
    items.append(Item("qc.together", "qc_mask", "多个通道同时被掩码的时间", _pct(many), "review" if many > 0.05 else "ok",
                      f"同时 ≥ {max(3, n // 4)} 个通道被掩码；占比高通常说明公共参考或运动伪迹，而不是单个坏电极"))
    cm = sorted((f["start"], f["end"]) for f in quality.get("flags", []) if "common_mode" in f.get("reason", ""))
    cm_sec, last = 0.0, 0.0
    for a, b in cm:  # the union over channels: the time during which the flag stands
        a = max(a, last)
        if b > a:
            cm_sec, last = cm_sec + (b - a), b
    p_ = cfg["quality"]
    if p_.get("common_mode_enabled", True):
        items.append(Item("qc.common", "qc_mask", "大摆幅事件（公共信号）", f"{cm_sec:.0f} s（{_pct(cm_sec / duration)}）", "review" if cm_sec / duration > 0.05 else "ok",
                          f"所有通道的公共信号（逐点中位数）在 2 s 窗内峰峰值 > {p_.get('common_mode_ptp_uv', 2000):g} µV：全通道标为“可疑”，不置零；"
                          "多为参考电极或运动，平均参考能去掉大部分（实测约 87 %），剩下的仍比平时大一个量级；这些时间的发作判读要格外小心。"
                          "注意：与其它通道反相的通道（对公共信号的增益约 −1，如记录时用了另一个参考）在平均参考后反而更大，需要单独看"))
    eps = sorted({(f["start"], f["end"]) for f in quality.get("flags", []) if "clip_episode" in f.get("reason", "")})
    if cfg["quality"].get("common_mode_enabled", True) and cfg["quality"].get("clip_per_sample", True):
        ep_sec, last = 0.0, 0.0
        for a, b in eps:  # (the same stretch for every channel; merged after the final quality step, so overlaps are taken once)
            a = max(a, last)
            if b > a:
                ep_sec, last = ep_sec + (b - a), b
        items.append(Item("qc.clip_episode", "qc_mask", "全头限幅事件", f"{len(eps)} 个 · {ep_sec:.0f} s（{_pct(ep_sec / duration)}）", "review" if ep_sec / duration > 0.05 else "ok",
                          "多数通道同时贴着限幅值：参考电极或运动造成的大摆幅，限幅只是峰顶。整段全通道标“可疑”、信号不动；"
                          + ("S8 的模型在其中读取为空。" if cfg["quality"].get("clip_episode_blind", True) else "S8 照常读取。") + "这些时间的发作判读要格外小心"))
    clip = report.get("quality_clip")
    if clip is not None:
        if clip.get("source") == "manual":
            items.append(Item("qc.clip", "qc_mask", "限幅值（手动设置）", f"±{clip['level_counts']} 计数 = ±{clip['level_uv']:.0f} µV", "info",
                              f"你设的值，没有看数据；{_clip_rule(cfg['quality'], clip)}"))
        elif clip.get("source") == "data":
            items.append(Item("qc.clip", "qc_mask", "限幅值（从数据估计）", f"±{clip['level_counts']} 计数 = ±{clip['level_uv']:.0f} µV", "info",
                              f"这个值上有 {clip['samples_at_level']} 个样本；{_clip_rule(cfg['quality'], clip)}"
                              "数字满量程 ±32768 计数，这批记录在这之前就已限幅"))
        else:
            items.append(Item("qc.clip", "qc_mask", "限幅值", "按数字满量程", "info", f"没能从数据里估出限幅值（{clip.get('reason', '')}）：只认数字满量程"))
    stretches = sum(1 for m in fitted.masks if m.get("status", "invalid") == "invalid")
    items.append(Item("qc.list", "qc_mask", "坏道清单已人工浏览", f"{stretches} 段无效", "review", "在“检查”页右侧“坏道清单”里逐段浏览，误报可标为“不是坏段”；浏览后在此确认"))

    # ---- repair
    method_sec: dict[str, float] = {}
    for a in report.get("actions", []):
        if a["reason"] in ("spatial_idw", "masked_placeholder"):
            method_sec[a["reason"]] = method_sec.get(a["reason"], 0.0) + (a["end"] - a["start"]) * len(a.get("channels", []))
    total = duration * n
    zero, interp = method_sec.get("masked_placeholder", 0.0) / total, method_sec.get("spatial_idw", 0.0) / total
    items.append(Item("repair.share", "repair", "被置零 / 插值的信号占比", f"置零 {_pct(zero)} · 插值 {_pct(interp)}", "review" if zero + interp > 0.05 else "ok",
                      "占比（通道×时间）；插值用同一时刻相邻好通道的反距离加权，置零则该通道此段为 0"))

    # ---- reference
    mode = cfg["processing"]["reference"]
    unavailable = sum(a["end"] - a["start"] for a in report.get("actions", []) if a["reason"] == "reference_unavailable")
    deriv = report.get("reference_derivation") if mode == "bipolar" else None
    label = {"preserve": "保留系统参考", "average": "平均参考（健康通道）", "robust": "稳健平均参考（因果）",
             "bipolar": f"双极（{len(deriv['pairs']) if deriv else 0} 对）"}[mode]
    items.append(Item("reref.mode", "reref", "参考方式", label, "info",
                      "同一次发作在系统参考和平均参考下功率可相差十几 dB；用检查页的“导联”切换比较" if mode != "bipolar" else
                      "电极对在残余复检之后由电极信号派生：坏道、插值、ASR 和残余复检都在电极上做（坏电极能归到电极、能按位置插值）；一对的任一电极被掩码，这一对就被掩码"))
    if deriv is not None:
        dropped, unused = deriv.get("dropped_pairs", []), deriv.get("unused_electrodes", [])
        lacking = "；".join(f"{d['pair']}（缺 {'、'.join(d['missing'])}）" for d in dropped[:8]) + (f" 等 {len(dropped)} 对" if len(dropped) > 8 else "")
        items.append(Item("reref.pairs", "reref", "电极对：缺电极被丢弃的对 / 没有用到的电极", f"丢弃 {len(dropped)} 对 · 未用 {len(unused)} 个电极",
                          "review" if dropped or unused else "ok",
                          (f"丢弃：{lacking}。" if dropped else "") + (f"未用的电极（不在最终信号里）：{'、'.join(unused)}。" if unused else "") or "所有给定的对都能做，所有电极都用到了"))
    if unavailable > 0:
        items.append(Item("reref.unavailable", "reref", "参考不可用的时间", f"{unavailable:.0f} s", "review", "健康通道不足 2 个，这些时间的信号被置零"))
    robust = report.get("robust_reference_excluded_seconds")
    if mode == "robust" and robust:
        worst_c = max(robust, key=robust.get)
        frac = robust[worst_c] / duration
        items.append(Item("reref.excluded", "reref", "被稳健参考排除的通道", f"最多 {worst_c} {_pct(frac)}", "review" if frac > 0.3 else "ok",
                          "、".join(f"{c} {_pct(s / duration)}" for c, s in sorted(robust.items(), key=lambda kv: -kv[1])[:4])))

    # ---- filters
    resp = filter_response(fitted)
    hp, lp = resp["highpass"], resp["lowpass"]
    p = cfg["processing"]
    notch_worst = max(resp["notch"].values()) if resp["notch"] else None
    if hp or resp["notch"]:
        ok = (hp[10.0] > -0.1 if hp else True) and (notch_worst is None or notch_worst < -20)
        value = f"10 Hz {hp[10.0]:+.2f} dB · 4 Hz {hp[4.0]:+.2f} dB · 1 Hz {hp[1.0]:+.1f} dB" if hp else "只做了陷波"
        items.append(Item("hp.response", "hp_notch", "高通 + 陷波响应", value, "ok" if ok else "review",
                          ("高通：" + "，".join(f"{f:g} Hz {g:+.1f} dB" for f, g in hp.items()) if hp else "未做高通（直流和慢漂移留在信号里）") +
                          ("；陷波：" + "，".join(f"{f:g} Hz {g:+.0f} dB" for f, g in resp["notch"].items()) if resp["notch"] else "；未陷波")))
        items.append(Item("hp.settling", "hp_notch", "滤波稳定时间", f"{resp['settling']:.1f} s", "info", f"每次通道掩码变化后重置滤波器（本次 {len(report.get('filter_resets', []))} 次），重置后这段时间标为不可靠"))
    else:
        items.append(Item("hp.response", "hp_notch", "高通 + 陷波", "已关闭", "info", "高通和工频陷波都没做：直流偏移、慢漂移和工频留在信号里"))
    if lp:
        items.append(Item("lp.response", "lp_decimate", "低通 + 降采样响应", f"通带边 {lp[p['lowpass_pass_hz']]:+.1f} dB · 阻带边 {lp[p['lowpass_stop_hz']]:+.0f} dB",
                          "ok" if lp[p["lowpass_stop_hz"]] < -(p["stop_attenuation_db"] - 3) else "review",
                          f"输出 {output_rate(p, fitted.fs):g} Hz，抽取 {resp['factor']} 倍；阻带边 {p['lowpass_stop_hz']:g} Hz ≤ 输出奈奎斯特 {resp['output_nyquist']:g} Hz，混叠被压低 ≥ {p['stop_attenuation_db']:g} dB"))
    else:
        items.append(Item("lp.response", "lp_decimate", "低通 + 降采样", "低通已关闭", "review" if resp["factor"] > 1 else "info",
                          f"输出 {output_rate(p, fitted.fs):g} Hz（抽取 {resp['factor']} 倍）" + ("，没有抗混叠低通，高频成分会混叠进低频" if resp["factor"] > 1 else "，没有降采样")))

    # ---- ASR
    if cfg["repair"]["asr"]:
        rec = report.get("seconds", {}).get("asr_reconstructed", 0.0) / duration
        exc = report.get("seconds", {}).get("asr_excess", 0.0) / duration
        items.append(Item("asr.share", "asr", "ASR 重构 / 过量掩码时间", f"{_pct(rec)} / {_pct(exc)}", "review" if rec > 0.1 or exc > 0.02 else "ok",
                          f"状态 {report.get('asr_status', '')}；重构时间占比高说明阈值过激进或记录伪迹多"))
        if asr_ratios and asr_ratios["events"]:
            ev = np.nanmedian(asr_ratios["events"])
            ctl = np.nanmedian(asr_ratios["controls"]) if asr_ratios["controls"] else float("nan")
            low = ev < 0.8 or (np.isfinite(ctl) and ev < ctl - 0.1)
            items.append(Item("asr.retention", "asr", "发作段能量保留比（ASR 后 / 前）", f"{ev:.2f}（对照段 {ctl:.2f}）" if np.isfinite(ctl) else f"{ev:.2f}",
                              "review" if low else "ok", f"{len(asr_ratios['events'])} 个标签窗口 RMS 比：" + "，".join(f"{r:.2f}" for r in asr_ratios["events"][:6]) +
                              "。低于 0.8 或明显低于对照段，说明发作节律被削弱，请在对比视图（S3 对 S4）复核"))
        else:
            items.append(Item("asr.retention", "asr", "发作段能量保留比（ASR 后 / 前）", "未评估" if not label_count else "无可用窗口", "review",
                              "没有标签窗口可用——“没有标签”不等于“没有发作”。请在对比视图（S3 对 S4）里亲自看几段，确认后点确认"))

    # ---- residual
    final = quality.get("masks", [])
    # new in the residual check = a final mask that overlaps no first-round mask of its channel (the reason words do not say which stage found it)
    first: dict[str, list[tuple[float, float]]] = {}
    for m in fitted.masks:
        first.setdefault(m.get("channel", ""), []).append((float(m["start"]), float(m["end"])))
    added = [m for m in final if not any(a < float(m["end"]) and float(m["start"]) < b for a, b in first.get(m.get("channel", ""), []))]
    flags = quality.get("flags", [])
    items.append(Item("residual.counts", "residual", "残余复检结果", f"{len(final)} 段最终掩码 · {len(flags)} 处提示", "info",
                      f"其中由残余复检新增 {len(added)} 段；最终掩码与提示在检查页显示"))
    return items


# ---------------------------------------------------------------------------------------------------- confirmations
class Confirmations:
    """``checks.json`` beside the result: who confirmed which item for which result."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.rows: list[dict] = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else []

    def confirm(self, item_id: str, by: str, rid: str, note: str = "") -> dict:
        if not by.strip():
            raise ValueError("确认检查项需要操作者姓名")
        row = dict(item=item_id, by=by.strip(), at=datetime.now(timezone.utc).isoformat(timespec="seconds"), result=rid, note=note)
        self.rows.append(row)
        self.path.write_text(json.dumps(self.rows, ensure_ascii=False, indent=1), encoding="utf-8")
        return row

    def status(self, item_id: str, rid: str) -> dict | None:
        """Latest confirmation of this item for this result, else None (older results do not count)."""
        mine = [r for r in self.rows if r["item"] == item_id and r["result"] == rid]
        return mine[-1] if mine else None


def items_as_dicts(items: list[Item], conf: Confirmations, rid: str) -> list[dict]:
    out = []
    for it in items:
        c = conf.status(it.id, rid)
        out.append(dict(asdict(it), confirmed=c is not None, by="" if c is None else c["by"], at="" if c is None else c["at"],
                        needs=it.status == "review" and c is None))
    return out
