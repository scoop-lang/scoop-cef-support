"""Build, split and link a real Ninja graph in separate workspaces."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import shards

MANIFEST = """\
rule cxx
  command = clang++ -MD -MF $out.d -c $in -o $out
  deps = gcc
  depfile = $out.d
rule host_cc
  command = clang++ -MD -MF $out.d -c $in -o $out
  deps = gcc
  depfile = $out.d
rule link
  command = clang++ $in -o $out
rule generate
  command = ./generator > $out
rule prepare
  command = touch $out
build obj/gen.o: host_cc generator.cc
build generator: link obj/gen.o
build generated.h: generate generator
build stamp: prepare
build obj/first.o: cxx first.cc | generated.h || stamp
  source_file_part = first.cc
  source_name_part = first
build obj/second.obj: host_cc second.cc
build obj/unrelated.o: cxx missing.cc
build cache.h: generate generator || obj/first.o
build obj/ui/webui/resources/code_cache_resources/late.o: cxx late.cc | cache.h
build cefclient: link obj/first.o obj/second.obj obj/ui/webui/resources/code_cache_resources/late.o
build chrome_sandbox: phony
"""


@unittest.skipUnless(
    sys.platform in ("darwin", "linux")
    and all(shutil.which(tool) for tool in ("clang++", "ninja", "zstd")),
    "requires a POSIX shell, clang++, ninja and zstd",
)
class ShardTest(unittest.TestCase):
    def test_link_uses_every_object_from_an_independent_compile_job(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "shared workspace"
            src = work / "chromium/src"
            ninja = src / "third_party/ninja/ninja"
            ninja.parent.mkdir(parents=True)
            ninja.symlink_to(shutil.which("ninja"))
            arch = "arm64" if sys.platform == "darwin" else "x64"
            out = src / "out" / f"Release_GN_{arch}"
            out.mkdir(parents=True)
            (out / "build.ninja").write_text("subninja toolchain.ninja\n")
            manifest = b"# toolchain \xc3\n" + MANIFEST.encode()
            (out / "toolchain.ninja").write_bytes(manifest)
            (out / "unreferenced.ninja").write_bytes(b"include missing.ninja\n")
            (out / "generator.cc").write_text(
                '#include <cstdio>\nint main() { puts("#define ANSWER 42"); }\n'
            )
            (out / "first.cc").write_text(
                '#include "generated.h"\nint answer() { return ANSWER; }\n'
            )
            (out / "second.cc").write_text(
                "int answer(); int cached(); int main() { return answer() == cached() ? 0 : 1; }\n"
            )
            (out / "late.cc").write_text(
                '#include "cache.h"\nint cached() { return ANSWER; }\n'
            )
            dist = root / "parts"
            command = [
                sys.executable,
                shards.__file__,
                "-j",
                "2",
                "--dist",
                dist,
                "--count",
                "2",
                "--work",
            ]
            subprocess.run([*command, work, "common"], check=True)
            self.assertEqual(
                (out / shards.PLAN).read_text().splitlines(),
                ["obj/first.o", "obj/second.obj"],
            )
            self.assertTrue((out / "generated.h").is_file())
            self.assertTrue((out / "stamp").is_file())
            self.assertTrue((out / "obj/gen.o").is_file())
            self.assertFalse((out / "cache.h").exists())
            for index in range(2):
                checkout = root / f"worker{index}"
                shutil.copytree(work, checkout, symlinks=True)
                subprocess.run(
                    [*command, checkout, "compile", "--index", str(index)], check=True
                )
            self.assertFalse((out / "obj/first.o").exists())
            result = subprocess.run(
                [*command, work, "link"], check=True, capture_output=True, text=True
            )
            self.assertIn(" -c late.cc ", result.stdout)
            self.assertNotIn(" -c first.cc ", result.stdout)
            self.assertNotIn(" -c second.cc ", result.stdout)
            subprocess.run([out / "cefclient"], check=True)
            self.assertEqual((out / "toolchain.ninja").read_bytes(), manifest)
            with self.assertRaisesRegex(SystemExit, "second.obj"):
                shards.restore(out, ["obj/second.obj"], dist / "part-0.tar.zst")
