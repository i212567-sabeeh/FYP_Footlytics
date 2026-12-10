# Ball tracking and match events (Phases 16–17, experimental)

Added on 2026-12-07, after the core scope (Phases 1–15 and 18). Both stages are
opt-in jobs on the Analytics page's **Ball & Events** tab. Neither changes an
existing result, and the PDF report and CSV exports do not include them.

- **Phase 16, ball tracking**, was measured against labelled balls on
  development and held-out clips (below). It works reasonably on broadcast
  close-ups and poorly on wide panoramas.
- **Phase 17, possession and events**, is a set of documented rules with **no
  validation**: no event ground truth exists for the footage used here. The
  rules are covered by unit tests on synthetic positions only. Treat every value
  as an indication, not a statistic.

## Phase 16: how the ball is tracked

Job type `ball_tracking`. Inputs: the active video and its saved pitch
calibration, the same prerequisites as player detection. A calibration change
makes the result stale.

1. **Candidates.** Frames are sampled every `BALL_FRAME_STRIDE` decoded frames.
   The pretrained COCO weights named by `YOLO_MODEL` include a "sports ball"
   class, which is run at `BALL_IMAGE_SIZE`. Frames wider than twice their height
   (panoramas) are cut into overlapping tiles as high as the frame, so the ball
   keeps its native pixels (`BALL_TILING=auto`). Candidates need confidence ≥
   `BALL_CONFIDENCE`.
2. **Pitch filter.** Each candidate's ground point (the bottom of its box) is
   mapped through the calibration. Candidates more than
   `BALL_PITCH_MARGIN_METRES` outside the touch or goal lines, or beyond the
   calibration's horizon, are dropped, so a spare ball lying beyond the margin
   cannot be chosen; one nearer the lines can, unless step 3 drops it. A ball
   out of play beyond the margin is not tracked either. The summary records the
   margin and the number of candidates dropped (`pitch_margin_metres`,
   `off_pitch_candidates`).
3. **Stationary filter.** The camera is fixed, as calibration requires, so an
   object lying still stays on the same pixels while the match ball moves.
   Candidate positions are grouped on a grid of `BALL_STATIONARY_RADIUS_PX`
   cells, and a candidate's spot is its cell and the eight around it.
   Candidates less than that distance apart in x and in y always share a spot,
   and some up to twice as far apart do. A stay is a run of sampled frames with
   a candidate at the spot, in which detection may lapse for up to
   `BALL_STATIONARY_GAP_SECONDS`, as when a player walks past. The candidates
   of a stay lasting at least `BALL_STATIONARY_SECONDS`, first to last, are
   dropped; 0 turns the filter off. Only then are the `BALL_MAX_CANDIDATES`
   most confident kept for each frame, so neither filtered kind of object
   takes one of those places. The summary records the three settings, the
   number of candidates dropped (`stationary_candidates`) and the ten spots
   with the most (`stationary_spots`: median image position, first and last
   time, count).
   - The match ball rests at set pieces too. A rest shorter than a minute is
     left to the tracker. A longer one, such as a long injury stoppage, is
     dropped, while the ball is out of play.
   - The match ball passing next to a still object can lose a sample or two
     with it; the path bridges those or leaves them missing.
   - Nothing stays a minute in a shorter clip, so the filter never acts on the
     6–10 s evaluation clips.
4. **Path.** One global pass keeps at most one candidate per frame
   (`app/cv/ball_tracker.py`):
   - A chosen candidate earns its confidence.
   - Consecutive choices link when they are at most `BALL_MAX_GAP_SECONDS` apart
     and within `BALL_JITTER_PX` plus `BALL_MAX_SPEED_WIDTHS_PER_SECOND` frame
     widths per second.
   - Any other step starts a new segment and costs `BALL_RESTART_PENALTY`.
   - Segments with fewer than `BALL_MIN_SEGMENT_DETECTIONS` detections are
     dropped.
   - Frames between linked detections are interpolated linearly. Nothing is
     extrapolated.
5. **Pitch position.** The bottom of the ball box is mapped through the
   calibration homography. This assumes the ball is on the ground: a ball in the
   air is placed beyond its true position, and the error grows with its height.
   Each position is `inside`, `near_boundary` (within the boundary tolerance),
   `outside`, or `unmapped` when the image point lies beyond the calibration's
   horizon and has no meaningful pitch position.

The job warns when the ball was located in fewer than `BALL_LOW_COVERAGE_WARNING`
of the sampled frames. It also warns when fewer than `BALL_LOW_INSIDE_WARNING` of
the located positions lie on the pitch or within the boundary tolerance, because
full coverage alone does not show a correct track.

## Phase 16: measured accuracy

Ground truth is the labelled ball box in image pixels. A predicted position is
correct within `max(8 px, labelled box side)` of the labelled centre.

| Metric | Definition |
| --- | --- |
| Detection recall | Share of labelled frames where any candidate is correct |
| Top-1 recall | Share of labelled frames where the most confident candidate is correct |
| Track recall | Correct tracked positions / labelled frames |
| Track precision | Correct / (correct + wrong) tracked positions in labelled frames |
| Coverage | Share of sampled frames with a tracked position |

Clips were split into development and held-out before any run:

- **SoccerNet-GSR broadcast:** frames 1–150 of each clip (6 s at 25 fps), so 75
  sampled frames per clip. The ball is a 9–21 px box at 1920 px.
  - Development: SNGS-021 and SNGS-039.
  - Held-out: SNGS-022, SNGS-023 and SNGS-078.
- **SoccerTrack 2022 wide panorama** (6500 × 1000, ball box median 11 px): the
  first 10 s of each clip, so 125 sampled frames per clip. All four clips come
  from one match (`F_20200220_1`), so its held-out clips are not independent
  footage.
  - Development: 0300_0330 and 0450_0480.
  - Held-out: 0600_0630 and 0690_0720.

Setup: `yolo11n.pt` at 1280 px, stride 2, confidence 0.1, at most five
candidates, run on a CPU (i5-1250P, WSL2) on mains power.

**Settings choice.** First the provisional settings (restart penalty 1.0, gap
0.5 s) were run on every clip. Then a sweep of 324 tracker settings was scored on
the development clips only. It covered the confidence floor, restart penalty,
minimum segment, maximum gap and speed. The best mean track F1 was 0.398, at
floor 0.1, penalty 2.0 and gap 1.0 s; the provisional settings scored 0.365.
Minimum segment length and speed made no difference among the best settings.

The adopted settings (penalty 2.0, gap 1.0 s) are now the defaults. They were
then scored once on the held-out clips:

| Split | Detection recall (top-1) | Track recall | Track precision | Coverage |
| --- | --- | --- | --- | --- |
| SoccerNet development | 0.253 (0.200) | 0.227 | 0.459 | 0.493 |
| **SoccerNet held-out** | 0.661 (0.603) | **0.677** | **0.692** | 0.982 |
| SoccerTrack development | 0.236 (0.236) | 0.340 | 0.895 | 0.380 |
| **SoccerTrack held-out** | 0.176 (0.176) | **0.204** | **0.836** | 0.244 |

The adopted settings, compared with the provisional ones on the same clips:

- **SoccerNet development:** unchanged.
- **SoccerNet held-out:** track recall/precision rose from 0.640/0.680.
- **SoccerTrack development:** rose from 0.304/0.717.
- **SoccerTrack held-out:** recall rose from 0.196 but precision **fell from
  0.925 to 0.836**. F1 moved from 0.323 to 0.328. The longer gap links more
  false candidates on the panorama.

Results vary widely between clips:

| Clip | Split | Track recall | Track precision |
| --- | --- | --- | --- |
| SNGS-021 | development | 0.000 | none tracked |
| SNGS-039 | development | 0.453 | 0.459 |
| SNGS-022 | held-out | 0.253 | 0.257 |
| SNGS-023 | held-out | 1.000 | 1.000 |
| SNGS-078 | held-out | 0.872 | 0.944 |
| ST 0300_0330 | development | 0.176 | 1.000 |
| ST 0450_0480 | development | 0.504 | 0.863 |
| ST 0600_0630 | held-out | 0.000 | none tracked |
| ST 0690_0720 | held-out | 0.408 | 0.836 |

On two clips the tracker kept no ball at all.

**Median image error** of correct positions: 3.4 px on SoccerNet held-out and
1.2 px on SoccerTrack held-out. The pitch-position error of the ball was **not
measured**: no ball pitch ground truth exists for this footage.

**CPU time** per sampled frame: 0.135–0.141 s for broadcast frames (one
1280 px inference). For the panorama it is 1.58–1.74 s, because each frame needs
seven tiles. A 90-minute panorama at stride 2 is about 67,500 sampled frames,
roughly 30 hours on this CPU.

**Interpretation.** The pretrained detector finds the ball in most frames of
broadcast close-ups. It finds only about one in five in wide panoramas, where the
ball is a few pixels. In this application pitch positions exist only for a
fixed, calibrated camera, which is usually such a wide view. Expect partial
ball tracks, and so partial possession and events. A football-specific ball
detector would be the next improvement; none was trained here.

**Objects beside the pitch captured the track; off-pitch and stationary
candidates are now dropped.** The global pass favours continuous, confident
candidates, and the
pitch boundary used to be applied only after tracking. On the live five-minute
panorama (see "What was verified"), a spare ball lying 5.8 m beyond the near
touchline was detected in every sampled frame and held the track for 99 % of
it, while the job reported full coverage and no warning. The pitch filter
(step 2) and the on-pitch warning were added for this. The 2 m margin keeps the
goal mouth and the ~0.9 m touchline calibration error. In the rerun the filter
removed that ball, and the track followed the match ball for part of the clip.
But a second stationary object, 1.3 m beyond the same touchline and so inside
the margin, held 69 % of the located positions, and the job warned. Coverage
is therefore not evidence of a correct track: compare `inside_frames` with
`mapped_frames`. Both objects lay at one point for the whole clip, far longer
than any set piece, so the stationary filter (step 3) was added next. The
tracked positions on the second object moved by at most 0.73 px over the clip,
and those on the spare ball by 0.22 px, so each object stays in one 4 px spot.
A rerun on a GPU laptop ([GPU_BALL_RERUN.md](GPU_BALL_RERUN.md)) measured
the filter on this clip (see "What was verified"). It dropped the second object
and nothing else. 93 % of the located positions were then on the pitch, and no
spot held more than 2.6 % of the track, but the ball was located in only 47 % of
the sampled frames. In a visual check, about 24 of 30 detected positions were on
the ball. Most of the others were people, chiefly a staff member carrying a
white object along the touchline. An object that moves, like that one, or rests
for less than a minute, can still be chosen. The evaluation above runs the detector with
its own limit, scores image pixels without a calibration, and uses clips
shorter than a minute, so neither filter changes its numbers.

Reproduce, from the repository root in the WSL environment:

```bash
python scripts/evaluation/ball_tracking_evaluation.py detect --name defaults    # caches candidates
python scripts/evaluation/ball_tracking_evaluation.py evaluate --name defaults  # scores current settings
python scripts/evaluation/ball_tracking_evaluation.py sweep --name defaults     # development clips only
```

Candidates and results stay in git-ignored `storage/evaluation/ball-tracking/`.
Under the SoccerNet NDA, only numbers leave that folder.

## Phase 17: possession and events (unvalidated rules)

Job type `match_events`. Inputs: the current ball track, the current cleaned
trajectories and the effective team assignments, all in pitch metres. Each
sampled ball frame is compared with the player sample closest in time, within
`EVENT_SYNC_TOLERANCE_SECONDS`.

Each sampled ball frame falls in exactly one control state:

| State | Rule |
| --- | --- |
| `no_ball` | No ball position on the pitch plane (missing or unmapped) |
| `out_of_play` | Ball position `outside` the lines and the boundary tolerance |
| `unsynced` | No player sample close enough in time |
| `loose` | No player within `EVENT_CONTROL_RADIUS_METRES` |
| `unattributed` | The closest player within the radius has no team (Unknown) |
| `contested` | Both teams within the radius and within `EVENT_CONTEST_MARGIN_METRES` of equal distance |
| `controlled` | Otherwise: the closest player controls the ball |

From these states:

- **Spells.** A spell is one player's run of controlled frames. It survives
  gaps up to `EVENT_MAX_SPELL_GAP_SECONDS` and ends when another player takes
  control or the ball goes out of play. Spells with fewer than
  `EVENT_MIN_CONTROL_FRAMES` controlled frames are dropped. Time on the ball is
  measured from the first to the last controlled frame of each spell.
- **Possession time.** A team holds possession from its spell's start until the
  next spell starts, the ball goes out of play, or `EVENT_MAX_LINK_SECONDS`
  pass after the spell ends. All other time is unattributed. Possession share is
  taken over the attributed time only, and possession coverage is the attributed
  share of the analysed time.
- **Passes and turnovers.** Two consecutive spells link when they are at most
  `EVENT_MAX_LINK_SECONDS` apart with no out-of-play frame between them.
  - Two players of one team: a pass, if the ball travelled at least
    `EVENT_MIN_PASS_DISTANCE_METRES`. A shorter same-team change is more likely
    a track-identity switch and is not counted.
  - Different teams: a turnover.
- **Shot candidates.** After a spell that does not start a pass, the ball's mean
  velocity is taken over the next `EVENT_SHOT_WINDOW_SECONDS`. It is a candidate
  when all of these hold:
  - The speed is at least `EVENT_SHOT_MIN_SPEED_MPS`.
  - The ball was released within `EVENT_SHOT_MAX_DISTANCE_METRES` of the goal it
    heads for.
  - Its line crosses the goal line within the 7.32 m mouth widened by
    `EVENT_GOAL_MARGIN_METRES` on each side.

  A shot blocked by an opponent is also a turnover. Outcomes are unknown, and no
  xG is estimated.

Every pass, turnover and shot carries `ball_observed_share`: the share of
sampled frames in between that had a ball position. A low share means the event
was bridged across unseen ball movement.

**Known failure modes.**

- Missed ball frames break spells and hide passes.
- A wrong ball candidate near a player creates false control.
- An airborne ball is mapped beyond its true position, so long passes and shots
  can appear outside the pitch or towards the wrong player.
- Track-identity switches can look like passes.
- Players with Unknown teams make frames unattributed.
- The default thresholds are documented guesses. Nothing was tuned, because
  there is nothing to tune against.

## Settings

All are read from the root `.env`. Restart the API and worker after a change.

| Setting | Default | Meaning |
| --- | --- | --- |
| `BALL_IMAGE_SIZE` | `1280` | Ball inference size, a multiple of 32 |
| `BALL_CONFIDENCE` | `0.1` | Lowest candidate confidence kept |
| `BALL_FRAME_STRIDE` | `2` | Sample every Nth decoded frame |
| `BALL_TILING` | `auto` | Tile frames wider than twice their height; `off` disables |
| `BALL_MAX_CANDIDATES` | `5` | Candidates kept per frame, after the pitch and stationary filters |
| `BALL_MAX_SPEED_WIDTHS_PER_SECOND` | `1.0` | Fastest plausible ball, in frame widths per second |
| `BALL_JITTER_PX` | `10` | Distance allowed regardless of time |
| `BALL_MAX_GAP_SECONDS` | `1.0` | Longest gap linked and interpolated (chosen by sweep) |
| `BALL_RESTART_PENALTY` | `2.0` | Cost of starting a new segment (chosen by sweep) |
| `BALL_MIN_SEGMENT_DETECTIONS` | `3` | Shorter segments are dropped |
| `BALL_PITCH_MARGIN_METRES` | `2.0` | Candidates further outside the lines (0–50) are dropped before tracking |
| `BALL_STATIONARY_SECONDS` | `60` | Candidates at a spot occupied this long (0–3600) are dropped before tracking; 0 turns this off |
| `BALL_STATIONARY_RADIUS_PX` | `4` | Grid cell size for a spot; positions closer in x and y share it |
| `BALL_STATIONARY_GAP_SECONDS` | `10` | Longest detection lapse within one stay at a spot |
| `BALL_LOW_COVERAGE_WARNING` | `0.5` | Warn below this located share |
| `BALL_LOW_INSIDE_WARNING` | `0.5` | Warn below this share of located positions on the pitch |
| `EVENT_CONTROL_RADIUS_METRES` | `2.0` | Control distance from a player's ground point |
| `EVENT_CONTEST_MARGIN_METRES` | `0.5` | Both teams this close to equal distance: contested |
| `EVENT_MIN_CONTROL_FRAMES` | `2` | Controlled frames needed for a spell |
| `EVENT_MAX_SPELL_GAP_SECONDS` | `1.0` | Control gap a spell survives |
| `EVENT_MAX_LINK_SECONDS` | `5.0` | Longest time between linked spells |
| `EVENT_MIN_PASS_DISTANCE_METRES` | `3.0` | Shortest pass counted |
| `EVENT_SHOT_MIN_SPEED_MPS` | `15.0` | Slowest shot candidate |
| `EVENT_SHOT_MAX_DISTANCE_METRES` | `30.0` | Furthest release from goal |
| `EVENT_SHOT_WINDOW_SECONDS` | `0.5` | Time over which shot velocity is measured |
| `EVENT_GOAL_MARGIN_METRES` | `2.0` | Accepted miss beyond each post |
| `EVENT_SYNC_TOLERANCE_SECONDS` | `0.1` | Largest ball-to-player sample time difference |

The ball detector uses `YOLO_MODEL` and `DEVICE`, like player detection.

## API and storage

| Method | Path | Result |
| --- | --- | --- |
| `POST` | `/api/matches/{id}/jobs/ball-tracking` | Queue ball tracking (202) |
| `POST` | `/api/matches/{id}/jobs/match-events` | Queue event inference (202) |
| `GET` | `/api/matches/{id}/ball` | Current ball summary |
| `GET` | `/api/matches/{id}/ball/positions` | Paged ball positions, one per sampled frame |
| `GET` | `/api/matches/{id}/events` | Current event summary and per-team totals |
| `GET` | `/api/matches/{id}/events/items?event_type=` | Paged passes, turnovers and shot candidates |
| `GET` | `/api/matches/{id}/events/spells` | Paged possession spells |

Admin, Coach, Analyst and Club Management users of the match's club can read
these results. Only Admin, Coach and Analyst can start or retry the jobs, on an
editable match. Players get 403.

Reads return 409 when no current result exists. They also return 409 when an
input changed: a new calibration, ball track, trajectories or team assignment.
Retrying a failed job recaptures the current inputs.

Results are versioned CSV bundles under `storage/ball/` and `storage/events/`,
with the same manifest checks as the other analytics. Migration
`0017_ball_and_events` adds the two job types and the `ball_summary`,
`ball_snapshot` and `event_summary` job columns. It is additive. A downgrade is
refused while ball or event jobs exist.

## What was verified

- **Unit tests:** the tracker, detector tiling, the evaluation scoring, pitch
  mapping including the horizon, and every Phase 17 rule on synthetic positions.
- **Job tests:** the real ball and event workers running through the API with a
  fixture detector. They cover staleness after calibration and assignment
  changes, failure and retry, damaged artifacts, roles and club scoping, and the
  0017 migration round trip with populated references.
- **Real footage:** the detector and tracker were scored on the real clips
  above.
- **End to end on a copy of the Phase 18 QA match:** a 50-frame still image at
  1920 × 1080, with a real calibration. Its player chain was regenerated first,
  then both jobs ran with their real workers.
  - The detector found no ball in the still frame (0 of 25 sampled frames), and
    the job completed with the low-coverage warning.
  - The events job analysed the 25 frames as `no_ball` and reported no
    possession, with its warning.
  - A browser check rendered that real result on the Ball & Events tab at 1920,
    1440, 834 and 390 px: 32 checks, with no overflow, browser errors or failed
    requests.
- **Live run on real footage (2026-12-08):** the live API, Redis and the
  long-running worker ran both jobs on the five-minute SoccerTrack v2 panorama
  already processed on the live system (4096 × 734, 25 fps, 7,500 frames, core
  jobs from October). Earlier checks had called the workers directly, so this
  was their first run through a real queue.
  - Ball tracking took 1 h 41 min (1.61 s per sampled frame, six tiles per
    frame). It reported one segment over all 3,750 sampled frames, coverage
    1.0 and no warning. But 3,711 positions (99.0 %) lay within 15 px of one
    point: a spare ball on the turf about 6 m beyond the near touchline,
    confirmed on the source frames. Only 37 positions were on the pitch or
    within the 1 m tolerance, so the match ball was tracked in at most a few
    dozen frames.
  - Match events ran in 3 s. They correctly treated 3,713 frames as out of
    play, found one 0.24 s spell and no passes, turnovers or shots, and warned
    that possession was attributed for 0 % of the analysed time.
  - The run shows that both jobs work end to end on real footage. It does not
    measure their accuracy, and it exposed the spare-ball failure above.
- **Pitch filter (2026-12-08, after the live run):** job tests show that a
  confident spare ball beside the pitch neither takes the only candidate place of
  a frame nor holds the track, and that a track mostly off the pitch completes
  with the new warning. On match 5's real calibration, the filter drops all 3,711
  spare-ball positions of the first live track and keeps all 39 others, the
  farthest 1.45 m outside the lines.
- **Live rerun with the filter (2026-12-08):** ball tracking, match events and
  both video exports ran again on the same panorama through the live stack. A
  first attempt of the ball job was stopped at 11 % when the laptop ran on
  battery; its retry ran on mains power. Every job completed, and the API and
  worker logs held no errors.
  - Ball tracking took 1 h 20 min. The filter dropped 12,287 candidates more
    than 2 m outside the lines or beyond the horizon, and no position of the
    new track lay at the spare ball or more than 2 m out. The track covered
    99.5 % of the 3,750 sampled frames in two segments (3,391 detected, 339
    interpolated, 20 missing). The job completed with the new warning: only
    29 % of the located positions (1,073 of 3,730) were on the pitch or within
    the 1 m tolerance.
  - 2,580 positions (69 %) lay within 15 px of a second stationary object on
    the turf, mapped 1.3 m beyond the same touchline and so inside the margin.
    The track returned to it throughout the clip. The other 1,150 positions
    were mostly on the pitch. In seven of eight source frames sampled from the
    four longest stretches away from the object, the track was on the match
    ball; in the eighth it was on a white object held by a person at the
    touchline.
  - Match events ran in 3 s. They treated 2,657 frames, the positions outside
    the pitch, as out of play. They found nine possession spells, one pass, one
    turnover and no shot candidates, and warned that possession was attributed
    for 7 % of the analysed time (0 % before).
  - Both exports drew the 771 tracks on all 7,500 frames at 2560 × 458, the
    new default width: 154 s and 15.9 MB with the ball trail (drawn on 7,460
    frames), 130 s and 15.6 MB without it. The download had the expected
    content type, `no-store` caching and size, and matched the stored file.
  - The filter removed the spare ball and let the match ball be followed for
    part of the clip, but an object inside the margin still held most of the
    track. Coverage stayed near 1.0, so the warning, not coverage, flagged it.
- **Stationary filter (2026-12-08, after the rerun):** unit tests on synthetic
  frames show that objects lying still for 70 s and 100 s are dropped while the
  moving ball is kept, and that a 45 s rest is kept. They also cover the
  60 s boundary, lapses shorter and longer than the gap, jitter across a grid
  edge reported as one spot, the off switch and invalid settings. A job test
  shows that a confident object lying still on the pitch neither takes the
  only candidate place of a frame nor holds the track, and that summaries saved
  before either filter still load. Its effect on match 5 was measured on
  2026-12-09 (next item).
- **GPU rerun with the stationary filter (2026-12-09):** `scripts/gpu/ball_rerun.py`
  ran the ball job twice, then match events and both exports, on a GPU laptop
  (NVIDIA RTX 3050 Laptop, 4 GB, CUDA 13.0). It worked on a copy of the live
  database and match 5's files, at commit 58cb43c with default settings. The
  results were compared here and not merged into the live database, which was
  rerun itself on 2026-12-10 (next item). Job numbers below are those of the
  copy. The five jobs took 24.5 min, and the logs held no errors.
  - With the filter off, as a control (job 37), ball tracking took 9.7 min on
    the GPU against 80 min for job 33 on the CPU, and matched job 33 to within
    two frames: 3,389 detected, 341 interpolated and 20 missing; 1,074 of 3,730
    positions on the pitch; 69.1 % at the second object.
  - With the filter on (job 38, 10.0 min), 3,574 candidates were dropped at one
    spot only: the second object, present from 0.0 s to 299.9 s. The track had
    1,118 detected, 636 interpolated and 1,996 missing frames (coverage 46.8 %).
    1,632 of the 1,754 located positions (93.0 %) were on the pitch or within the
    1 m tolerance, and no 15 px spot held more than 2.6 % of the track. Neither
    object beside the pitch was on the track. The job warned that the ball was
    located in 47 % of sampled frames.
  - Crops of the source frames showed a small blue-and-white object, probably a
    bottle, at the dropped spot. The busiest spot of the new track was a white
    object held by a person standing at the touchline. Of 30 detected positions
    evenly spaced in time, about 24 were on the ball in play; five were on
    people (two staff at the touchline holding white objects, a goalkeeper, a
    person in red and a player bending down), and one was unclear. Of 18
    interpolated positions, only about six were on or at the ball; the others
    lay on empty grass between detections or on people. This is a visual spot
    check, not a measurement.
  - Match events (job 39) attributed possession for 18.5 % of the analysed time
    (7.2 % with job 33's track). They found 13 spells, one pass, two turnovers
    and no shot candidates.
  - Both exports completed at 2560 × 458: 3.5 min with the ball trail (drawn on
    3,508 of 7,500 frames) and 3.3 min without it.
  - A rule against the person at the touchline was checked before any was
    added. Persons were detected around each of job 38's 1,118 detected
    positions: 322 lay inside a person's box, and 60 lay between 15 % and 80 %
    of the way down the box of a person standing within 3 m of a touchline. In
    those 60 crops, 16 were the white object held at the touchline and 44 were
    the match ball beside or in front of a player, so dropping them would lose
    about three real balls for each wrong one. No rule was added: telling
    players from other people would need their kit colours, which the ball job
    does not use.
  - The filter removed the object it was built for, and the detected positions
    are now mostly the ball. But the ball is located in under half of the frames,
    the filled-in positions often miss it, and a person carrying a white object
    along the touchline can still be chosen.
- **Live rerun with the stationary filter (2026-12-10):** ball tracking, match
  events and both exports ran again on match 5 through the live API, Redis and
  worker, on the development laptop's CPU at commit fc018fa with default
  settings. Every job completed, and the API and worker logs held no errors.
  Live jobs 38–41 are not the copy's jobs with the same numbers.
  - Ball tracking (job 38) ran for about 1 h 25 min, not counting 81 min in
    which the laptop slept: midway, the charger lost power while the lid was
    closed. The job carried on where it had stopped when the lid was opened.
  - The track matched the GPU run's filtered track. All 3,750 sampled frames
    had the same state (1,118 detected, 636 interpolated and 1,996 missing),
    and 1,750 of the 1,754 located positions lay within 2 px of the GPU's.
    1,632 of them (93.0 %) were on the pitch or within the 1 m tolerance. The
    filter dropped 3,577 candidates (3,574 on the GPU), all at the same spot,
    and the job gave the same warning: the ball was located in 47 % of
    sampled frames.
  - Match events (job 39) matched the copy's in every count: possession
    attributed for 18.5 % of the analysed time, 13 spells, one pass, two
    turnovers and no shot candidates.
  - Both exports drew the 771 tracks on all 7,500 frames at 2560 × 458 in
    2.2 min each: job 40 with the ball trail (drawn on 3,508 frames) and job 41
    without it. They also drew the names of the four tracks that had been
    linked to placeholder squad players that day.
  - In the live app, job 38 is now the current ball result in place of job 33,
    with job 39's events and job 41's export.
