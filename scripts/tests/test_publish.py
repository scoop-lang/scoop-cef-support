"""Exercise SDK selection and publication without contacting GitHub."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import compile_runs, release, release_runs

TAG = "v158.0.7-scoop.1"
COMMIT = "a" * 40
REPO = "test/cef"
PUBLISH = release.build.ROOT / ".github/scripts/publish.sh"


class BuildRunsTest(unittest.TestCase):
    def test_three_distinct_run_ids_or_none(self):
        inputs = dict.fromkeys(release.TARGETS, "")
        self.assertEqual(release_runs.select_runs(inputs), {})
        inputs.update(macosarm64="11", linux64="22")
        for value in ["", "0", "11", "-1", "33/main"]:
            with self.subTest(value=value), self.assertRaises(SystemExit):
                release_runs.select_runs({**inputs, "windows64": value})
        inputs["windows64"] = "33"
        self.assertEqual(release_runs.select_runs(inputs), inputs)

    def setUp(self):
        self.run_data = {
            "id": 42,
            "repository": {"full_name": REPO},
            "head_repository": {"full_name": REPO},
            "head_branch": "main",
            "head_sha": COMMIT,
            "event": "workflow_dispatch",
            "path": ".github/workflows/compile.yml",
            "conclusion": "success",
        }

    @patch("subprocess.check_output")
    def test_only_successful_same_repo_main_compiles(self, command):
        for key, value in {
            "id": 41,
            "repository": {"full_name": "other/repo"},
            "head_repository": {"full_name": "fork/cef"},
            "head_branch": "feature",
            "head_sha": "not-a-commit",
            "event": "pull_request",
            "path": ".github/workflows/ci.yml",
            "conclusion": "failure",
        }.items():
            with (
                self.subTest(key=key),
                self.assertRaisesRegex(SystemExit, "linux64 run 42"),
            ):
                command.return_value = json.dumps({**self.run_data, key: value})
                release_runs.verify_run(REPO, "linux64", "42")

    @patch("subprocess.check_output")
    def test_resume_only_missing_parts_of_a_partial_matrix(self, command):
        def respond(args, **kwargs):
            if args[0] == "git":
                return ""
            path = args[-1].split("/")
            if path[-1].startswith("artifacts"):
                names = {
                    "42": ["common-macosarm64", "part-macosarm64-0", "part-linux64-2"],
                    "43": [f"part-macosarm64-{i}" for i in (1, 2, 3, 4)],
                }[path[-2]]
                return json.dumps(
                    {
                        "artifacts": [
                            *({"name": name, "expired": False} for name in names),
                            {"name": "part-macosarm64-1", "expired": True},
                        ]
                    }
                )
            return json.dumps(
                {**self.run_data, "id": int(path[-1]), "conclusion": "cancelled"}
            )

        command.side_effect = respond
        choose = compile_runs.select_parts
        self.assertEqual(choose(REPO, "macosarm64", ["42"], "4,2"), ([2, 4], {0: "42"}))
        self.assertEqual(
            choose(REPO, "macosarm64", ["42"], ""), ([1, 2, 3, 4], {0: "42"})
        )
        indices, parts = choose(REPO, "macosarm64", ["42", "43"], "")
        self.assertEqual(indices, [])
        self.assertEqual(parts, {0: "42", 1: "43", 2: "43", 3: "43", 4: "43"})
        for runs, requested in [
            (["43"], ""),
            ([], "3"),
            (["42"], "0"),
            (["42"], "5"),
            (["42"], "-1"),
        ]:
            with (
                self.subTest(runs=runs, shards=requested),
                self.assertRaises(SystemExit),
            ):
                choose(REPO, "macosarm64", runs, requested)

    @patch("subprocess.check_output")
    def test_build_inputs_must_match_but_unrelated_ci_changes_are_allowed(
        self, command
    ):
        command.side_effect = [json.dumps(self.run_data), ""]
        release_runs.verify_run(REPO, "linux64", "42")
        diff = command.call_args.args[0]
        self.assertEqual(diff[:6], ["git", "diff", "--name-only", COMMIT, "HEAD", "--"])
        self.assertEqual(
            set(diff[6:]),
            {
                "scripts/build.py",
                "scripts/shards.py",
                "scripts/release.py",
                "patches",
                ":!patches/windows-link",
                ".github/actions/host",
                ".github/scripts/windows.ps1",
            },
        )
        command.side_effect = [json.dumps(self.run_data), ""]
        release_runs.verify_run(REPO, "windows64", "42", partial=True)
        self.assertIn(":!patches/windows-link", command.call_args.args[0])
        command.side_effect = [
            json.dumps(self.run_data),
            "patches/windows-link/instance-tracer.patch\n",
        ]
        with self.assertRaisesRegex(SystemExit, "instance-tracer.patch"):
            release_runs.verify_run(REPO, "windows64", "42")
        self.assertNotIn(":!patches/windows-link", command.call_args.args[0])
        command.side_effect = [json.dumps(self.run_data), "patches/cef.patch\n"]
        with self.assertRaisesRegex(SystemExit, "patches/cef.patch"):
            release_runs.verify_run(REPO, "linux64", "42")

    @patch("subprocess.run")
    def test_collect_exact_platform_and_tag(self, command):
        expected = release.asset(TAG, "linux64")
        with tempfile.TemporaryDirectory() as temp:
            dist = Path(temp)
            for names in [
                [],
                [release.asset(TAG, "windows64")],
                [release.asset("v158.0.7", "linux64")],
                [expected, "extra"],
                [expected],
            ]:

                def download(args, check, names=names):
                    self.assertEqual(
                        args[:9],
                        [
                            "gh",
                            "run",
                            "download",
                            "42",
                            "--repo",
                            REPO,
                            "--name",
                            "sdk-linux64",
                            "--dir",
                        ],
                    )
                    for filename in names:
                        (Path(args[-1]) / filename).touch()

                command.side_effect = download
                with self.subTest(names=names):
                    if names == [expected]:
                        release_runs.download(REPO, "linux64", "42", TAG, dist)
                        self.assertTrue((dist / expected).is_file())
                    else:
                        with self.assertRaisesRegex(SystemExit, "sdk-linux64"):
                            release_runs.download(REPO, "linux64", "42", TAG, dist)


FAKE_GH = """#!/usr/bin/env bash
set -eu
echo "$*" >> "$TRACE"
case "$1 $2" in
  "api repos/test/cef/git/matching-refs/tags/$TAG") echo "$REFS";;
  "api --method") test "$3" = POST;;
  "api repos/test/cef/commits/refs/tags/$TAG") echo "$LIVE_COMMIT";;
  "release create") cat >> "$TRACE";;
  *) exit 10;;
esac
"""

MANUAL = {
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_REF": "refs/heads/main",
    "PUBLISH": "true",
}


@unittest.skipUnless(
    all(shutil.which(command) for command in ["jq", "bash", "sha256sum"]),
    "needs jq, bash and sha256sum",
)
class PublishTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        gh = self.root / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        self.trace = self.root / "trace"
        self.trace.touch()
        dist = self.root / "dist"
        dist.mkdir()
        lines = []
        for target in sorted(release.TARGETS):
            name = release.asset(TAG, target)
            data = name.encode()
            (dist / name).write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            lines.append(f"{digest}  {name}\n")
        (dist / "SHA256SUMS").write_text("".join(lines), encoding="ascii")

    def invoke(self, *, success=False, **env):
        process = subprocess.run(
            ["bash", str(PUBLISH)],
            cwd=self.root,
            check=False,
            capture_output=True,
            text=True,
            env={
                "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
                "TRACE": str(self.trace),
                "REFS": json.dumps([{"ref": f"refs/tags/{TAG}"}]),
                "TAG": TAG,
                "COMMIT": COMMIT,
                "LIVE_COMMIT": COMMIT,
                "CEF": release.build.CEF_VERSION,
                "CHROMIUM": release.build.CHROMIUM,
                "GH_REPO": REPO,
                "GITHUB_SHA": COMMIT,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": f"refs/tags/{TAG}",
                **env,
            },
        )
        self.assertEqual(
            process.returncode == 0, success, process.stderr + process.stdout
        )
        return self.trace.read_text()

    def test_dry_run_and_untrusted_refs_never_call_github(self):
        for env in [
            {**MANUAL, "PUBLISH": "false"},
            {**MANUAL, "GITHUB_REF": "refs/heads/feature"},
            {**MANUAL, "GITHUB_SHA": "b" * 40},
            {"GITHUB_REF": "refs/tags/other"},
            {"GITHUB_EVENT_NAME": "pull_request"},
        ]:
            with self.subTest(env=env):
                self.assertEqual(self.invoke(**env), "")

    def test_modified_archive_stops_before_writes(self):
        (self.root / "dist" / release.asset(TAG, "linux64")).write_bytes(b"changed")
        self.assertEqual(self.invoke(**MANUAL, REFS="[]"), "")

    def test_existing_tag_must_match_target(self):
        for env in [{}, MANUAL]:
            trace = self.invoke(**env, LIVE_COMMIT="b" * 40)
            self.assertNotIn("POST", trace)
            self.assertNotIn("release create", trace)

    def test_manual_publish_creates_only_missing_exact_tag(self):
        prefix_match = json.dumps([{"ref": f"refs/tags/{TAG}-other"}])
        trace = self.invoke(success=True, **MANUAL, REFS=prefix_match)
        self.assertIn(
            f"POST repos/{REPO}/git/refs -f ref=refs/tags/{TAG} -f sha={COMMIT}", trace
        )
        self.assertLess(trace.index("POST"), trace.index("/commits/refs/tags/"))
        self.assertLess(
            trace.index("/commits/refs/tags/"), trace.index("release create")
        )

    def test_publish_existing_tag_with_three_verified_sdks(self):
        for env in [{}, MANUAL]:
            self.trace.write_text("")
            trace = self.invoke(success=True, **env)
            self.assertNotIn("POST", trace)
            self.assertIn(f"release create {TAG}", trace)
            self.assertIn(f"SHA256SUMS --verify-tag --target {COMMIT}", trace)
            for target in release.TARGETS:
                self.assertIn(release.asset(TAG, target), trace)
            self.assertIn(f"CEF {release.build.CEF_VERSION}", trace)
            self.assertIn(f"Chromium {release.build.CHROMIUM}", trace)
            self.assertIn("sha256sum -c SHA256SUMS", trace)


if __name__ == "__main__":
    unittest.main()
