"""Select and download exactly one SoccerNet raw HQ match (gated, NDA).

--select lists repository metadata only (paths, sizes, hashes; no file
contents) and applies the deterministic selection rule below. --download
fetches the allowlisted files of one game with hf_hub_download at a pinned
revision and checks every size and SHA-256 against the Hub's LFS metadata.
Needs huggingface_hub (not a project dependency) and approved access; the token
is read from a file and never printed.

Selection rule, in order:
1. complete match (1_HQ.mkv, 2_HQ.mkv, video.ini);
2. the 2016-2017 season (the highest bitrate in every competition);
3. both halves inside their competition-season's interquartile size range and
   within 25 % of each other;
4. SoccerNet-v3 frames exist for the game (frames-v3 branch);
5. the median total size of the remaining games, then the path.

    python scripts/evaluation/fetch_soccernet_match.py --select
    python scripts/evaluation/fetch_soccernet_match.py --download \\
        "italy_serie-a/2016-2017/2016-09-20 - 21-45 AC Milan 2 - 0 Lazio" \\
        --output data/external/soccernet_raw_hq/2016-09-20_ac-milan_2-0_lazio
"""

import argparse
import hashlib
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path, PurePosixPath

from huggingface_hub import HfApi, hf_hub_download

REPOSITORY = "SoccerNet/SoccerNet_raw_HQ"
FILES = ("1_HQ.mkv", "2_HQ.mkv", "video.ini")


def branch_games(api: HfApi, branch: str) -> tuple[str, dict]:
    refs = api.list_repo_refs(REPOSITORY, repo_type="dataset")
    commit = next(b.target_commit for b in refs.branches if b.name == branch)
    games: dict[str, dict] = defaultdict(dict)
    for entry in api.list_repo_tree(
        REPOSITORY, repo_type="dataset", revision=commit, recursive=True
    ):
        parts = PurePosixPath(entry.path).parts
        if hasattr(entry, "size") and len(parts) == 4:
            lfs = getattr(entry, "lfs", None)
            games["/".join(parts[:3])][parts[3]] = {
                "size": entry.size,
                "sha256": getattr(lfs, "sha256", None) if lfs else None,
            }
    return commit, games


def select(api: HfApi) -> dict:
    commit, games = branch_games(api, "videos-HQ")
    _, v3 = branch_games(api, "frames-v3")
    sizes = defaultdict(list)
    for game, files in games.items():
        sizes[tuple(game.split("/")[:2])] += [files[f]["size"] for f in FILES[:2]]
    quartiles = {
        key: statistics.quantiles(values, n=4) for key, values in sizes.items()
    }

    def typical(game: str) -> bool:
        low, _, high = quartiles[tuple(game.split("/")[:2])]
        first, second = (games[game][f]["size"] for f in FILES[:2])
        return (
            low <= first <= high
            and low <= second <= high
            and 0.8 <= first / second <= 1.25
        )

    steps = {"games": len(games)}
    remaining = [g for g, f in games.items() if set(FILES) <= set(f)]
    steps["complete"] = len(remaining)
    remaining = [g for g in remaining if g.split("/")[1] == "2016-2017"]
    steps["2016-2017"] = len(remaining)
    remaining = [g for g in remaining if typical(g)]
    steps["typical, balanced halves"] = len(remaining)
    remaining = [g for g in remaining if g in v3]
    steps["SoccerNet-v3 frames"] = len(remaining)
    total = {g: sum(games[g][f]["size"] for f in FILES[:2]) for g in remaining}
    median = statistics.median(total.values())
    game = min(remaining, key=lambda g: (abs(total[g] - median), g))
    return {"revision": commit, "steps": steps, "game": game, "files": games[game]}


def download(api: HfApi, token: str, game: str, output: Path) -> dict:
    commit, games = branch_games(api, "videos-HQ")
    results = []
    for name in FILES:
        expected = games[game][name]
        started = time.monotonic()
        local = Path(
            hf_hub_download(
                REPOSITORY,
                f"{game}/{name}",
                repo_type="dataset",
                revision=commit,
                token=token,
                local_dir=output,
            )
        )
        with local.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        ok = local.stat().st_size == expected["size"] and expected["sha256"] in (
            None,
            digest,
        )
        results.append(
            {
                "remote": f"{game}/{name}",
                "local": str(local),
                "bytes": local.stat().st_size,
                "sha256": digest,
                "matches_hub_metadata": ok,
                "download_seconds": round(time.monotonic() - started, 1),
            }
        )
        if not ok:
            raise SystemExit(f"{name} does not match the Hub metadata")
    record = {"repository": REPOSITORY, "revision": commit, "files": results}
    (output / "download_record.json").write_text(
        json.dumps(record, indent=1), encoding="utf-8"
    )
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--select", action="store_true")
    action.add_argument("--download", metavar="GAME_PATH")
    parser.add_argument("--output", default=None)
    parser.add_argument("--token-file", default="~/.cache/huggingface/token")
    args = parser.parse_args()
    token = Path(args.token_file).expanduser().read_text(encoding="utf-8").strip()
    api = HfApi(token=token)
    if args.select:
        print(json.dumps(select(api), indent=1))
        return 0
    if not args.output:
        raise SystemExit("--download needs --output (a git-ignored folder)")
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    record = download(api, token, args.download, output)
    print(
        json.dumps(
            [
                {k: f[k] for k in ("remote", "bytes", "matches_hub_metadata")}
                for f in record["files"]
            ],
            indent=1,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
