# P0 findings (2026-11-18)

Everything below was measured on this machine (Windows 11, RTX 5080 + AMD iGPU + a virtual display driver).
Scripts are in `spikes/`. Source data was only read.

## 1. Old software baseline (`prep`, causal-eeg-prep 1.6.2)
- `pytest` in `prep`: **350 passed, 2 failed** in 116 s (README claimed 352 passing on the other computer).
- The 2 failures: `tests/edf/test_channel_quality.py::test_actual_processing_with_residual_fill_chunk_and_prefix_invariance[False-True]`
  and `[True-True]` — i.e. **only with ASR enabled**. Processing the first 30000 samples alone gives one quality row
  (index 270, channel Fp1, t=47 s, `high_amplitude;step;composite_outlier`) different from the same prefix of the full run.
- Environment: numpy 2.5.4, scipy 1.18.1 (the failure may be a numeric/library-version effect, or a real prefix-dependence
  of the ASR path). **Not diagnosed yet.** It matters for the golden regression: ASR-on output can't be treated as
  reference until this is understood (planned for P2 when the ASR is ported).
- Logs: `docs/baseline/_baseline_prep_tests_full.log` and `.xml`.

## 2. NK direct read vs official converter — **verified bit-exact**
Record `DC0382IU` (P3 record 1, EEG type, 500 Hz, 31 channels):
- NK `.EEG` data layout: **sample-major, (n_channels + 1) little-endian uint16 words per sample**
  (the extra word is the event/marker word); signed ADC value = `word - 32768`.
- Header parser from `transferSoft/selected/survey_disk.py` gives `data_offset`, `n_channels`, `n_samples`, `fs`.
- Compared all 14400 s × 31 channels × 500 Hz (223 M words) against `d-example/NPZ/P3/records/record_00001.npz`
  (produced via the official converter): **0 mismatching words**. Read + compare took 5 s.
- sEEG file header parses too (`DT03069G.EEG`: 273 channels + 1 word, 2000 Hz, 28.8 M samples, data offset 24205).
  No converter output exists for it, so no value comparison yet (only EEG-type files have been compared).
- Consequence: scalp extraction can stream the file once in chunks and select columns; no need for the converter.
  The file must still be read in full (sample-major), ≈ 2.4 min per 16 GB sEEG file at 112 MB/s.
- Scripts: `spikes/verify/` (nk_check3.py etc.).

## 3. QML rendering spike — what works and what does not
Benchmark: 64 channels, 1 h at 250 Hz, min/max pyramid, 1400 px wide, ~180k vertices, frame-paced, steady state.

| Finding | Evidence |
|---|---|
| Python `QQuickItem` + `QSGGeometryNode` + numpy zero-copy vertex fill **works** | pixels drawn, screenshot checked |
| **A geometry node created with 0 vertices is never drawn later** (even after allocate + dirty) | minimal repro `qml_render_debug3.py` |
| **After resizing a geometry, `markVertexDataDirty()` is required** | present in the final code |
| **One node with > 65535 vertices is silently truncated** (only ~37 % of the strip was drawn) | bottom-10 % pixel check; fixed by one node per channel |
| Per-channel nodes: 64 nodes × 2802 vertices, all channels visible | `qml_bench_2.png` |
| **D3D11 / D3D12 / Vulkan RHI are throttled to 12.6–19 fps on this machine, even for a plain QML animation with no custom code** | `qml_baseline.py` |
| **OpenGL RHI: 62.5 fps for the plain animation; waveform item 40–49 fps (20–25 ms/frame) in the worst case** (64 ch × 1400 px, numpy envelope build 2–3 ms/frame on the GUI thread, no optimisation) | `qml_render_paced.py` |
| The software Qt Quick backend is also 62 fps but cannot draw custom geometry | not usable |

Decisions:
- Use **QML + custom scene-graph geometry on the OpenGL RHI backend** (`QSG_RHI_BACKEND=opengl` /
  `QQuickWindow.setGraphicsApi(OpenGL)` before the first window).
- **One geometry node per channel** (also gives per-channel colour / visibility); never create a node with 0 vertices.
- Earlier "16.7 ms/frame" numbers in the first runs were **wrong**: nothing was being drawn (blank screenshots) and an
  unpaced update loop coalesced frames. The final numbers come from the frame-paced script with pixel checks.
- Open question for the user's real display path: D3D throttling is probably tied to the display driver setup of this
  session (a virtual display adapter `OrayIddDriver` is installed). The OpenGL backend avoids it here; confirm on the
  machine/session where the tool will actually be used.
- Not yet measured: split view with two items, trackpad/gesture events, text/labels over the waveform, GPU memory.

## 4. Model environment
- `download.pytorch.org` was unreachable at first and reachable later (intermittent). `files.pythonhosted.org` works but slow.
- PyPI `torch==2.15.0` on Windows resolves **without CUDA runtime wheels (CPU-only)**.
- Available CUDA wheels for cp312/win: `2.11.0+cu128`, `2.14.1+cu130`. cu128 builds support Blackwell (sm_120).
- `envs/detect/pyproject.toml` pins `torch==2.11.0` from the cu128 index; install runs in the background.
- DINO-EEG official code was only verified with PyTorch 2.5.1 (cu118/cu124), so DINO must be re-validated on 2.11.

## 5. New package environment
- `eegstudio/.venv`: Python 3.12.16, numpy 2.5.4, scipy 1.18.1, PyQt6 6.11 (via uv, reusing `prep/.uv-cache`).
- Repo: `git init` done on `main`; **no commit yet**.

## 6. Detector input contract (EventNet / SeizureTransformer), from the SzCORE code (read-only)
- Both take **19 unipolar channels, common-average referenced, 256 Hz**, in the `epilepsy2bids` order
  `Fp1, F3, C3, P3, O1, F7, T3, T5, Fz, Cz, Pz, Fp2, F4, C4, P4, O2, F8, T4, T6`
  (`Eeg.ELECTRODES_10_20`; the SzCORE datasets were converted with `reReferenceToCommonAverage`, i.e. mean over those 19).
- The adapter must therefore recompute the average over exactly these 19 channels, whatever reference the pipeline output uses.
- EventNet: raw µV, no filtering/normalisation, 120 s windows (+128-sample context each side); SeizureTransformer: per-recording
  z-score + 0.5-120 Hz band-pass + 1 Hz and 60 Hz notches (60 Hz is the US mains frequency; our data is 50 Hz).
- 500 Hz and 2000 Hz recordings do not divide into 256 Hz: use polyphase resampling (500 -> 256 = 128/250).

## 7. Incident: green screen (2026-11-18)
Running the QML benchmark (OpenGL backend, 1400x900 window, several runs) turned the user's whole screen green.
Rule from now on: **no visible windows / GPU swapchains in any test on this machine** (see memory `no-gui-windows-in-tests`).
Viewer work continues with data-level tests only; any real-window check is run by the user. This also means the
OpenGL-backend decision in section 3 is **provisional**: it was faster, but it is the configuration that disturbed the display.

## 8. Warm-up for on-demand step previews (legacy filter chain, no masks/ASR)
10 s windows vs the full streaming pass (HP 0.5 Hz + notch + LP + decimation to 250 Hz), error relative to signal RMS:
warm-up 2 s: 1.7e-1; 5 s: 4e-4; **10 s: 1e-9**; 20 s and more: ~1e-11 (machine precision). Same at 500 Hz and 2000 Hz inputs.
So linear filter steps can be previewed on demand with >= 10-20 s of warm-up. ASR calibration state and mask hysteresis
are not covered by this test (P2).

## 9. NK direct reader (`eegstudio.ingest.nk`) — verified on all 374 real files
- Header parser ported from the legacy survey code. Parsed **374/374** files in 6.8 s; `n_channels+1`, `n_samples`, `fs`,
  `data_offset` match the old catalog for every file.
- Channel names match except **2 channels in each of the 54 EEG-type files**: the new parser reads `$A1`/`$A2` from the `.21E`
  (same names the official converter writes into the EDF: `POL $A1`/`POL $A2`); the old catalog had its own fallback `CH76`/`CH77`.
- Sensitivity code (last u16 of each 10-byte channel entry) is **0x0510 for all 88,768 channels of all 374 files**.
  Converter calibration of the EEG-type file is exactly 100/1024 = 0.09765625 uV per count on every channel.
  So uV scaling is `0.09765625 * (word - 32768)`; verified bit-exact only for EEG-type files, **assumed** for sEEG files
  (identical code, but no converter output to compare). Unknown codes raise.
- `RawNpz` (legacy package reader) agrees with the old reader to 1.2e-4 uV (float32 rounding) on P1/P3 records.

## 10. Channel classification on the real catalog
`classify_channels` / `record_type` on all 374 channel tables: **54 eeg_only, 208 seeg_with_scalp, 112 seeg_only** — identical to the
earlier catalog analysis; 1 EEG layout + 7 sEEG layouts.

## 11. Golden regression of the legacy engine
`spikes/freeze_golden.py` froze the old Stage 2/3 output for 8 variants (reference preserve/average x interpolate x ASR)
on the legacy synthetic case into `tests/golden/` (8.7 MB npz + manifest with sha256). Reproducible: two runs give identical hashes.
Chunk-size invariance holds for all variants (max diff <= 6.7e-16). ASR variants are flagged `asr_reference_unverified`
because of the two failing legacy prefix-invariance tests (section 1).

## 12. Detector environment and first end-to-end run
- `envs/detect/.venv`: Python 3.12, `torch 2.11.0+cu128`, `torchvision 0.26.0+cu128`, numpy 2.5.5, scipy 1.18.1.
  Wheels were downloaded from the Aliyun mirror with 16 resumable range requests and their **SHA256 verified against the official
  index** (the official host gave ~45 KB/s). CUDA works on the RTX 5080 (`sm_120` is in the build's arch list).
- `spikes/eventnet_probe.py`: EventNet released weights, P1 record #3 (4 h, 500 Hz): 19 channels in `epilepsy2bids` order,
  CAR over those 19, 500->256 Hz polyphase, raw uV. **0.9 s on GPU** for 4 h.
  Result on this single record: detection 3916.7-3992.1 s overlaps the reviewed seizure 3931-3969 s; the second reviewed label
  (11408-11454 s, a manually added event) is **not detected**; one further detection (7264-7319 s) has no label.
  One record is an interface check only, not a performance estimate.

## 13. (superseded by sections 14-18)
- DINO-EEG: needs timm/einops/addict/h5py/mne/pyprep, a shim for the CUDA deformable-attention op, and re-validation on torch 2.11.
- On-demand preview vs full pass for stateful steps (ASR, mask hysteresis); only the linear filter chain is verified (section 8).
- Split-view / gesture / label-overlay rendering (blocked by the no-windows rule, section 7).
- Diagnosing the 2 failing legacy ASR tests.

## 14. The 2 failing legacy ASR tests: diagnosed, not a defect
`spikes/diag_asr_prefix.py`: same input twice -> identical rows and output; on the 30000-sample prefix the output is bit-identical,
masks, calibration masks and row counts are identical. Only 2 residual-quality rows differ in one diagnostic value
(`line_ratio` 2.7392111195701393e-06 vs 2.7392111195704023e-06, relative 1e-13) and the legacy test compares rows with `==`.
Cause: floating-point summation order with the newer numpy/scipy, not prefix dependence. The ASR golden outputs are usable.

## 15. On-demand preview of stateful steps (`spikes/preview_stateful.py`, legacy engine)
Window [t0-W, t0+10 s) processed from a fresh state with the full-run masks shifted into the window, relative error vs the full pass:
| step | W=5 s | W=10 s | W=20 s | W>=40 s |
|---|---|---|---|---|
| masks (bad-channel zeroing + resets) | 7e-7 | 3e-11 | 6e-13 | 0 |
| masks + average reference | 7e-7 | 3e-11 | 6e-13 | 0 |
| masks + ASR | 7e-7 | **1.3 (wrong)** unless the window start lines up with the global calibration | 1.3 or 6e-13 | 1.3 or 6e-13 |
Masks and average reference can be previewed with ~10-20 s of warm-up. **ASR cannot**: its state is the calibration made on the first
clean data it sees, so a window re-calibrates on different data and the result differs by 1.3-1.6x the signal RMS no matter how long the
warm-up is. Design consequence (now required, not optional): `Step.fit()` stores the ASR calibration (`reference`, `threshold`,
`calibrated_at`; frozen after calibration in the legacy code), and `preview()` applies the stored state.

## 16. DINO-EEG (`eegstudio.detectors.dino_eeg`) — runs
- Checkpoint (`weights_only=True`, only `argparse.Namespace` allowed; the pickle references nothing else): keys `model, optimizer,
  lr_scheduler, epoch, select_thresholds_index, args`. DINO with `swin_L_384_22k`, 900 queries, 6+6 layers, 4 feature levels, 5 classes,
  219 M parameters. Builds with **0 missing / 0 unexpected keys** on torch 2.11 without the CUDA op (pure-PyTorch deformable attention
  through a shim) and without the ImageNet Swin weights.
- Pipeline reproduced: TCP bipolar pairs (22; pairs lacking electrodes are skipped), 200 Hz, STFT (1 s window, 0.5 s hop, 64 bins, columns
  normalised), per-window inference, per-channel NMS, cross-channel merge (union of overlapping boxes, minimum score = official rule).
  Differences from the official script: mains frequency is a parameter (50 Hz), band-pass is Butterworth zero-phase instead of MNE FIR,
  no pyprep interpolation, recordings are cut into windows.
- P1 record #3 (4 h): 600 s windows 30 s (8 s per recording hour, 1.2 GiB GPU): events at 3940.6-3968.4 s (label 3931-3969: detected,
  5 right-hemisphere bipolar channels, score 0.39) and 7231-7303 s (no label); second label (11408-11454) **missed**.
  200 s windows 66 s: 7 events, **both labels detected** (11401-11462 for the second), plus 5 events supported by only 1-2 channels.
  Window length matters; default is now 200 s. EventNet also fires at ~7264-7319 s, i.e. both models see an unlabelled event there.
- **DINO's band (0.1-70 Hz, bipolar, STFT) does not match our main pipeline output (0.5-40 Hz low-pass).** Detectors need their own
  input branch from an earlier snapshot, declared in the detector contract, and recorded in provenance.
- Licence: the repo has no LICENSE file; local research use only.

## 17. P0.5 — robust reference pre-study (`spikes/p05_reference_study.py`, 4 x 1 h excerpts, 2 patients)
Causal prototype (trailing 10 s per-channel std, cross-channel robust z > 5 or flat, 3 iterations), compared with the system
reference and a plain 19-channel average:
- **No sign of a bad common reference**: 0 % of seconds had >= 6 of 19 channels flagged simultaneously in the as-recorded signal
  (<= 0.11 % after plain averaging). The failure mode PREP's robust reference is designed for did not occur in these 4 hours.
- Robust vs plain average: spatial pattern of the seizure band-power change correlates 0.79-0.99; EventNet detections identical
  (same hits, same events) on all four excerpts. Effect on seizure contrast has no consistent sign (+4.4, +0.5, +5.0, -4.3 dB, in excerpt order).
- The robust reference excludes 6.6-9.1 % of channel-seconds and differs from the plain average by 3.7-9.0 uV on average.
- **The reference itself matters for appearance**: system reference vs average reference changes the seizure's spatial pattern a lot
  (correlation 0.14-0.78 for R0 vs R1; seizure power change -3.8 dB under the system reference vs +8.4 dB under the average in one case).
  Viewer must offer reference/montage switching (average, bipolar) as a display option.
- Limits: 4 excerpts, 2 patients, a crude flagging rule (no correlation / RANSAC criteria), no ground truth for "bad channel", sEEG-with-scalp
  files (unknown reference) not studied. This does not show the robust reference is useless, only that these data give no reason to
  switch it on by default.
- DINO is bipolar and therefore insensitive to the reference choice except through bad channels.

## 18. Viewer interaction logic (headless)
`viewer_core/viewport.py`: anchored zoom, pan, clamping, no fixed zoom limit (16 samples ... whole recording, the old 300 s cap is gone),
`classify_wheel` (Ctrl+wheel zoom, wheel vertical scroll, Shift+wheel pan, Alt+wheel gain, two-finger horizontal swipe pans, precise
pixel deltas preferred), `SplitView` with independently switchable time / cursor / gain links. 11 tests. No window involved.

## 19. Still open after P0 / P0.5
- DINO-EEG on the other records and patients (P7 evaluation); threshold and window-length selection.
- Rendering of split view / label overlays / real gesture events (needs a window; only small windowed checks are allowed, never full display).

## 20. Real-window viewer check (2026-11-19, 900x560 window, D3D11 default adapter, dpr 1.5)
Code: `ui/wave_item.py` (per-channel scene-graph item), `ui/split_backend.py`, `ui/qml/SplitViewer.qml`, `spikes/viewer_check.py`.
Left pane = real P1 excerpt as recorded (mean removed), right pane = average reference + 0.5-40 Hz (display only); lanes doctor / model /
final with blocks, flag, text and a translucent tint across the channels.
- **Automated check: 21/21 pass** (pixel counts of waveform ink per pane, label colours per lane, label x position equals the viewport
  mapping, Ctrl+wheel zoom keeps the pointer time, plain wheel does not move time, Shift+wheel pans, Alt+wheel changes gain, horizontal swipe
  pans, drag pans, unlinked panes stay independent and label widths follow each pane's own zoom, re-linking aligns the panes,
  zoom to 16 samples, whole 500 s excerpt). Screenshots in `out/viewer_check_*.png`.
- **Real mouse** (guided capture, `out/gesture_log.json`): wheel events arrive as `source=Mouse`; Ctrl+wheel zooms, Shift+wheel pans,
  plain wheel leaves time unchanged, left-button drag pans (344 drag-move events, t0 180.0 -> 185.3 s).
- **Findings that fixed real bugs**: PyQt6 has no `QmlElement` (use `qmlRegisterType`); a QML `WheelHandler` reacts to one orientation only
  (a second handler is needed for horizontal); `DragHandler` did not fire from synthetic events, `MouseArea` is used; **on Windows Qt delivers
  Alt+wheel as a horizontal wheel (`angleDelta.y = 0`, `x = +-120`)**: the first mapping ignored it, the synthetic test passed but 70 real
  events changed nothing; now fixed and covered by a test; `QWheelEvent.source()` does not exist in PyQt6 (`pointingDevice().type()`).
- **Not verified: touchpad pinch / two-finger gestures** (no touchpad available). The Ctrl+wheel route for a Windows precision-touchpad
  pinch and the QML `PinchHandler` fallback are assumptions. The logger and a guided capture exist: run
  `.venv/Scripts/python.exe -I spikes/viewer_check.py capture 40 d3d11` on a machine with a touchpad (edit `PHASES` to the touchpad actions).
- Frame rate on D3D11 was not re-measured here; earlier a plain QML animation ran at 12.6 fps on this machine (OpenGL: 62.5 fps, but OpenGL is
  the configuration that preceded the green-screen incident). The final backend choice stays open until it can be compared on the
  machine/session where the tool will be used.
- Display notes: the raw left pane overlaps heavily at a fixed 100 uV row scale (slow drifts of hundreds of uV) -> per-channel auto-gain
  and a high-pass for display are needed in P3.

P1 and P2 results: see `p1_p2_findings.md`.

> **Correction 2026-11-30 (M0 of the sEEG branch, `prep/PLAN_SEEG.md` §0):** the statements in §2/§9 that the gain of every file is 100/1024 uV per count because the sensitivity code is
> always 0x0510 hold for the EEG-type files and the 162-contact sEEG files only. The official converter writes **0.390625 uV/count** for the 198-contact sEEG files (177 of the 320
> sEEG files). The header u16 at offset 0x1820 tells them apart (512 -> 50/512, 128 -> 50/128). Samples were identical to the converter's on all 6 files compared. Extraction before this
> date stored 0.09765625 for those files; `eegstudio ingest-fix-gain` corrects the records.
