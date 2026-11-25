"""Channel/time quality contract for 1.0. No prediction-window decisions.

Raw observation validity, residual anomalies and processing provenance are separate.
All automated intervals start at the decision boundary, never in the future's past.
"""
import numpy as np
from .quality import CausalQuality, initial_rows
from ..masks import annotated
from .repair import add_interval, spatial_weights

VERSION = 'channel_quality_v2'
HARD = {'flat', 'saturation', 'nonfinite'}
RESIDUAL = HARD | {'low_std', 'line_noise', 'composite_outlier'}
UNKNOWN = {'quality_warmup', 'notch_warmup', 'filter_warmup', 'filter_recovery'}


def raw_detector(fs, names, config, limits=None):
    return CausalQuality(fs, names, dict(config['quality'], pre_notch=False,
        adaptive=False, hard_only=True, hard_strict=True, raw_extreme_guard=False,
        common_mode=bool(config['quality'].get('common_mode_enabled', False))), limits)


def estimate_clip_limits(read, samples, fs, limits, chunk_seconds=60.0, tolerance_counts=3, progress=None, manual_level=0):
    """The level at which the signal really clips, from the data. The ADC's digital range (+-32768 counts) is not where this hardware stops: the converted records
    clip at +-32255 counts (+-3150 uV at 97.7 nV/count), the same in all 23 records of the test project, so a rail test at the digital range sees almost nothing.

    One pass over the record: the most frequent |count| among the large ones (>= 30000) is the clip level when it is seen at least 50 times and below the digital
    range. Returns (limits with (-level, +level, tolerance) in uV per channel, info); the limits are returned unchanged (info says why) when there is no evidence."""
    if limits is None:
        return limits, None
    gain = np.array([l[2] for l in limits], float)  # (the limits' tolerance is one count: its size is the gain in uV per count)
    if manual_level and manual_level > 0:  # the person's own level: no pass over the record, it is what they said
        level = int(manual_level)
        new = [(-level * g, level * g, tolerance_counts * g) for g in gain]
        return new, dict(source="manual", level_counts=level, level_uv=float(level * np.median(gain)), samples_at_level=None, tolerance_counts=tolerance_counts)
    hist = np.zeros(34000, np.int64)
    step = max(1, round(fs * chunk_seconds))
    for a in range(0, samples, step):
        x = read(a, min(samples, a + step))
        counts = np.rint(np.abs(x) / gain[:, None]).astype(np.int64)
        big = counts[counts >= 30000]
        hist += np.bincount(np.minimum(big, 33999), minlength=34000)
        if progress:
            progress(min(1.0, (a + step) / samples))
    level = int(np.argmax(hist))
    seen = int(hist[level])
    if seen < 50:
        return limits, dict(source="digital", reason="no sample is repeated near the top of the range", level_counts=None, samples_at_level=seen)
    if level >= 32766:
        return limits, dict(source="digital", reason="the signal reaches the digital rails", level_counts=level, samples_at_level=seen)
    new = [(-level * g, level * g, tolerance_counts * g) for g in gain]
    return new, dict(source="data", level_counts=level, level_uv=float(level * np.median(gain)), samples_at_level=seen, tolerance_counts=tolerance_counts)


def classify_rows(rows, hard=False, states=None):
    """Keep warning evidence; single amplitude/step excursions do not invalidate."""
    if states is None:states={}
    for row in rows:
        reasons=set(filter(None,row.get('detected_reasons',row['reasons']).split(';')))
        current=set(filter(None,row['reasons'].split(';')))
        invalid=reasons & (HARD if hard else RESIDUAL)
        unknown=current & UNKNOWN
        if row.get('quality_unassessed'):severity='unknown';invalid=set()
        elif invalid: severity='invalid'
        elif unknown: severity='unknown'
        elif reasons: severity='suspect'
        elif 'recovery_hold' in current: severity=states.get(row['channel'],'unknown')
        else: severity='good'
        states[row['channel']]=severity
        row['severity']=severity
        row['invalid_reasons']=';'.join(sorted(invalid)) if invalid else ('recovery_hold' if severity=='invalid' else '')
    return rows


def intervals(rows, severities=('invalid','unknown')):
    return [dict(channel=r['channel'],start=r['start'],end=r['end'],
                 reason=r['invalid_reasons'] or r['reasons'],status=r['severity'],lead=float(r.get('lead',0.)))
            for r in rows if r['severity'] in severities]


def common_mode_flags(rows):
    """The common-mode note of the first round, whatever else the row is (a window that is also clipped is a hard mask AND part of a common-mode episode):
    suspect intervals with the reason ``common_mode``."""
    return [dict(channel=r['channel'],start=r['start'],end=r['end'],reason='common_mode',status='suspect',lead=float(r.get('lead',0.)))
            for r in rows if 'common_mode' in r.get('detected_reasons','').split(';')]


def combine(first, second):
    raw={(r['channel'],r['start']):r for r in first}
    result=[]
    for r in second:
        h=raw[(r['channel'],r['start'])];row=dict(r)
        # Stage 2 output is triage, not a permanent union of soft failures.
        row.update(round1_reasons=h['reasons'],round2_reasons=r['reasons'],
                   round2_std_uv=r.get('std_uv'),round2_abs_max_uv=r.get('abs_max_uv'),
                   round2_line_ratio=r.get('line_ratio'),repair_reasons='')
        if h['severity'] in ('invalid','unknown'):
            row.update(severity=h['severity'],invalid_reasons=h['invalid_reasons'])
        elif row['severity']=='invalid':
            row.update(severity='suspect',invalid_reasons='')
        row['reasons']=';'.join(dict.fromkeys(filter(None,(h['reasons']+';'+r['reasons']).split(';'))))
        result.append(row)
    return result


def normalized_intervals(items,names,duration):
    """Expand explicit all-channel annotations, clip and merge per channel/status.

    Never merge across channels. Reasons remain an auditable union.
    """
    groups={}
    for item in items:
        a=max(0.,item['start']);b=min(duration,item['end'])
        if a>=b:continue
        targets=names if not item.get('channel') else [item['channel']]
        for name in targets:
            if name not in names:continue
            key=(name,item.get('status','invalid'))
            groups.setdefault(key,[]).append(dict(item,channel=name,start=a,end=b,status=key[1]))
    result=[]
    for key,rows in groups.items():
        merged=[]
        for row in sorted(rows,key=lambda r:r['start']):
            if merged and row['start']<=merged[-1]['end']:
                last=merged[-1];last['end']=max(last['end'],row['end'])
                last['reason']=';'.join(sorted(set(last['reason'].split(';')+row['reason'].split(';'))))
            else:merged.append(dict(row))
        result.extend(merged)
    return sorted(result,key=lambda r:(r['start'],r['channel'],r['status']))


def sample_flags(record,names,start,stop,fs):
    """uint8 bitfield: 1 invalid, 2 unknown, 4 suspect, 8 reconstructed.

    Bit 0 means no stored flag, not a clinical claim of clean EEG.
    """
    flags=np.zeros((len(names),stop-start),dtype=np.uint8)
    for item in record.get('channel_masks',[])+record.get('channel_flags',[]):
        if item.get('channel') not in names:continue
        a=max(start,int(np.ceil(item['start']*fs-1e-8)))
        b=min(stop,int(np.ceil(item['end']*fs-1e-8)))
        bit={'invalid':1,'unknown':2,'suspect':4,'reconstructed':8}.get(item.get('status','invalid'),4)
        if a<b:flags[names.index(item['channel']),a-start:b-start] |= bit
    return flags


def final_quality(names,refs,duration,raw_masks,residual,report,warmup,raw_flags=None):
    """The quality masks and flags of a result, as ANNOTATIONS: each mask starts where its evidence starts (masks.py), the causal start that gated the processing is
    kept as ``gate_start``. ``raw_flags``: the first round's suspect intervals (the common-mode flag)."""
    masks=[];flags=[]
    for item in annotated(raw_masks):
        targets=names if item.get('channel') in refs or not item.get('channel') else [item['channel']]
        masks.extend(dict(item,channel=n,status=item.get('status','invalid')) for n in targets)
    masks.extend(dict(channel=n,start=0.,end=warmup,reason='filter_warmup',status='unknown') for n in names)
    masks.extend(annotated(intervals(residual)))
    flags.extend(annotated(intervals(residual,('suspect',))))
    common=[dict(item,status='suspect') for item in annotated(raw_flags or []) if 'clip_episode' not in item.get('reason','')]  # merged on their own: a note of its own, not stretched by the residual flags next to it
    episodes=[dict(item,status='suspect') for item in annotated(raw_flags or []) if 'clip_episode' in item.get('reason','')]  # (and these are not stretched by the common-mode flag: they blind the model)
    for item in report.get('filter_resets',[]):
        masks.extend(dict(channel=n,start=item['start'],end=item['end'],reason=item['reason'],status='unknown') for n in item['channels'])
    for item in report.get('actions',[])+report.get('asr_masks',[]):
        if item['reason'] in ('masked_placeholder','output_masked_placeholder'):continue
        reason=item['reason'];status='reconstructed' if reason in ('spatial_idw','output_spatial_idw','asr_reconstructed') else 'invalid'
        if reason=='asr_excess_mask':reason='asr_limit_or_unstable';status='suspect'
        target=flags if status in ('reconstructed','suspect') else masks
        target.extend(dict(channel=n,start=item['start'],end=item['end'],reason=reason,status=status) for n in item.get('channels',names))
    return (normalized_intervals(masks,names,duration),
            sorted(normalized_intervals(flags,names,duration)+normalized_intervals(common,names,duration)+normalized_intervals(episodes,names,duration),key=lambda r:(r['start'],r['channel'],r['status'])))


class ResidualChannelHandler:
    """Apply newly known residual decisions forward, after final filtering.

    Detection sees the unfilled processed waveform. Filling never certifies it.
    """
    def __init__(self,names,fs,repair,protected_intervals=(),warmup_seconds=0):
        self.names=list(names);self.fs=fs;self.repair=repair;self.position=0
        self.states={};self.bad=np.zeros(len(names),dtype=bool);self.actions=[]
        self.untrusted=np.ones(len(names),dtype=bool)
        self.warmup_seconds=warmup_seconds
        self.assessment_ranges={name:[] for name in names}
        self.protected=np.zeros(len(names),dtype=int);self.protection_events={}
        for item in protected_intervals:
            targets=names if not item.get('channel') else [item['channel']]
            for name in targets:
                if name not in names:continue
                i=self.names.index(name)
                self.protection_events.setdefault(round(item['start']*fs),[]).append((i,1))
                self.protection_events.setdefault(round(item['end']*fs),[]).append((i,-1))
                self.assessment_ranges[name].append((item['start'],item['end']))
        self.assessment_ends={}
        for name,rows in self.assessment_ranges.items():
            merged=[]
            for a,b in sorted(rows):
                if merged and a<=merged[-1][1]:merged[-1][1]=max(b,merged[-1][1])
                else:merged.append([a,b])
            self.assessment_ranges[name]=merged;self.assessment_ends[name]=[b for a,b in merged]

    def apply(self,y,rows):
        from bisect import bisect_right
        for row in rows:
            a=row.get('observation_start',row['start']);b=row.get('observation_end',row['start'])
            ranges=self.assessment_ranges[row['channel']]
            i=bisect_right(self.assessment_ends[row['channel']],a)
            if a<self.warmup_seconds or (i<len(ranges) and ranges[i][0]<b):
                row['quality_unassessed']=True;row['reasons']='filter_warmup' if a<self.warmup_seconds else 'filter_recovery'
        classify_rows(rows,states=self.states)
        events={}
        for row in rows:
            events.setdefault(round(row['start']*self.fs),[]).append(row)
        end=self.position+y.shape[1];origin=self.position;out=y.copy()
        protection=[t for t in self.protection_events if self.position<=t<=end]
        for boundary in sorted(set([self.position,end]+list(events)+protection)):
            if boundary<self.position or boundary>end:continue
            if boundary>self.position:
                a=self.position-origin;b=boundary-origin
                if self.bad.any():
                    excluded=self.bad|self.untrusted|(self.protected>0)
                    weights=spatial_weights(self.names,excluded,self.repair) if self.repair['interpolate'] else None
                    if weights is None:out[self.bad,a:b]=0;method='output_masked_placeholder'
                    else:out[self.bad,a:b]=(weights@out[:,a:b])[self.bad];method='output_spatial_idw'
                    add_interval(self.actions,self.position/self.fs,boundary/self.fs,method,
                        [self.names[i] for i in np.flatnonzero(self.bad)])
                self.position=boundary
            for row in events.get(boundary,[]):
                i=self.names.index(row['channel']);self.bad[i]=row['severity']=='invalid';self.untrusted[i]=row['severity']!='good'
            for i,change in self.protection_events.pop(boundary,[]):self.protected[i]+=change
        return out


def stuck_channels(found, min_seconds, gap_seconds):
    """What the clipping of single channels is worth, after the whole-head episodes took their part: (masks, flags). The pieces of one channel that lie closer than
    ``gap_seconds`` are one run; a run that lasts at least ``min_seconds`` is a channel that is stuck at the limit (a bursty one too: a 3 Hz swing that clips at every
    peak): ONE mask from ``min_seconds`` after the run began (that is when it is known to last: the gate) to its end, reaching back to where the run began (``lead``).
    A shorter run is a blip of one electrode (the peaks of a swing that most channels did not reach, an electrode pop): flagged "suspect", the signal is not touched.
    On the real records 99 % of the pieces were shorter than 0.5 s and only 288 of 4195 runs away from an episode lasted that long (10 lasted 2 s)."""
    masks, flags = [], []
    by: dict = {}
    for i in found:
        by.setdefault(i['channel'], []).append(i)
    for ch, items in by.items():
        items.sort(key=lambda r: r['start'])
        run = [dict(items[0])]
        runs = []
        for it in items[1:]:
            if it['start'] - run[-1]['end'] < gap_seconds:
                run.append(dict(it))
            else:
                runs.append(run)
                run = [dict(it)]
        runs.append(run)
        for r in runs:
            a, b = r[0]['start'], max(x['end'] for x in r)
            if b - a >= min_seconds:
                masks.append(dict(r[0], start=a + min_seconds, end=b, lead=min_seconds))
            else:
                flags.extend(dict(x, status='suspect') for x in r)
    return masks, flags


class ClipTracker:
    """Clipping, sample by sample. A sample that sits at the clip level (within the tolerance of ``limits``) is clipped; a run of at least ``min_run`` of them is a
    plateau of the hardware limit (the real ones are about 100 samples long; a single sample touching the level is a waveform that happens to get there), and the
    plateau masks itself and the ``hold_seconds`` after its last sample, so plateaus that are close together become one interval.

    Nothing is looked at beyond the sample itself, so the decision is as causal as a decision can be: the mask starts at the first clipped sample (no window that
    has to be seen first, no lead) and ends a short hold after the last one. The window rule that this replaces started at the decision, up to 2 s after the first
    clipped sample, and ended 1 + 3 steps later (P21 follow-up: in the real records it left 24 %-67 % of the clipped samples outside the gate and masked 3-4 times
    as much time as was clipped).

    ``feed`` takes consecutive chunks (any size, the result does not depend on it); ``finish`` closes what is open and returns the intervals.

    Whole-head episodes (``episode_fraction``): in the real records 94-96 % of the clipped samples are clipped at the same time as at least half of the other channels (a
    swing of the reference or a movement, of which the clipped plateaus are only the peaks), and only 6-8 % belong to one electrode. A moment at which at least that
    fraction of the channels is clipped starts an EPISODE; episodes close to each other (``episode_hold_seconds``) are one. ``episodes`` are (start, end) in seconds,
    the channels' plateaus lose the part that lies inside an episode (what remains is the single channel's clipping, ``finish``)."""

    def __init__(self, fs, names, limits, hold_seconds=0.1, min_run=2, episode_fraction=None, episode_hold_seconds=1.0):
        self.fs, self.names = fs, list(names)
        self.lo = np.array([l[0] + l[2] for l in limits], float)
        self.hi = np.array([l[1] - l[2] for l in limits], float)
        self.hold = max(0, round(hold_seconds * fs))
        self.min_run = max(1, int(min_run))
        n = len(names)
        self.position = 0
        self.run = np.zeros(n, int)  # length of the clipped run that reaches the end of the last chunk (it is not decided yet)
        self.open = [None] * n  # [first sample, end (exclusive) of the last plateau] of the interval that is being built
        self.items: list[dict] = []
        self.need = max(2, int(np.ceil(episode_fraction * n))) if episode_fraction else 0  # channels that must be clipped at one sample: 0 = no episodes
        self.ep_hold = max(0, round(episode_hold_seconds * fs))
        self.ep_run = 0  # samples of the run of "whole head clipped" that reaches the end of the last chunk
        self.ep_open = None  # [first sample, end (exclusive) of the last run] of the episode being built
        self.ep_done: list[list[int]] = []
        self.episodes: list[tuple[float, float]] = []

    def _close(self, i, stop=None):
        a, b = self.open[i]
        end = b + self.hold if stop is None else min(b + self.hold, stop)
        self.items.append(dict(channel=self.names[i], start=a / self.fs, end=end / self.fs, reason='saturation', status='invalid', lead=0.))
        self.open[i] = None

    def _plateau(self, i, a, b):
        if b - a < self.min_run:
            return
        if self.open[i] is not None and a <= self.open[i][1] + self.hold:
            self.open[i][1] = b
        else:
            if self.open[i] is not None:
                self._close(i)
            self.open[i] = [a, b]

    def feed(self, x):
        x = np.asarray(x, float)
        clip = (x <= self.lo[:, None]) | (x >= self.hi[:, None])  # (a non-finite sample is not "clipped": the first round reports it as ``nonfinite``)
        for i in range(len(self.names)):
            ext = np.r_[np.ones(self.run[i], bool), clip[i]]
            origin = self.position - self.run[i]
            edges = np.diff(np.r_[False, ext, False].astype(np.int8))
            starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
            self.run[i] = 0
            for a, b in zip(starts, ends):
                if b == len(ext):  # still going on: decided when it ends
                    self.run[i] = b - a
                else:
                    self._plateau(i, origin + a, origin + b)
        if self.need:
            ext = np.r_[np.ones(self.ep_run, bool), clip.sum(axis=0) >= self.need]
            origin = self.position - self.ep_run
            edges = np.diff(np.r_[False, ext, False].astype(np.int8))
            starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
            self.ep_run = 0
            for a, b in zip(starts, ends):
                if b == len(ext):
                    self.ep_run = b - a
                else:
                    self._episode(origin + a, origin + b)
        self.position += x.shape[1]

    def _episode(self, a, b):
        if b - a < self.min_run:
            return
        if self.ep_open is not None and a <= self.ep_open[1] + self.ep_hold:
            self.ep_open[1] = b
        else:
            if self.ep_open is not None:
                self.ep_done.append(self.ep_open)
            self.ep_open = [a, b]

    def finish(self):
        for i in range(len(self.names)):
            if self.run[i]:
                self._plateau(i, self.position - self.run[i], self.position)
                self.run[i] = 0
            if self.open[i] is not None:
                self._close(i, self.position)
        items = sorted(self.items, key=lambda r: (r['start'], r['channel']))
        if not self.need:
            return items
        if self.ep_run:
            self._episode(self.position - self.ep_run, self.position)
            self.ep_run = 0
        if self.ep_open is not None:
            self.ep_done.append(self.ep_open)
            self.ep_open = None
        self.episodes = [(a / self.fs, min(b + self.ep_hold, self.position) / self.fs) for a, b in self.ep_done]
        out = []
        for it in items:  # the single channels' clipping: what is left of a plateau when the episodes are taken away
            pieces = [(it['start'], it['end'])]
            for a, b in self.episodes:
                pieces = [q for lo, hi in pieces for q in ((lo, min(hi, a)), (max(lo, b), hi)) if q[1] > q[0]]
            out.extend(dict(it, start=lo, end=hi) for lo, hi in pieces if (hi - lo) * self.fs >= self.min_run)
        return out
