"""Select previous CEF object shards and compile just the missing ones."""

from __future__ import annotations

import json
import os
import re
import subprocess

from . import release, release_runs

HOSTS = {
    "macosarm64": ("xcode-27", 3, 5),
    "linux64": ("ubuntu-24.04", 4, 6),
    "windows64": ("windows-2025", 4, 12),
}


def select_parts(
    repo: str, target: str, runs: list[str], shards: str
) -> tuple[list[int], dict[int, str]]:
    count = HOSTS[target][2]
    previous = {}
    for position, run in enumerate(runs):
        if not re.fullmatch(r"[1-9][0-9]*", run):
            raise SystemExit(f"Invalid compile run ID: {run}")
        # A failed or running matrix can have finished individual shards.
        release_runs.verify_run(repo, target, run, partial=True)
        result = subprocess.check_output(
            ["gh", "api", f"repos/{repo}/actions/runs/{run}/artifacts?per_page=100"]
        )
        names = {a["name"] for a in json.loads(result)["artifacts"] if not a["expired"]}
        if position == 0 and f"common-{target}" not in names:
            raise SystemExit(f"Missing common-{target} in run {run}")
        for index in range(count):
            if f"part-{target}-{index}" in names:
                previous[index] = run
    missing = [i for i in range(count) if i not in previous]
    if shards:
        if not runs or not re.fullmatch(r"[0-9]+(,[0-9]+)*", shards):
            raise SystemExit("Provide resume_runs and comma-separated shard indices")
        selected = sorted({int(i) for i in shards.split(",")})
        if not set(selected).issubset(missing):
            raise SystemExit(f"Select only missing shard indices from {missing}")
        return selected, previous
    return missing, previous


def main() -> None:
    target = os.environ["PLATFORM"]
    release.validate_tag(os.environ["TAG"])
    resume = os.environ.get("RESUME_RUNS", "")
    runs = resume.split(",") if resume else []
    indices, parts = select_parts(
        os.environ["GITHUB_REPOSITORY"], target, runs, os.environ.get("SHARDS", "")
    )
    runner, jobs, count = HOSTS[target]
    print(f"runner={runner}")
    print(f"jobs={jobs}")
    print(f"count={count}")
    print(f"indices={json.dumps(indices)}")
    print(f"common={runs[0] if runs else os.environ['GITHUB_RUN_ID']}")
    print(f"parts={json.dumps(parts)}")


if __name__ == "__main__":
    main()
