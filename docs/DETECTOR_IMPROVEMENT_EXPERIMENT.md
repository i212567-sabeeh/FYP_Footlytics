# Detector improvement experiment: YOLO11s vs YOLO11n

**Question.** Does a larger generic detector improve the detection of small
and far players, and does better detection give better identity continuity?

**Window.** SoccerTrack 2022 recording 20200220_1, capture 300–600 s. This is
the window of [SOCCERTRACK_2022_VALIDATION.md](SOCCERTRACK_2022_VALIDATION.md)
and, from now on, a **development** window: results here are not held-out
results.

**What was compared.**
- **Baseline: YOLO11n.** The committed validation run (`517c845`), read and
  never rerun.
- **Candidate: YOLO11s.** Exactly one stronger model.
- **Identical apart from the weights:**
  - 2560 px, stride 2;
  - reported confidence 0.25, candidates from 0.10;
  - pitch ROI;
  - processing video, ground truth and calibration;
  - box matching (IoU 0.5), height bins and pitch regions;
  - the tuned ByteTrack: high 0.25, low 0.10, match 0.90, buffer 30, fused
    scores.

**Not done.** No production default, live data or committed result changed.
No ReID, no fine-tuning, no tracker tuning.

- **Code:** `scripts/evaluation/detector_improvement_experiment.py`.
- **Results:** `docs/detector_improvement/`.

## 1. Fairness of the comparison

- **Shared scoring code.** Detection, tracking and identity-break scoring
  were moved out of `evaluate()` in
  `scripts/evaluation/soccertrack2022_validation.py` into shared functions:
  `detection_section`, `tracking_section` and `break_section`. Behaviour is
  unchanged.
- **Baseline reproduced exactly.** Before scoring YOLO11s, the experiment
  recomputes YOLO11n from its stored artifacts with these functions and stops
  unless the result equals the committed numbers. Equality held exactly:
  - every detection metric and recall stratum;
  - the whole tracking summary;
  - the whole identity-break summary.
- **Same inputs.** The experiment checks that both runs used:
  - the same video (SHA-256);
  - the same 4,500 processed frames;
  - the same thresholds and inference size;
  - the same ROI polygon and tracker settings.

## 2. Weights

| | YOLO11n (baseline) | YOLO11s (candidate) |
| --- | --- | --- |
| File | `storage/models/yolo11n.pt` (live, unchanged) | `storage/evaluation/detector-improvement/models/yolo11s.pt` |
| Size | 5,613,764 bytes | 19,313,732 bytes |
| SHA-256 | `0ebbc80d…17644ee1` | `85a76fe8…22d502d5` |
| Parameters | 2.62 M | 9.46 M |
| Source | live weights | Ultralytics `attempt_download_asset` (`ultralytics/assets` release v8.4.0) |

- Ultralytics 8.4.170, torch 2.14.1+cpu, Python 3.14.4.
- CPU only, 8 torch threads, on a 16-thread i5-1250P.
- The production detector loads both models (task detect, person class 0).
- Full hashes are in `weights.json`.

## 3. Decision gate (fixed before any YOLO11s result)

The gate was written to `decision_gate.json` at 2026-10-13 18:28:53 UTC,
before any YOLO11s benchmark, detection or evaluation.

YOLO11s passes only if **precision ≥ max(0.60, baseline − 0.10)** and at
least one of:

| Criterion | Threshold |
| --- | --- |
| A. Overall recall | ≥ baseline + 0.05 (≥ 0.433) |
| B. Small-player recall (< 12 px) | ≥ 0.10 |
| C. Far-third recall | ≥ 0.10 |

Otherwise the experiment stops before tracking.

## 4. Power state and runtime

**Battery incident.**
- The first benchmark attempt (2026-10-13) ran on battery: the charger had
  been disconnected at 17:29:55 UTC, after the validation run.
- At 12 % charge, with the CPU capped, YOLO11n ran at 0.40 s/frame, about
  twice its usual time.
- That run was stopped and its sample discarded. No battery measurement is
  used anywhere.

**Verification on 2026-10-14, before any measurement.**
- AC power online and the battery charging at 28.4 W (charge 7 %, 29 % by the
  detection run, 53 % after it).
- The charger connection was logged as Kernel-Power event 105 at 05:37:07
  UTC.
- Under load the CPU ran at 200–216 % of its 1.7 GHz base clock (turbo), not
  throttled.
- Background CPU load was 14–29 %.

**Protocol.** A first, short-burst benchmark gave YOLO11n 0.132 s/frame.
- This is a turbo burst: a 3-minute continuous trace settled at about
  0.145 s/frame, with the CPU at about 165 % of base.
- That run is kept for transparency as `runtime_benchmark_burst.json`, but
  not used.

The reported benchmark (`runtime_benchmark.json`) uses a sustained protocol:
- the same 60 frames (every 150th) for both models;
- one fresh process per model and round, in rotating order, 3 rounds;
- 120 s of continuous inference before one timed, back-to-back pass.

**No standby.** No sleep, standby, resume or power-source event occurred
between 05:40 and 06:43 UTC (both benchmarks, the detection run and
tracking).

| Measure | YOLO11n | YOLO11s | Difference |
| --- | ---: | ---: | ---: |
| Inference s/frame (sustained median; rounds) | 0.154 (0.137 / 0.154 / 0.200) | 0.347 (0.334 / 0.347 / 0.380) | 2.26× |
| CPU s/frame | 1.23 | 2.78 | 2.26× |
| Predicted 5-minute detection (decode + 4,500 inferences) | 699 s | 1,571 s | +872 s |
| Predicted 90-minute detection | 3.5 h | 7.9 h | +4.4 h |
| Peak memory, benchmark process (incl. 173 MB of held frames) | 912 MB | 1,042 MB | +130 MB |
| Measured 5-minute detection run | 883 s (2026-10-13) | 1,598 s (2026-10-14) | see below |
| Peak memory, measured run | 703 MB (whole pipeline) | 821 MB (detection only) | |

- **YOLO11s run vs benchmark.** The measured YOLO11s run (1,598 s,
  0.355 s per processed frame, 5.3× real time) is within 1.7 % of the
  benchmark prediction.
- **YOLO11n across sessions.** YOLO11n's committed run (883 s) is slower
  than today's prediction (699 s): it used 1.56 CPU s per frame against 1.23
  today. The same work took more CPU time, so the CPU was clocked lower in
  that session.
- **Use relative numbers.** Absolute times on this laptop vary by about
  ±20 % with power management (even within one session: 0.137–0.200
  s/frame). The relative cost, YOLO11s about 2.3× YOLO11n (2.6× in the burst
  protocol), is the robust figure.

## 5. Detection

The same 98,974 ground-truth boxes on the same 4,500 frames, scored with the
same code.

| Metric | YOLO11n | YOLO11s | Change |
| --- | ---: | ---: | ---: |
| Reported predictions (per frame) | 54,898 (12.2) | 73,180 (16.3) | +33 % |
| TP / FP / FN | 37,883 / 17,015 / 61,091 | 55,399 / 17,781 / 43,575 | +17,516 / +766 / −17,516 |
| **Precision** | 0.690 | **0.757** | +0.067 |
| **Recall** | 0.383 | **0.560** | +0.177 (+46 %) |
| **F1** | 0.492 | **0.644** | +0.151 |
| **AP50** | 0.283 | **0.450** | +0.168 |
| Mean matched IoU | 0.651 | 0.672 | +0.021 |
| Small recall (< 12 px, 23.6 % of boxes) | 0.032 | 0.129 | +0.097 (×4.0) |
| Medium recall (12–24 px, 60.4 %) | 0.438 | 0.676 | +0.238 |
| Large recall (≥ 24 px, 16.0 %) | 0.691 | 0.755 | +0.064 |
| Near-third recall | 0.699 | 0.800 | +0.101 |
| Middle-third recall | 0.382 | 0.655 | +0.273 |
| Far-third recall | 0.014 | 0.101 | +0.087 (×7.1) |

## 6. Gate decision: PASS

| Check | Required | YOLO11s | Result |
| --- | --- | ---: | --- |
| Precision | ≥ 0.60 | 0.757 | pass |
| A. Recall | ≥ 0.433 | 0.560 | pass |
| B. Small recall | ≥ 0.10 | 0.129 | pass |
| C. Far recall | ≥ 0.10 | 0.101 | pass |

- All four checks pass.
- The far-third criterion passes only narrowly. The decision does not depend
  on it: overall recall (+0.177) and small-player recall pass with margin.
- Precision rose rather than fell.

## 7. Tracking (same tuned ByteTrack)

Tracking took 8.4 s for YOLO11s (7.8 s for YOLO11n).

| Metric | YOLO11n + ByteTrack | YOLO11s + ByteTrack | Change |
| --- | ---: | ---: | ---: |
| IDF1 | 0.125 | 0.165 | +0.040 (+32 %) |
| MOTA | 0.222 | 0.389 | +0.166 (+75 %) |
| ID switches | 581 | 706 | +125 |
| Mostly tracked / mostly lost players | 0 / 7 | 4 / 2 | |
| Predicted Track IDs | 470 | 476 | +6 |
| Track duration median / p90 / max | 2.9 / 22.7 / 83.6 s | 3.8 / 28.7 / 143.5 s | +0.9 / +6.0 / +59.9 s |
| Tracks < 2 / 5 / 15 s | 41.9 / 60.9 / 84.0 % | 36.3 / 55.3 / 78.4 % | −5.6 / −5.6 / −5.7 points |
| Fragments per player (median) | 23 | 31 | +8 |
| Best-track coverage (median player) | 7.2 % | 10.6 % | +3.4 points |
| All-track coverage (median player) | 37.8 % | 61.1 % | +23.3 points |
| Detections entering tracks | 89.8 % | 94.9 % | +5.1 points |
| Matched player-time | 2,581 s | 3,753 s | +45 % |

**Coverage improved strongly; identity continuity only modestly.**
- Players are covered for far longer: all-track coverage +23 points, and 5
  fewer mostly-lost players.
- But the time is still split across tracks:
  - best-track coverage is only 10.6 % of the median player's time;
  - the best player reaches 38.4 %;
  - fragments per player rose to 31, because more covered time gives more
    chances to break.
- ID switches and fragments rise with coverage. Per minute of matched
  player-time, breaks **fell** (section 8).

## 8. Identity breaks

The validation's A–F classifier, unchanged:

| Category | YOLO11n | YOLO11s |
| --- | ---: | ---: |
| A detector gap beyond tracker memory | 115 (16.3 %) | 131 (15.8 %) |
| B association failed with continuous detections | 34 (4.8 %) | 42 (5.1 %) |
| C short detection gap | 188 (26.6 %) | 196 (23.7 %) |
| D handover to an existing Track ID | 272 (38.5 %) | 324 (39.1 %) |
| E swap with a nearby player | 97 (13.7 %) | 134 (16.2 %) |
| F other | 1 (0.1 %) | 1 (0.1 %) |
| **A + C (detector gaps)** | 303 (42.9 %) | 327 (39.5 %) |
| **B + D + E (association)** | 403 (57.0 %) | 500 (60.4 %) |

Per minute of matched player-time:

| Breaks per matched player-minute | YOLO11n | YOLO11s | Change |
| --- | ---: | ---: | ---: |
| All | 16.4 | 13.2 | −19 % |
| A + C | 7.04 | 5.23 | −26 % |
| B + D + E | 9.37 | 7.99 | −15 % |

- **Detection presence.** Usable detections were present throughout 33.5 %
  of breaks (33.2 % for YOLO11n). At the IoU 0.3 sensitivity it is 45.9 %
  (46.5 %).
- **Opponents.** 80 % of player-to-player transfers involve an opponent (80 %
  for YOLO11n too), so kit colour remains a usable cue.
- **By region.**

  | Region | Breaks | Share from |
  | --- | ---: | --- |
  | Far third (newly reachable) | 125 (24 before) | 80 % detector gaps |
  | Near third | — | 83 % association |

**Did stronger detection reduce A + C and leave B + D + E as the larger
problem? Yes.**
- Detector-gap breaks fell 26 % per matched minute, and fell as a share of
  all breaks from 42.9 % to 39.5 %.
- Association breaks fell less (15 %) and are now 60 % of all breaks.
- Detector gaps still dominate in the far third, where recall is only 0.10.

## 9. Physical KPIs not recalculated

Distance, speed, peak speed and sprints were **not** rerun. The rule allowed
it only if continuity improved materially. It did not:
- best-track coverage reached only 10.6 %;
- fragments per player rose;
- no player is near the 80 % best-track share that a window-level player KPI
  needs.

## 10. Main bottleneck and recommendation

**Main bottleneck: C, both.**
- **Detection** still misses 44 % of player boxes overall: 87 % of small
  players and 90 % of the far third.
- **Association** now accounts for 60 % of identity breaks, at 8.0 per
  matched player-minute against 5.2 for detector gaps. It is why a median
  player keeps only 10.6 % of their time in one track out of 61 % covered.

**Recommendation: 1. Test one appearance/ReID tracker next.**
- **Detector step done.** It met its gate with margin: recall +0.18,
  precision +0.07. Coverage is no longer the main loss for player-level KPIs:
  the gap between all-track (61 %) and best-track (10.6 %) coverage is
  fragmentation within detected time.
- **The ReID trigger condition is met.** Detector-gap breaks fell 26 % per
  matched minute while handovers and swaps (D + E) remain the majority
  (55 %).
- **Appearance cues have a clear target.** 80 % of player-to-player
  transfers are between opponents, whose kits differ, and detections were
  continuously present during a third to almost half of all breaks.
- **How to run it.** Reuse the YOLO11s detections: same window, same
  evaluation code, one appearance/ReID tracker against the current tuned
  ByteTrack.
- **Detector work stays open.** Football-specific detector work (tiny and far
  players) remains the follow-up for the far third, where 80 % of breaks are
  detector gaps. It needs separate training data to avoid leakage into
  SoccerTrack.

**Held-out policy.** Capture 300–600 s is now a development window. If
YOLO11s is adopted, it must be confirmed once on a non-overlapping window.
- Reserved: SoccerTrack 2022 capture 0–300 s (wide-view labels 0000–0360,
  drone and GNSS clips 0000–0300).
- Its synchronization gate must be repeated there.
- It was not downloaded or run here.

**Cost.** YOLO11s is about 2.3× slower on this CPU: about 1,600 s per five
minutes, about 8 h per 90 minutes.

## 11. Files

**`docs/detector_improvement/`:**

| File | Contents |
| --- | --- |
| `weights.json` | Model files, hashes and versions |
| `decision_gate.json` | The pre-registered gate |
| `runtime_benchmark.json` | The sustained benchmark, used |
| `runtime_benchmark_burst.json` | The short-burst benchmark, not used |
| `detection_comparison.json` / `.csv` | Detection metrics and the gate decision |
| `tracking_comparison.json` / `.csv` | Tracking metrics |
| `identity_break_comparison.csv` | Break categories for both models |
| `identity_coverage_comparison.csv` | Per-player coverage for both models |

**Artifacts.** `storage/evaluation/detector-improvement/` (git-ignored) holds
the weights, detections, tracks and `run.json` / `tracking.json`.

Reproduce (WSL, repository root):

```bash
python scripts/evaluation/detector_improvement_experiment.py weights
python scripts/evaluation/detector_improvement_experiment.py gate  # refuses to rewrite
python scripts/evaluation/detector_improvement_experiment.py benchmark
python scripts/evaluation/detector_improvement_experiment.py detect
python scripts/evaluation/detector_improvement_experiment.py evaluate-detection
python scripts/evaluation/detector_improvement_experiment.py track  # only after a PASS
python scripts/evaluation/detector_improvement_experiment.py evaluate-tracking
```

## 12. Limitations

- **Scope.** One development window, one camera, one detector size step.
- **Not yet confirmed on held-out data.**
- **Strict IoU.** IoU 0.5 on 15 px boxes is strict for both models.
- **Timing.** Absolute timings depend on the laptop's power state. The
  YOLO11n full run comes from a slower session.
- **Not evaluated.** Physical KPIs and team classification were not evaluated
  for YOLO11s.
