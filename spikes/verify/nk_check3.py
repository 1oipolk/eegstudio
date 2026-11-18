import sys; sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/transferSoft/selected")
import importlib.util, numpy as np, time
from pathlib import Path
spec=importlib.util.spec_from_file_location('survey',r'D:/Projects/Motion/Epilepsy/transferSoft/selected/survey_disk.py')
s=importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
# 1) full-file comparison on the EEG record
src=Path(r'Z:/5-6/成博雅 SEEG+评估/NKT/EEG2100/DC0382IU.EEG')
h=s.read_wave_header(src); n=h['n_channels']; fs=h['sfreq_hz']; W=n+1
raw=np.memmap(src,dtype='<u2',mode='r',offset=h['data_offset'],shape=(h['n_samples'],W))
dig=np.load(r'D:/Projects/Motion/Epilepsy/d-example/NPZ/P3/records/record_00001.npz',mmap_mode='r',allow_pickle=False)['digital']
t=time.time(); bad=0
for a in range(0,dig.shape[0],600):
    d=np.asarray(dig[a:a+600]).reshape(-1,W,fs)           # (rec, ch, fs)
    r=np.asarray(raw[a*fs:(a+d.shape[0])*fs]).reshape(-1,fs,W)
    r=(r.astype(np.int32)-32768).transpose(0,2,1)[:,:n,:]
    bad+=int((d[:,:n,:]!=r).sum())
print('EEG full file: records',dig.shape[0],'mismatching signal words',bad,'time %.1fs'%(time.time()-t))
# 2) header + plausibility on one sEEG file (first 10 s only)
sf=sorted(Path(r'Z:/5-6/成博雅SEEG/NKT/EEG2100').glob('*.EEG'))[0]
t=time.time(); h2=s.read_wave_header(sf); print('sEEG',sf.name,{k:v for k,v in h2.items() if k not in('physical_channel_indices','channel_names')},'header %.1fs'%(time.time()-t))
n2=h2['n_channels']; fs2=h2['sfreq_hz']
m=np.memmap(sf,dtype='<u2',mode='r',offset=h2['data_offset'],shape=(h2['n_samples'],n2+1))
blk=np.asarray(m[:10*fs2]).astype(np.int32)-32768
names=h2['channel_names']; up=[x.upper() for x in names]
for nm in ('FP1','CZ','PZ','EKG',"A'1","H'1"):
    if nm in up:
        i=up.index(nm); print(nm,'idx',i,'std(adc)=%.1f'%blk[:,i].std(),'ptp',int(np.ptp(blk[:,i])))
