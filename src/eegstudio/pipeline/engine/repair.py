"""Forward-only optional repair, with conservative masks retained throughout.

ASR variant: frozen past calibration, directional RMS thresholds, trailing 1 s
covariance, zero lookahead and next-block reconstruction. Not EEGLAB-equivalent.
"""
import numpy as np
from .signal import CausalFilter


# Approximate standard 10-20 projected positions, explicitly not measured geometry.
# Inverse-distance spatial estimates use simultaneous healthy electrodes only.
POSITIONS = dict(Fp1=(-.31,.95),Fp2=(.31,.95),F7=(-.81,.59),F8=(.81,.59),
                 F3=(-.45,.55),F4=(.45,.55),Fz=(0.,.55),T3=(-1.,0.),T4=(1.,0.),
                 C3=(-.55,0.),C4=(.55,0.),Cz=(0.,0.),T5=(-.81,-.59),T6=(.81,-.59),
                 P3=(-.45,-.55),P4=(.45,-.55),Pz=(0.,-.55),O1=(-.31,-.95),O2=(.31,-.95))
POSITIONS.update(T7=POSITIONS['T3'],T8=POSITIONS['T4'],P7=POSITIONS['T5'],P8=POSITIONS['T6'])


def spatial_weights(names,bad,config,not_donors=None):
    # not_donors: channels that are no donor but no target either (they do not count against interpolation_max_bad: the dropped electrodes)
    bad=np.asarray(bad,dtype=bool)
    targets=np.flatnonzero(bad)
    skip=bad if not_donors is None else bad|np.asarray(not_donors,dtype=bool)
    donors=[i for i,n in enumerate(names) if not skip[i] and n in POSITIONS]
    if not len(targets) or len(targets)>config['interpolation_max_bad'] or len(donors)<config['interpolation_min_good']:
        return None
    if any(names[i] not in POSITIONS for i in targets):return None
    matrix=np.eye(len(names))
    for i in targets:
        delta=np.array([POSITIONS[names[j]] for j in donors])-POSITIONS[names[i]]
        distance=np.sum(delta**2,axis=1)
        if np.any(distance<1e-8):return None
        weights=1/distance;weights/=weights.sum()
        matrix[i]=0;matrix[i,donors]=weights
    return matrix


class PastASR:
    def __init__(self,n,config):
        self.n=n; self.c=config; self.reference=None; self.threshold=None
        self.calibration=[]; self.R=np.eye(n); self.active=False; self.excess=False
        self.calibrated_at=None

    def update(self,x,clean,time):
        centered=x-x.mean(axis=1,keepdims=True)
        cov=centered@centered.T/max(1,x.shape[1])
        if self.reference is None:
            if not clean:self.calibration.clear();return
            self.calibration.append(cov)
            if len(self.calibration)<self.c['asr_calibration_seconds']:return
            covs=np.asarray(self.calibration)
            base=np.median(covs,axis=0)
            eig,basis=np.linalg.eigh((base+base.T)/2)
            eig=np.maximum(eig,max(float(np.trace(base))/self.n*1e-6,1e-8))
            self.reference=(basis*np.sqrt(eig))@basis.T
            rms=np.sqrt(np.maximum(np.einsum('ij,bik,kj->bj',basis,covs,basis),0))
            med=np.median(rms,axis=0)
            spread=np.maximum(1.4826*np.median(abs(rms-med),axis=0),.1*np.maximum(med,1e-4))
            self.threshold=np.diag(med+self.c['asr_cutoff']*spread)@basis.T
            self.calibrated_at=time;self.calibration.clear()
            return
        eig,basis=np.linalg.eigh(cov)
        keep=eig<=np.sum((self.threshold@basis)**2,axis=0)
        rejected=int((~keep).sum())
        self.excess=rejected>int(self.n*self.c['asr_max_fraction'])
        self.active=bool(rejected and not self.excess)
        if self.active:
            self.R=self.reference@np.linalg.pinv(keep[:,None]*(basis.T@self.reference))@basis.T
            if not np.isfinite(self.R).all() or np.linalg.norm(self.R,2)>10:
                self.active=False;self.excess=True;self.R=np.eye(self.n)
        else:self.R=np.eye(self.n)



def add_interval(rows, start, end, reason, channels=None):
    """Append or extend a contiguous interval record (ported from CausalRepairFilter._interval)."""
    if rows and rows[-1]['reason'] == reason and rows[-1].get('channels') == channels and abs(rows[-1]['end'] - start) < 1e-9:
        rows[-1]['end'] = end
    else:
        row = dict(start=start, end=end, reason=reason)
        if channels is not None:
            row['channels'] = list(channels)
        rows.append(row)
