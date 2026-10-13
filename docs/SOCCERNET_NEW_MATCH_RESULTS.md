# SoccerNet New-Match Test

This report describes a **new-match application test**: the current FOOTLYTICS
configuration was run on one previously unused SoccerNet broadcast match. It is
separate from:

- the SoccerTrack v2 validation ([PRODUCTION_KPI_VALIDATION.md](PRODUCTION_KPI_VALIDATION.md));
- the controlled experiments ([PRODUCTION_KPI_EXPERIMENTS.md](PRODUCTION_KPI_EXPERIMENTS.md));
- the frozen Phase 15 evaluation.

None of those files or results was modified. No production code, default,
database row or live job was changed. The run used the production stage
functions offline, in git-ignored storage.

The footage is protected by the SoccerNet NDA (research and non-commercial use;
no redistribution of videos, clips or frames). This folder contains numbers
only. All frames and clips stay in git-ignored `data/external/` and `storage/`.

## 1. Selected match

| | |
| --- | --- |
| Dataset | `SoccerNet/SoccerNet_raw_HQ` (gated, NDA), branch `videos-HQ`, revision `462c8ed7da5784d606c6173efe93aa90cc15fea1` |
| Competition / season | Italy Serie A, 2016-2017 |
| Game | `2016-09-20 - 21-45 AC Milan 2 - 0 Lazio` |
| Downloaded files | `1_HQ.mkv` (3,048,604,594 B), `2_HQ.mkv` (2,885,556,870 B), `video.ini` (72 B) |
| Total | 5,934,161,536 B (5.93 GB), in `data/external/soccernet_raw_hq/2016-09-20_ac-milan_2-0_lazio/` (git-ignored) |

**How the match was chosen.** The choice used only repository metadata, and no
bytes of any other match were read. The branch holds 500 complete games
(two halves plus `video.ini` each, 2.19 TB). The filters were applied in this
order:

1. Complete match: all 500 games pass.
2. Quality: the 2016-17 season, which has the highest bitrate in every
   competition (259 games).
3. Integrity: both halves within their competition-season's interquartile
   size range, and within 25 % of each other (85 games).
4. Validation potential: official SoccerNet-v3 frames exist for the game
   (73 games).
5. The median total size of what remained.

`scripts/evaluation/fetch_soccernet_match.py --select` implements the rule. Run
again later, it returned the same game, revision, sizes and hashes.

**Previously unused.**

- FOOTLYTICS has never downloaded or processed a SoccerNet raw HQ game.
- Phase 15 used SoccerNet-GSR clips (SNGS-021/022/023/039/078). These carry
  only GSR game numbers.
- Frames of all three games show Swiss Super League stadiums (Lucerne, Bern,
  St. Gallen). That competition is not among the six in this repository.

## 2. Download and verification

- **Download method:**
  - `hf_hub_download` for three exact paths at the pinned revision;
  - no snapshot, clone, other game, branch or annotation;
  - the existing Hugging Face login was used, and the token was never printed
    or stored.
- **Integrity:** each file's size and SHA-256 match the Hub's LFS metadata.
- **Decoding:** the first, middle and final frames of both halves decode.
- **Details:** [soccernet_match_run/dataset_manifest.json](soccernet_match_run/dataset_manifest.json).

## 3. Video characteristics

| | 1st half (`1_HQ.mkv`) | 2nd half (`2_HQ.mkv`) |
| --- | --- | --- |
| Codec | H.264 High, yuv420p, progressive | same |
| Resolution | 1920 × 1080 | 1920 × 1080 |
| Nominal frame rate | 25 fps | 25 fps |
| Duration | 3,413.1 s | 3,095.1 s |
| Frames (counted) | 59,519 | 53,951 |
| **Measured frame rate** | **17.4 fps** (30 % of nominal frames missing) | **17.4 fps** (30 % missing) |
| Kick-off in file (`video.ini`) | 430 s | 116 s |
| Audio | Vorbis stereo (not used) | same |

The recording drops frames:

- In the pilot, 72 % of frame intervals are 40 ms, but 28 % are longer.
- The longest gaps are 240 ms, i.e. five missing frames.

FOOTLYTICS reads each frame's container timestamp, so time stays correct.
However, the tracker receives irregular updates.

## 4. Camera suitability

FOOTLYTICS was designed around **one static camera** with one pitch
calibration. This footage is a **moving broadcast camera**: a television
production with cuts, replays, close-ups and on-screen graphics.

These measurements cover the 300 s pilot. Frames are compared on their own
timestamps; the methods are in the manifest.

| Property | Measurement | Meaning |
| --- | --- | --- |
| Shot changes | 37 detected cuts (7.4 per minute); median shot 3.4 s, longest 34 s | Approximate (histogram method). Cuts break camera continuity and tracks. |
| Camera motion | Still (under 3 px/s at 640 px width) in only 28 % of 0.2 s samples; median pan 33 px/s, 90th percentile 166 px/s | The camera pans continuously to follow play. |
| Zoom | Scale changes in 60 % of samples | The image scale changes continually. |
| Pitch visible | Median pitch-colour fraction 0.75; 16 % of samples below 0.3 | Most of the time a wide shot of part of the pitch. Close-ups, crowd and replays appear for about one sixth of the time. |
| Overlays | Scoreboard and clock (top left), channel logo and "live" banner (top right) | Not people; they cover part of the image |
| Players in view | Visual check of wide shots: 11–17 people, players about 90–130 px tall | About half of the pitch is in view, not the whole pitch |

**Verdict:** the full video does **not** satisfy FOOTLYTICS' static-camera
assumption. Detection and tracking run, but metric positions need a
calibration for every camera pose. Section 5 explains why that does not exist.

## 5. Calibration

- **No usable official calibration was found for this footage.**
  - The downloaded files contain only the videos and the kick-off offsets.
  - SoccerNet publishes pitch-line annotations for individual still images
    (SoccerNet-v3 and the calibration challenge). They describe single
    frames, not the continuous video, and were not downloaded.
- **A four-point calibration is not defensible.** FOOTLYTICS fits one
  homography per video, but the camera pans, zooms and cuts. A homography from
  one frame is valid only while the camera keeps that exact pose, usually
  under a second.
- **What a person would have to supply** to obtain metric positions:
  - for every frame, or every short static shot, four or more visible pitch
    landmarks with known coordinates (penalty-box corners, centre-circle and
    halfway-line points, goal-area corners);
  - alternatively, a camera-tracking calibration model, which FOOTLYTICS does
    not have.
- **Decision:** no coordinates were invented. Coordinate mapping, trajectory
  cleaning, distance, speed, sprints, heatmaps and team tactics are therefore
  **unavailable** for this match. Detection, tracking and team colours do not
  need calibration and were run. Without calibration there is also no
  pitch-region filter, so people off the pitch (coaches, staff) can be
  detected.

## 6. Processing configuration

The settings are the evidence-based interim configuration from the SoccerTrack
experiments. They are recorded in
[soccernet_match_run/pilot-2560-s2-match09/processing_config.json](soccernet_match_run/pilot-2560-s2-match09/processing_config.json).

| Setting | Value | Source |
| --- | --- | --- |
| Model | `yolo11n.pt` (live weights, SHA-256 `0ebbc80d…44ee1`), CPU | unchanged |
| Inference size | **2560** | Phase E choice. On 1080p footage this **upscales** each frame to 2560 × 1440. |
| Frame stride | **2** (every second decoded frame) | Phase D |
| Reported / candidate confidence | 0.25 / 0.10 | unchanged |
| ByteTrack | high 0.25, low 0.10, new 0.25, **match 0.90**, buffer 30 frames (15 updates), `fuse_score` on | Phase D (match 0.9) |
| Pitch ROI | not applied (no calibration) | — |
| Team classification | production automatic mode. No user-seeded colours: a person would have to pick kit samples. | unchanged |

## 7. Runtime

**Pilot segment.** The pilot is the first 300 s of play from kick-off: 1st half
430–730 s, which the on-screen clock confirms as 00:00–05:00. It has 5,300
real frames and 2,650 processed frames.

| Stage | Time | Note |
| --- | ---: | --- |
| Detection (2,650 inferred frames at 2560) | **≈ 1,490 s (≈ 25 min)** at the clean rate of 0.56 s/frame | Measured on 20 pilot frames: 4.5 CPU s per frame, 8 threads. The pilot's recorded wall time (7,038 s) includes about an hour of Windows **connected standby** (10:29–11:25, 11:28–11:31 and 12:03–12:05 UTC), when the run was paused or throttled. That time and its CPU time are not valid measurements. |
| Tracking | 4.5 s | |
| Team classification (automatic) | 68.6 s | Decodes 1,212 frames |
| Peak memory | 1.22 GB | Higher than on the panorama (0.67 GB) because 2560 px upscales 1080p frames to 2560 × 1440 |

The same detection costs 0.14 s per frame at 1280 px. That figure is for
information only; 2560 was used as instructed.

**Whole match: estimated, not run.**

- 113,470 frames, of which 56,735 would be inferred at stride 2.
- That is about **8.8 h of detection and about 9.3 h in total** on this CPU.
- Detection and track CSVs would take about 250 MB.

It was not started, because the pilot already shows what it would produce:

- **No metric KPI:** there is no calibration.
- **Many more fragments:** the median track is 1.1 s, so the 300 s pilot
  already gave 1,371 track IDs.
- **Machine risk:** nine CPU-hours on a machine that entered standby during
  the pilot.

Running it remains possible and needs only the commands in section 17, run
once per half. The PC must stay on and awake.

## 8. Detection

| | Value |
| --- | ---: |
| Video frames (pilot) | 5,300 |
| Processed frames | 2,650 |
| Reported detections (≥ 0.25) | 28,136 |
| Candidate detections (0.10–0.25; ByteTrack's low-score boxes) | 22,843 |
| Average reported detections per processed frame | 10.6 |
| Reported box height | median 111 px (p25 72, p75 138, p90 164; up to 610 px in close-ups) |
| Inference size / stride | 2560 / 2 |

No detection accuracy ground truth is available for this run (section 14).
Counts are not accuracy. Without a pitch-region filter they include coaches,
staff and people in close-ups and replays.

## 9. Tracking

| | Value |
| --- | ---: |
| Unique track IDs | 1,371 (in 300 s) |
| Track observations | 19,714 |
| Reported detections entering a track | 66.7 % |
| Track duration: mean / median | 1.75 s / 1.12 s |
| p25 / p75 / p90 / max | 0.44 / 2.36 / 4.16 / 18.84 s |
| Tracks shorter than 2 s / 5 s / 15 s | 68.8 % / 94.4 % / 99.9 % |

The ten longest tracks are listed below. Coverage is the share of the 300 s
pilot.

| Track | Observed | Coverage | Observations |
| ---: | ---: | ---: | ---: |
| 3018 | 18.84 s | 6.3 % | 156 |
| 5035 | 14.40 s | 4.8 % | 109 |
| 5048 | 13.52 s | 4.5 % | 117 |
| 5046 | 12.28 s | 4.1 % | 110 |
| 1135 | 11.72 s | 3.9 % | 77 |
| 3055 | 11.48 s | 3.8 % | 100 |
| 4861 | 11.12 s | 3.7 % | 88 |
| 1052 | 10.88 s | 3.6 % | 88 |
| 5064 | 10.88 s | 3.6 % | 94 |
| 2357 | 10.04 s | 3.3 % | 49 |

There are no persistent ground-truth identities, so **IDF1, MOTA and ID
switches cannot be measured**. The numbers above describe continuity, not
accuracy.

## 10. Team classification

This is the production automatic mode, with no user-seeded kit colours.

| Team A | Team B | Unknown | Classified |
| ---: | ---: | ---: | ---: |
| 3 | 6 | 1,362 | **0.7 %** |

The two kits are well separated in colour (Lab cluster separation 63.8). The
tracks are too short:

- 949 tracks had too few jersey samples (median 2 samples per track; 3 are
  needed);
- 356 had inconsistent colour evidence;
- 57 had an ambiguous colour.

No labels were forced. User-seeded colours might classify more, but they need
a person to pick kit samples, which was out of scope for this unattended test.

## 11. Track-level KPIs

Track IDs are CV fragments, not footballers. Every value is a **track-level KPI
over an observed segment** in image space.

| | Value |
| --- | ---: |
| Total tracks | 1,371 |
| Tracks observed ≥ 15 s / ≥ 30 s | 1 / 0 |
| Longest track | 18.84 s (6.3 % of the pilot) |
| Median observed duration | 1.12 s |
| Useful coverage (share of observations in tracks ≥ 15 s) | 0.8 % |
| Coverage cautions (production rule) | 1,278 short fragments, 92 single observations, 1 low coverage; **none without a caution** |
| Distance, average speed, sustained 1 s peak, sprint eligibility, sprints | **unavailable**: they need pitch coordinates (section 5) |

## 12. Heatmaps and team tactics

**Heatmaps were not generated.** They are pitch-coordinate maps, and there are
no coordinates.

**Team tactics are unavailable:**

- centroid, width, depth, compactness, average spacing, bounding-box area and
  convex-hull area all need pitch coordinates;
- they also need several confidently classified players at once, and only 9
  tracks have a team.

No team-shape number was produced.

## 13. Output files

| File | Content |
| --- | --- |
| `docs/soccernet_match_run/dataset_manifest.json` | Repository, revision, files, sizes and hashes, video facts, decode checks, pilot and camera measurements, licence |
| `docs/soccernet_match_run/processing_config.json` | Every setting used, derived tracker values, weights hash, software versions |
| `docs/soccernet_match_run/pilot-2560-s2-match09/summary.json` | Detection, tracking, team and track-KPI summaries; unavailable stages and why |
| `docs/soccernet_match_run/pilot-2560-s2-match09/track_kpis.csv` | One row per track: timing, coverage and caution, box height, team. Metric columns are `n/a`. |
| `docs/soccernet_match_run/pilot-2560-s2-match09/team_classification.csv` | Team, confidence and Unknown reason per track |
| PDF report | **Not generated.** The production report is built from movement analytics, which need calibration. |

Git-ignored, never committed (the footage is under NDA):

- the downloaded match in `data/external/soccernet_raw_hq/`;
- the pilot clip, sample frames and run artifacts in
  `storage/evaluation/soccernet-match/`.

## 14. Ground truth available for this match

This section is separate from processing the match. It records what could
**validate** FOOTLYTICS on this game.

| Metric | Ground truth available? | Can validate FOOTLYTICS? |
| --- | --- | --- |
| Detection (player boxes) | Not in the downloaded files. SoccerNet-v3 annotates players on still images (action and replay frames). This game has v3 images (`Frames-v3.zip`, `frames-v3` branch). The labels (`Labels-v3.json`) are distributed separately and were **not downloaded or inspected**. | **Not in this run.** Possible later: image-level precision and recall on the annotated still frames, after aligning them to the HQ video through `video.ini`. |
| Persistent identities (MOT) | No. SoccerNet tracking/GSR identities exist for other games (Swiss Super League clips). | **No:** IDF1, MOTA and ID switches cannot be measured. |
| Calibration | Not for the video. SoccerNet calibration annotations are pitch-line points on individual still images. | No for the video. Per-image only. |
| Pitch coordinates | No | No |
| Team labels | Per the SoccerNet-v3 publication, team-side classes on still images. Not downloaded. | Partially, on still images only, in a later step |
| Speed | No | No |
| Distance | No | No |
| Sprints | No | No |

This match therefore validates **nothing** about FOOTLYTICS accuracy as run
here. It tests whether the pipeline **runs** on unseen broadcast footage, and
what it produces. Accuracy claims remain those of the SoccerTrack validation.

## 15. SoccerTrack vs the new SoccerNet match

Each column covers five minutes of video. Accuracy metrics are excluded
because only SoccerTrack has ground truth.

| Metric | SoccerTrack, same settings (2560 px, stride 2, match 0.9) | SoccerTrack presented run (2560 px, stride 5, match 0.8) | New SoccerNet match (pilot) | Interpretation |
| --- | --- | --- | --- | --- |
| Video | 4096 × 734 rectified panorama, constant 25 fps | same | 1920 × 1080 broadcast, nominal 25 fps, **measured 17.7 fps** | The broadcast recording drops frames |
| Camera | one static camera, whole pitch | same | moving broadcast camera, about half the pitch, cuts, replays, zoom, overlays | Breaks the static-camera design |
| Inference size | 2560 (downscales the frame 0.625×) | 2560 | 2560 (**upscales** 1.33×) | Same setting, opposite effect |
| Stride | 2 | 5 | 2 | |
| Detection cost per processed frame | 0.21 s (2.7× real time) | 0.24 s (1.2×) | 0.56 s (about 5× real time) | Upscaled 1080p costs 2.6× more per frame |
| Reported detections per processed frame | 11.5 | 11.5 | 10.6 | Similar counts, different content: SoccerTrack sees about half of 22 players; the broadcast shows the players in view plus staff |
| Median player box height | 29.5 px | 29.5 px | 111 px | Broadcast players are about 4× taller |
| Track IDs in 300 s | 488 | 771 | 1,371 | Supporting evidence only |
| Detections entering a track | 87.8 % | 47.0 % | 66.7 % | |
| Median track duration | 3.5 s | 1.2 s | 1.1 s | **Worse on the broadcast** |
| Longest track | 90.2 s | 27.6 s | 18.8 s | Tracks rarely outlive a camera shot (median 3.4 s) |
| Tracks shorter than 15 s | 87.7 % | 99.6 % | 99.9 % | |
| Automatic team classification | not run | 0 of 771 (user-seeded colours: 100 of 771, 13 %) | 9 of 1,371 (0.7 %) | Too few samples per short track |
| Mapped positions | 99.8 % of track rows usable | 99.8 % inside the pitch | **0 %** (no calibration) | Metric KPIs need a calibration |
| Sprint-eligible tracks | 334 (1 sprint) | 430 (1 sprint) | unavailable | |

## 16. Main findings

1. **Did FOOTLYTICS process the unseen match?**
   - The five-minute pilot from kick-off ran without errors through every
     stage that does not need calibration: detection, ByteTrack tracking and
     automatic team classification.
   - It used the production functions and produced track-level outputs.
   - The whole match was not processed: about 9.3 h on this CPU (section 7).
   - Mapping, cleaning, movement KPIs, heatmaps, tactics and the PDF report
     could not run, because no defensible calibration exists for a moving
     broadcast camera.
2. **Did tracking continuity improve or worsen?**
   - It **worsened** against SoccerTrack at the same settings: median track
     1.1 s vs 3.5 s, longest 18.8 s vs 90.2 s, 99.9 % vs 87.7 % of tracks
     under 15 s.
   - Likely causes, measured above:
     - a camera cut every ~8 s;
     - continuous panning and zooming, which moves every box between updates;
     - 30 % dropped frames, which make updates irregular (up to 0.5 s apart
       at stride 2).
   - Without identity ground truth no accuracy figure exists.
3. **Are the track KPIs usable?** No.
   - There are no distance, speed or sprint values.
   - Only one track reaches 15 s, and 0.7 % of tracks have a team.
   - The continuity statistics are diagnostics, not player performance.
4. **Does the camera style violate FOOTLYTICS' assumptions?** Yes.
   - The video has cuts, replays, close-ups, continuous camera motion and
     zoom.
   - Only part of the pitch is in view, and graphics are overlaid.
   - One calibration per video, the design FOOTLYTICS relies on, cannot hold.
5. **What is the largest remaining limitation?**
   - For broadcast footage: there is no per-frame camera calibration, so no
     metric output at all. Tracking also cannot survive cuts and camera
     motion.
   - For FOOTLYTICS in general: identity continuity. On the static SoccerTrack
     panorama the best configuration still keeps tracks for only seconds.

FOOTLYTICS should therefore be presented as a **static-camera** system. A
broadcast match is out of scope until per-frame calibration and shot-aware or
appearance-based tracking exist.

## 17. Reproducibility

Run from the repository root in WSL with the project environment. Selection
and download need `huggingface_hub` (not a project dependency; it was
installed into a separate folder for this test) and approved NDA access.

```bash
# Metadata-only selection, then the allowlisted download (git-ignored output).
python scripts/evaluation/fetch_soccernet_match.py --select
python scripts/evaluation/fetch_soccernet_match.py --download \
    "italy_serie-a/2016-2017/2016-09-20 - 21-45 AC Milan 2 - 0 Lazio" \
    --output data/external/soccernet_raw_hq/2016-09-20_ac-milan_2-0_lazio
# Verification, manifest, pilot (1st half 430-730 s) and camera measurement.
python scripts/evaluation/soccernet_match_inputs.py \
    --match-dir data/external/soccernet_raw_hq/2016-09-20_ac-milan_2-0_lazio \
    --pilot-half 1 --pilot-start 430 --pilot-seconds 300
# Production stages on the pilot (pass a half's 1_HQ.mkv / 2_HQ.mkv for the
# whole match, one run per half).
python scripts/evaluation/process_new_match.py --name pilot-2560-s2-match09 \
    --video storage/evaluation/soccernet-match/pilot.mp4 \
    --set yolo_image_size=2560 --set detection_frame_stride=2 \
    --set track_match_thresh=0.9 --output docs/soccernet_match_run
```
