# The GPU ball rerun as one brief

This brief puts the whole of [GPU_BALL_RERUN.md](GPU_BALL_RERUN.md) into one
task, to hand to whoever runs it on the GPU laptop. Copy the text in the box as
it is; it works before the repository is cloned. Copy the bundle into WSL as
`~/match5-bundle.tar` first (step 4 of the runbook says how); otherwise the
brief asks where it is.

```text
Work inside WSL on this Windows laptop, in the default WSL distribution (the one `wsl -l -v` marks with *). Keep command output short: use pip with -q and apt-get with -qq, and show only the last 20 lines of anything long.

1. Get the code. If ~/footlytics-ball-rerun does not exist, run:
   git clone --branch feature/review-fixes https://github.com/i212567-sabeeh/FYP_Footlytics.git ~/footlytics-ball-rerun
   If it exists, check that it is on feature/review-fixes with no local changes, then run `git pull --ff-only` there. Do not use or update any other FOOTLYTICS checkout on this laptop. Then read ~/footlytics-ball-rerun/docs/GPU_BALL_RERUN.md in full.
2. The bundle must be at ~/match5-bundle.tar. If it is not there, ask me where match5-bundle.tar is and copy it there with cp. Do not search whole drives for it.
3. Do steps 2 to 7 of the runbook in order. Show me the output of `check`; if every line reads ok or note, continue with `run`.

Rules:
- Obey the runbook's "Rules for this run": do not edit, commit or push anything; do not create a .env file; do not run alembic or edit the database; do not change any setting; do not use any --allow-… option; ignore the other GPU documents in docs/.
- Ask me before every sudo command and before installing anything the runbook does not list.
- If `check` prints a FAIL line, stop and tell me. Fix only what the runbook describes, then run `check` again.
- Start `run` detached, so that nothing can cut it off:
  cd ~/footlytics-ball-rerun && setsid nohup ~/.venvs/footlytics-ball-rerun/bin/python scripts/gpu/ball_rerun.py run > ~/ball-rerun.out 2>&1 < /dev/null &
  Then wait 10 minutes at a time and look only at `tail -n 3 ~/ball-rerun.out`, until a line starting with "Results:" appears or `pgrep -f "ball_rerun[.]py run"` finds nothing. Never interrupt the run.
- If a job fails or the run stops early, do not retry with other settings. Report the error, results.md and the last 50 lines of run.log, then wait for my instruction.

When `run` has finished, run `pack`. Then show me results.md in full and the path of the results tar.
```
