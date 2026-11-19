import math
import numpy as np
from scipy import signal


def harmonic_frequencies(fs, bases, harmonics=False, ceiling=None):
    """Resolve explicit centers and optional multiples, never a Nyquist notch."""
    if not math.isfinite(fs) or fs <= 0:
        raise ValueError('Invalid sampling rate')
    result=set()
    for hz in bases:
        if isinstance(hz,bool) or not isinstance(hz,(int,float)) or not math.isfinite(hz) or not 0 < hz < fs/2:
            raise ValueError('Frequency must be positive and strictly below input Nyquist')
        result.add(float(hz))
        if harmonics:
            limit=min(fs/2, ceiling if ceiling is not None else fs/2)
            result.update(float(hz*k) for k in range(2,math.floor(limit/hz)+1) if hz*k < fs/2)
    return sorted(result)


def output_rate(config, fs):
    """Rate of the processed signal: the configured output rate, or the input rate when decimation is switched off."""
    return float(fs) if not config.get("resample_enabled", True) else config["output_hz"]


def notch_frequencies(fs, config):
    if not config.get("notch_enabled", True):
        return []
    return harmonic_frequencies(fs,config['notch_hz'],config.get('notch_harmonics',False),config['lowpass_stop_hz'])


def design(fs, config):
    c=config
    hp_on,lp_on=c.get("highpass_enabled",True),c.get("lowpass_enabled",True)
    out=output_rate(c,fs)
    factor=round(fs/out)
    if factor<1 or not math.isclose(fs, factor*out,abs_tol=1e-8):
        raise ValueError("Only integer decimation is supported; choose output_hz dividing input rate")
    if int(out) != out:
        raise ValueError("EDF output currently requires integer Hz")
    edges=([c["highpass_hz"]] if hp_on else [])+([c["lowpass_pass_hz"],c["lowpass_stop_hz"]] if lp_on else [])
    if edges and not (0 < edges[0] and all(x<y for x,y in zip(edges,edges[1:])) and edges[-1] < fs/2):
        raise ValueError("Require 0 < highpass < lowpass pass < lowpass stop < input Nyquist")
    if lp_on and c["lowpass_stop_hz"] > out/2:
        raise ValueError("Lowpass stopband must begin at or below output Nyquist")
    if hp_on and (c["highpass_order"] < 1 or int(c["highpass_order"]) != c["highpass_order"]):
        raise ValueError("Highpass order must be a positive integer")
    sos=[]
    if hp_on:
        sos.append(signal.butter(int(c["highpass_order"]),c["highpass_hz"],"highpass",fs=fs,output="sos"))
    if lp_on:
        sos.append(signal.iirdesign(c["lowpass_pass_hz"],c["lowpass_stop_hz"],c["pass_loss_db"],c["stop_attenuation_db"],fs=fs,ftype="butter",output="sos"))
    for hz in notch_frequencies(fs,c):
        b,a=signal.iirnotch(hz,c["notch_q"],fs=fs)
        sos.append(signal.tf2sos(b,a))
    if not sos:  # nothing is filtered: nothing to settle
        return np.zeros((0,6)),factor,0.0
    sos=np.vstack(sos)
    probe_n=round(c["settling_probe_seconds"]*fs)
    if probe_n<10:
        raise ValueError("Settling probe too short")
    impulse=np.zeros(probe_n);impulse[0]=1
    step=signal.sosfilt(sos,np.ones(probe_n))
    if not hp_on:  # without the high-pass the step response ends at the DC gain, not at zero: measure the deviation from it
        step=step-step[-1]
    responses=[signal.sosfilt(sos,impulse),step]
    last=0
    for response in responses:
        threshold=c["settling_relative_tolerance"]*max(abs(response))
        active=np.flatnonzero(abs(response)>threshold)
        if active.size and active[-1] >= probe_n-max(1,round(fs)):
            raise ValueError("Filter has not settled in probe horizon; increase settling_probe_seconds")
        last=max(last,int(active[-1]+1) if active.size else 0)
    settling=last/fs
    return sos,factor,settling


def split_design(fs,config):
    """ASR sees highpassed/notched EEG; anti-alias filtering follows reconstruction."""
    _,factor,settling=design(fs,config)
    pre=[signal.butter(int(config['highpass_order']),config['highpass_hz'],'highpass',fs=fs,output='sos')] if config.get('highpass_enabled',True) else []
    pre.extend(signal.tf2sos(*signal.iirnotch(hz,config['notch_q'],fs=fs)) for hz in notch_frequencies(fs,config))
    post=signal.iirdesign(config['lowpass_pass_hz'],config['lowpass_stop_hz'],config['pass_loss_db'],
                          config['stop_attenuation_db'],fs=fs,ftype='butter',output='sos') if config.get('lowpass_enabled',True) else np.zeros((0,6))
    return (np.vstack(pre) if pre else np.zeros((0,6))),post,factor,settling


class CausalFilter:
    def __init__(self,sos,channels,factor,reference="preserve"):
        self.sos=sos
        self.zi=np.zeros((len(sos),channels,2))
        self.factor=factor
        self.position=0
        self.reference=reference

    def apply(self,x):
        if not np.isfinite(x).all():
            raise ValueError("Nonfinite samples; explicit segmentation and filter reset required")
        if self.reference=="average":
            x=x-x.mean(axis=0,keepdims=True)
        if len(self.sos):
            y,self.zi=signal.sosfilt(self.sos,x,axis=1,zi=self.zi)
        else:  # no filter sections: the signal passes unchanged (decimation, if any, still applies)
            y=x
        first=(-self.position)%self.factor
        self.position+=x.shape[1]
        return y[:,first::self.factor]
