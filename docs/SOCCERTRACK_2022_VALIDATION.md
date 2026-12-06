# SoccerTrack 2022 validation (five-minute window)

This is a controlled validation of the selected FOOTLYTICS configuration on the
original SoccerTrack dataset (2022). It is not SoccerTrack v2. The window is
recording 20200220_1, capture time 300–600 s, and it was fixed before any result.

Three independent references are kept apart:

| Role | Reference |
| --- | --- |
| Detection and tracking | Hand-corrected person boxes in the wide view (the view FOOTLYTICS processes) |
| Position | Drone (top-view) boxes, mapped through the official drone keypoints |
| Physical movement | 10 Hz GNSS, mapped through the official GNSS keypoints |

Nothing in the live application was changed or used. There is no database
match, no published job, and no change to any default. Raw data stays in
git-ignored folders.

- **Code:**
  - `scripts/evaluation/soccertrack2022_validation.py` runs four steps: `sync-gate`, `prepare-video`, `run` and `evaluate`.
  - `backend/app/evaluation/soccertrack2022.py` holds the readers, timing and GNSS math.
  - `backend/tests/test_soccertrack2022.py` holds the tests.
- **Results:** `docs/soccertrack_2022_validation/`.

## 1. Dataset and download

**Source.**
- Kaggle `atomscott/soccertrack`, version 6, LGPL-3.0: 411 files, 6.83 GB.
- Files were downloaded one at a time with `kaggle datasets download -f <path>`. The archive was never downloaded.

**Downloaded: 51 files, 133,390,184 bytes.**

| Files | Count |
| --- | ---: |
| `wide_view/videos/F_20200220_1_0300_0330.mp4` … `_0690_0720.mp4` | 14 |
| Matching `wide_view/annotations/*.csv` | 14 |
| `top_view/annotations/D_20220220_1_0300_0330.csv` … `_0570_0600.csv` | 10 |
| `GNSS/G_20200220_1_0300_0330.csv` … `_0570_0600.csv` | 10 |
| `fisheye_keypoints.json`, `drone_keypoints.json`, `gnss_keypoints.json` | 3 |

**Used: 47 files, 116,038,935 bytes.**
- The wide clips 0300_0330 and 0330_0360, with their annotations, cover capture 250–300 s.
- They were fetched under the initial 25 fps label assumption, before the timing defect (section 3) was measured, and are not used.
- `dataset_manifest.json` lists every file with its size, SHA-256, capture span and use.

**Prefixes.** `F_20200220_1` (wide view), `D_20220220_1` (drone) and `G_20200220_1`
(GNSS) are one session:
- After the timing correction, the 22 identities and formations agree.
- 22 of 22 identities match in every consistent clip (`sync_gate.json`).

## 2. Data integrity

| Source | Check | Result |
| --- | --- | --- |
| Wide-view videos | 12 clips used | H.264, 6500×1000, tagged 25 fps, exactly 750 frames each (ffprobe frame count). All 9,000 frames decode in order (section 4). |
| Wide-view annotations | Player box completeness | 197,948 of 198,000 player boxes present (99.97 %). The ball is excluded. |
| Drone annotations | Box completeness | 197,995 of 198,066 (99.96 %). Clip 0570_0600 has 903 frames, and its identity labels are inconsistent (below). |
| GNSS | Rows and timestamps | 22 units, 13:45:18.1–13:50:18.0. 3,053 rows over 3,000 grid ticks: 61 duplicate timestamps and 8 single missing samples. No longer gaps, no implausible jumps. |
| Keypoints | Count and extent | 65 per source. Pitch extent exactly 0–105 × 0–68 m for all three. |

Three defects in the release were **measured from reference data only**,
before FOOTLYTICS ran:

1. **Wide-view timing.**
   - The clips are 750-frame pieces cut and tagged as 25 fps, but the footage is the camera's 30 fps (paper, Table 2: Z CAM E2-F8 at 30 fps).
   - Under the 25 fps assumption, wide-view vs drone positions were about 25 m apart at every offset tried, and the best offset drifted at 0.835 s/s ≈ 25/30.
   - The clip labelled L starts at capture frame 25·L, so capture 300–600 s is wide-view labels 0360–0720.
2. **GNSS identity labels.** GNSS player *p* is wide-view/drone player
   (*p* + 2) mod 11 of the same team.
   - Gate clip: 22 of 22 identities are nearest their own drone track.
   - Every other clip: 19–22 of 22 (section 3).
3. **Drone clip 0570_0600.** Its labels do not match the other nine clips:
   - only 9 of 22 identities nearest their own wide-view track;
   - team 0 players 0 and 10 are swapped and team 1 is scrambled;
   - the formation still matches (Hungarian assignment 1.8 m).

   It is excluded from every drone-based measure, so the drone reference
   covers 270 s.

## 3. Synchronization

**Time model.**

| Source | Time |
| --- | --- |
| Wide view | capture time = (label × 25 + frame − 1) / 30. Processing-video frame *k* is 300 + *k*/30 s. |
| Drone | label time = label + (frame − 1) / 30 |
| GNSS | clock − 13:45:18.000 + 300 s |

Offsets were measured by **velocity alignment**:
- The method compares 1 s displacement vectors of the same identity moving faster than 1 m/s.
- It is therefore insensitive to the constant position bias of GNSS.
- It uses 29 s windows inside each consistent drone clip, on reference data only.

| Mapping | Per-window offsets (300→569 s) | Model | Residual |
| --- | --- | --- | --- |
| Wide → drone | +0.42, +0.48, +0.51, +0.54, +0.56, +0.53, +0.55, +0.62, +0.63 s | +0.440 s at 300 s, drift +0.724 ms/s | SD 0.022 s |
| GNSS → drone | −1.03, −1.02, −1.02, −1.02, −1.01, −1.05, −1.06, −1.05, −1.03 s | −1.032 s constant | SD 0.015 s |

Closure check: wide → GNSS direct is 1.474 s against 1.447 s predicted by the
model, a 0.027 s difference. The slow wide-view drift is consistent with
29.97 fps footage, but that remains a hypothesis; the fitted model is what is
used.

**One-clip gate** (wide 0360_0390 = capture 300–325 s; drone and GNSS
0300_0330).
- The first gate, run under the 25 fps assumption and without the GNSS relabelling, failed. That failure led to the diagnosis in section 2.
- The corrected gate's nine pass criteria (`GATE` in the script) were written before it ran, and all passed:

| Instant | Video frame (0-based) | Wide annotation frame | Capture s | Drone frame (clip 0300) | GNSS clock (nearest sample) | Wide–drone median (22 players) | GNSS–drone median |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| Start | 0 | 1 | 300.000 | 14 | 13:45:19.447 (19.400) | 0.89 m | 2.60 m |
| Middle | 374 | 375 | 312.467 | 388 | 13:45:31.914 (31.900) | 1.12 m | 2.40 m |
| End | 749 | 750 | 324.967 | 763 | 13:45:44.414 (44.400) | 1.24 m | 2.37 m |

- **Offsets on the clip.**

  | Mapping | Whole clip | First half | Second half | Median distance at offset | At zero |
  | --- | ---: | ---: | ---: | ---: | ---: |
  | Wide → drone | +0.419 s | +0.387 s | +0.567 s | 1.08 m | 1.44 m |
  | GNSS → drone | −1.028 s | −1.024 s | −1.126 s | 2.26 m | 3.47 m |

- **Identities.**
  - Wide vs drone: 22 of 22 nearest are the same identity, median margin 7.1 m.
  - GNSS vs drone: 22 of 22, margin 5.5 m.
- **Video vs annotations.**
  - Production detections on the START, MIDDLE and END frames matched the most ground-truth boxes at shifts of +1, −1 and −1 frames.
  - At ±10–15 frames the matches fall to 1–8.
  - The frame alignment is within ±1 frame.
- **Orientation.**

  | Pair | Direction cosine (1 s) | x correlation | y correlation | Median distance | If mirrored |
  | --- | ---: | ---: | ---: | ---: | ---: |
  | Wide vs drone | 0.991–0.999 | 0.998–0.999 | 0.977–0.997 | 0.53–1.66 m | ≥ 6.3 m |
  | GNSS vs drone | 0.986–0.999 | — | — | — | — |

- **Over 270 s with the model.**
  - Wide-view ground-truth feet vs drone: median 1.19 m (p90 2.59 m).
  - GNSS vs drone: median 2.27 m.

**Per-clip identity consistency.**
- Drone vs wide view: 22 of 22 in clips 0300–0540, 9 of 22 in 0570_0600 (excluded).
- GNSS was checked against the drone in clips 0300–0540, using the gate's rule: 20–22 of 22.
  - The misses involve units 0/8 and 1/7, which are biased by 7–12 m (section 12), and once unit 1/2.
- In clip 0570_0600 GNSS was checked against the wide view: 19 of 22.
  - This equals the lowest drone-verified clip, which also scored 19 against the wide view.
  - This last-clip rule was set after the per-clip counts were seen, but before any FOOTLYTICS output existed.
  - The misses are two marking opponents (own track 3.1–4.1 m away, opponent 2.8 m) and unit 0/8, so all GNSS clips are kept.

## 4. Processing video

| Item | Value |
| --- | --- |
| Inputs | 12 clips (labels 0360–0690), 6500×1000, 9,000 frames |
| Output | 2560×394, H.264 CRF 18, 30 fps, 9,000 frames, 300.0 s |
| Retiming | The 25 fps tags were ignored and frames retimed to 30 fps (ffmpeg `-r 30` input, `setpts=N/(30*TB)`, `-fps_mode passthrough`) |
| Frame changes | No crop, no frame dropped, duplicated or interpolated |
| Scaling | `scale_x` = 2560/6500 = 0.393846; `scale_y` = 394/1000 = 0.394 (height rounded to even). Ground-truth boxes and wide-view keypoints were scaled identically. Metric drone and GNSS coordinates were not resized. |
| Order check | 26 frames, including both sides of every clip boundary. Each output frame is closest (MSE) to the scaled source frame of the same index, not its neighbours. Passed, and all 9,000 frames decoded. |
| Detection | Processes 4,500 frames (stride 2) |

## 5. Calibration

**Lens.**
- The Kaggle release contains the authors' already-rectified wide-view panorama. Their checkerboard fisheye calibration (OpenCV, 200–300 frames) was applied before release.
- No intrinsics or distortion files are published, so no lens model is applied or fitted.
- Residual non-planarity shows up in the keypoint residuals below.

**Pitch.** 105 × 68 m. The paper normalises pitch coordinates to 0–68 × 0–105 m,
and all three keypoint files span exactly 0–105 × 0–68.

**Method.**
- **Wide view:** the production `compute_homography` (RANSAC, 0.5 m inlier threshold), applied to the 65 official `fisheye_keypoints.json` points scaled to the processing video. The pitch ROI comes from the four official corner keypoints.
- **Drone and GNSS references:** least-squares homographies over all 65 official keypoints each. GNSS is fitted in local equirectangular metres.

**Fit residual** (on the keypoints used to fit; not accuracy):

| Calibration | Fit residual | Leave-one-out |
| --- | --- | --- |
| Wide view | mean 0.68 m, median 0.51, RMSE 0.93, p90 1.39, max 3.73 m (32 of 65 within 0.5 m) | mean 0.74 m, median 0.59, p90 1.67, max 2.34 m |
| Drone | mean 0.16 m (median 0.10; one keypoint 3.5 m) | — |
| GNSS | mean 0.10 m | — |

**Independent position consistency** (wide-view ground-truth feet through the
FOOTLYTICS calibration vs drone positions):
- Median 1.19 m over all players and 270 s.
- Median 0.90 m on the observations FOOTLYTICS matched.

This is the floor that FOOTLYTICS positions cannot beat.

## 6. FOOTLYTICS run (offline, isolated)

**Configuration.** The selected configuration from
`docs/PRODUCTION_KPI_EXPERIMENTS.md`, not tuned here:
- `yolo11n.pt` (the live weights, SHA-256 recorded), CPU.
- 2560 px, stride 2.
- Reported detections at confidence 0.25, candidates at 0.10.
- Pitch ROI on.
- ByteTrack:
  - high/new-track threshold 0.25, low 0.10;
  - match 0.90;
  - buffer 30 frames (15 updates, 1.0 s);
  - fused scores.
- Production trajectory cleaning and track analytics:
  - 0.2 s windows and 1 s sustained peak;
  - sprints at 7 m/s or faster for at least 1 s;
  - 12 m/s plausibility, 2 s maximum gap, 3-point smoothing capped at 0.5 m.

**Pipeline and storage.**
- The production functions and artifact writers run: detection → ByteTrack → mapping → cleaning → analytics.
- Storage is `storage/evaluation/soccertrack-2022/`.
- Team classification was not run.

## 7. Evaluation rules (fixed before any FOOTLYTICS output existed)

- **Detection and tracking.**
  - IoU 0.5, one-to-one (the Phase 15 rule), on all 4,500 processed frames.
  - AP50 (all-points, IoU 0.5) uses only the reported boxes, at confidence 0.25 or above: 54,898 of the 78,271 stored predictions. The 23,373 ByteTrack-only candidates between 0.10 and 0.25 are excluded (`detection_metrics.json`). An earlier version of this line said every stored box from 0.10; the committed AP50 was always computed on reported boxes.
- **Box-height bins** (processing pixels):
  - small < 12 px, medium 12–24 px, large ≥ 24 px;
  - ground-truth height p5 / median / p95 is 8.8 / 15.4 / 33.5 px.
- **Regions.** Thirds of the pitch width from the camera-side touchline (y = 68 m), using ground-truth feet through the official calibration.
- **Identity breaks** (a player matched to a different track than at its previous matched frame).
  - A "usable detection" is a stored box at or above `TRACK_LOW_THRESH` (0.10) with IoU 0.5 or more to the player.
  - Tracker memory is 15 updates (1.0 s).
  - Precedence is E > D > F > A > C > B.

  | Code | Rule |
  | --- | --- |
  | E | The new track's last match within the memory was another player within 3 m |
  | D | The new track already existed (handover to another existing Track ID) |
  | F | The player was not annotated during the gap |
  | A | New track; detection absent longer than the memory |
  | C | New track; shorter detection gap |
  | B | New track although usable detections were continuous |

- **GNSS preprocessing** (Phase Y).
  - Coordinate conversion as in section 5.
  - A 0.1 s grid: duplicates averaged, a single missing sample interpolated, longer gaps left open.
  - Steps above 12 m/s (the production limit) removed.
  - Centred 5-sample (0.5 s) moving average.
  - Both raw and processed GNSS are kept in the analysis.
- **GNSS as a movement reference.** A unit qualifies only if, against the drone, its median position error is at most 5 m and its median 1 s displacement error is at most 1 m.
- **Movement.**
  - Production movement windows whose two endpoints match one player are joined into continuous matched segments (`matched_runs`).
  - GNSS distance is taken over the same windows.
  - Percentage errors are reported only for segments with at least 10 m of GNSS distance.
- **Sprints.**
  - The production `run_metrics` rule is applied unchanged to processed GNSS.
  - A predicted event takes the player matched on more than half of its frames.
  - Matching: same player, intervals overlapping after widening each reference event by 0.5 s, one-to-one.
  - Unassigned predicted events are false positives.
- **Exploratory labels.**

  | Metric | Labelled exploratory if |
  | --- | --- |
  | Peak | Fewer than 20 eligible segments, or GNSS−drone peak MAE ≥ 0.5 m/s |
  | Sprint | Fewer than 5 reference events, or GNSS−drone event agreement F1 < 0.8 |

- **Added after the first evaluation, as diagnostics only.** No score or category changed:
  - where each break's new track came from (same player, teammate or opponent);
  - the IoU 0.3 usable-detection sensitivity;
  - the identity votes and track coverage in `sprint_events.csv`.

## 8. Detection

| GT boxes | Predictions | TP | FP | FN | Precision | Recall | F1 | AP50 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 98,974 | 54,898 | 37,883 | 17,015 | 61,091 | 0.690 | 0.383 | 0.492 | 0.283 |

The mean IoU of matched boxes is 0.65.

| Stratum | Share of GT boxes | Recall |
| --- | ---: | ---: |
| Small (< 12 px) | 23.6 % | 0.032 |
| Medium (12–24 px) | 60.4 % | 0.438 |
| Large (≥ 24 px) | 16.0 % | 0.691 |
| Near third | 28.9 % | 0.699 |
| Middle third | 46.3 % | 0.382 |
| Far third | 24.8 % | 0.014 |

At 2560 px the median player is 15 px tall. The far third of the pitch is
practically invisible to the detector.

## 9. Tracking

| Measure | Value |
| --- | --- |
| GT identities / predicted Track IDs | 22 / 470 |
| Track observations | 54,845 |
| IDF1 / MOTA / ID switches | 0.125 / 0.222 / 581 |
| Mostly tracked / mostly lost | 0 / 7 |
| Track duration | mean 8.1 s; median 2.9; p25 0.75; p75 9.5; p90 22.7; max 83.6 s |
| Tracks under 2 / 5 / 15 s | 41.9 / 60.9 / 84.0 % |
| Fragments per player | median 23 (19–34 interquartile), 550 in total |
| Best-single-track coverage | median 7.2 % (max 25.6 %) |
| All-track coverage | median 37.8 % (max 76.2 %) |
| Detections entering tracks | 89.8 % |

Several tracks may cover one player for evaluation. No tracks were stitched.
`identity_coverage.csv` has the per-player breakdown.

## 10. Identity breaks

There are **707 breaks**, a median of 33 per player.

| Category | Count | % | Usable detections throughout the gap |
| --- | ---: | ---: | ---: |
| A Detection absent beyond tracker memory | 115 | 16.3 | 0 |
| B Detection present, association failed (new track) | 34 | 4.8 | 34 |
| C Short detection gap (new track) | 188 | 26.6 | 0 |
| D Handover to another existing Track ID | 272 | 38.5 | 159 |
| E Identity swap with a nearby player | 97 | 13.7 | 42 |
| F Other (player not annotated in the gap) | 1 | 0.1 | 0 |

**Where the new track came from** (its most recent earlier match):

| Category | Same player's earlier track | Opponent | Teammate | Never matched |
| --- | ---: | ---: | ---: | ---: |
| D | 128 | 65 | 30 | 49 |
| E | — | 89 | 8 | — |

- In D, the 128 same-player cases are mostly between consecutive processed frames: concurrent or duplicate tracks on one player.
- Of the 213 breaks in which a track passed from one player to another, **171 (80 %) were between opponents**, whose kits differ.

**Detection presence.**
- Usable detections were present on every gap frame for 33 % of breaks; 67 % involve at least one frame without a usable detection.
- Sensitivity: counting a detection as usable from IoU 0.3 instead of 0.5 (misaligned boxes on 15 px players):
  - present throughout: 47 %;
  - A 75, C 183, B 79.
- In both cases, detector gaps (A + C) are 36–43 % of breaks.

## 11. Position vs drone (primary position score)

**Coverage.**
- Eligible: 88,844 player observations with a drone position, on processed frames in the 270 s drone period.
- Matched: 35,188 observations (39.6 %), representing 2,346 s of 5,923 s of player time.

| Error (raw mapped) | Value |
| --- | --- |
| Median / mean | 1.06 / 1.32 m |
| RMSE / p90 / max | 1.59 / 2.56 / 9.19 m |
| Signed bias x / y | −0.43 / −0.94 m |
| After production cleaning | median 1.06 m, RMSE 1.59 m |
| Floor (ground truth vs drone, same observations) | median 0.90 m |

| Region | Observations | Median error | Floor |
| --- | ---: | ---: | ---: |
| Near third | 19,443 | 0.84 m | 0.81 m |
| Middle third | 15,576 | 1.66 m | 1.17 m |
| Far third | 169 | 2.17 m | 2.20 m |

Where FOOTLYTICS sees a player, its position is within about 0.2 m of what
this calibration allows.

## 12. GNSS position quality (not a FOOTLYTICS score)

This section measures how noisy the movement reference is. It is not a
FOOTLYTICS result.

**Processed GNSS vs drone** (88,844 matched player-times):

| Median | Mean | RMSE | p90 |
| ---: | ---: | ---: | ---: |
| 2.27 m | 3.25 m | 4.36 m | 6.92 m |

- **Effect of preprocessing.** Unsmoothed GNSS gives the same figures (median 2.27 m). Smoothing moves positions by 0.02–0.05 m RMS.
- **Bias and noise.** Errors are mostly constant per-unit bias: bias-corrected RMSE is 0.67–1.1 m for most units. The 1 s displacement error is a median 0.14–0.91 m per unit.
- **Unusable units.** Four units fail the reference rule:

  | Player | Median position error vs drone |
  | --- | ---: |
  | 0/6 | 6.0 m |
  | 0/8 | 12.0 m |
  | 0/9 | 6.5 m |
  | 1/7 | 6.8 m |

  Their displacement error is acceptable (0.34–0.50 m). Even so, they are not
  used as movement references, and 18 players remain.

`gnss_quality.csv` has per-unit counts and errors.

## 13. Distance and average speed vs GNSS

These are values over **matched observed segments**, not full-match player
distances.

- 1,005 segments: 1,548 s, 17 players, 28.7 % of the eligible players' time.
- Segments average 1.5 s, so percentage errors come from the 45 segments with at least 10 m of GNSS distance.

| Distance | Value |
| --- | --- |
| FOOTLYTICS / GNSS | 3,576 m / 2,740 m: pooled +30.5 % |
| Percentage error, segments ≥ 10 m (45) | median +20.0 %, mean +20.0 % |
| Absolute error per segment | median 0.54 m, mean 0.98 m; bias +0.83 m |
| Segments ≥ 5 s (61, 536 s) | pooled +33.6 % |

| Average speed (same 1,005 segments) | Value |
| --- | --- |
| MAE / median AE / RMSE / bias | 0.90 / 0.63 / 1.25 / +0.58 m/s |
| Segments ≥ 5 s (61) | MAE 0.45, bias +0.44 m/s |

**Reference uncertainty (GNSS vs drone)**, on the 918 of these segments that
lie inside the drone period:

| Measure | GNSS vs drone | FOOTLYTICS vs drone |
| --- | --- | --- |
| Distance | −5.5 % | +24.7 % |
| Average speed | MAE 0.32 m/s, bias −0.11 | — |

The FOOTLYTICS overestimate is therefore far larger than the reference noise.

## 14. Sustained 1-second peak

- **Eligibility.** 419 matched segments of at least 1 s: 1,299 s, 17 players.
- **Error.** MAE 0.83 m/s; median AE 0.73; RMSE 1.01; bias +0.74 m/s.
- **Reference.** The GNSS−drone peak MAE is 0.28 m/s on 386 segments, below the 0.5 m/s bar.

Result: **reliable, not exploratory**. FOOTLYTICS overstates sustained peaks by
about 0.7 m/s.

## 15. Sprints

| Reference (GNSS) | Predicted (scored) | TP | FP | FN | Precision | Recall | F1 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 2 | 0 | 2 | 4 | 0 | 0 | 0 |

- **Predicted events.** FOOTLYTICS produced four.
  - Two were on players whose GNSS units are unusable (0/6, 0/9), so they cannot be judged.
  - The other two could not be assigned to one player.
- **Reference sprints not seen.** Three of the four were never covered by any track (0 %).
- **The fourth reference sprint.**
  - Player 1/5 at 421.5 s was 68 % covered by track 1783.
  - That track fired a 7.47 m/s sprint 0.9 s earlier.
  - Its frames matched 1/5 on only 10 of 23 frames, so the fixed rule leaves it unassigned.
- **Within matched segments:** 0 reference and 0 predicted events.
- **Reference uncertainty.**
  - 3 of the 4 reference events peak below 7.5 m/s, and 6 reference runs peak in 6.5–7.0 m/s.
  - The same rule on drone positions finds 6 events where GNSS finds 3 (agreement F1 0.67).

Result: **SPRINT VALIDATION EXPLORATORY.**

## 16. Player KPI eligibility

`player_kpi_eligibility.csv` lists each player. The thresholds were fixed
before the results.

| KPI | Rule | Players (of 22) |
| --- | --- | ---: |
| Position | ≥ 100 matched drone samples | 21 |
| Distance over matched segments | GNSS usable and ≥ 30 s of matched segments | 14 |
| Average speed | Same as distance | 14 |
| 1 s peak | GNSS usable and ≥ 3 matched segments of ≥ 1 s | 17 |
| Sprint comparison | GNSS usable and ≥ 1 s segments covering ≥ 50 % of the window | 2 |
| Full five-minute KPI | Best single track ≥ 80 % of the player's time | 0 |

The best single track of any player covers at most 25.6 % of the window.

## 17. Comparison with the SoccerTrack v2 held-out window

The SoccerTrack v2 values come from `docs/PRODUCTION_KPI_EXPERIMENTS.md`,
section 6. They are unchanged.

| Metric | SoccerTrack v2 held-out | SoccerTrack 2022 | Interpretation |
| --- | ---: | ---: | --- |
| Detection precision | 0.846 (curated 177 s) | 0.690 (300 s) | Smaller players (median 15 px) make IoU 0.5 stricter; FP includes poorly localised boxes |
| Detection recall | 0.388 | 0.383 | The same ceiling on a different camera |
| Detection F1 | 0.532 | 0.492 | Similar |
| AP50 | 0.349 | 0.283 | Similar |
| IDF1 | 0.160 curated; 0.124 five minutes | 0.125 (IoU, 300 s) | Generalises |
| MOTA | 0.283 curated; 0.305 five minutes | 0.222 | Similar |
| ID switches (five minutes) | 584 | 581 | Similar |
| Fragments per player | 29.5 | 23 | Similar |
| Median track duration | 2.8 s | 2.9 s | Generalises |
| Best-track coverage | 6.5 % | 7.2 % | Generalises |
| All-track coverage | 35.6 % | 37.8 % | Generalises |
| Detections entering tracks | 83.3 % | 89.8 % | Generalises |
| Position median error | 1.93 m | 1.06 m | The drone is a cleaner reference (floor 0.90 m) |
| Position RMSE | 3.08 m | 1.59 m | As above |
| Distance error | +29.2 % (provider speed) | +30.5 % vs GNSS; +24.7 % vs drone | The overestimate is confirmed independently |
| Average-speed MAE | 1.02 m/s | 0.90 m/s | Similar; bias positive in both |
| 1 s peak MAE | 0.89 m/s | 0.83 m/s | Similar; bias about +0.7 m/s in both |
| Sprint F1 | 0 (0 of 6; 5 false) | 0 (0 of 4; 2 false; exploratory) | No sprint claim possible |

**Reference quality.**

| Aspect | SoccerTrack v2 | SoccerTrack 2022 |
| --- | --- | --- |
| Box ground truth | 177 s of curated MOT boxes; game-state boxes are not person extents (foot-point protocol) | Hand-corrected person boxes for all 300 s and all 22 players |
| Position reference | Game-state positions, rounded | Drone top view, an independent view with 0.06 m keypoint error (paper) and a measured 0.90 m calibration floor |
| Movement reference | Provider speed | 10 Hz GNSS, also independent, with measured uncertainty |
| Defects | — | Three release defects that had to be measured and corrected |

**Did the new dataset make KPI validation cleaner and more defensible?**
- **Yes** for detection, tracking, position, distance, average speed and the 1 s peak:
  - full-frame person boxes;
  - an independent position reference with a measured floor;
  - a movement reference with quantified noise (GNSS vs drone: −5.5 % distance, 0.28 m/s peak MAE).
- **No** for sprints: only four reference events, and GNSS and drone disagree on them.
- The SoccerTrack v2 conclusions hold:
  - fragmentation;
  - a distance overestimate of +25–30 %;
  - a peak overestimate of about +0.7 m/s.

## 18. ReID decision (not implemented)

1. **Is tracking identity still the dominant limitation?** For player-level KPIs, yes in effect:
   - 23 fragments per player, best track 7.2 %, no player above 25.6 %.
   - But detection is the larger ceiling. Recall is 0.383; small players 3 %; the far third 1.4 %.
   - All-track coverage, the most that any association could achieve, is a median 38 %.
2. **Are detections present during enough identity failures to justify ReID?** Partly:
   - Usable detections were continuous in 33 % of breaks (47 % with the IoU 0.3 sensitivity) and in 54 % of the handovers and swaps (D + E).
   - 80 % of player-to-player transfers were between opponents, so appearance cues have a clear target.
   - The 128 same-player flips (concurrent tracks) would not be fixed by ReID.
3. **Should the next experiment be ONE appearance/ReID tracker?** Not next:
   - 53–67 % of breaks involve frames where the detector found nothing usable on the player, depending on the IoU criterion.
   - ReID cannot raise coverage above what is detected.
   - At 15 px, appearance features are little more than kit colour.
4. **Detector improvement should come first.** Small and far players are the target. When the ReID experiment follows, it should:
   - be one appearance/ReID tracker against the current tuned ByteTrack;
   - use this same window and the same detections;
   - use the same evaluation code.

This revises the priority, not the substance, of the SoccerTrack v2
recommendation (B: evaluate appearance/ReID). The per-frame person boxes here
show directly that most breaks involve detector gaps.

## 19. What FOOTLYTICS can defensibly claim

- Where a player is detected and tracked, the mapped position is accurate:
  - median 1.06 m from an independent drone reference, against a 0.90 m calibration and annotation floor;
  - 0.84 m on the near third;
  - 1.66 m on the middle third.
- Measured detection recall where players are near the camera or large: 0.70 on the near third and 0.69 for boxes of 24 px or more. Overall recall is 0.38.
- Track-level movement over continuous matched segments, with stated biases:
  - distance is overestimated by about 25–30 %;
  - average speed by about 0.4–0.6 m/s;
  - the sustained 1 s peak by about 0.7 m/s;
  - the same biases appear against GNSS and against drone positions, and on two datasets.
- The synchronization, identity mapping and calibration checks of this evaluation are reproducible and documented, including three dataset defects.

## 20. What FOOTLYTICS still cannot claim

- Any per-player full-match or full-window KPI (distance, speed, peak, sprints): no player has a track covering more than 25.6 % of the window, and 0 of 22 players qualify.
- Sprint detection: F1 0, with the validation exploratory.
- Detection or tracking of far-side players: far-third recall 1.4 %; 7 players are mostly lost.
- Unbiased distance or speed: the biases above are systematic.
- Persistent identities: IDF1 0.125 and 470 track IDs for 22 players.
- Generalisation beyond two fixed panoramic cameras on two university matches.

## 21. Runtime

The runs used WSL2 on 16 logical CPUs, CPU only, with keep-awake on. No
sleep, standby or resume event occurred during the runs. The only power event,
ID 105 (power source), came after the run had finished.

| Stage | Wall | CPU | Peak memory |
| --- | ---: | ---: | ---: |
| Sync gate (incl. model load and 3 detections) | 61 s | 87 s | 1.14 GB |
| Video preparation (encode 41 s + order check) | 184 s | 884 s | 0.91 GB |
| Detection (4,500 frames, 0.196 s each) | 883 s | 7,021 s | — |
| Tracking | 7.8 s | 6.9 s | — |
| Mapping | 1.6 s | 1.0 s | — |
| Trajectory cleaning | 4.8 s | 3.3 s | — |
| Analytics | 1.4 s | 0.9 s | — |
| FOOTLYTICS run total (3.0× real time) | 899 s | 7,040 s | 0.70 GB |
| Evaluation | 16 s | 19 s | 0.51 GB |
| **Total** | **1,160 s** | | |

## 22. Files

| Location | Contents |
| --- | --- |
| `docs/soccertrack_2022_validation/` | `dataset_manifest.json`, `processing_config.json`, `sync_gate.json`, `summary.json`, `detection_metrics.json`, `identity_coverage.csv`, `position_errors.csv`, `gnss_quality.csv`, `movement_segments.csv`, `sprint_events.csv`, `player_kpi_eligibility.csv` |
| `data/external/soccertrack_2022/` (ignored) | Raw downloads and `download_manifest.json` |
| `storage/evaluation/soccertrack-2022/` (ignored) | Processing video, run artifacts and `run.json` |

Reproduce, from the repository root, with the FOOTLYTICS WSL environment:

```bash
python scripts/evaluation/soccertrack2022_validation.py sync-gate
python scripts/evaluation/soccertrack2022_validation.py prepare-video
python scripts/evaluation/soccertrack2022_validation.py run
python scripts/evaluation/soccertrack2022_validation.py evaluate
```

## 23. Limitations

- **One window, one recording and one camera.** Small sample sizes:
  - 4 reference sprints;
  - 45 segments with at least 10 m.
- **Strict IoU 0.5 on small boxes.** It understates detection of tiny players, and some false positives are localisation misses.
- **Reference coverage.**
  - The drone reference covers 270 of 300 s.
  - Four GNSS units are biased and unused.
  - GNSS has its own noise, which is quantified above.
- **Fitted timing model.** The wide-view drift and the GNSS offset are fitted from reference data. The cause of the 25 fps tags, and whether the footage is exactly 30 or 29.97 fps, are not established.
- **Not evaluated.** Team classification and the PDF report.
