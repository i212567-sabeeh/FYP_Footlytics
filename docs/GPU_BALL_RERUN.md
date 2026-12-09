# Rerunning the ball filter on a GPU laptop

The stationary ball filter (step 3 in [BALL_AND_EVENTS.md](BALL_AND_EVENTS.md))
was added after the last ball job on match 5, the five-minute panorama. That job
(33) took 1 h 20 min on the development laptop's CPU. This runbook reruns ball
tracking on a laptop with an NVIDIA GPU, then match events and both annotated
videos, and brings the results back.

`scripts/gpu/ball_rerun.py` does the work. It runs the jobs in one process
through the normal API, workers and database, so no Redis, worker or frontend is
needed. A bundle made on the development laptop carries match 5's database
rows, stored files and detector weights.

Everything below runs in WSL on the GPU laptop, in the distribution named
`Ubuntu` (not `UbuntuRecovered`), from the checkout folder, with the
environment from step 3 activated.
[GPU_BALL_RERUN_BRIEF.md](GPU_BALL_RERUN_BRIEF.md) puts the whole run into one
brief, to hand to whoever runs it.

## Rules for this run

- Change, commit or push nothing in the repository. Everything the run writes
  stays in `storage/`, which Git ignores.
- Do not run `alembic upgrade`, edit the database or create a `.env` file.
  `unpack` provides the database, and the script signs its own requests with a
  key that exists only while it runs.
- Do not change any ball, event or export setting, and do not use the
  `--allow-…` options of `check` and `run`; they exist to test the script.
- Stop at the first failure and report it (see "If something fails").
- Other GPU documents in `docs/` describe a different experiment. Do not
  follow them for this run.
- The bundle holds match 5's video, user emails and match data (no password
  hashes). Keep it private, and delete it when the results are back.

## 1. Get the code

```bash
git clone --branch feature/review-fixes https://github.com/i212567-sabeeh/FYP_Footlytics.git ~/footlytics-ball-rerun
cd ~/footlytics-ball-rerun
git log -1 --oneline
```

Use a folder inside WSL, as above, not one under `/mnt/c`. Saved results
identify their input files by size and modification time, and `unpack`
restores each time to the nanosecond; a Windows drive is slower and may not
keep it. If an older checkout from earlier GPU work exists, leave it as it is. A
clone made before 8 December 2026 has a different history from GitHub's, so
never run `git pull` in it.

## 2. System packages

```bash
nvidia-smi
sudo apt-get update
sudo apt-get install -y ffmpeg
python3.14 --version
```

`nvidia-smi` must list the NVIDIA GPU. Ubuntu's ffmpeg includes the H.264
encoder (libx264) that the earlier videos used. If `python3.14` is missing:

```bash
sudo add-apt-repository -y ppa:deadsnakes/ppa
sudo apt-get update
sudo apt-get install -y python3.14 python3.14-venv
```

## 3. Python environment

```bash
python3.14 -m venv ~/.venvs/footlytics-ball-rerun
source ~/.venvs/footlytics-ball-rerun/bin/activate
python -m pip install --upgrade pip
python -m pip install torch==2.14.1 torchvision==0.29.1
grep -v -E '^(torch|torchvision)==' backend/requirements-wsl-cpu.lock > /tmp/footlytics-ball-rerun.lock
python -m pip install -r /tmp/footlytics-ball-rerun.lock
python -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())"
```

The last command must print a CUDA version and `True`. On Linux the PyPI
builds of PyTorch include CUDA (a download of a few GB). If it prints `None` or
`False`, reinstall `torch==2.14.1` and `torchvision==0.29.1` from the CUDA
index that pytorch.org lists for that release, with a CUDA version no newer
than the one `nvidia-smi` shows, and run the command again. The lock file holds
the versions the project was validated with: install the rest as they are.

## 4. Unpack the bundle

Copy the bundle, `match5-bundle.tar`, from the development laptop into WSL,
for example to `~/match5-bundle.tar` (Windows Explorer shows WSL under
`\\wsl$`). Then:

```bash
python scripts/gpu/ball_rerun.py unpack ~/match5-bundle.tar
```

It writes `storage/footlytics.db` and match 5's files, checks every file's
checksum and restores its modification time. It never replaces a database.

## 5. Check

```bash
python scripts/gpu/ball_rerun.py check
```

It changes nothing. Every line must read `ok` or `note`; fix what a `FAIL` line
names, then run it again. It checks that:

- the detector runs on the CUDA GPU, and ffmpeg has libx264;
- the laptop is on mains power;
- every ball, event and export setting has its default value;
- 3 GB of disk are free;
- the database matches this checkout's migrations and has no active job;
- each unpacked file has the source's size and modification time, and the
  app reads the saved ball result as current.

## 6. Run

Keep the charger connected. In Windows, set **Settings > System > Power >
Screen and sleep > When plugged in, put my device to sleep after** to
**Never** for the run, and leave the lid open. The script also asks Windows to
stay awake while it runs.

Run it in a terminal that stays open until it ends, and keep an Ubuntu window
open as well. Windows stops a WSL distribution once no session uses it, and that
ends a run started in the background by a short `wsl.exe` command: on the GPU
laptop such a run died within seconds and left an empty log. `-u` writes each
line as it comes, and `tee` keeps a copy to look at:

```bash
python -u scripts/gpu/ball_rerun.py run 2>&1 | tee ~/ball-rerun.out
```

The steps run one at a time, because a match allows one active job:

1. Ball tracking with the stationary filter off (`BALL_STATIONARY_SECONDS=0`).
   These are job 33's settings, so the filter's effect is measured on one
   machine and not mixed with differences between CPU and GPU.
2. Ball tracking with the filter on (the defaults). This becomes the current
   ball result.
3. Match events from that result.
4. The annotated video with the ball trail.
5. The annotated video without it.

On the development laptop's CPU, ball tracking took 1 h 20 min, events 3 s and
each video about 2.5 min (the videos use the CPU on any machine). On the GPU
laptop (RTX 3050 Laptop, 4 GB) on 2026-12-09, each ball job took about 10 min,
events under a second and each video about 3.5 min: 24.5 min in all. Progress is
logged once a minute, and the run stops at the first job that fails. That run's
results are recorded in [BALL_AND_EVENTS.md](BALL_AND_EVENTS.md) under "What was
verified".

The results go to `storage/gpu-runs/<date-time>/`: `results.md` (the summary),
`results.json` (every number and job summary), `run.log` and `crop-*.png`.

## 7. Pack and bring back

```bash
python scripts/gpu/ball_rerun.py pack
```

This writes `storage/gpu-runs/<date-time>-results.tar`: the results, crops and
log, plus the new jobs' ball positions, event files and both videos. It holds
no database or password. Copy it back to the development laptop. The results
are compared there; they are not merged into its database.

## Reading results.md

- **Ball track** puts job 33 (CPU, before the filter) next to the two new runs.
  With the filter on, "Track at the object 1.3 m beyond the near touchline"
  should fall from about 69 % towards 0 %, and "Dropped at stationary spots"
  counts the candidates removed.
- "Busiest 15 px spot of the track" shows whether something else now holds
  the track. A large share at one spot means a still object won, not that the
  ball was followed. The crops show that spot and the three spots the filter
  dropped most.
- "Located positions on the pitch" was 29 % for job 33. The job warns while it
  stays below half.
- The match events and videos are experimental and unvalidated, like the ball
  track.

## If something fails

- **`check` fails:** fix what the line names and run `check` again.
- **A job fails:** `run` stops, and `results.md` and `run.log` name the job and
  its error. Report both, with the last 50 lines of `run.log`. Do not retry
  with other settings.
- **The run was interrupted** (Ctrl+C, a crash or sleep): the database may hold
  a job left running, and `check` then fails. Start from a fresh copy, then
  check and run again:

  ```bash
  mv storage/footlytics.db storage/footlytics-interrupted.db
  python scripts/gpu/ball_rerun.py unpack ~/match5-bundle.tar
  ```

## Making the bundle (development laptop)

With the API and worker stopped, in WSL with the project's environment:

```bash
python scripts/gpu/ball_rerun.py export --match 5 --output .tools/gpu-handoff-20261208/match5-bundle.tar
```

`export` reads the database without changing it. It packs a copy in which every
password hash is replaced by the hash of a random password, then vacuumed so
that no old hash remains in the file. It also packs every stored file of the
match (video, tracks, analytics, ball, events, reports and videos) and the
detector weights, and records each file's size, checksum and modification
time. `.tools/` is ignored by Git.
