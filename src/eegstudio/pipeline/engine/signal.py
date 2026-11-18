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


def notch_frequencies(fs, config):
    return harmonic_frequencies(fs,config['notch_hz'],config.get('notch_harmonics',False),config['lowpass_stop_hz'])


def design(fs, config):
    c=config
    factor=round(fs/c["output_hz"])
    if factor<1 or not math.isclose(fs, factor*c["output_hz"],abs_tol=1e-8):
        raise ValueError("Only integer decimation is supported; choose output_hz dividing input rate")
    if int(c["output_hz"]) != c["output_hz"]:
        raise ValueError("EDF output currently requires integer Hz")
    if not 0 < c["highpass_hz"] < c["lowpass_pass_hz"] < c["lowpass_stop_hz"] < fs/2:
        raise ValueError("Require 0 < highpass < lowpass pass < lowpass stop < input Nyquist")
    if c["lowpass_stop_hz"] > c["output_hz"]/2:
        raise ValueError("Lowpass stopband must begin at or below output Nyquist")
    if c["highpass_order"] < 1 or int(c["highpass_order"]) != c["highpass_order"]:
        raise ValueError("Highpass order must be a positive integer")
    sos=[signal.butter(int(c["highpass_order"]),c["highpass_hz"],"highpass",fs=fs,output="sos"),
         signal.iirdesign(c["lowpass_pass_hz"],c["lowpass_stop_hz"],c["pass_loss_db"],c["stop_attenuation_db"],fs=fs,ftype="butter",output="sos")]
    for hz in notch_frequencies(fs,c):
        b,a=signal.iirnotch(hz,c["notch_q"],fs=fs)
        sos.append(signal.tf2sos(b,a))
    sos=np.vstack(sos)
    probe_n=round(c["settling_probe_seconds"]*fs)
    if probe_n<10:
        raise ValueError("Settling probe too short")
    impulse=np.zeros(probe_n);impulse[0]=1
    responses=[signal.sosfilt(sos,impulse),signal.sosfilt(sos,np.ones(probe_n))]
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
    pre=[signal.butter(int(config['highpass_order']),config['highpass_hz'],'highpass',fs=fs,output='sos')]
    pre.extend(signal.tf2sos(*signal.iirnotch(hz,config['notch_q'],fs=fs)) for hz in notch_frequencies(fs,config))
    post=signal.iirdesign(config['lowpass_pass_hz'],config['lowpass_stop_hz'],config['pass_loss_db'],
                          config['stop_attenuation_db'],fs=fs,ftype='butter',output='sos')
    return np.vstack(pre),post,factor,settling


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
        y,self.zi=signal.sosfilt(self.sos,x,axis=1,zi=self.zi)
        first=(-self.position)%self.factor
        self.position+=x.shape[1]
        return y[:,first::self.factor]
