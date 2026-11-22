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

### `ingest-extract`

copy the scalp channels of confirmed layouts (sEEG is registered, not copied)

| 参数 | 说明 | 默认 |
|---|---|---|
| `plan` |  |  |
| `--out`（必填） |  |  |
| `--only` |  |  |
| `--no-verify` |  |  |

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

