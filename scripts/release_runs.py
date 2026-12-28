"""Select successful GitHub-hosted builds and collect their CEF SDKs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

from . import release

BUILD_INPUTS = (
    "scripts/build.py",
    "patches",
    "scripts/release.py",
    "scripts/shards.py",
    ".github/actions/host",
    ".github/scripts/windows.ps1",
)


def select_runs(inputs: dict[str, str]) -> dict[str, str]:
    if not any(inputs.values()):
        return {}
    if not all(re.fullmatch(r"[1-9][0-9]*", value) for value in inputs.values()):
        raise SystemExit("Supply all three numeric compile run IDs or leave all empty")
    if len(set(inputs.values())) != len(release.TARGETS):
        raise SystemExit("Each platform must have a distinct compile run ID")
    return inputs


def verify_run(repo: str, target: str, run_id: str, *, partial: bool = False) -> None:
    run = json.loads(
        subprocess.check_output(["gh", "api", f"repos/{repo}/actions/runs/{run_id}"])
    )
    sha = run.get("head_sha", "")
    if not (
        str(run.get("id")) == run_id
        and (run.get("repository") or {}).get("full_name") == repo
        and (run.get("head_repository") or {}).get("full_name") == repo
        and run.get("head_branch") == "main"
        and run.get("event") == "workflow_dispatch"
        and run.get("path") == ".github/workflows/compile.yml"
        and (partial or run.get("conclusion") == "success")
        and re.fullmatch("[a-f0-9]{40}", sha or "")
    ):
        raise SystemExit(
            f"{target} run {run_id} must be a matching compile.yml "
            f"workflow_dispatch on {repo} main"
        )
    inputs = BUILD_INPUTS
    # Only the final Windows link consumes this patch. Configured source and
    # object shards can be reused when the patch changes, but a finished
    # Windows SDK must have been linked with the release version.
    if target != "windows64" or partial:
        inputs = (*inputs, ":!patches/windows-link")
    changes = subprocess.check_output(
        ["git", "diff", "--name-only", sha, "HEAD", "--", *inputs], text=True
    )
    if changes:
        raise SystemExit(
            f"{target} run {run_id} has different build inputs:\n{changes}"
        )


def download(repo: str, target: str, run_id: str, tag: str, dist: Path) -> None:
    name = release.asset(tag, target)
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        subprocess.run(
            [
                "gh",
                "run",
                "download",
                run_id,
                "--repo",
                repo,
                "--name",
                f"sdk-{target}",
                "--dir",
                temp,
            ],
            check=True,
        )
        sdk = Path(temp) / name
        if list(Path(temp).iterdir()) != [sdk] or not sdk.is_file():
            raise SystemExit(f"Expected only {name} in sdk-{target} from run {run_id}")
        sdk.rename(dist / name)


def repack(repo: str, target: str, source: str, tag: str, dist: Path) -> None:
    name = release.asset(source, target)
    destination = dist / release.asset(tag, target)
    with tempfile.TemporaryDirectory(dir=dist) as temp:
        subprocess.run(
            [
                "gh",
                "release",
                "download",
                source,
                "--repo",
                repo,
                "--pattern",
                name,
                "--pattern",
                "SHA256SUMS",
                "--dir",
                temp,
            ],
            check=True,
        )
        archive = Path(temp) / name
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        sums = (Path(temp) / "SHA256SUMS").read_text(encoding="ascii").splitlines()
        if f"{digest}  {name}" not in sums:
            raise SystemExit(f"Unexpected SHA-256 for {name}")
        if target == "windows64":
            archive.rename(destination)
            return
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(temp, filter="data")
        release.pack(Path(temp) / release.SDK, tag, target, dist, strip=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["plan", "download", "repack"])
    args = parser.parse_args()
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = os.environ["TAG"]
    release.validate_tag(tag)
    source = os.environ.get("REPACK_FROM", "")
    runs = select_runs(
        {target: os.environ[f"{target.upper()}_RUN"] for target in release.TARGETS}
    )
    if args.command == "plan":
        if source:
            release.validate_tag(source)
            if source == tag or runs:
                raise SystemExit("Repack to a different tag without compile run IDs")
            subprocess.run(
                [
                    "git",
                    "diff",
                    "--exit-code",
                    f"refs/tags/{source}",
                    "HEAD",
                    "--",
                    "patches",
                ],
                check=True,
            )
        for target, run_id in runs.items():
            verify_run(repo, target, run_id)
        mode = "repack" if source else "reuse" if runs else "compile"
        print(f"mode={mode}")
        print(f"cef={release.build.CEF_VERSION}")
        print(f"chromium={release.build.CHROMIUM}")
    else:
        dist = Path("dist")
        dist.mkdir(exist_ok=True)
        if args.command == "repack":
            repack(repo, os.environ["PLATFORM"], source, tag, dist)
            return
        for target in release.TARGETS:
            download(
                repo, target, runs.get(target, os.environ["GITHUB_RUN_ID"]), tag, dist
            )


if __name__ == "__main__":
    main()
