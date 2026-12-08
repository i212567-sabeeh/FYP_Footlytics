# The GPU ball rerun as one brief

This brief puts the whole of [GPU_BALL_RERUN.md](GPU_BALL_RERUN.md) into one
task, to hand to whoever runs it on the GPU laptop. Copy the text in the box as
it is. It assumes the bundle is already in WSL at `~/match5-bundle.tar` (step 4
of the runbook says how to copy it there).

```text
Work inside WSL Ubuntu on this laptop. Follow docs/GPU_BALL_RERUN.md from the FOOTLYTICS repository exactly, one step at a time.

1. If ~/footlytics-ball-rerun does not exist, clone the repository into it as step 1 of the runbook shows (branch feature/review-fixes). If it exists, check that it is on feature/review-fixes with no local changes, then run `git pull --ff-only` there. Do not use or update any other FOOTLYTICS checkout on this laptop. Read docs/GPU_BALL_RERUN.md in full before running anything else.
2. The bundle is at ~/match5-bundle.tar.
3. Do steps 2 to 7 in order. Show me the output of `check`; if every line reads ok or note, continue with `run`.

Rules:
- Obey the runbook's "Rules for this run": do not edit, commit or push anything; do not create a .env file; do not run alembic or edit the database; do not change any setting; do not use any --allow-… option; ignore the other GPU documents in docs/.
- Ask me before every sudo command and before installing anything the runbook does not list.
- If `check` prints a FAIL line, stop and tell me. Fix only what the runbook describes, then run `check` again.
- `run` may take an hour or more; never interrupt it. If your shell cannot wait that long, start it with
  cd ~/footlytics-ball-rerun && setsid nohup ~/.venvs/footlytics-ball-rerun/bin/python scripts/gpu/ball_rerun.py run > ~/ball-rerun.out 2>&1 < /dev/null &
  then check `tail -n 5 ~/ball-rerun.out` every 10 minutes until a line starting with "Results:" appears or the process exits.
- If a job fails or the run stops early, do not retry with other settings. Report the error, results.md and the last 50 lines of run.log, then wait for my instruction.

When `run` has finished, run `pack`. Then show me results.md in full and the path of the results tar.
```
