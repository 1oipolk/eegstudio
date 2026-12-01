## 附录 A. 命令行参考

入口 `eegstudio`（`src/eegstudio/cli.py`；没有安装命令时 `python -m eegstudio.cli`）。下表由程序自己的参数定义生成（`tools/gen_cli_appendix.py`）。

### `ingest-survey`

read headers/sidecars of all .EEG files below ROOT and propose channel classes

| 参数 | 说明 | 默认 |
|---|---|---|
| `root` |  |  |
| `--out`（必填） |  |  |

### `ingest-confirm`

record a person's confirmation of channel layouts in the plan

| 参数 | 说明 | 默认 |
|---|---|---|
| `plan` |  |  |
| `--by`（必填） | name of the person confirming |  |
| `--layout` | layout fingerprint (repeatable) |  |
| `--all-defaults` | explicitly accept the automatic proposal for every unconfirmed layout |  |
| `--include-aux` | aux channel to copy with the scalp signal, e.g. EKG (with --layout) |  |
| `--branches` | which branches take the layout(s): eeg (scalp leads), seeg (contacts), or both |  |
| `--include-aux-seeg` | aux channel to copy with the contacts, e.g. EKG (the sEEG branch's own choice) |  |

### `ingest-extract`

copy the scalp channels of confirmed layouts (sEEG is registered, not copied)

| 参数 | 说明 | 默认 |
|---|---|---|
| `plan` |  |  |
| `--out`（必填） | folder of the EEG branch's records |  |
| `--out-seeg` | folder of the sEEG branch's records (layouts confirmed with --branches seeg are extracted there) |  |
| `--only` |  |  |
| `--no-verify` |  |  |

### `ingest-fix-gain`

correct uv_per_count of records extracted with the old gain rule (needs the folder with the source .EEG files)

| 参数 | 说明 | 默认 |
|---|---|---|
| `records` | the folder of extracted records |  |
| `--source-root`（必填） | a folder below which the source .EEG files of these records can be found |  |
| `--dry-run` |  |  |

### `ingest-legacy`

summarise a legacy raw package (read-only)

| 参数 | 说明 | 默认 |
|---|---|---|
| `package` |  |  |

### `process`

run the preprocessing pipeline on a scalp record folder or a legacy NPZ

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` |  |  |
| `--out`（必填） |  |  |
| `--reference` |  | preserve |
| `--bipolar-preset` | --reference bipolar: the 18 pairs of the double banana, or the 22 TCP pairs (needs A1/A2) | banana |
| `--bipolar-pairs` | --reference bipolar: your own pairs, e.g. "Fp1-F3,F3-C3" (the first electrode minus the second); replaces the preset |  |
| `--asr` |  |  |
| `--interpolate` |  |  |
| `--channels` |  | core19 |

### `ablate`

run pipeline variants (methods and step order) on a window of a record and write a comparison report

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` |  |  |
| `--out`（必填） |  |  |
| `--start` | window start, seconds |  |
| `--seconds` |  | 600.0 |
| `--event` | event window 'start,end' in seconds from the window start (repeatable); only used to place the retention windows |  |
| `--variants` | comma separated preset names (default: all; 'plain' is the reference) |  |

### `scan`

run a detector (EventNet / DINO-EEG) over a record or a span; results are cached and resumable

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` |  |  |
| `--detector`（必填） |  |  |
| `--cache`（必填） |  |  |
| `--masks` | fitted.json of a processing result (hard masks are applied to the detector input) |  |
| `--start` |  |  |
| `--end` |  |  |
| `--chunk` |  | 1200.0 |
| `--threshold` |  |  |
| `--min-channels` |  |  |

### `project`

list the extracted records of a folder (EEG and sEEG-file scalp records together) with their processing state

| 参数 | 说明 | 默认 |
|---|---|---|
| `records` |  |  |
| `--work`（必填） |  |  |
| `--type` |  |  |

### `batch`

process many records at once (any mix of types); resumable: records with a fresh result are skipped

| 参数 | 说明 | 默认 |
|---|---|---|
| `records` |  |  |
| `--work`（必填） |  |  |
| `--type` |  |  |
| `--ids` |  |  |
| `--force` | process again even when the result is fresh |  |
| `--jobs` | records processed in parallel (processes) | 1 |
| `--params` | parameter file (from the window's 参数 > 导出参数, or params-export): used for every record |  |

### `params-export`

save the parameter table of a work folder as a file (to import elsewhere)

| 参数 | 说明 | 默认 |
|---|---|---|
| `records` |  |  |
| `--work`（必填） |  |  |
| `--out`（必填） |  |  |
| `--by` |  |  |

### `app`

open the application window: one record folder, or a folder of records (project)

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` | a record folder, or a folder that contains many records (default: <work>/records, filled by importing an NKT folder in the window) |  |
| `--work`（必填） | work folder for parameters, results and confirmations |  |
| `--operator` | name recorded with every decision (can also be typed in the window) |  |
| `--import-folder` | NKT folder to put into the import field of the records page (it is only filled in, nothing is scanned) |  |
| `--size` | window size, e.g. 1280x800 | (1280, 800) |
| `--gpu` | graphics adapter: 'auto' (the discrete GPU if any) or its number (see the records page); default: the saved choice |  |
| `--branch` | the branch the pages show at the start (default: EEG; sEEG when the recording has only contacts) |  |

### `seeg-app`

open the application's window with the sEEG branch chosen (EEG and sEEG are side by side in one window; same as `app`)

| 参数 | 说明 | 默认 |
|---|---|---|
| `--work`（必填） | the work folder: the EEG records are in <work>/records, the sEEG records in <work>/records_seeg, sEEG parameters and results in <work>/seeg |  |
| `--records` | (not used: the sEEG records are in <work>/records_seeg, the EEG ones in <work>/records) |  |
| `--operator` |  |  |
| `--size` |  | (1400, 860) |
| `--gpu` |  |  |

### `export`

export the final signal of the records (EDF+ or NPZ) with their labels, a labels.csv and an export.json

| 参数 | 说明 | 默认 |
|---|---|---|
| `records` | the folder of extracted records |  |
| `--work`（必填） |  |  |
| `--out`（必填） | folder to write into |  |
| `--format` |  | edf |
| `--ids` | only these records (default: every record that has a result) |  |
| `--no-doctor` | leave out the doctor's seizure starts / ends |  |
| `--no-model` | leave out the model's labels |  |
| `--no-masks` | leave out the quality masks |  |
| `--by` | name written into export.json |  |

### `start`

open the application on the last work folder used (or a default one in the user folder); what the packaged EEGStudio.cmd runs

| 参数 | 说明 | 默认 |
|---|---|---|
| `--work` | this work folder instead (created if missing) |  |
| `--operator` | name recorded with every decision (can also be typed in the window) |  |
| `--size` | window size, e.g. 1400x860 | (1400, 860) |
| `--gpu` | graphics adapter: 'auto' or its number; default: the saved choice |  |

### `selfcheck`

check the installation: runtime, graphics adapters, detector environment (torch, CUDA), models, and a real EventNet run

| 参数 | 说明 | 默认 |
|---|---|---|
| `--no-run` | do not run EventNet (only check that the files are there) |  |

### `seeg-list`

list the sEEG records of a folder (and their state in a work folder)

| 参数 | 说明 | 默认 |
|---|---|---|
| `records` |  |  |
| `--work` |  |  |

### `seeg-quality`

aids for judging contacts: per-contact numbers and the spectrogram wall of one record (evidence, not a verdict)

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` |  |  |
| `--work`（必填） | work root (the session of the record is <work>/seeg/<id>) |  |
| `--top` |  | 20 |
| `--quiet` |  |  |

### `seeg-remove`

take contacts out of a record for the whole record (a person's decision: needs --operator), or put them back

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` |  |  |
| `--work`（必填） |  |  |
| `--operator`（必填） |  |  |
| `--contacts`（必填） |  |  |
| `--note` |  |  |
| `--restore` |  |  |

### `seeg-marks`

S1: count (and list) the marked stretches of a record: stimulation, saturation, flat, the person's own

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` |  |  |
| `--work`（必填） |  |  |
| `--operator` |  |  |
| `--list` | also list the first N stretches |  |

### `seeg-process`

run the sEEG chain on a record: main band (+ HFO band) and the chosen reference

| 参数 | 说明 | 默认 |
|---|---|---|
| `record` |  |  |
| `--work`（必填） |  |  |
| `--operator` |  |  |
| `--montage` |  | bipolar |
| `--highpass` |  | 0.5 |
| `--lowpass` |  | 120.0 |
| `--out-fs` |  | 500.0 |
| `--notch` | notch frequency (off by default; the contacts of the 5-6 data carry no line) |  |
| `--notch-harmonics` |  |  |
| `--hfo` | also the HFO band, stored: ripple / fast_ripple / LO-HI (Hz, custom) |  |
| `--preset` | start from a preset of defaults (causal: IIR + causal HFO FIR; retro: linear-phase FIR + aligned HFO FIR); the options below then change single choices |  |
| `--filter` | main band: causal Butterworth / zero-phase Butterworth (non-causal) / linear-phase FIR (non-causal); default iir |  |
| `--hfo-filter` | HFO band: aligned FIR (non-causal) / FIR with its delay kept (causal) / zero-phase Butterworth (non-causal) / Butterworth (causal) |  |
| `--stim-handling` | S2, stimulation marks: keep (only marked), zero, hold the last value, neighbours (shaft neighbours), linear (a straight line); default keep |  |
| `--stim-scope` | which contacts a treated stimulation reaches: those marked, + same shaft within 2, all; default marked |  |
| `--bad-handling` | S2, the other marks (saturation, flat, the person's own); default keep |  |
| `--quiet` |  |  |

### `seeg-export`

export processed sEEG records (EDF+ / NPZ) with labels, stimulation marks and masks; --eeg-export merges an EEG export folder

| 参数 | 说明 | 默认 |
|---|---|---|
| `records` |  |  |
| `--work`（必填） |  |  |
| `--out`（必填） |  |  |
| `--format` |  | edf |
| `--ids` |  |  |
| `--signals` |  | ['main', 'hfo'] |
| `--channels` | only these rows of the result (names as in the viewer) |  |
| `--no-doctor` |  |  |
| `--no-masks` |  |  |
| `--no-stim` |  |  |
| `--operator` |  |  |
| `--eeg-export` | folder of an EEG branch export (eegstudio export): copied to <out>/eeg and merged with this one in <out> |  |

