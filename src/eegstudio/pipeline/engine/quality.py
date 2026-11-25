"""Past-only channel quality decisions. No label or full-record calibration."""
from collections import deque
import numpy as np
from scipy import signal
from .signal import harmonic_frequencies


def line_frequencies(fs, config):
    maximum=config.get('line_max_hz',100)
    if config['line_hz']>=fs/2:return []
    return [hz for hz in harmonic_frequencies(fs,[config['line_hz']],config.get('line_harmonics',False),maximum) if hz<=maximum]


def metrics(x, fs, config, previous=None, flat_run=None):
    if not np.isfinite(x).all():
        raise ValueError("Nonfinite raw samples: segment/reset explicitly")
    c = config
    sd = x.std(axis=1)
    amp = np.max(np.abs(x), axis=1)
    dx = np.diff(x, axis=1, prepend=(previous[:, None] if previous is not None else x[:, :1]))
    step = np.max(np.abs(dx), axis=1)
    flat = np.abs(dx) <= c["flat_tolerance_uv"]
    longest, tails = [], []
    for i, row in enumerate(flat):
        # First difference is artificial if no previous block exists.
        row = row.copy()
        if previous is None:
            row[0] = False
        boundaries = np.flatnonzero(~row)
        runs = np.diff(np.r_[-1, boundaries, len(row)]) - 1
        runs[0] += 0 if flat_run is None else flat_run[i]
        longest.append(max(runs) / fs)
        tails.append(int(runs[-1]))
    f, psd = signal.welch(x, fs, nperseg=min(x.shape[1], max(8, round(fs * 2))), axis=1)
    band = (f >= 1) & (f <= min(c.get('line_max_hz',100), fs / 2))
    centers=line_frequencies(fs,c)
    line = np.zeros_like(f,dtype=bool)
    for hz in centers:line |= np.abs(f-hz) <= c['line_halfwidth_hz']
    line &= band # Numerator must be a subset of denominator, including edge bands.
    power = psd[:, band].sum(axis=1)
    ratio = np.divide(psd[:, line].sum(axis=1), power, out=np.zeros(len(x)), where=power>0)
    rows = []
    for i in range(len(x)):
        flags = []
        for condition, reason in [(sd[i]<c["std_min_uv"], "low_std"), (amp[i]>c["abs_max_uv"], "high_amplitude"),
                                  (step[i]>c["step_max_uv"], "step"), (longest[i]>=c["flat_seconds"], "flat"),
                                  (ratio[i]>c["line_ratio_max"], "line_noise")]:
            if condition:
                flags.append(reason)
        rows.append(dict(std_uv=float(sd[i]), abs_max_uv=float(amp[i]), step_max_uv=float(step[i]),
                         flat_seconds=float(longest[i]), line_ratio=float(ratio[i]), reasons=";".join(flags)))
    return rows, x[:, -1], np.asarray(tails)


class CausalQuality:
    """Decide after receiving sample t-1; state applies from t onwards.

    Fixed update grid makes decisions independent of I/O chunk boundaries.
    No end-of-file flush: an incomplete observation never alters the past.
    """
    def __init__(self, fs, names, config, limits=None, highpass_hz=0.):
        self.fs, self.names, self.c = fs, list(names), config
        self.window = round(fs * config['window_seconds'])
        self.step = round(fs * config['step_seconds'])
        if self.window < 2 or self.step < 1 or self.window % self.step:
            raise ValueError('QC window must be an integer multiple of update step')
        if any(abs(fs * config[k] - round(fs * config[k])) > 1e-8 for k in ('window_seconds','step_seconds')):
            raise ValueError('QC durations must use whole samples')
        self.position = 0
        self.buffer = np.empty((len(names),0))
        self.filtered = np.empty((len(names),0))
        self.limits = limits
        self.notches = line_frequencies(fs,config) if config.get('pre_notch',False) else []
        self.sos = np.array([signal.tf2sos(*signal.iirnotch(hz,config.get('pre_notch_q',30),fs=fs))[0] for hz in self.notches])
        if highpass_hz:
            hp=signal.butter(2,highpass_hz,'highpass',fs=fs,output='sos')
            self.sos=np.vstack([hp,self.sos]) if len(self.sos) else hp
        self.zi = np.zeros((len(self.sos),len(names),2))
        # Bound startup/nonfinite transients by pole decay, then observe a full window.
        radius = max((max(abs(np.roots(s[3:]))) for s in self.sos),default=0.)
        self.settling_samples = int(np.ceil(np.log(1e-4)/np.log(radius))) if radius else 0
        self.valid_after = np.full(len(names),self.window+self.settling_samples,dtype=int)
        self.bad = np.ones(len(names),dtype=bool)
        self.clean = np.zeros(len(names),dtype=int)
        self.previous = None
        self.flat_tail = np.zeros(len(names),dtype=int)
        self.history = deque(maxlen=max(1,round(config['history_seconds']/config['step_seconds'])))
        self.gains={i:[] for i in range(len(names))}  # each channel's gain on the common signal, in the windows in which the common signal is big enough to measure it
        self.anti_since={}  # channel -> the time from which it is known to carry the common signal the other way round

    def feed(self, x):
        x = np.asarray(x,dtype=float)
        if x.ndim != 2 or len(x) != len(self.names):
            raise ValueError('QC channel geometry mismatch')
        decisions=[]; offset=0
        while offset < x.shape[1]:
            n=min(self.step-self.position%self.step,x.shape[1]-offset)
            part=x[:,offset:offset+n]
            dx=np.diff(part,axis=1,prepend=self.previous[:,None] if self.previous is not None else part[:,:1])
            for i,row in enumerate(np.abs(dx)<=self.c['flat_tolerance_uv']):
                if self.previous is None:row[0]=False
                breaks=np.flatnonzero(~row)
                self.flat_tail[i]=n-1-breaks[-1] if len(breaks) else self.flat_tail[i]+n
            self.previous=part[:,-1].copy()
            self.buffer=np.concatenate((self.buffer,part),axis=1)[:,-self.window:]
            if len(self.sos):
                for i in range(len(part)):
                    invalid=np.flatnonzero(~np.isfinite(part[i]))
                    if len(invalid):self.valid_after[i]=self.position+int(invalid[-1])+1+self.settling_samples+self.window
                clean=np.where(np.isfinite(part),part,0.)
                filtered,self.zi=signal.sosfilt(self.sos,clean,axis=1,zi=self.zi)
            else:filtered=part
            self.filtered=np.concatenate((self.filtered,filtered),axis=1)[:,-self.window:]
            offset+=n; self.position+=n
            if self.position%self.step==0 and self.position>=self.window:
                decisions.extend(self._decide())
        return decisions

    def _decide(self):
        c=self.c; x=self.buffer
        finite=np.isfinite(x).all(axis=1)
        safe=np.where(np.isfinite(self.filtered),self.filtered,0.)
        rows,_,_=metrics(safe,self.fs,c)
        sd=np.array([r['std_uv'] for r in rows])
        logsd=np.log(np.maximum(sd,.01))
        hf=np.std(np.diff(safe,axis=1),axis=1)/np.maximum(sd,.01)
        def robust_z(v):
            center=np.median(v); scale=max(1.4826*np.median(abs(v-center)),.1)
            return (v-center)/scale
        z=robust_z(logsd); hz=robust_z(hf)
        # The amplitude and jump rules look at a COPY in which the common signal is taken away from every channel by that channel's own gain (least squares on the
        # window): a swing that all channels carry (the reference) is no fault of any one channel, what is left large is. The signal of the pipeline is not touched
        # (the reference of the pipeline is made later, from the signal itself). A channel that carries the swing the other way round (gain -1: it is recorded against
        # another reference) is not "large" either after this, only the plain average reference would make it so.
        amp_rows=None
        if c.get('common_removal',False) and len(x)>=4 and finite.sum()>=4:
            common=np.median(safe[finite],axis=0);cc=common-common.mean();den=float(cc@cc)
            if den>1e-6:
                sc=safe-safe.mean(axis=1,keepdims=True);beta=sc@cc/den
                amp_rows,_,_=metrics(sc-beta[:,None]*cc[None],self.fs,c)
                if common.max()-common.min()>=c.get('common_mode_ptp_uv',2000.)/4:  # a swing that can be measured against
                    for i in np.flatnonzero(finite):
                        self.gains[i].append(float(beta[i]))
                        if self.names[i] not in self.anti_since and len(self.gains[i])>=5 and np.median(self.gains[i])<-0.5:
                            self.anti_since[self.names[i]]=self.position/self.fs
        corr=np.zeros(len(x))
        if len(x)>=4:
            centered=safe-safe.mean(axis=1,keepdims=True)
            norm=np.linalg.norm(centered,axis=1)
            cm=np.abs(centered@centered.T)/np.maximum(norm[:,None]*norm[None,:],1e-12)
            np.fill_diagonal(cm,0);corr=np.quantile(cm,.9,axis=1)
        baseline_ready=c['adaptive'] and len(self.history)*c['step_seconds']>=c['baseline_seconds']
        threshold=np.full(len(x),np.inf)
        if baseline_ready:
            history=np.asarray(self.history)
            med=np.median(history,axis=0);scale=np.maximum(1.4826*np.median(abs(history-med),axis=0),.1)
            # Bounded adaptation affects only the composite soft rule, never hard limits.
            threshold=med+np.maximum(np.log(4),np.minimum(c['robust_z']*scale,np.log(10)))
        # Many channels with a huge excursion at the same time: a common-mode artefact (the reference, a movement). The criteria above compare a channel with the
        # others, so they cannot see it when all of them move together. Only a window rule across channels can (EEGLAB's clean_windows is the same kind of rule).
        cm=False;cm_lead=self.window/self.fs
        if c.get('common_mode',False):
            fin=np.flatnonzero(finite)
            if len(fin)>=4:
                thr=c.get('common_mode_ptp_uv',2000.)
                common=np.median(x[fin],axis=0)  # what all the channels carry together (a reference that swings, a movement): the median over the channels
                cm=bool(common.max()-common.min()>thr)
                if cm:  # where the swing began: the first sample at which the common signal is a quarter of the threshold away from its middle
                    far=np.flatnonzero(np.abs(common-np.median(common))>thr/4)
                    if len(far):cm_lead=(x.shape[1]-far[0])/self.fs
        start=self.position/self.fs
        for i,r in enumerate(rows):
            reasons=[v for v in r['reasons'].split(';') if v]
            if amp_rows is not None:  # (high amplitude / jump: judged on the copy without the common signal)
                reasons=[v for v in reasons if v not in ('high_amplitude','step')]+[v for v in amp_rows[i]['reasons'].split(';') if v in ('high_amplitude','step')]
                r['abs_max_uv']=amp_rows[i]['abs_max_uv'];r['step_max_uv']=amp_rows[i]['step_max_uv']
            if c.get('hard_only',False):reasons=[v for v in reasons if v in ('flat','low_std')]
            if c.get('hard_strict',False):reasons=[v for v in reasons if v=='flat']
            if not finite[i]:reasons.append('nonfinite')
            raw=np.where(np.isfinite(x[i]),x[i],0.)
            raw_std=float(raw.std())
            # A notch must not hide disconnection/flatness or ADC rail hits.
            if not c.get('hard_strict',False) and raw_std<c['std_min_uv'] and 'low_std' not in reasons:reasons.append('low_std')
            sat_lead=None
            if self.limits is not None:
                lo,hi,tolerance=self.limits[i]
                rails=(raw<=lo+tolerance)|(raw>=hi-tolerance)
                if rails.any():sat_lead=(len(raw)-int(np.flatnonzero(rails)[0]))/self.fs  # from the first sample at the clip level
                if (rails.mean()>=c.get('saturation_fraction',.01) if c.get('hard_strict',False) else rails.any()):reasons.append('saturation')
            if cm and finite[i]:reasons.append('common_mode')
            if len(self.sos) and self.position<self.valid_after[i]:reasons.append('notch_warmup')
            r['raw_std_uv']=raw_std
            r['raw_abs_max_uv']=float(np.max(abs(raw)))
            if c.get('raw_extreme_guard',False):
                if r['raw_abs_max_uv']>c.get('raw_abs_max_uv',5*c['abs_max_uv']):reasons.append('raw_extreme_amplitude')
                if np.max(abs(np.diff(raw)),initial=0)>c.get('raw_step_max_uv',5*c['step_max_uv']):reasons.append('raw_extreme_step')
            r['flat_seconds']=max(r['flat_seconds'],self.flat_tail[i]/self.fs)
            if r['flat_seconds']>=c['flat_seconds'] and 'flat' not in reasons:reasons.append('flat')
            if len(x)>=4 and not c.get('hard_only',False):
                atypical=(z[i]>c['robust_z'] or logsd[i]>threshold[i])
                if (atypical and (hz[i]>c['robust_z'] or corr[i]<c['correlation_min'])) or (hz[i]>c['robust_z'] and corr[i]<c['correlation_min']):
                    reasons.append('composite_outlier')
            # Where the evidence lies: the window that was looked at, or, for a flat stretch that is still going on, back to its first flat sample.
            # The row itself (start = the decision) is what gates the processing; ``lead`` only lets an annotation reach back (masks.py).
            lead=0.
            evidence=[v for v in reasons if v not in ('quality_warmup','notch_warmup')]
            if evidence:
                window_s=self.window/self.fs
                leads=[]
                for v in evidence:  # a rule that knows where its evidence began says so; the others point at the whole window that was looked at
                    if v=='flat' and self.flat_tail[i]/self.fs>=c['flat_seconds']:leads.append(max(window_s,self.flat_tail[i]/self.fs))
                    elif v=='saturation' and sat_lead is not None:leads.append(sat_lead)
                    elif v=='common_mode':leads.append(cm_lead)
                    else:leads.append(window_s)
                lead=max(leads)
            r['lead']=round(lead,3)
            # the common-mode flag is a note, not a fault of the channel: it does not start the hold-down that follows a fault
            if [v for v in reasons if v!='common_mode']:self.bad[i]=True;self.clean[i]=0
            else:
                self.clean[i]+=1
                if (self.position==self.window and not len(self.sos)) or self.clean[i]>=c['recovery_updates']:self.bad[i]=False
            r.update(channel=self.names[i],start=start,end=start+self.step/self.fs,
                     decision_time=start,observation_start=(self.position-self.window)/self.fs,observation_end=start,
                     reasons=';'.join(reasons) if reasons else ('recovery_hold' if self.bad[i] else ''),
                     detected_reasons=';'.join(reasons),state='bad' if self.bad[i] else 'good',
                     robust_deviation_z=float(z[i]),hf_z=float(hz[i]),correlation=float(corr[i]),
                     adaptive_ready=bool(baseline_ready),adaptive_std_limit_uv=float(np.exp(threshold[i])) if baseline_ready else None)
        # Update after deciding. Only globally accepted observations enter the baseline.
        if not self.bad.any() and finite.all():self.history.append(logsd.copy())
        return rows


def initial_rows(names,window_seconds):
    return [dict(channel=name,start=0.,end=window_seconds,decision_time=0.,observation_start=0.,observation_end=0.,
                 reasons='quality_warmup',detected_reasons='',state='unknown',adaptive_ready=False) for name in names]


def window_bad(record,start,end):
    """Gate both the input interval and the quality state known at forecast time."""
    if record.get('quality_granularity')=='channel_time':
        raise ValueError('Channel/time quality does not define window usability; the downstream system must decide')
    causal=record.get('quality_endpoint_gate',False)
    if any(start<x['end'] and end>x['start'] or (causal and x['start']<=end<x['end']) for x in record['masks']):return True
    return bool(causal and abs(end-record['duration'])<1e-8 and record.get('quality_end_bad',False))
