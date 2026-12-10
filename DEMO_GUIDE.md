# FOOTLYTICS demonstration guide

Core scope: Phases 1–15 plus Phase 18. Ball tracking and possession/pass/shot
inference (Phases 16–17) are **experimental** extras on the Analytics page's
**Ball & Events** tab; the core demonstration does not need them. Use the setup in
[README.md](README.md) first; this guide assumes migrations and an administrator
already exist. Choose and retain your own password privately.

## Before the demo

Prepare a short fixed-camera clip with visible verified pitch landmarks, or reuse
an already processed match and explain which outputs were prepared in advance.
The processed five-minute panorama is public footage whose players are unknown,
so its squad holds placeholder players (Demo A1–A4 and Demo B1–B4). Four tracks
are linked in advance (A1, A2, B1, B2); A3, A4, B3 and B4 are free to link during
the demo. Say that these names are placeholders, not identified players.
CPU processing can exceed a 5–10 minute demo, so precompute the long stages.
Keep an untouched copy of the source and back up the database plus its storage.
The Phase 18 still-frame QA clip is labelled controlled integration and must not
be presented as real player motion or a coordinate-accuracy benchmark.

In Ubuntu, check Redis:

```bash
redis-cli ping
```

If it is not running, keep this command in a separate Ubuntu terminal:

```bash
redis-server --bind 127.0.0.1 --port 6379
```

Start the backend in another Ubuntu terminal:

```bash
cd "/mnt/d/VS Projects/FYP_Footlytics"
source "$HOME/.venvs/footlytics-yolo/bin/activate"
python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000 --forwarded-allow-ips 127.0.0.1
```

Start the worker in another Ubuntu terminal, with the same root `.env`:

```bash
cd "/mnt/d/VS Projects/FYP_Footlytics"
source "$HOME/.venvs/footlytics-yolo/bin/activate"
python scripts/run_worker.py
```

Start Vite in Windows PowerShell:

```powershell
Set-Location 'D:\VS Projects\FYP_Footlytics'
# This workstation only, when Node is not on PATH:
$nodeTools = Get-ChildItem .tools/node -Directory | Select-Object -First 1
$env:Path = $nodeTools.FullName + ';' + $env:Path
Set-Location frontend
npm.cmd run dev
```

Verify `http://127.0.0.1:8000/api/health`, `/docs`, and the frontend at
`http://127.0.0.1:5173`. `http://127.0.0.1:8000/api/health/ready` should report
`"status": "ready"` with at least one worker; if it reports no worker, start the
worker before queuing jobs (the pipeline also warns about stuck jobs and offers a
cancel action). Use the existing administrator at `/login`. If one is
needed, the activated Ubuntu command is:

```bash
python scripts/create_admin.py --email admin@example.com --name "FOOTLYTICS Admin"
```

Run it from the root and choose an 8–128 character password at the secure prompts.
No password belongs in this guide, screenshots or the source repository.

For the signup flow, open `/signup` from the login page and submit an access
request with one non-admin **Requested role**. Sign in as administrator, open
**Access requests**, confirm that role, optionally assign a club, and approve it. The applicant can then sign in with their chosen password.
Pending/rejected requests cannot sign in; approval notifications are manual.

## A 5–10 minute presentation

| Time | Demonstration |
| --- | --- |
| 0–1 min | Sign in; show the Home dashboard, sidebar navigation, club scope and administrator user management. |
| 1–2 min | Show club, two teams, a Player/squad record and a match with its own pitch dimensions. Explain that named players are separate from CV track IDs. |
| 2–3 min | On Match details, walk through the **Processing pipeline** card: each stage's state comes from the current video's jobs and saved results, and the next step only appears when its inputs are current. Show video metadata, **Video Prepared ✓** and Processing History. Open **Pitch calibration**: the step guide, numbered frame/pitch landmark pairs, X/Y orientation, reprojection error and homography matrix; discuss the fixed-camera assumption. |
| 3–4 min | Open Detection & Tracking Review. Step through processed frames with the buttons, scrubber or ←/→ keys; compare YOLO confidence boxes with ByteTrack IDs and use **Full resolution** for distant players. Turn on **Step both viewers together** and **Interactive boxes**, hover a box, then follow one track and jump between its appearances. Show asynchronous job progress/history. |
| 4–5 min | Review classification mode and Team A/Team B/Unknown labels. Open Set Team Colors for real crop examples or demonstrate a manual correction. Explain that tactics/reports then require matching effective assignments; avoid editing the prepared match unless ready to recompute. |
| 5–7 min | Open Match Analytics: Overview (KPIs and result availability), Tracks (one row per CV track, not per player: coverage banner → metrics table → track details → heatmap or **Movement path**), Team Tactics (data basis, team comparison, centroid paths, time series). On Team Assignments, link a track to a squad player, then show the **Players** tab: totals cover only that player's linked tracks. Explain units, observed coverage and null/unavailable values. |
| 7–8 min | In Reports / Exports, show the current PDF summary, download it, then download player and team CSVs. Reports consume saved results and preserve historical artifacts. In the **Annotated video** panel below, download an MP4 with team colours and linked names (generate it before the demo: it decodes every frame). |
| 8–10 min | Show the separate Phase 15 SoccerNet summary and its limitations; demonstrate logout or a read-only role. |

To process a new match, follow the order: upload/preparation → calibration → YOLO
→ ByteTrack → jersey classification/manual review → coordinate mapping → trajectory
cleaning → player analytics and team tactics → dashboard/report. The UI/API will
reject missing or stale prerequisites; wait for completion before the next stage.
Team classification and coordinate mapping both depend on current tracks; physical
analytics does not require a team label. Never imply that an earlier completed
job automatically makes every later result available.

## Explain the scientific choices

YOLO detects people. ByteTrack associates saved image-coordinate detections across
frames. The bounding-box **bottom centre** estimates ground contact. Homography
maps that point to each match's pitch dimensions in metres. Cleaning flags invalid
positions and implausible continuity while retaining raw evidence. Physical
metrics use usable cleaned movement windows of at least 0.2 s, because a single
25 FPS step is mostly bounding-box jitter (per-frame measurement added 21% to
distance and doubled maximum speeds on the real clip). Peak speed is the highest
mean over a continuous 1 s span, so one jittery 0.2 s window cannot set it. On the
five-minute clip the single-window maximum reached 11.49 m/s, but the 1 s peak
reached 7.68 m/s. A track without a continuous 1 s run has no peak, and its sprint
count reads **Insufficient coverage**, not zero. Tactical metrics summarize visible assigned
team geometry. Unknown assignments and unavailable data remain explicit. Normal
reports do not contain invented match narratives or hidden ground-truth metrics.

SoccerNet was used for a separate real CV evaluation: 450 frames, 18 seconds, three
different broadcast games. Detection precision/recall/F1 were 88.64%/85.45%/87.01%,
AP50 81.40%; tracking IDF1 76.44%, MOTA 73.09%, with 58 ID switches. Automatic team
coverage was **6.12%** and **46 of 49 identities were Unknown** with the frozen
Phase 15 predictions (8.2%, 4 of 49, with current-code predictions). Classified-only
accuracy was 100% over just three identities; it is not evidence of reliable team
coverage. Full provenance and metrics are linked in README. These broadcast clips
are short and not representative of wide or panoramic footage, where results are
weaker ([README validation summary](README.md#validation-summary)):

- [SoccerTrack 2022](docs/SOCCERTRACK_2022_VALIDATION.md), five minutes of a wide
  fixed camera with drone and GNSS references: detection recall 0.383, IDF1 0.125
  (0.165 with YOLO11s), position median 1.06 m, distance overestimated by 30.5%
  against GNSS and 24.7% against the drone, sprint F1 0.
- [Production KPI validation](docs/PRODUCTION_KPI_VALIDATION.md) and
  [experiments](docs/PRODUCTION_KPI_EXPERIMENTS.md), SoccerTrack v2: IDF1 0.050
  over five minutes for the presented run; the selected 2560 px, stride 2, match
  0.9 configuration reached 0.124 on held-out footage and found 0 of 6 sprints.
- [YOLO11s against YOLO11n](docs/DETECTOR_IMPROVEMENT_EXPERIMENT.md): recall 0.383
  → 0.560 on the same SoccerTrack 2022 window, not yet confirmed on held-out data.
- [Unseen broadcast match](docs/SOCCERNET_NEW_MATCH_RESULTS.md): the pipeline ran,
  but without calibration or ground truth it validates no accuracy.
- [KPI quality report](docs/KPI_QUALITY_REPORT.md): measurement fixes, rejected
  changes and the current-code SoccerNet scores.

## State the limitations openly

- Static planar homography does not compensate for camera pan, zoom or movement.
- Coordinate accuracy was measured only on fixed panoramic footage (median 1.06 m
  from an independent drone reference on SoccerTrack 2022). A calibration
  fitting residual is not held-out metre accuracy: on the development panorama,
  unfitted pitch markings were 0.9–4.4 m off (mean 2.1 m) although the four-corner
  residual is effectively zero. Calibrate with eight or more spread markings.
- Automatic jersey classification coverage was poor on SoccerNet; explicit manual
  correction is useful but is separate from automatic evaluation.
- CPU processing is not real time. Occlusion/ID switches affect track continuity.
- The SoccerNet evaluation covers only 18 seconds from three broadcast 11v11
  games, and the panoramic validations five-minute windows from two university
  matches; none establishes broad 5v5, arbitrary user-footage or full-match
  performance.
- Ball tracking, possession, passes, turnovers and shot candidates are
  experimental. The pretrained detector misses most balls in wide panoramas (held-out
  track recall 0.204), and the event rules are unvalidated because no event ground
  truth exists. No xG is computed ([details](docs/BALL_AND_EVENTS.md)). On the
  live five-minute panorama a spare ball beside the pitch held the whole ball
  track; with off-pitch candidates dropped, a second object just inside the 2 m
  margin still held 69 % of it, and the job warned. A filter for objects lying
  still in one spot removed that object in the current result (rerun on
  2026-12-10): 93 % of the located positions are on the pitch, but the ball is
  located in only 47 % of the sampled frames, and a person carrying a white
  object along the touchline is still chosen at times. Compare the tab's "On the
  pitch" count with the mapped positions before presenting a track.
- Visible-team geometry is descriptive and does not infer tactical quality.
- Player names come only from staff links; a link names one track, and a player
  whose identity switched to another track is not followed there.

If a stage is unavailable during the demo, show its real state and explain the
missing prerequisite. Never substitute fabricated results or label fixture data
as measured football performance.

## Hardening demo notes

After `alembic upgrade head`, restart the API and worker; a stale API process can
reject the signup form's `requested_role`. Keep the existing quoted WSL repository
path and Linux virtual environment used above.

In Team Assignments, **Set Team Colors** accepts several real examples per team.
For the controlled 60-second experiment the user specified **Team A = blue;
Team B = white**. This is user-seeded color mapping, not inferred club identity.
Preview a usable torso at a current Track ID/frame, add examples to both teams,
save prototypes, then queue classification. It uses saved tracks and video crops;
no new detection job is needed. Manual overrides remain authoritative.

Explain the limits while showing heatmaps: fragment coverage is relative to the
source video, gaps add no occupancy, and stitching was not adopted. The hardening
experiment classified only 3/251 tracks with the seeded examples; with the KPI
branch's separable-vote rule the same seeds classify 29/251 (9 blue, 20 white,
all visually correct). The rest are mostly tracks too short for three votes. On
SoccerNet-GSR seeded mode labelled 21 of the 41 identities that were not used as
seeds, with 20 correct (28 of 49 with 27 correct if the 8 seed players are counted).

The development five-minute results were made stale by older duplicate preparation
jobs changing the video's update timestamp. They were preserved, not relabelled as
current. Preparation now leaves the timestamp alone when the video metadata is
unchanged, so repeating it no longer causes this. Browser QA reused the matching pre-duplication database snapshot in an
isolated copy; it did not restore/overwrite the live database. To regenerate a
current five-minute dashboard, queue team classification and coordinate mapping using the current saved tracks,
then cleaning, player analytics, team tactics and reports. Do not rerun YOLO
or tracking for this timestamp-only staleness. The frozen Phase 15 evaluation stays
separate. See [the full hardening record](docs/HARDENING.md).
