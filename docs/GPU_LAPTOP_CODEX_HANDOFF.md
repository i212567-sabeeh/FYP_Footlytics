# FOOTLYTICS — GPU Laptop Codex Handoff

## Purpose

This repository was transferred from the CPU development laptop to a GPU
laptop so that computationally expensive FOOTLYTICS computer-vision
experiments can be performed on CUDA.

This document is an instruction file for Codex.

Read this entire document before modifying anything.

Do not assume the machine is configured.

Do not modify production defaults until explicitly instructed.

---

# 1. Hardware

Target laptop:

NVIDIA GeForce RTX 3050 Laptop GPU

VRAM:
4096 MiB

Power limit:
approximately 75 W

Windows NVIDIA driver previously reported:

592.82

Windows `nvidia-smi` reported driver CUDA capability:

CUDA 13.1

Important:

The CUDA version shown by `nvidia-smi` is the maximum driver capability.

Do NOT blindly install a CUDA 13.1 PyTorch package.

Use an official CUDA-enabled PyTorch binary supported by the current stable
PyTorch release and compatible with this NVIDIA driver.

Prefer official PyTorch wheels.

Do not install the full CUDA Toolkit unless actually required.

---

# 2. Repository

Expected branch:

feature/kpi-quality

Do not work from main.

First run:

```bash
git branch --show-current
git status --short
git log --oneline -n 12
git remote -v
```

Confirm the branch is:

feature/kpi-quality

Working tree must initially be clean.

Do not reset or discard repository history.

---

# 3. Important Experimental History

FOOTLYTICS originally used:

YOLO11n
+
ByteTrack

The production/reproducible environment was stabilized around:

Ultralytics 8.4.170

Do not alter the project's production dependency locks merely to run a new
model.

Existing SoccerTrack-2022 development window:

capture time:
300–600 seconds

Reserved final held-out window:

0–300 seconds

DO NOT touch the reserved 0–300 s interval during model development.

---

# 4. Existing Detection Evidence

YOLO11n at the established SoccerTrack-2022 setup:

Precision:
0.690

Recall:
0.383

F1:
0.492

AP50:
0.283

Small recall:
0.032

Medium recall:
0.438

Large recall:
0.691

Near recall:
0.699

Middle recall:
0.382

Far recall:
0.014

---

YOLO11s:

Precision:
0.757

Recall:
0.560

F1:
0.644

AP50:
0.450

Small recall:
0.129

Medium recall:
0.676

Large recall:
0.755

Near recall:
0.800

Middle recall:
0.655

Far recall:
0.101

YOLO11s is currently the best tested FOOTLYTICS detector.

It is NOT yet the permanent production default.

---

# 5. Existing Tracking Evidence

YOLO11s with the same tuned ByteTrack:

IDF1:
0.165

MOTA:
0.389

ID switches:
706

Predicted Track IDs:
476

GT players:
22

Median track duration:
3.8 s

Best-track coverage:
10.6%

All-track coverage:
61.1%

Therefore detection improved significantly, but persistent player identity is
still poor.

ReID was going to be the next experiment.

However, before locking the detector, we now want to evaluate the latest
released Ultralytics YOLO generation on the GPU.

---

# 6. Latest YOLO Experiment

At the time this handoff was created, the latest released Ultralytics
generation is YOLO26.

YOLO27 is not released yet.

The initial candidate is:

yolo26s.pt

Reason:

it is the closest size-class comparison to yolo11s.pt.

Do NOT jump directly to:

yolo26m
yolo26l
yolo26x

on a 4 GB RTX 3050.

First test YOLO26s.

---

# 7. Environment Separation

Production reproducibility matters.

Do NOT replace or upgrade the project's pinned Ultralytics environment.

Create a SEPARATE experimental GPU environment.

Suggested:

~/.venvs/footlytics-gpu-experiment

The production dependency files must remain unchanged unless the project owner
later explicitly approves an upgrade.

The GPU experiment may use a newer stable Ultralytics release supporting
YOLO26.

IMPORTANT FAIRNESS RULE:

YOLO11s and YOLO26s must be evaluated using the SAME experimental Ultralytics
environment.

Do not compare:

YOLO11s from one Ultralytics version

against

YOLO26s from another version

and attribute the difference entirely to model architecture.

---

# 8. WSL GPU Preflight

Run inside WSL:

```bash
nvidia-smi
```

The RTX 3050 must appear.

Then inspect:

```bash
python3 --version
```

Create the experimental venv using a Python version supported by current
stable PyTorch.

Install a CUDA-enabled PyTorch build using the official PyTorch installation
instructions.

Do not infer the PyTorch CUDA wheel solely from:

nvidia-smi -> CUDA 13.1

After installation verify:

```bash
python - <<'PY'
import torch

print("Torch:", torch.__version__)
print("Torch CUDA:", torch.version.cuda)
print("CUDA available:", torch.cuda.is_available())

if torch.cuda.is_available():
    p = torch.cuda.get_device_properties(0)
    print("GPU:", torch.cuda.get_device_name(0))
    print("VRAM GB:", p.total_memory / 1024**3)
    x = torch.randn((1024, 1024), device="cuda")
    y = x @ x
    torch.cuda.synchronize()
    print("CUDA tensor test:", float(y[0, 0]))
PY
```

HARD GATE:

torch.cuda.is_available()

must be:

True

and device must be the RTX 3050.

If not:

STOP.

Do not run detection on CPU by accident.

---

# 9. Laptop Power Requirement

All performance measurements must be done:

- plugged into AC power;
- in the normal/high-performance power state;
- without sleep or standby during inference.

Record:

GPU power state
GPU temperature
GPU utilization
VRAM use

during benchmarks.

Do not compare battery-throttled timings.

---

# 10. Dataset Availability

Raw SoccerTrack data is intentionally NOT stored in Git.

Expected ignored location:

data/external/soccertrack_2022/

Expected evaluation window:

300–600 s

The previous machine downloaded only the minimum subset.

If the raw dataset is absent on this laptop:

DO NOT download the whole SoccerTrack archive.

Use the committed documentation/results to identify the exact selected files.

Dataset:

Kaggle
atomscott/soccertrack
version 6

Required selected window is the same SoccerTrack-2022 development window.

Use selective Kaggle file downloads only.

Never print:

~/.kaggle/kaggle.json

Never commit Kaggle credentials.

If Kaggle authentication is unavailable:

STOP and tell the project owner to install the token manually.

Do not substitute another dataset.

---

# 11. Reproduce Dataset Preparation

Read:

docs/SOCCERTRACK_2022_VALIDATION.md

and:

docs/soccertrack_2022_validation/

and the evaluation code.

Important discovered dataset facts include:

wide-view source:
6500x1000

true footage rate:
30 fps

release metadata incorrectly tags the footage as 25 fps

processing video used previously:
2560x394

source frames:
9000

stride:
2

processed inference frames:
4500

Do not silently revert to the incorrect 25 fps metadata.

Reproduce the same synchronization and preparation rules.

---

# 12. GPU Input Resolution Policy

The previous experiment used:

imgsz = 2560

The RTX 3050 has only 4 GB VRAM.

Start with:

batch = 1
FP16 where supported
imgsz = 2560

Run a small memory smoke test first.

If CUDA OOM occurs, try in this order:

2304
2048
1920

Do not keep lowering resolution indefinitely.

Select the HIGHEST resolution that BOTH:

YOLO11s
and
YOLO26s

can run reliably.

The two detectors must use the SAME resolution in the comparison.

If the common resolution is below 2560:

the previous CPU metrics are historical context only.

The new GPU comparison must rerun BOTH YOLO11s and YOLO26s at the new common
resolution.

---

# 13. Fair Detector Comparison

Compare:

YOLO11s

vs

YOLO26s

Use exactly the same:

- environment
- GPU
- video
- source frames
- processing resolution
- stride
- reported confidence
- candidate confidence
- GT boxes
- evaluation code
- box-size bins
- pitch-region bins

Use:

stride = 2

Keep the existing thresholds unless incompatibility is demonstrated.

Do not tune one model separately.

---

# 14. Benchmark Procedure

Before the full five-minute run:

warm both models.

Use the same fixed frame sample.

Measure separately:

YOLO11s:
- wall seconds/inferred frame
- GPU memory
- GPU utilization
- power
- temperature

YOLO26s:
same metrics

Synchronize CUDA before and after timing.

Do not report asynchronous CUDA enqueue time as inference runtime.

Record:

torch.cuda.max_memory_allocated()

and ideally:

torch.cuda.max_memory_reserved()

Reset CUDA peak-memory statistics between models.

---

# 15. Detection Metrics

Evaluate both detectors against the same fisheye GT.

Report:

Precision
Recall
F1
AP50
TP
FP
FN

Also:

Small recall
Medium recall
Large recall

and:

Near recall
Middle recall
Far recall

Our main problem remains:

tiny and far-side football players.

Do not choose the winner from generic COCO benchmarks.

Choose from FOOTLYTICS data.

---

# 16. Pre-register YOLO26 Decision Gate

Before running the complete YOLO26 evaluation, write a decision gate.

Use the new same-environment YOLO11s run as the baseline.

YOLO26s should be considered clearly better only if precision remains usable
and it produces a meaningful FOOTLYTICS-specific gain.

Suggested gate:

precision >= 0.70

AND at least ONE:

A. overall recall improves by >= 0.03 absolute

B. small-player recall improves by >= 0.05 absolute

C. far-side recall improves by >= 0.03 absolute

Record the gate BEFORE viewing the complete result.

Do not alter it afterward.

---

# 17. Tracking Policy

Do NOT start ReID during the initial detector comparison.

First freeze the detector.

If YOLO26s wins:

run the existing SAME tuned ByteTrack once using YOLO26s detections.

Tracker settings must remain unchanged.

Measure:

IDF1
MOTA
ID switches
Track IDs
median track duration
fragments/player
best-track coverage
all-track coverage

Then STOP.

The following task can evaluate ReID.

---

# 18. If YOLO26s Does Not Win

Do not automatically try:

YOLO26m
YOLO26l
YOLO26x

If YOLO26s fails to improve the football-specific metrics enough:

stop and report.

Possible later options:

- detector fine-tuning for football/tiny players;
- YOLO26m if memory/runtime evidence justifies it;
- multi-camera fusion.

Do not perform them automatically.

---

# 19. Multi-camera Future Direction

The project owner is considering a multi-camera extension.

Do NOT implement it during this handoff.

Target architecture later:

```text
Camera A
 -> detector
 -> local tracking
 -> homography

Camera B
 -> detector
 -> local tracking
 -> homography

then:

common pitch-coordinate fusion
 -> global player identities
 -> global trajectories
 -> KPIs
```

The RTX 3050 has 4 GB VRAM.

Initial multi-camera processing should therefore be sequential per camera, not
two simultaneous detector models in GPU memory.

This is future work only.

---

# 20. Production Safety

Do NOT:

- make YOLO26 production default
- make YOLO11s production default
- alter production lock files
- replace ByteTrack
- implement ReID yet
- alter Phase 15
- touch the held-out 0–300 s interval
- delete prior validation outputs
- rewrite Git history
- push experimental changes automatically

---

# 21. Expected First Codex Run

When Codex receives this file on the GPU laptop, it should:

1. audit repository and branch;
2. verify RTX 3050 access from WSL;
3. create isolated CUDA environment;
4. verify CUDA PyTorch;
5. verify dataset availability;
6. selectively restore the SoccerTrack subset if needed;
7. reproduce preparation;
8. determine highest common safe resolution;
9. benchmark YOLO11s and YOLO26s;
10. preregister the detector gate;
11. run the five-minute detection comparison;
12. run ByteTrack only if YOLO26s wins;
13. write a report;
14. STOP.

Do not start ReID automatically.

---

# 22. Report File

Create later on GPU laptop:

docs/YOLO26_GPU_EXPERIMENT.md

and:

docs/yolo26_gpu_experiment/

Suggested outputs:

environment.json
hardware.json
weights.json
resolution_gate.json
decision_gate.json
runtime_comparison.json
detection_comparison.json
detection_comparison.csv

and only if YOLO26s wins:

tracking_comparison.json
tracking_comparison.csv

---

# 23. Final Codex Response

At completion report:

## GPU Environment

GPU
VRAM
Driver
Torch
Torch CUDA
Ultralytics
Python

## Dataset

Exact development window
Files restored
Preparation verification

## Resolution

2560 result
Any OOM
Selected common resolution

## Runtime

YOLO11s
YOLO26s
speed ratio
VRAM
GPU utilization
power

## Detection

Metric | YOLO11s | YOLO26s | Change

Precision
Recall
F1
AP50
Small
Medium
Large
Near
Middle
Far

## Decision Gate

PASS or FAIL

## Tracking

Only if YOLO26s won.

## Recommended Detector

Exactly one detector.

## Remaining Bottleneck

Detection / association / both.

## Next Step

Exactly one next task.

## Git Status

Do not commit or push automatically.

STOP.
