"""The sEEG branch of eegstudio (plan: ``prep/PLAN_SEEG.md``).

A second, separate branch next to the EEG (scalp) branch. It shares the headings (import, preprocessing, viewer, export) and the generic parts
(NK reader, viewer core, label store, EDF writer), but its records, processing chain, quality aids and exports are its own:

* ``shafts``   electrode shafts of the contacts, adjacent pairs, channel identity;
* ``stim``     electrical stimulation marks of the LOG;
* ``record``   the extracted record (``eegstudio_seeg_v1``) and its reader;
* ``extract``  one streaming, resumable, verified pass over the source file (contacts, and the scalp part too when both branches are wanted);
* ``montage``  average (global / per shaft) and bipolar references, editable by hand;
* ``process``  the chain (high-pass, reference, low-pass + decimation) and the HFO band-pass branch;
* ``quality``  per-contact numbers and the spectrogram wall (aids for the person's judgement, never an automatic verdict);
* ``session``  one record's work folder: parameters, decisions, results, freshness;
* ``export``   EDF+ / NPZ of the processed signals with the labels and the stimulation marks.
"""
