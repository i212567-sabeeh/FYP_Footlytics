#!/usr/bin/env bash
# Read-only preflight for the GPU laptop (docs/GPU_LAPTOP_CODEX_HANDOFF.md).
# It installs nothing, downloads nothing, changes nothing in Git and prints no
# credentials. Run it inside WSL from anywhere in the repository:
#
#     bash scripts/gpu/preflight_gpu_laptop.sh
set -euo pipefail

echo "=== FOOTLYTICS GPU PREFLIGHT ==="

echo
echo "--- Repository ---"
git rev-parse --show-toplevel
cd "$(git rev-parse --show-toplevel)"
git branch --show-current
git status --short
git log -1 --oneline

echo
echo "--- NVIDIA / WSL ---"
if ! command -v nvidia-smi >/dev/null 2>&1; then
    echo "ERROR: nvidia-smi is not available inside WSL."
    exit 1
fi

nvidia-smi

echo
echo "--- Python ---"
python3 --version || true

echo
echo "--- Existing virtualenvs ---"
ls -la "$HOME/.venvs" 2>/dev/null || true

echo
echo "--- PyTorch GPU check (current Python, if installed) ---"
python3 - <<'PY' || true
try:
    import torch
    print("Torch:", torch.__version__)
    print("Torch CUDA:", torch.version.cuda)
    print("CUDA available:", torch.cuda.is_available())
    if torch.cuda.is_available():
        p = torch.cuda.get_device_properties(0)
        print("GPU:", torch.cuda.get_device_name(0))
        print("VRAM GB:", round(p.total_memory / 1024**3, 2))
except Exception as exc:
    print("PyTorch GPU check unavailable:", exc)
PY

echo
echo "--- Dataset ---"
if [ -d "data/external/soccertrack_2022" ]; then
    echo "SoccerTrack-2022 raw directory exists."
else
    echo "SoccerTrack-2022 raw directory is absent."
    echo "This is expected on a fresh clone."
fi

echo
echo "=== PREFLIGHT COMPLETE ==="
echo "Read docs/GPU_LAPTOP_CODEX_HANDOFF.md before making changes."
