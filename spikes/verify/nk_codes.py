import sys; sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/transferSoft/selected"); sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
import importlib.util, struct, collections
from pathlib import Path
from eegstudio.ingest.channels import classify_channels
spec=importlib.util.spec_from_file_location('survey',r'D:/Projects/Motion/Epilepsy/transferSoft/selected/survey_disk.py'); s=importlib.util.module_from_spec(spec); spec.loader.exec_module(s)
files={'EEG-type':r'Z:/5-6/成博雅 SEEG+评估/NKT/EEG2100/DC0382IU.EEG'}
d=Path(r'Z:/5-6/方秋月 SEEG+评估/NKT/EEG2100'); files['sEEG (方秋月)']=str(sorted(d.glob('*.EEG'))[5])
d=Path(r'Z:/5-6/成博雅SEEG/NKT/EEG2100'); files['sEEG (成博雅SEEG)']=str(sorted(d.glob('*.EEG'))[0])
for label,f in files.items():
    f=Path(f); h=s.read_wave_header(f); n=h['n_channels']; start=h['data_offset']-n*10
    with open(f,'rb') as fh: fh.seek(start); tab=fh.read(n*10)
    infos=classify_channels(h['channel_names'])
    codes=collections.defaultdict(collections.Counter)
    for i in range(n):
        idx,*_ ,code=struct.unpack('<H6xH',tab[i*10:i*10+10]); codes[infos[i].kind][code]+=1
    print(f.name,label,'n',n,'fs',h['sfreq_hz'],{k:dict(v) for k,v in codes.items()})
