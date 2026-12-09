# The GPU ball rerun as one brief

This brief puts the whole of [GPU_BALL_RERUN.md](GPU_BALL_RERUN.md) into one
task, from an empty laptop to the packed results, for whoever runs it on the
GPU laptop. Copy the text in the box as it is. Before handing it over, put
`match5-bundle.tar` in the laptop's Windows Downloads or Desktop folder,
connect the charger and leave the lid open. Also open an Ubuntu window from the
Start menu and leave it open until the results are packed: Windows stops a WSL
distribution that no session uses, and that ends a run started in the
background.

```text
Run the FOOTLYTICS ball rerun for match 5 on this Windows laptop's NVIDIA GPU, from start to finish. Work only in the WSL distribution named Ubuntu, never in UbuntuRecovered. If you run on Windows, run each Linux command as wsl.exe -d Ubuntu -- bash -lc '<command>'. If you are already inside WSL, first check that echo $WSL_DISTRO_NAME prints Ubuntu, and stop if it does not. Be brief: say nothing between steps unless something fails, use pip with -q and apt-get with -qq, and show only the last 20 lines of any long output.

1. Code. If ~/footlytics-ball-rerun does not exist, run:
   git clone --branch feature/review-fixes https://github.com/i212567-sabeeh/FYP_Footlytics.git ~/footlytics-ball-rerun
   If it exists, check that it is on feature/review-fixes with no local changes, then run git pull --ff-only there. Do not touch any other FOOTLYTICS checkout. Then read ~/footlytics-ball-rerun/docs/GPU_BALL_RERUN.md in full. It is the runbook, and its "Rules for this run" apply throughout: change, commit or push nothing; no .env file; no alembic or database edits; no setting changes; no --allow-... options; ignore the other GPU documents in docs/.
2. Bundle. If ~/match5-bundle.tar is missing, look for match5-bundle.tar only in my Windows Downloads and Desktop folders (/mnt/c/Users/*/Downloads and /mnt/c/Users/*/Desktop). If you find exactly one, copy it to ~/match5-bundle.tar; otherwise ask me where it is. Then sha256sum ~/match5-bundle.tar must print 701c1fdf620f37c5e32e1ce4cb91a0477ec33b4033242c4aec0473b929982b87; if it does not, stop and tell me.
3. System packages (runbook step 2). Run root commands as wsl.exe -d Ubuntu -u root -- <command>, which needs no password. You may run these without asking: apt-get -qq update and apt-get -qq install -y ffmpeg; and, only if python3.14 is missing or python3.14 -c "import ensurepip" fails: apt-get -qq install -y software-properties-common, add-apt-repository -y ppa:deadsnakes/ppa, apt-get -qq update and apt-get -qq install -y python3.14 python3.14-venv. Ask me before any other root command.
4. Python environment (runbook step 3), exactly as the runbook says. The CUDA check must print True; if it does not, follow the runbook's fallback.
5. Unpack and check (runbook steps 4 and 5), from ~/footlytics-ball-rerun with the environment activated. Every check line must read ok or note. If one reads FAIL, fix only what the runbook describes and check again; if it says the laptop is on battery, ask me to plug in.
6. Sleep. Note the current mains sleep and hibernate timeouts (powercfg.exe /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE and powercfg.exe /query SCHEME_CURRENT SUB_SLEEP HIBERNATEIDLE; the "Current AC Power Setting Index" is in seconds). Then set both to never: powercfg.exe /change standby-timeout-ac 0 and powercfg.exe /change hibernate-timeout-ac 0. If that fails, ask me to set sleep to Never by hand.
7. Run (runbook step 6) in a terminal that stays open until the command ends; a background terminal is fine, but never start the run detached, because Windows may stop WSL and end it:
   cd ~/footlytics-ball-rerun && ~/.venvs/footlytics-ball-rerun/bin/python -u scripts/gpu/ball_rerun.py run 2>&1 | tee ~/ball-rerun.out
   It took about 25 minutes on an RTX 3050 laptop. Wait 10 minutes at a time and look only at tail -n 3 ~/ball-rerun.out, until the command ends after a line starting with "Results:". Never interrupt the run.
8. Pack (runbook step 7), then copy the results tar to my Windows Downloads folder.
9. Restore the two timeouts you noted in step 6, in minutes (powercfg.exe /change standby-timeout-ac <minutes> and powercfg.exe /change hibernate-timeout-ac <minutes>; 0 means never).

If a job fails or the run stops early, do not retry with other settings. Restore the timeouts, report the error, results.md and the last 50 lines of run.log, then wait for me.

At the end, show me results.md in full and the Windows path of the copied results tar. Do not delete anything.
```
