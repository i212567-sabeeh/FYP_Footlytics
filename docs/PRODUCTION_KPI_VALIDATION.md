# Production KPI Validation

This report scores the **production pipeline as it actually ran** for the FYP
five-minute example: FOOTLYTICS match 5, SoccerTrack v2 match 128058, first half.
It compares that run against SoccerTrack v2 ground truth.

- It is a new evaluation path, separate from the frozen Phase 15 SoccerNet
  evaluation. No Phase 15 code, configuration or result was changed or re-run.
- All numbers come from `docs/production_kpi_validation/summary.json`, generated
  by `scripts/evaluation/production_kpi_validation.py` at code revision `e9538e9`
  plus the uncommitted evaluation files.

> **Follow-up.** Controlled stride, tracker and inference-size experiments, and
> a held-out validation, are in
> [PRODUCTION_KPI_EXPERIMENTS.md](PRODUCTION_KPI_EXPERIMENTS.md). The baseline
> numbers in this report are unchanged.

## Objective

Find out which KPI claims can be defended in the FYP presentation. The
measured quantities are:

- detection and tracking quality;
- track fragmentation and how much of each real player a track represents;
- position error in metres;
- speed, distance and sprint accuracy;
- calibration accuracy.

Each is measured against independent reference data, under the configuration
that produced the presented results. Where a quantity cannot be measured
defensibly, the report says so.

## Production Configuration

The code is the authority. Values come from `app.core.config.Settings`, loaded
with the live `.env`, and from the CV modules. The live `.env` overrides none of
the KPI-relevant defaults. The machine-readable snapshot is
`docs/production_kpi_validation/production_config.json`.

| Stage | Setting | Live application | Evaluated run (match 5) |
| --- | --- | --- | --- |
| Detection | Model | `yolo11n.pt` (sha256 `0ebbc80d…44ee1`) | same |
| | Inference image size | **640** | **2560** |
| | Frame sampling | **every frame (stride 1)** | **every 5th frame (5 Hz)** |
| | Reported detection | confidence ≥ 0.25 | same |
| | Candidates kept for ByteTrack | confidence ≥ 0.10 | same |
| | Classes | person only | same |
| | NMS | Ultralytics defaults (IoU 0.7, ≤ 300 boxes) | same |
| | Pitch ROI | box bottom-centre inside the four-corner pitch polygon, 2 px tolerance | same |
| | Device | `auto` (= CPU here) | CPU |
| Tracking | Tracker | Ultralytics BYTETracker, one ID counter per match | same |
| | High / new-track threshold | 0.25 | same |
| | Low-score threshold | 0.10 | same |
| | Match threshold | 0.8 | same |
| | Track buffer | 30 source frames (= 30 updates at stride 1) | 30 frames = **6 updates (1.2 s)** at stride 5 |
| | `fuse_score` | on | same |
| Coordinates | Ground point | box bottom centre `((x1+x2)/2, y2)` | same |
| | Transform | saved 3×3 homography from 4 pitch corners | calibration 3, 4096×734 rectified canvas |
| | Pitch | 105 × 68 m, corner origin, y towards the camera-side touchline | same |
| Cleaning | Plausible speed / max gap | 12 m/s / 2 s | recomputed with the current code |
| | Boundary band | 1.0 m (near-boundary rows usable, never clamped) | recomputed |
| | Smoothing | 3-point median residual, ≤ 0.5 m shift; no interpolation | recomputed |
| Analytics | Movement windows | ≥ 0.2 s inside continuous runs | recomputed |
| | Peak speed | highest mean over ≥ 1.0 s (`sustained_window_mean_v1`) | recomputed |
| | Sprint | ≥ 7 m/s sustained, ≥ 1 s; needs a ≥ 1 s continuous run | recomputed |
| | Coverage flags | short fragment < 15 s; low coverage < 20 % of the video | same |

**Finding: the presented run did not use the live defaults.**

- The five-minute example was processed with image size **2560** and stride
  **5**. These were run-specific overrides on an isolated worker, as the job
  provenance records.
- With the live application's own settings (image size 640), the production
  detector found **no players at all** on this footage: 0 reported detections
  on the curated 62 s, and 1 of 33,000 player instances over five minutes.
  Detected players are a median 29.6 px tall (p10–p90: 21–48 px) on the
  4096-px-wide canvas. 640-px inference shrinks that to about 5 px, below what
  `yolo11n` detects.
- The results below therefore describe the 2560 / stride-5 configuration.

**Stages used as saved versus recomputed:**

- Detection, tracking and coordinate mapping are the saved production outputs
  (jobs 16, 17 and 20). YOLO was not re-run for them.
- Cleaning and track analytics were recomputed in memory with the current code,
  because the saved results predate the 1 m boundary band and sustained peaks.
  Nothing was published.
- The recomputation gives 8,696 rows (all usable, 16 near-boundary), 784
  segments and 7,912 movement windows. It finds 1 sprint, and 430 of 771
  tracks are sprint-eligible.

## Dataset

**SoccerTrack v2**, release v1.2 (Hugging Face `atomscott/soccertrack-v2`, pinned
revision `325bd4c5…`), licensed **CC BY 4.0**.

- **Match:** 128058 (M8), University of Tsukuba B1 vs B2, first half. The
  camera is a fixed panoramic system covering the whole pitch.
- **Evaluated window:** video frames 0–7,499 (300 s), every 5th frame as in
  the production run. That is 1,500 frames, 22 reference identities and
  33,000 player instances.
- **Storage:** the reference extracts are local and git-ignored, under
  `data/external/soccertrack_v2/128058/`, with a provenance manifest. Only
  summaries are in the repository.

The dataset provides three reference sources.

| Source | Content | Used for |
| --- | --- | --- |
| Game state (`gsr/128058/128058_1st.json`) | Every frame: persistent player IDs, roles, team side, image boxes, pitch positions | Identity coverage, positions, movement, timing |
| Curated MOT boxes (`mot/128058.txt`, SoccerTrack Challenge 2025) | Person boxes with 22 IDs for a 4-minute clip; the clip starts at raw frame **5,950**, pixel-identical (MSE 0) | IoU detection and tracking on the 62 s overlap: frames 5,950–7,499, 310 evaluated frames, 6,820 boxes |
| Provider raw export (`raw/128058/128058_tracker_box_data.xml`) | The same rounded locations, plus a per-frame speed (m/s) | Speed and distance reference |

Annotation limitations, measured where possible:

- **Positions are rounded** to 1 % of the pitch, a 1.05 m × 0.68 m grid. That
  alone is 0.30 m / 0.20 m RMS.
- **The positions are the data provider's tracking.** Its method is not
  documented, so they are a third-party reference, not survey-grade truth.
- **The game-state image boxes for this match are not person extents.** 99 % are
  wider than tall (median ~22 × 17 px, against ~14 × 30 px for detector boxes
  and ~25 × 52 px for curated boxes). IoU against them is meaningless. Their
  bottom-centres do mark the feet: a median 7 px from the curated boxes' feet.
- **Only players and goalkeepers are annotated**, not referees.
- **Synchronisation:** the publisher states video agreement within one frame.
  The checks below confirm it.

## Evaluation Protocol

**Reconciling the two image spaces.**

- The production clip is the raw panorama, undistorted with the publisher's
  fisheye model into a 4096 × 734 canvas.
- The evaluation rebuilds that canvas camera and maps reference boxes into it.
- The rebuilt canvas reproduces the production calibration's corner pixels
  exactly (difference 0.0 px).

**Coordinate convention.**

- Reference pitch positions use a centre origin. Shifting by (+52.5 m, +34 m)
  gives FOOTLYTICS corner-origin coordinates with the same axes.
- Check: reference feet mapped through the production homography land a median
  1.5 m from their reference positions. With y flipped, they land 27 m away.

**Timing.** Video frame *i* (0-based) is game-state frame *i* + 1. Three checks
confirm this:

- The game-state-to-curated foot distance is smallest at shift 0: 7.00 px,
  against 7.05 / 7.18 px at −1 / +1.
- Provider frame = game-state frame + 276 reproduces 100 % of rounded
  locations; one frame off reproduces 86 %.
- Detection recall peaks at offset 0.

**Two matching rules.**

1. **IoU ≥ 0.5 against curated boxes** on the 62 s overlap. Scored with Phase
   15's own `evaluate_detection` / `evaluate_tracking` (motmetrics) code.
2. **Foot points within 20 px**, one-to-one, over the full five minutes. The
   threshold comes from the overlap: 95 % of IoU-confirmed matches lie within
   18.7 px of the reference foot.
   - The two rules agree on the overlap: recall 0.541 vs 0.534, IDF1 0.130 vs
     0.122.
   - Recall at 10 / 15 / 20 / 30 px is 0.34 / 0.44 / 0.47 / 0.49.

**Identity mapping is for measurement only.**

- Each track observation is linked to the reference player it matches in that
  frame.
- Tracks are never merged, stitched or altered.

**Movement comparison: matched observed segments.**

- A segment is a maximal chain of production movement windows whose endpoints
  all match the same player.
- Reference speed and distance are computed over exactly those windows, with
  the production functions (`window_pairs` ≡ the production window rule,
  `run_metrics`).
- Two references are used:
  - **Provider speed (primary):** the trapezoidal integral of the provider's
    per-frame speed. It agrees with 1 s displacements (median ratio 0.984).
  - **Rounded positions (secondary):** inflated by the rounding grid.

**Sprints.**

- The production sprint rule is applied to every reference player's full
  trajectory, at the same 5 Hz sampling.
- A predicted event matches a reference event when it has the same identity
  and overlapping frames.

## Detection Results

**Curated overlap (IoU 0.5; 310 frames, 6,820 player boxes).**

| Metric | Value |
| --- | --- |
| Precision | **0.896** (lower bound: unannotated officials count as false positives; ≈1.4 unmatched boxes per frame) |
| Recall | **0.534** |
| F1 | **0.669** |
| AP50 (all-point, reported boxes) | **0.507** |
| Mean IoU of matches | 0.762 |

**Full five minutes (feet within 20 px, 33,000 player instances).**

| Metric | Value |
| --- | --- |
| Precision | 0.908 |
| Recall | 0.473 |
| F1 | 0.622 |

Recall depends strongly on distance from the camera:

| Pitch area (reference position) | Player instances | Detection recall | Represented by a track |
| --- | --- | --- | --- |
| Near camera (y ≥ 45.3 m) | 8,903 | **82.7 %** | 50.8 % |
| Middle third | 14,872 | 51.6 % | 23.4 % |
| Far side (y < 22.7 m) | 9,225 | **6.3 %** | 1.6 % |
| Within 5 m of a touchline | 3,140 | 37.1 % | 24.5 % |

**Live-default settings (image size 640) on the same frames:**

- 0 reported detections on the overlap: recall 0.0, AP50 0.0.
- Recall 0.003 % over five minutes.

## Tracking Results

| Metric | Curated overlap (IoU 0.5, 62 s) | Full five minutes (feet, 20 px) |
| --- | --- | --- |
| IDF1 | **0.122** | **0.050** |
| MOTA | 0.169 | 0.207 |
| MOTP | 0.251 (1 − IoU) | 8.0 px |
| ID switches | 157 | 764 |
| Fragmentations | 200 | 838 |
| Missed player instances | 5,363 of 6,820 | 24,861 of 33,000 |
| False positives | 149 | 557 |
| Mostly tracked / mostly lost (of 22) | 0 / 12 | 0 / 10 |
| Predicted track IDs | 162 | 771 |

**Losses inside the tracker.**

- Only **47 %** of reported detections ever appear in a track.
- 7.6 % of track rows come from low-confidence candidates.

**Likely cause (an interpretation, not a separately measured fact).**

- Distant players are small, so recall is low there.
- At 5 Hz, a small box often moves further between updates than its own width,
  so IoU-based association fails and new IDs start.

## Fragmentation

| Measure | Value |
| --- | --- |
| Predicted track IDs / reference identities | **771 / 22** (≈ 35 per player) |
| Track lifespan p25 / median / p75 / max | 0.4 / **1.2** / 2.8 / 27.6 s |
| Tracks shorter than 2 s / 5 s / 15 s | **64.2 % / 88.5 % / 99.6 %** |
| Observations per track (median) | 7 (at 5 Hz) |

## Identity Coverage

For each of the 22 players over five minutes (per player in
`docs/production_kpi_validation/identity_coverage.csv`):

| Measure | Median | Range |
| --- | --- | --- |
| Visible time represented by the **best single track** | **3.1 %** | 0.2 – 9.2 % |
| Visible time represented by **any** track | **20.5 %** | 0.2 – 59.5 % |
| Distinct tracks representing the player | **40** | 1 – 70 |

No track represents a player for more than 9.2 % of the five minutes. Most of
each player's time is represented by no track at all.

## Position Accuracy

This covers matched track observations (8,141, i.e. 24.7 % of reference
instances): the production-mapped pitch position against the reference
position.

| Statistic | Raw mapped | After cleaning |
| --- | --- | --- |
| Mean error | **1.94 m** | 1.93 m |
| Median | **1.53 m** | 1.52 m |
| RMSE | 2.43 m | 2.42 m |
| p90 | 3.75 m | 3.73 m |
| Maximum | 13.8 m | 13.6 m |
| X error: bias / MAE | +0.85 / 1.20 m | +0.85 / 1.20 m |
| Y error: bias / MAE | +1.00 / 1.38 m | +0.99 / 1.38 m |

| Pitch area | Matched | Median | Mean | p90 |
| --- | --- | --- | --- | --- |
| Near camera | 4,519 | 1.42 m | 1.44 m | 2.07 m |
| Middle | 3,475 | 1.84 m | 2.46 m | 5.06 m |
| Far side | 147 | 3.68 m | 4.97 m | 10.99 m |
| Near a touchline | 768 | 1.49 m | 1.75 m | 2.01 m |

**Interpretation.**

- Reference rounding alone contributes about 0.36 m RMS.
- Mapping the reference's own feet through the same homography gives a median
  of 1.51 m. So most of the error comes from calibration and the ground-point
  definition, not from the detector.
- The far side is both rarely detected and badly mapped.

## Speed Accuracy

**Basis:** 694 matched observed segments totalling 1,497 s. That is **22.7 %**
of the 6,600 player-seconds. Segments are short: median 1.2 s, p90 5.0 s.
They cover 90.8 % of all production movement-window time, so tracks rarely
switch players mid-track; they are short, not mixed.

| Error (FOOTLYTICS − reference) | vs provider speed | vs rounded positions |
| --- | --- | --- |
| Average speed: bias / MAE / median abs. / RMSE | +0.36 / **0.71** / 0.41 / 1.16 m/s | +0.04 / 0.96 / 0.55 / 1.51 m/s |
| Sustained 1 s peak (405 segments ≥ 1 s): bias / MAE / median abs. / RMSE | +0.49 / **0.62** / 0.43 / 0.87 m/s | −0.11 / 0.70 / 0.60 / 0.89 m/s |

**Track peaks are not player maxima.**

- Each player's real 1 s peak over the five minutes (provider speed) has a
  median of 6.36 m/s and a maximum of 8.48 m/s.
- FOOTLYTICS track peaks have a median of 2.24 m/s and a maximum of 7.68 m/s.
- A track sees only a short fragment of a player's movement.

## Distance Accuracy

This is distance over matched observed segments, not player distance.

| | vs provider speed | vs rounded positions |
| --- | --- | --- |
| Total over segments (FOOTLYTICS / reference) | 2,751.7 / 2,348.5 m | 2,751.7 / 2,719.5 m |
| Pooled relative error | **+17.2 %** | **+1.2 %** |
| Per segment: bias / MAE | +0.58 / 0.79 m | +0.05 / 0.92 m |
| Segments with ≥ 10 m reference distance: MAE (bias) | 14.2 % (+13.6 %), n = 51 | 11.5 % (−1.0 %), n = 62 |

**The two references disagree by 16 % on the same windows.**

- Rounding positions to a 1 m grid inflates the path.
- The provider's speed matches 1 s displacements, so it is the less biased
  reference.
- The defensible statement is therefore that FOOTLYTICS overestimates segment
  distance, by up to about 17 %. The exact figure is not established.

No full-match or per-player distance can be stated (see Identity Coverage).

## Sprint Validation

The FOOTLYTICS rule is ≥ 7 m/s sustained over ≥ 1 s, at 5 Hz sampling.

| | Provider-speed reference | Rounded-position reference |
| --- | --- | --- |
| Reference sprint events (players) | 7 (6) | 9 (7) |
| Reference events at 6.0 / 6.5 / 7.5 m/s | 23 / 12 / 4 | 96 / 18 / 7 |
| FOOTLYTICS events | 1 | 1 |
| True / false positives / missed | 0 / 1 / 7 | 0 / 1 / 9 |
| Precision / recall / F1 | **0 / 0 / 0** | 0 / 0 / 0 |

**Why the reference sprints were missed.**

- 5 of the 7 reference sprints had **no track at all** while they happened.
- The other two were tracked for 40 % and 20 % of their frames. Their longest
  continuous matched sections were 0.6 s and 0.4 s, below the 1 s a sprint needs.

**The one FOOTLYTICS sprint.**

- It lasts 1.00 s at 7.04 m/s (track 1763).
- It is matched to a player who was not sprinting by the reference.

Missed sprints come from coverage and fragmentation, not from the speed rule.
Sprint detection is **not validated**.

## Calibration Validation

**A. Fit residual (not accuracy).**

- Calibration 3 uses **4 fit points**: the pitch corners.
- Residual: 2.5 × 10⁻⁶ m, which is exact by construction.
- Leave-one-out is impossible with four points, so the fit itself has no
  internal accuracy check.

**B. Independent position accuracy.**

| Check | n | Mean | Median | p90 | Max |
| --- | --- | --- | --- | --- | --- |
| Held-out published landmarks (65 keypoints minus the 4 fit corners) | **61** | **3.57 m** | 3.15 m | 8.02 m | 10.27 m |
| Reference player feet → production mapping → reference positions | 33,000 | 2.42 m | **1.51 m** | 5.59 m | 12.2 m |
| … near camera | 8,903 | 1.16 m | 1.15 m | 1.71 m | 3.1 m |
| … middle | 14,872 | 1.64 m | 1.27 m | 3.50 m | 6.3 m |
| … far side | 9,225 | 4.88 m | 4.66 m | 8.06 m | 12.2 m |

Notes on these checks:

- The held-out landmarks were not used by the app homography. The publisher did
  use them to fit the fisheye model that produced the canvas, so they are only
  partly independent.
- The far side shows a systematic depth error of −4.7 m (y bias). The
  four-corner homography on this rectified panorama does not hold across the
  whole pitch.

## Limitations

**Scope.**

- One match, one half and five minutes, from one fixed panoramic installation
  in daylight.
- Nothing here establishes performance on other cameras, broadcast footage,
  5v5 or full matches.

**Configuration.**

- The evaluated run used image size 2560 and stride 5.
- The live defaults (640, stride 1) fail on this footage, and tracking at
  stride 1 was not evaluated.

**Reference quality.**

- The data provider's positions (method undocumented) are rounded to
  1.05 × 0.68 m.
- The provider's speed is used as the speed reference after a consistency
  check, but its derivation is not published.
- Game-state image boxes are unusable for IoU.
- Officials are not annotated, so precision is a lower bound.

**Protocol.**

- The 20 px foot threshold was chosen from data, and its sensitivity is
  reported.
- Timing is aligned to about one frame.
- Movement comparisons cover only short matched segments (22.7 % of player
  time).

**Not evaluated here.** Team classification, tactics and heatmaps.

**What "accuracy" means here.** All accuracy figures are agreement with
SoccerTrack v2 references, not survey-grade ground truth.

## What FOOTLYTICS Can Claim

These claims hold for this match and this configuration.

- **Detection:** the configuration used for the five-minute example (`yolo11n`,
  2560 px, 5 Hz) detects **53 %** of annotated players at IoU 0.5 with **≥ 90 %
  precision** (AP50 0.51). Recall is 83 % near the camera and 6 % on the far
  side.
- **Positions:** for detected, tracked players, mapped positions lie a median
  **1.5 m** (mean 1.9 m, p90 3.8 m) from the dataset's reference positions, and
  about 1.4 m near the camera.
- **Speed:** over short, confidently matched track segments, average speed is
  within **0.7 m/s MAE** of the provider's speed and the 1 s sustained peak
  within **0.6 m/s MAE**. Both read slightly high.
- **Calibration honesty:** the four-point fit residual (≈ 0 m) is not accuracy;
  held-out landmarks give a **3.6 m** mean error.
- **Fragment labelling:** FOOTLYTICS is right to label per-track values as
  fragment-level. Measured fragmentation is 771 track IDs for 22 players, with
  a median lifespan of 1.2 s.
- **Reproducibility:** the validation is reproducible from tracked code and kept
  separate from the frozen Phase 15 evaluation.

## What FOOTLYTICS Cannot Yet Claim

- **Per-player distance, speed or workload**, for a match or even five minutes.
  The best single track covers at most 9.2 % (median 3.1 %) of a player's time.
- **True maximum player speed.** Track peaks (median 2.2 m/s) are not player
  maxima (reference median 6.4 m/s).
- **Sprint detection or sprint counts:** 0 of 7 reference sprints were found and
  the one detected sprint was false (F1 0).
- **Persistent identity or re-identification:** IDF1 0.05–0.12, with 157 ID
  switches in 62 s.
- **Reliable far-side analytics:** 6 % detection recall and about 4–5 m position
  error there.
- **That the live default settings handle full-pitch panoramic video:** 0 %
  recall at 640 px.
- **Distance accuracy better than "overestimates by up to ~17 %"**, even over
  matched segments.
- **Generalisation** beyond this one match and camera, or survey-grade accuracy.

## Panel Summary

| Metric | Result | Interpretation |
| --- | --- | --- |
| Detection precision / recall / F1 (IoU 0.5, curated 62 s) | 0.90 / 0.53 / 0.67 | Half the players found; most detections correct. Precision is a lower bound. |
| Detection AP50 | 0.51 | Moderate for distant, small players |
| Detection recall: near camera / middle / far side | 83 % / 52 % / 6 % | Far side effectively unseen |
| Live-default (640 px) detection recall | 0 % | Live defaults unsuitable for full-pitch panoramas |
| Tracking IDF1 / MOTA (curated 62 s) | 0.12 / 0.17 | Identity not maintained |
| Tracking IDF1 (five minutes) | 0.05 | Identity not maintained |
| GT identities / predicted track IDs | 22 / 771 | About 35 IDs per player |
| Median track duration | 1.2 s (99.6 % < 15 s) | Tracks are fragments |
| Best single track's share of a player's time | median 3.1 % (max 9.2 %) | No player-level KPIs |
| Any track's share of a player's time | median 20.5 % | Most time unrepresented |
| Position error, matched (median / mean / p90) | 1.53 / 1.94 / 3.75 m | Metre-level; worse far away |
| Held-out landmark error (mean / max) | 3.57 / 10.27 m | A fit residual of 0 is not accuracy |
| Average-speed MAE (matched segments) | 0.71 m/s (bias +0.36) | Short segments only |
| Peak-speed MAE (matched segments ≥ 1 s) | 0.62 m/s (bias +0.49) | Short segments only |
| Distance error (matched segments) | +17 % (provider speed) / +1 % (rounded positions) | Overestimates; reference-dependent |
| Sprint F1 | 0.0 (0 of 7 found; 1 false) | Not supported |

## Reproducibility

Run from the repository root in WSL with the project virtual environment. The
fetch needs approved access to the gated dataset, via `HF_TOKEN` or a token
file:

```bash
# 1. Reference data, streamed from the pinned release into data/external/ (git-ignored).
python scripts/evaluation/fetch_soccertrack_gt.py --last-frame 7510 \
    --token-file ~/.cache/huggingface/token --mot-clip
# 2. Validation: reads the live database and artifacts read-only; writes
#    docs/production_kpi_validation/ and storage/evaluation/production-kpi/.
python scripts/evaluation/production_kpi_validation.py \
    --live-default-detection --verify-mot-start
# 3. Unit tests for the evaluation math.
python -m pytest backend/tests/test_production_kpi.py backend/tests/test_soccertrack.py
```

Requirements:

- `--verify-mot-start` needs the raw first-half video in
  `storage/raw/soccertrack_v2/128058/` and the MOT clip (`--mot-clip`).
- The validation needs the published calibration files in
  `storage/raw/soccertrack_v2/128058/calibration/` and the match 5 production
  artifacts.

Outputs in `docs/production_kpi_validation/`:

- `production_config.json`
- `summary.json`
- `identity_coverage.csv`
- `movement_segments.csv`

Per-frame assignments are written to `storage/evaluation/production-kpi/`.

Code locations:

- **Metric definitions:** `backend/app/evaluation/production_kpi.py`.
- **SoccerTrack parsing and coordinate conventions:**
  `backend/app/evaluation/soccertrack.py`.
- **Unchanged Phase 15 code reused for IoU detection and tracking:**
  `backend/app/evaluation/detection.py` and `tracking.py`.
- **Production analytics functions reused for windows, peaks and sprints:**
  `backend/app/analytics/player.py`.

SoccerTrack v2 is © its authors, CC BY 4.0. Cite the SoccerTrack v2 paper when
publishing these results.
