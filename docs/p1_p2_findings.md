# P1 / P2 results (2026-11-19)

Continues `p0_findings.md`. All numbers were measured on this machine; source data (Z:, d-example, DetectionModels) was only read.

## 1. P1 data ingest (`eegstudio.ingest`, `compat/legacy_package.py`)
Modules: `nk` (header, sensitivity, memory-mapped words), `nk_meta` (PNT / LOG / CMT), `channels` (classification), `plan` (survey, layout
confirmation, channel plan), `extract` (resumable, verified extraction), `scalp_record` (reader of the extracted record), `raw_npz` (legacy NPZ
reader), `compat/legacy_package` (legacy raw package incl. reviewed labels), `cli`.

- **Real 5-6 disk survey**: 374 records in 23 s; **54 eeg_only, 208 seeg_with_scalp, 112 seeg_only; 8 layouts; 2 patients** (identical to the old catalog).
- Sidecars vs the old catalog on all 374 records: **LOG events, CMT counts, start times and device models are identical**; patient grouping is identical.
  Found on the way: a GBK pair such as 0xC7 0xB0 (the character for "front") is also valid UTF-8, so the old UTF-8-first decoding turned "RF1前" into
  "RF1ǰ" in 4 files; LOG/CMT text is now decoded as GB18030 first. The old catalog's `patient_key` cannot be reproduced (not even by the old parser),
  so the new key is name + birth date (else patient id). Identity fields (name, birth date, id, sex, comment) are never stored or returned.
- **Extraction** to `eegstudio_scalp_v1` (int16 ADC counts, channel-major, `meta.json` with gains, `seeg_registry.json`, `doctor_events.json`):
  * EEG-type record DC0382IU (4 h, 500 Hz): 25 scalp channels; point-by-point comparison with the old converter's NPZ: **0 mismatching words** (180 M compared).
  * Full-size sEEG-with-scalp record DT0306AL (4 h, 2000 Hz, ~16 GB source): 24 scalp channels (1.4 GB), 162 contacts registered; written and verified
    (second read of the source) in **166 s**.
  * Covered by tests: resume after an interruption, restart when the source changed during the pause, verification catching a corrupted copy, idempotent
    batches, `seeg_only` registered but not extracted, unconfirmed layouts refused, case-only duplicates (EKG/ekg) kept apart, EKG selectable.
- A layout must be confirmed by a named person before anything is copied. The real-disk runs above used `--all-defaults` (an explicit, scripted acceptance of
  the automatic proposal): **this is not a human review of the 8 layouts.**
- Not done in P1: the confirmation UI (P4/P5); `$A1`/`$A2` stay "unknown"; the sEEG gain is assumed (p0_findings section 9).

## 2. P2 pipeline (`eegstudio.pipeline`)
Numerical modules were ported verbatim (`engine/`: signal design, causal quality detector, channel quality, ASR, residual handler). The fused legacy
`CausalRepairFilter` was split into steps with an explicit `Block` interface: S1 MaskTracker, S2 Repair, S3 HpNotch, S4 Asr, S5 Reference
(`preserve | average | robust`), S6 LpDecimate, plus the residual stage (S7). Each step declares `causal`; the pipeline reports `causal`.

- **Golden regression: all 8 frozen configurations reproduce the legacy engine bit for bit** (max abs difference 0.0 in float64), including ASR,
  interpolation and the second-round residual handling. The signal really exercises those paths (ASR reconstructed 7 s, interpolated 4 s, zeroed, filter
  resets, 10 QC masks). Chunk size does not matter (< 1e-12); the quality fit does not depend on how the record is read in chunks.
- **Causality**: changing the signal after t = 60 s changes no output sample before t - 1 s (average + ASR + interpolation; robust + ASR; preserve).
- **On-demand preview equals the full pass**: S1-S6 windows with 20 s warm-up match the full run to <= 1e-9 on synthetic data (also with ASR, using the
  stored calibration; without it the preview is wrong, as found in P0) and to **~1e-12 on a real 20-minute excerpt** (with and without ASR, 3 windows each).
  A 15-60 s window takes **0.03-0.06 s**.
- **Robust reference** (optional, default off, causal): a noisy channel is left out of the reference after the first judgement (error against "the channel
  never existed" < 1e-6, while the plain average leaks tens of uV of it into every other channel); the preview equals the full pass.
- **Real data**: DC0382IU (4 h, 500 Hz, 19 channels) in 67 s (297 QC masks, 194 s zeroed); DT0306AL (4 h, 2000 Hz, 19 channels) in 149 s (584 QC masks, 104 s
  interpolated, 217 s zeroed). The result is a float32 `.npy` (no EDF quantisation) plus `fitted.json`, `report.json`, `quality.json`.
- **Not ported**: the legacy `linked_ears` reference (the sEEG files have no A1/A2); PREP's original (retrospective) robust reference; EDF output; a separate
  S7 preview (the stored final signal is S7); the legacy `diagnostic_pass` / `merge_rounds` experiment helpers.
- Tests: 97 pass, none uses patient data.

## 3. Tooling note
Backslash escapes inside shell command text (`\x00`, `\xff`, `\0` in a Python heredoc) were expanded to real bytes before Python saw them: literal NUL
bytes once ended up in a source file. Source files are edited with the Edit/Write tools only.
