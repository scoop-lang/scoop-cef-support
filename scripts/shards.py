#!/usr/bin/env python3
"""Share a generated CEF Ninja graph across one run's compile jobs."""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

if __package__:
    from .build import PLATFORMS
else:
    from build import PLATFORMS

PLAN = "cef-objects.txt"
# GN emits literal paths. Leave multi-output edges, PCHs, modules and other
# languages in the original graph, including when they build host tools.
OBJECT = re.compile(
    r"^build ((?:\$[ $:]|[^ \t:$\n])+\.(?:o|obj)): (?:[\w.-]+_)?(?:cc|cxx|objc|objcxx) "
    r"([^\n]+)\n(?:[ \t]+[^\n]*\n)*",
    re.MULTILINE,
)
INCLUDE = re.compile(r"^(subninja|include) (.+)$", re.MULTILINE)
WORD = re.compile(r"(?:\$[ $:]|[^ \t$])+")
ESCAPE = re.compile(r"\$([ $:])")
# These consumers need packed CEF resources, code_cache_generator (which
# links Blink), or make_top_domain_list_variables (which links net). Keep
# their complete edges in the final build, after the heavy objects arrive.
LATE = (
    "/cef/",
    "/code_cache_resources/",
    "/webui/util/",
    "/top_bucket_domains/",
)


def unescape(name: str) -> str:
    return ESCAPE.sub(r"\1", name).replace("\\", "/")


def manifest_text(out: Path, name: str) -> str:
    # Ninja accepts arbitrary bytes in command lines. Preserve them in the
    # shadow graph, including bytes outside UTF-8 in generated tool commands.
    return (out / unescape(name)).read_text(encoding="utf-8", errors="surrogateescape")


def objects(ninja: Path, out: Path, targets: list[str]) -> set[str]:
    data = subprocess.check_output(
        [ninja, "-t", "inputs", *targets], cwd=out, encoding="utf-8"
    )
    return {
        name.replace("\\", "/")
        for line in data.splitlines()
        if (name := line.strip("'\"")).endswith((".o", ".obj"))
    }


def aggregate(ninja: Path, out: Path, inputs: list[str], jobs: int) -> None:
    # Pass large target lists through the manifest, not the process command line.
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        manifest = Path(tmp) / "aggregate.ninja"
        manifest.write_text(
            "include build.ninja\nbuild cef-shard: phony " + " ".join(inputs) + "\n",
            encoding="utf-8",
        )
        subprocess.run(
            [ninja, "-f", manifest.relative_to(out), "-j", str(jobs), "cef-shard"],
            cwd=out,
            check=True,
        )


def common(ninja: Path, out: Path, targets: list[str], jobs: int) -> None:
    needed = objects(ninja, out, targets)
    dependencies = set()
    candidates = {}
    pending = ["build.ninja"]
    while pending:
        graph = manifest_text(out, pending.pop())
        pending.extend(m[2] for m in INCLUDE.finditer(graph))
        for match in OBJECT.finditer(graph):
            name = unescape(match[1])
            if name not in needed or any(marker in name for marker in LATE):
                continue
            # Do not hoist variables or continuations out of their GN scope.
            if "$" in ESCAPE.sub("", match[2]):
                continue
            candidates[name] = match[1]
            dependencies.update(WORD.findall(match[2]))
    dependencies.difference_update(("|", "||", "|@"))
    if not candidates:
        raise SystemExit("No single-output C/C++ compilation edges in the CEF graph")
    aggregate(ninja, out, sorted(dependencies), jobs)
    # Code generators and their support libraries are already in the snapshot.
    remaining = sorted(name for name in candidates if not (out / name).is_file())
    if not remaining:
        raise SystemExit("No objects left for compile jobs")
    print(f"{len(remaining)} objects to distribute from {len(needed)} required objects")
    (out / PLAN).write_text(
        "".join(candidates[name] + "\n" for name in remaining), encoding="utf-8"
    )


def part(dist: Path, index: int) -> Path:
    return dist / f"part-{index}.tar.zst"


def compile_part(
    ninja: Path, out: Path, jobs: int, selected: list[str], archive: Path
) -> None:
    aggregate(ninja, out, selected, jobs)
    archive.parent.mkdir(parents=True, exist_ok=True)
    with (
        archive.open("wb") as target,
        subprocess.Popen(
            ["zstd", "-q", "-1", "-c"], stdin=subprocess.PIPE, stdout=target
        ) as compressor,
    ):
        with compressor.stdin as pipe, tarfile.open(fileobj=pipe, mode="w|") as tar:
            for entry in selected:
                name = unescape(entry)
                path = out / name
                if path.is_symlink() or not path.is_file() or not path.stat().st_size:
                    raise SystemExit(f"Missing or invalid compiled object: {name}")
                tar.add(path, arcname=name, recursive=False)
        if compressor.wait():
            raise SystemExit(f"Failed to compress {archive}")


def restore(out: Path, selected: list[str], archive: Path) -> None:
    with subprocess.Popen(["zstd", "-qdc", archive], stdout=subprocess.PIPE) as decoder:
        with decoder.stdout as pipe, tarfile.open(fileobj=pipe, mode="r|") as tar:
            for entry in selected:
                name = unescape(entry)
                member = tar.next()
                if (
                    not member
                    or member.name != name
                    or not member.isfile()
                    or not member.size
                ):
                    raise SystemExit(
                        f"Expected regular nonempty object {name} in {archive}"
                    )
                dest = out / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as source, dest.open("wb") as target:
                    shutil.copyfileobj(source, target)
            if tar.next():
                raise SystemExit(f"Unexpected extra files in {archive}")
            pipe.read()
        if decoder.wait():
            raise SystemExit(f"Failed to decompress {archive}")


def link(
    ninja: Path, out: Path, targets: list[str], jobs: int, selected: list[str]
) -> None:
    # Write shadow manifests only for files that contain imported edges or
    # reference another shadow file. Ninja resolves includes relative to cwd.
    pending = set(selected)
    with tempfile.TemporaryDirectory(dir=out) as tmp:

        def omit(match: re.Match) -> str:
            if match[1] not in pending:
                return match[0]
            pending.remove(match[1])
            return ""

        def rewrite(name: str) -> str:
            source = manifest_text(out, name)
            text = INCLUDE.sub(lambda m: m[1] + " " + rewrite(m[2]), source)
            text = OBJECT.sub(omit, text)
            if text == source:
                return name
            dest = Path(tmp) / unescape(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8", errors="surrogateescape")
            return Path(tmp).name + "/" + name

        manifest = rewrite("build.ninja")
        if pending:
            raise SystemExit(
                f"Imported object absent from current graph: {min(pending)}"
            )
        subprocess.run(
            [ninja, "-f", manifest, "-j", str(jobs), *targets], cwd=out, check=True
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["common", "compile", "link"])
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("-j", "--jobs", type=int, required=True)
    parser.add_argument("--index", type=int)
    parser.add_argument("--count", type=int)
    parser.add_argument("--dist", type=Path)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("jobs must be positive")
    work = args.work.resolve()
    src = work / "chromium/src"
    _, arch, extra = PLATFORMS[sys.platform, platform.machine().lower()]
    out = src / "out" / f"Release_GN_{arch}"
    ninja = src / "third_party/ninja" / ("ninja.exe" if os.name == "nt" else "ninja")
    tools = work / "depot_tools"
    os.environ["DEPOT_TOOLS_UPDATE"] = "0"
    os.environ["PATH"] = os.pathsep.join(
        (str(tools), str(tools / "python-bin"), os.environ["PATH"])
    )
    if os.name == "nt":
        os.environ["DEPOT_TOOLS_WIN_TOOLCHAIN"] = "0"
    targets = ["cefclient", *extra]
    if args.stage == "common":
        common(ninja, out, targets, args.jobs)
        return
    entries = (out / PLAN).read_text(encoding="utf-8").splitlines()
    if args.dist is None or not args.count or not 1 <= args.count <= len(entries):
        parser.error(
            "specify --dist and a positive --count no greater than the object count"
        )
    if args.stage == "compile":
        if args.index is None or not 0 <= args.index < args.count:
            parser.error("specify --index in [0, count)")
        compile_part(
            ninja,
            out,
            args.jobs,
            entries[args.index :: args.count],
            part(args.dist, args.index),
        )
    else:
        for index in range(args.count):
            restore(out, entries[index :: args.count], part(args.dist, index))
        link(ninja, out, targets, args.jobs, entries)


if __name__ == "__main__":
    main()
