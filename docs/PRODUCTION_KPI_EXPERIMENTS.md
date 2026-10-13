# Production KPI Experiments

Controlled follow-up experiments to [PRODUCTION_KPI_VALIDATION.md](PRODUCTION_KPI_VALIDATION.md).
That report scores the saved production run (the **baseline**) and is
unchanged. This report keeps four kinds of result apart:

1. **Baseline**: the saved production run (2560 px, stride 5, production
   ByteTrack), scored once in the original report.
2. **Controlled experiments**: one changed setting at a time, on the same five
   minutes (match 128058, first half, 00:00–05:00), the same ground truth and
   the same protocol.
3. **Chosen configuration**: selected from the controlled experiments only.
4. **Final validation**: the chosen configuration run **once** on held-out
   footage (05:00–10:00 of the same half) that no experiment used.

No production code, default, migration or live data was changed. The live API
and worker were not restarted. Every run used the production stage functions
offline.

## 1. Method

**Runner.** `scripts/evaluation/production_pipeline_experiment.py` runs the
production stages offline, in this order:

- `detect_video`, `track_detections` and `map_tracking`;
- the production artifact writers;
- a copy of the live settings in which only the named settings differ.

Inputs and outputs:

- The live database is read only, for the match video and calibration 3.
- Artifacts go to git-ignored `storage/evaluation/production-kpi/experiments/<name>/`.
- The weights are the live `yolo11n.pt`, loaded by path (SHA-256 `0ebbc80d…44ee1`).

**Tracker-only runs.** A tracker-only run reuses another run's detection CSV,
checked by hash, and may change only tracker settings. Re-tracking the 2560 px
stride 1 detections with no change reproduced that run's track and coordinate
files byte for byte. This confirms that ByteTrack is deterministic and that the
reuse path is faithful.

**Held constant** unless a row says otherwise:

- Footage: the 4096×734 rectified example (SHA-256 `06dcd55d…0f9d`), frames
  0–7,499.
- Detection:
  - `YOLO_CONFIDENCE` 0.25, candidate boxes at 0.1;
  - pitch ROI on, CPU.
- ByteTrack:
  - high/new-track threshold 0.25, low threshold 0.1;
  - `TRACK_MATCH_THRESH` 0.8, `fuse_score` on;
  - `TRACK_BUFFER` 30 frames. Production converts this to `30 // stride`
    updates, so the lost-track memory is 1.2 s at every stride.
- Calibration 3 and its homography, trajectory cleaning, KPI definitions and
  the evaluation protocol.

**Scoring.** `scripts/evaluation/production_kpi_validation.py` scores each
configuration twice:

- **Common grid:** every 10th frame for every configuration. That is 750
  frames over five minutes, of which 155 fall in the curated 62 s MOT overlap.
- **Native:** every frame the run itself processed.

Some measures always use every processed frame:

- track lifespans and counts;
- detection-to-track assignment;
- identity transitions and break sources;
- movement and sprint KPIs.

`scripts/evaluation/compare_kpi_experiments.py` builds the tables below. Its
CSVs are in `docs/production_kpi_validation/experiments/`.

**Runtime.** Measured on one PC: 16 logical CPUs, CPU-only PyTorch, runs one at
a time.

- Each stage records wall-clock time (monotonic), process CPU time and peak
  resident memory.
- The baseline's time comes from its worker job timestamps; CPU time and memory
  were not recorded for it.
- The 2560 px stride 1 detection run overlapped about 10 minutes of Windows
  connected standby (08:26–08:36 UTC; the full-sleep period is excluded by the
  monotonic clock). Its wall time (2,006 s) and CPU time are therefore
  inflated and are not used. Section 7 replaces them with a controlled
  benchmark.
- Later runs held a temporary keep-awake request. About 30 s of single-core
  verification work overlapped the first minute of that run, which is
  negligible against the standby.

**Decision criteria.** These were fixed before any stride result was scored.
Following the owner's interpretation rule, track-ID count is supporting
evidence only. The original "more than 5 track IDs per player" test was
replaced by fragments per player before scoring.

- *Substantial improvement* means at least two of:
  - IDF1 at least 2× the baseline;
  - median best-single-track coverage at least 2×;
  - median fragments per player at most 0.5×.
- *Still severely fragmented* means any of:
  - median best-track coverage below 25 %;
  - median track lifespan below 5 s;
  - median fragments per player above 5.

## 2. Phase B–C: frame stride

Stride is the only changed setting: 2560 px at strides 5 (baseline), 2 and 1.

| Experiment | Hypothesis | Result | Decision |
| --- | --- | --- | --- |
| 2560-s2 | Updating ByteTrack 2.5× more often reduces fragmentation of small moving players | Coverage and IDF1 up; lifespan unchanged | Partial cause |
| 2560-s1 | At the native 25 Hz, fragmentation largely disappears | Coverage up, IDF1 ×2; lifespan 1.0 s, best track 6 % | Not the dominant cause |

**Continuity on the common grid** (identical 750 frames; detection is per-frame
and therefore identical at every stride):

| Configuration | IDF1 62 s | IDF1 5 min | Best-track cov. (median) | Fragments / player | ID sw. 62 s | ID sw. 5 min | All-track cov. | MOTA 62 s | Det. P / R / F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 2560-s5 (baseline) | 0.123 | 0.050 | 3.1 % | 36.0 | 131 | 696 | 20.7 % | 0.153 | 0.898 / 0.535 / 0.670 |
| 2560-s2 | 0.182 | 0.086 | 5.7 % | 38.5 | 182 | 844 | 41.4 % | 0.355 | same |
| 2560-s1 | 0.240 | 0.094 | 6.2 % | 42.0 | 212 | 891 | 49.3 % | 0.406 | same |

**Continuity on each run's own frames (native)**:

| Configuration | Frames | IDF1 62 s | IDF1 5 min | Best-track cov. | Median lifespan | Fragments / player | Det. in tracks | ID sw. 5 min | All-track cov. | Tracks < 2 / 5 / 15 s | Track IDs (supporting) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 2560-s5 | 1,500 | 0.122 | 0.050 | 3.1 % | 1.2 s | 40.0 | 47.0 % | 764 | 20.5 % | 64 / 88 / 99.6 % | 771 |
| 2560-s2 | 3,750 | 0.185 | 0.086 | 5.6 % | 1.1 s | 47.5 | 78.9 % | 1,020 | 41.2 % | 62 / 83 / 95 % | 1,000 |
| 2560-s1 | 7,500 | 0.241 | 0.094 | 6.2 % | 1.0 s | 57.0 | 88.9 % | 1,201 | 49.1 % | 64 / 82 / 95 % | 1,105 |

**KPI consequences** (detection and positions on the common grid):

| Configuration | Players matched | Position error (median) | Movement segments | Reference time covered | Distance error | Avg-speed MAE | Peak-speed MAE | Sprints found |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 2560-s5 | 24.8 % | 1.53 m | 694 | 22.7 % | +17.2 % | 0.71 m/s | 0.62 m/s | 0 of 7 (1 false) |
| 2560-s2 | 42.8 % | 1.50 m | 1,275 | 39.8 % | +17.7 % | 0.85 m/s | 0.68 m/s | 1 of 7 (1 false) |
| 2560-s1 | 48.6 % | 1.51 m | 2,760 | 40.1 % | +17.3 % | 0.94 m/s | 0.70 m/s | 0 of 7 (1 false) |

Higher update rates double the share of player time represented by tracks.
Position error is unchanged. Speed errors rise a little, because the extra
segments are short ones.

## 3. Phase D: decision gate

### Is stride 5 the dominant cause of the fragmentation?

**No.**

What stride 5 does cause is the baseline's loss of **coverage**:

- At stride 5, 24.4 % of visible player instances were detected but in no
  track. New tracks were not confirmed when updates came only every 0.2 s.
- At stride 1 that falls to 4.4 %.
- Detection-to-track assignment rises from 47 % to 89 %, and IDF1 roughly
  doubles.

**Identity persistence** does not improve:

- the median track lives 1.0–1.2 s at every stride;
- the best single track covers at most 6.2 % of a player's visible time;
- fragments per player rise.

Against the criteria, IDF1 just misses 2× (1.95×), best-track coverage reaches
2.0× from a 3 % base, and fragments get worse. All three severity criteria
still hold at stride 1.

### Why identities break

Each identity break is a reference player matched to a different track than at
their previous matched frame. Breaks are classified on native frames as
follows:

- **A. Detector absence beyond tracker memory:** the longest run without a
  usable detection exceeded ByteTrack's memory (30 updates at stride 1, i.e.
  1.2 s).
- **B. Association failed with continuous detections:** a usable detection was
  on the player at every processed frame in between.
- **C. Short detection gap within tracker memory.**
- **D. Far-side region:** the far third of the pitch width, where players are
  smallest.
- **E. Previous track still within 20 px of the player:** close players or a
  duplicate box.

Classes are exclusive with precedence D > E > A > C > B. A usable detection is
any stored box ByteTrack can associate (≥ 0.1) whose foot lies within 20 px of
the player's foot. The strict variant counts only reported boxes (≥ 0.25).
This matters because ByteTrack re-finds a *lost* track only with boxes ≥ 0.25.

| Configuration | Breaks | A | B | C | D | E | Strict A / B / C / E (all regions) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 2560-s5 | 800 | 13.0 % | 53.0 % | 27.6 % | 4.1 % | 2.2 % | 24.2 / 39.1 / 34.4 / 2.2 % |
| 2560-s2 | 1,222 | 7.8 % | 44.4 % | 30.4 % | 7.3 % | 10.1 % | 20.4 / 32.9 / 36.6 / 10.1 % |
| 2560-s1 | 1,687 | 5.1 % | 34.6 % | 29.2 % | 8.2 % | 22.9 % | 17.0 / 26.3 / 33.4 / 23.4 % |

**Detector absence is a minority source.** Even with the strict definition it
explains 17 % of stride-1 breaks. Far-side breaks are 8 %, and 40 % of those
are absences.

Most breaks happen while the information to keep the identity existed:

- detections were continuous (B), or
- the gap was short enough for the lost track to still be in memory (C).

At stride 1, half of the B breaks happen between consecutive frames, and 56 %
of all B breaks hand the player to a track that was already live.

E breaks are mostly **close players**, not duplicate detections. Two reported
boxes on one player occur in 3.4 % of player instances, but on an *isolated*
player (no other player within 40 px) in only 0.6 %.

Under the agreed rule, identities split frequently while usable detections
remain available, so the bottleneck is association, not detection continuity.
A limited ByteTrack investigation was therefore justified before the
resolution study.

### Targeted tracker tests (no grid)

The tests target ByteTrack's first-association gate. Installed Ultralytics
8.4.170 matches tracks to boxes ≥ 0.25 only when IoU × score ≥ 1 −
`TRACK_MATCH_THRESH`, which is 0.2 with fused scores. A small player detected
at score 0.35 therefore needs IoU ≥ 0.57 to keep its track. Each test changes
one variable on cached detections.

| Experiment | Change | IDF1 62 s | IDF1 5 min | Best-track cov. | Median lifespan | Fragments / player | Det. in tracks | ID sw. 5 min | All-track cov. | Sprints (false) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 2560-s1 | production tracker | 0.241 | 0.094 | 6.2 % | 1.0 s | 57 | 88.9 % | 1,201 | 49.1 % | 0 (1) |
| 2560-s1-nofuse | `fuse_score` off (experiment-only override) | 0.311 | 0.117 | 7.8 % | 1.6 s | 57 | 97.8 % | 1,141 | 58.9 % | 0 (3) |
| 2560-s1-match09 | `TRACK_MATCH_THRESH` 0.9 | 0.323 | 0.122 | 7.8 % | 2.7 s | 43 | 93.4 % | 845 | 54.5 % | 0 (2) |
| 2560-s2 | production tracker | 0.185 | 0.086 | 5.6 % | 1.1 s | 47.5 | 78.9 % | 1,020 | 41.2 % | 1 (1) |
| 2560-s2-match09 | `TRACK_MATCH_THRESH` 0.9 | 0.324 | 0.126 | 7.2 % | 3.5 s | 31 | 87.8 % | 613 | 49.1 % | 1 (0) |

All values are native. Common-grid values agree; see `tracker_comparison_s1_s2.csv`.

Relaxing the gate helps every priority metric, at no runtime cost:

- `TRACK_MATCH_THRESH` 0.9 raises IDF1 by 34 % at stride 1 and 75 % at stride 2.
- It also lengthens the median track 2.7–3.2× and cuts ID switches by 30–40 %.
- Turning off fused scores helps less and adds false sprints.

The residual problem is still severe. The best track covers under 8 % of a
player and tracks last under 4 s. The remaining breaks are now dominated by
hand-overs to a track that already exists (74–92 % of B breaks) and by close
players (E, 22–35 %). An association that uses only box overlap and motion
cannot separate those cases.

### Recommendation: **B. Evaluate a tracker with appearance/ReID**

ByteTrack threshold tuning (A) is not sufficient. The single justified change,
`TRACK_MATCH_THRESH` 0.9, is a configuration value with measured gains, and is
carried into the chosen configuration as an interim setting. The held-out
validation tests it. ByteTrack is not replaced and no post-hoc stitching is
used. Appearance-based association is the next development step, to be
evaluated separately on these tables.

**Stride choice.** The choice depends on the tracker setting:

- With the production tracker, stride 1 is clearly better than stride 2
  (IDF1 0.24 vs 0.18).
- With `TRACK_MATCH_THRESH` 0.9, stride 2 equals stride 1 on IDF1
  (0.324 vs 0.323). It is better on lifespan (3.5 vs 2.7 s), fragments (31 vs
  43) and ID switches (613 vs 845), for half the detection cost.
- Stride 1 keeps slightly more coverage: best track 7.8 vs 7.2 %, all-track
  54.5 vs 49.1 %.

**Stride 2 with `TRACK_MATCH_THRESH` 0.9 is the configuration carried
forward.**

## 4. Phase E: inference size

Only the inference size changes: 1280, 1920 and 2560, at stride 2 with
`TRACK_MATCH_THRESH` 0.9. The goal is the lowest acceptable size for this
4096×734 panorama.

| Experiment | Hypothesis | Result | Decision |
| --- | --- | --- | --- |
| 1280-s2-match09 | Smaller inputs keep enough recall at a third of the cost | Recall collapses to 2 % | Rejected |
| 1920-s2-match09 | A middle size keeps most recall | Recall and IDF1 halve; far side lost | Rejected |
| 2560-s2-match09 | (reference) | Best on every quality metric | **Chosen** |

Detection P / R / F1 use IoU on the curated 62 s. Recall by area uses the
foot-point protocol over five minutes. Continuity is native.

| Size | Det. P / R / F1 | Foot recall | Far side | Middle | Near camera | IDF1 62 s | Best-track cov. | Median lifespan | All-track cov. | Detection time | Peak memory |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 1280 | 0.947 / 0.016 / 0.031 | 2.3 % | 0.0 % | 0.1 % | 8.4 % | 0.017 | 0.1 % | 1.5 s | 0.1 % | 286 s (0.96× real time) | 558 MB |
| 1920 | 0.896 / 0.256 / 0.398 | 23.1 % | 0.2 % | 15.2 % | 60.0 % | 0.148 | 4.4 % | 2.7 s | 20.6 % | 501 s (1.69×) | 592 MB |
| 2560 | 0.898 / 0.535 / 0.670 | 47.5 % | 6.4 % | 52.0 % | 82.8 % | 0.324 | 7.2 % | 3.5 s | 49.1 % | 798 s (2.68×) | 666 MB |

**2560 is the lowest acceptable size.**

- At 1920, recall and IDF1 halve and the far side disappears.
- At 1280 almost nothing is detected. On the full panorama the letterboxed
  input is too small for the players.
- Sizes above 2560 were outside the requested study.
- Even at 2560 the far third of the pitch has 6 % recall. The far side
  remains unsolved at every tested size.

## 5. Phase G: recommended settings

These are recommendations for review only. No default, code or `.env` file
was changed.

| Setting | Old default | Evaluated options | Recommended value | Evidence | Runtime consequence |
| --- | --- | --- | --- | --- | --- |
| `YOLO_IMAGE_SIZE` | 640 (live default; 0 % recall on this panorama). The presented run used 2560. | 640, 1280, 1920, 2560 | **2560** for full-pitch panoramas like this one | Section 4: the only size with usable recall | About 3× the cost of 1280 per frame. On 1080p broadcast footage 2560 upscales; that case was not studied here. |
| `DETECTION_FRAME_STRIDE` | 1 (live default). The presented run used 5. | 1, 2, 5 | **2** | Section 3: stride 2 plus the match threshold equals stride 1 on IDF1 for half the cost | 2.7× real time at 2560 on this CPU (about 4 h per 90 min). Stride 5 is 1.2× (about 1.8 h); stride 1 is 5.2× (about 7.8 h). See section 7. |
| `TRACK_MATCH_THRESH` | 0.8 | 0.8, 0.9; `fuse_score` off was tested as an experiment-only override | **0.9** (interim) | IDF1 +34–75 %, median track 2.7–3.2× longer, 30–40 % fewer ID switches | None (tracking takes seconds) |
| `fuse_score` (fixed in code) | on | on, off | keep on | Off helps less and adds false sprints | None |
| `TRACK_BUFFER`, high/low thresholds | 30 frames; 0.25 / 0.1 | not tuned | unchanged | Absence beyond the tracker memory causes only 5–17 % of breaks | None |
| Tracker | ByteTrack | ByteTrack only | keep; evaluate an appearance/ReID tracker next | Section 3: most remaining breaks are hand-overs between nearby tracks | To be measured |

The held-out validation (section 6) runs this configuration once:
2560 px, stride 2, `TRACK_MATCH_THRESH` 0.9.

## 6. Phase H: final held-out validation

**Footage:** 05:00–10:00 of the same first half (raw frames 7,500–14,999). No
experiment above used these frames.

- It was rendered exactly like the example (`render_soccertrack_window.py`):
  - the same fisheye model and canvas;
  - bilinear remap;
  - x264 veryfast CRF 18.
- Its ground truth was fetched from the same pinned SoccerTrack release into a
  separate folder (`data/external/soccertrack_v2/128058/heldout-15010/`). The
  baseline's inputs are untouched.
- The curated MOT boxes cover 05:00–07:57 of this window (raw 7,500–11,930).

**Runs.** The chosen configuration ran **once**, with no tuning against the
results. The old configuration (2560 px, stride 5, `TRACK_MATCH_THRESH` 0.8)
ran on the same footage as a like-for-like reference.

**Alignment checks.** All pass on the held-out window:

- provider offset 276 at 100 % agreement;
- canvas corners 0.0 px;
- game-state-to-curated foot distance smallest at shift 0 (9.18 px);
- detection recall greatest at shift 0.

No sleep or standby occurred during either run.

### Final held-out validation (chosen configuration, run once)

**Configuration:**

- `yolo11n.pt` (live weights), CPU.
- 2560 px, stride 2.
- `YOLO_CONFIDENCE` 0.25, candidate boxes at 0.10.
- Pitch ROI on (calibration 3).
- ByteTrack:
  - high/new-track threshold 0.25, low 0.10;
  - **`TRACK_MATCH_THRESH` 0.90**;
  - `TRACK_BUFFER` 30 frames (15 updates, 1.2 s);
  - fused scores.
- Production trajectory cleaning and analytics.

| Metric | Value | Basis |
| --- | --- | --- |
| Detection P / R / F1 / AP50 | 0.846 / 0.388 / 0.532 / 0.349 | IoU 0.5 on curated boxes, 177 s (444 grid frames) |
| IDF1 | 0.160 (curated 177 s); 0.124 (five minutes) | IoU; foot points |
| MOTA | 0.283 (curated); 0.305 (five minutes) | common grid (native: 0.305; 0.328) |
| ID switches | 289 (curated); 500 (five minutes) | common grid (native: 367; 584) |
| Predicted track IDs | 456 (22 reference players) | native |
| Median track duration | 2.8 s | native |
| Tracks under 2 / 5 / 15 s | 41.4 / 66.7 / 88.2 % | native |
| Best-single-track coverage | 6.5 % of a player's visible time (median player) | common grid |
| All-track coverage | 35.6 % | common grid |
| Position error, matched | median 1.93 m, mean 2.51 m, p90 5.19 m | game-state positions |
| Speed error, matched segments | average speed MAE 1.02 m/s (bias +0.55); 1 s peak MAE 0.89 m/s (bias +0.74) | provider speed |
| Distance error, matched segments | +29.2 % (provider speed); +14.6 % (rounded positions) | pooled |
| Sprints | 0 of 6 reference sprints found; 5 false (F1 0) | provider speed |
| Runtime | detection 815 s, tracking 5.6 s, mapping 0.9 s: 822 s for 300 s (2.74× real time); peak memory 675 MB | clean |

### Did the improvement generalise?

The table compares four runs:

- the original baseline and the selected configuration on the development
  window (00:00–05:00);
- the same two configurations on the unseen window (05:00–10:00).

Coverage uses the common grid; continuity counts are native.

| Metric | Development: original baseline (2560 / s5 / 0.8) | Development: selected (2560 / s2 / 0.9) | Held-out: old configuration | **Held-out: selected (final)** |
| --- | ---: | ---: | ---: | ---: |
| Detection P / R / F1 | 0.898 / 0.535 / 0.670 | same | 0.846 / 0.388 / 0.532 | same |
| AP50 | 0.509 | 0.509 | 0.349 | 0.349 |
| IDF1, curated | 0.123 | 0.321 | 0.065 | **0.160** |
| IDF1, five minutes | 0.050 | 0.126 | 0.055 | **0.124** |
| MOTA, curated | 0.153 | 0.416 | 0.122 | **0.283** |
| ID switches, curated (grid) | 131 | 118 | 309 | 289 |
| ID switches, five minutes | 764 | 613 | 570 | 584 |
| Track IDs (supporting) | 771 | 488 | 602 | 456 |
| Median track | 1.2 s | 3.5 s | 1.0 s | **2.8 s** |
| Tracks under 2 / 5 / 15 s | 64 / 89 / 99.6 % | 35 / 60 / 88 % | 70 / 89 / 99 % | 41 / 67 / 88 % |
| Fragments per player | 40 | 31 | 28.5 | 29.5 |
| Detections entering tracks | 47.0 % | 87.8 % | 42.0 % | **83.3 %** |
| Best-single-track coverage | 3.1 % | 7.1 % | 2.1 % | **6.5 %** |
| All-track coverage | 20.7 % | 49.0 % | 13.1 % | **35.6 %** |
| Position error (median) | 1.53 m | 1.52 m | 1.98 m | 1.93 m |
| Average / peak speed MAE | 0.71 / 0.62 m/s | 0.86 / 0.69 m/s | 0.92 / 0.78 m/s | 1.02 / 0.89 m/s |
| Distance error | +17.2 % | +18.4 % | +27.7 % | +29.2 % |
| Sprints found (false) | 0 of 7 (1) | 1 of 7 (0) | 0 of 6 (1) | 0 of 6 (**5**) |
| Detection time per 5 min | 361 s | 798 s | 362 s | 815 s |

**The continuity gains generalised.** Against the old configuration on the
same unseen footage:

| Measure | Held-out gain | Development gain |
| --- | ---: | ---: |
| IDF1, curated | ×2.5 | ×2.6 |
| IDF1, five minutes | ×2.3 | ×2.5 |
| MOTA | ×2.3 | ×2.7 |
| Median track | ×2.8 | ×2.9 |
| All-track coverage | ×2.7 | ×2.4 |
| Best-track coverage | ×3.1 | ×2.3 |

Detections entering tracks rose from 42 % to 83 %.

**The fragment and switch reductions did not generalise.** On the development
window, fragments fell from 40 to 31 and switches from 764 to 613. On the
held-out window they stay flat (28.5 → 29.5; 570 → 584).

**Movement KPIs did not improve and sprints got worse.**

- Speed errors are 0.1 m/s higher.
- Distance error is about the same (+29 %).
- The chosen configuration produces **5 false sprints** on unseen footage
  (old configuration: 1), and finds none of the 6 real ones.
- More frequent, more permissive association lets identity jumps pass the
  sprint rule.

Absolute levels are lower in the held-out window because detection recall is
lower there (0.388 vs 0.535). The camera is the same; the game situations
differ.

## 7. Controlled runtime benchmark

`scripts/evaluation/benchmark_detection_runtime.py` runs the production
detector with the live weights. It times 60 frames of the example clip at each
size, in rotating order over 3 rounds, and times decoding over all 7,500
frames. It ran with keep-awake on and no other load, and no standby occurred.

| Inference size | Seconds per inferred frame (median) | CPU seconds per frame | Predicted detection per 5 min, stride 1 / 2 / 5 | Clean measured detection per 5 min |
| ---: | ---: | ---: | --- | --- |
| 1280 | 0.063 | 0.50 | 492 / 258 / 117 s | 286 s (stride 2) |
| 1920 | 0.108 | 0.87 | 834 / 429 / 185 s | 501 s (stride 2) |
| 2560 | 0.205 | 1.64 | 1,562 / 793 / 331 s | 798 and 815 s (stride 2); 361 and 362 s (stride 5) |

Decoding costs 3.1 ms per frame. The predictions are within 3 % at 2560
stride 2. They are 8–14 % low at smaller costs, where per-run overheads
(model load, ROI filter, CSV writing) weigh more.

**Corrected runtime of the selected configuration (2560 px, stride 2):**

- 0.205 s per inferred frame, or 0.21 s per processed frame including
  decoding.
- Detection for 5 minutes: 793 s predicted, 798–815 s measured.
- Whole pipeline for 5 minutes: 805–822 s, 2.7× real time.
- For 90 minutes, about 18 × that: **about 4.0 h** (detection 14,300–14,700 s,
  plus 2–4 min of tracking and mapping).
- Peak memory: 666–675 MB in the clean pipeline runs. The pipeline streams
  frames, so memory should not grow with video length; a 90-minute run was not
  measured.

**Stride 1 at 2560.** This replaces the inflated 2,006 s: 1,562 s per 5 minutes
(5.2× real time), about 7.8 h per 90 minutes.

The benchmark process itself peaked at 1.29 GB. That is not a pipeline figure:
it holds 60 decoded frames and three models at once.

## 8. Limitations

- **One match, one camera.** Every experiment uses the first five minutes of
  SoccerTrack 128058. The held-out window is the same match and camera.
- **Ground truth is a reference, not survey truth.** These are the same caveats
  as the baseline report: rounded positions and game-state foot points.
  Curated boxes cover only 62 s of the development window.
- **Runtime is one PC, CPU only.** The 2560 px stride 1 run overlapped
  Windows standby, so its timing comes from the benchmark (section 7).
- **The held-out window is the same match and camera.** It tests unseen
  frames, not unseen footage of another kind. The SoccerNet broadcast test is
  reported separately in
  [SOCCERNET_NEW_MATCH_RESULTS.md](SOCCERNET_NEW_MATCH_RESULTS.md).
- **Tracker tests are targeted, not a search.** Two single-variable changes
  were tested. Other ByteTrack settings, and trackers with appearance cues,
  were not.
- **Far side unsolved.** Recall in the far third is 6 % at the best tested
  size.

## 9. Reproducibility

```bash
# Offline experiment (production stages, git-ignored artifacts).
python scripts/evaluation/production_pipeline_experiment.py --name 2560-s2 \
    --set yolo_image_size=2560 --set detection_frame_stride=2
# Tracker-only variant on cached detections.
python scripts/evaluation/production_pipeline_experiment.py --name 2560-s2-match09 \
    --detections-from 2560-s2 --set track_match_thresh=0.9
# Score on the common grid (every 10th frame) and compare.
python scripts/evaluation/production_kpi_validation.py --eval-step 10 \
    --experiment storage/evaluation/production-kpi/experiments/2560-s2-match09
python scripts/evaluation/compare_kpi_experiments.py 2560-s5 2560-s2 2560-s1 \
    --csv docs/production_kpi_validation/experiments/stride_comparison.csv
# Held-out footage and ground truth (section 6).
python scripts/evaluation/render_soccertrack_window.py --start-frame 7500 \
    --frames 7500 --output storage/evaluation/production-kpi/heldout/128058-1st-05m00s-10m00s-corrected.mp4
python scripts/evaluation/fetch_soccertrack_gt.py --last-frame 15010 \
    --token-file ~/.cache/huggingface/token \
    --output data/external/soccertrack_v2/128058/heldout-15010
# The single held-out run and its scoring.
python scripts/evaluation/production_pipeline_experiment.py \
    --name heldout-final-2560-s2-match09 --raw-start 7500 \
    --video storage/evaluation/production-kpi/heldout/128058-1st-05m00s-10m00s-corrected.mp4 \
    --set yolo_image_size=2560 --set detection_frame_stride=2 --set track_match_thresh=0.9
python scripts/evaluation/production_kpi_validation.py --eval-step 10 \
    --experiment storage/evaluation/production-kpi/experiments/heldout-final-2560-s2-match09 \
    --gt-dir data/external/soccertrack_v2/128058/heldout-15010 \
    --gsr-file gsr_128058_1st_frames_1-15010.csv \
    --output docs/production_kpi_validation/final_validation/heldout-final-2560-s2-match09
# Controlled runtime benchmark (section 7).
python scripts/evaluation/benchmark_detection_runtime.py \
    --output docs/production_kpi_validation/experiments/runtime_benchmark.json
```

The single-stream range download of the held-out game-state data was very
slow. The two whole source files were therefore fetched once with
`huggingface_hub`'s parallel client, from the same pinned revision and with
the same LFS hashes, and handed to the fetcher. The fetcher extracted the
frames and removed the raw files. Its `fetch_whole` now reuses an identical
local copy and retries timeouts.

Outputs:

- Per-configuration summaries are in
  `docs/production_kpi_validation/experiments/<name>/`, and the comparison
  CSVs beside them.
- The held-out results are in `docs/production_kpi_validation/final_validation/`.
