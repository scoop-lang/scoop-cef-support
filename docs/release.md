# 发布 CEF SDK

[构建脚本](../scripts/build.py) 固定 CEF `158.0.7`、提交 `89004482e7003e635a6178275ac8c294c1512103` 和 Chromium `158.0.8127.108`。Git 标签使用 `v158.0.7`。同一上游版本再次发布补丁时，可加 `-scoop.1`、`-scoop.2` 等后缀。后缀由英文字母和数字组成，可用点或连字符分段。升级上游时同时更新构建脚本、补丁和版本测试。

每个 Release 都有 `SHA256SUMS` 和三个压缩包。以首个版本为例。

| 主机 | Release 资产 |
| --- | --- |
| Apple silicon Mac | `scoop-cef-v158.0.7-chromium-158.0.8127.108-macosarm64.tar.gz` |
| Linux x86-64 | `scoop-cef-v158.0.7-chromium-158.0.8127.108-linux64.tar.gz` |
| Windows x64 | `scoop-cef-v158.0.7-chromium-158.0.8127.108-windows64.tar.gz` |

每份归档解包后都有同名根目录 `cef-deferred_minimal/`，需分别解压。带后缀时，文件名中的 `v158.0.7` 整段替换成对应标签，例如 `v158.0.7-scoop.1`。下载时保留 SDK 的 `LICENSE.txt` 和 `CREDITS.html`。

## 用 GitHub Actions 构建和发布

需要查看三种托管运行器的磁盘、内存和工具版本时，单独执行 `gh workflow run ci.yml --ref main`。发布流程会运行脚本测试和补丁检查，复用已编译的 SDK 时无需再申请三个平台的运行器来列出环境信息。

[发布工作流](../.github/workflows/release.yml) 使用 GitHub 托管运行器和仓库内建的 `GITHUB_TOKEN`。推送指向 `main` 历史中某个提交的 `v*` 标签会自动构建并发布。手动运行仅允许选择 `main`，默认只构建和校验，保留 `checksums-<尝试次数>` 产物。下面的命令会启动一次演练。

```sh
gh workflow run release.yml --ref main -f tag=v158.0.7 -f publish=false
```

默认情况下，工作流并行调用三次 [compile.yml](../.github/workflows/compile.yml)。也可以按下面的步骤独立构建各平台，最后合并发布。

### 从已有 Release 重新打包

仅调整打包方式时，可以用 `repack_from` 指定同一 CEF 版本的已发布标签。新旧标签必须不同，`patches/` 必须相同，同时留空三个编译运行 ID。以下命令演练重新打包，正式发布时将 `publish` 改为 `true`。

```sh
gh workflow run release.yml --ref main -f tag=v158.0.7-scoop.1 -f repack_from=v158.0.7 -f publish=false
```

工作流跳过 Chromium 编译，下载各平台原始归档，按原版 `SHA256SUMS` 核对后，在 macOS 和 Linux 上分别精简符号并重新打包。Windows 归档只更改文件名。后续沿用完整发布流程的解包、校验和发布后回读检查。

### 分阶段构建

1. [prepare.yml](../.github/workflows/prepare.yml) 在各平台下载固定的 Chromium 和 CEF，应用补丁，生成 GN / Ninja 构建文件。源码、工具和构建图一起保存为 `source-<平台>`。
2. [compile.yml](../.github/workflows/compile.yml) 的 `common` 作业编译代码生成器，并把公共依赖、生成文件和 Ninja 构建记录存入 `common-<平台>`。
3. 同一工作流的 `compile` 矩阵将剩余的单输出 C、C++ 和 Objective-C 编译任务分配给多台同平台运行器。每个分片只上传分配给它的目标文件。最后 `link` 作业收齐分片，按原始依赖关系构建剩余目标、链接并生成 `sdk-<平台>`。

例如，单独构建 Linux 版可执行以下两条命令。在第一条返回的运行页面确认对应平台已成功，再把运行 ID 填入 `SOURCE_RUN`。也可直接执行第二条并省略 `source_run`，由它自动准备源码。

```sh
gh workflow run prepare.yml --ref main -f target=linux64
gh workflow run compile.yml --ref main -f target=linux64 -f tag=v158.0.7 -f source_run="$SOURCE_RUN"
```

将 `linux64` 换成 `macosarm64` 或 `windows64` 可构建另外两个平台。用 `prepare.yml` 的 `target=all` 可让三个平台共用同一个准备运行 ID。源码、公共依赖和分片在 Actions 里保留两天，完整 SDK 保留七天。遇到临时错误可用 `gh run rerun "$RUN_ID" --failed` 重试失败的作业和依赖它的作业。

### 补编缺失的分片

如果某些分片未分配到运行器，其他分片还在编译，可以先用 `shards` 只补编缺失的分片。分片编号从 0 开始。以下以 macOS 的第 4 号分片为例，`BUILD_RUN` 是生成 `common-macosarm64` 的运行 ID。准备源代码时如果未单独调用 `prepare.yml`，这两条命令都省略 `source_run`。

```sh
gh workflow run compile.yml --ref main -f target=macosarm64 -f tag=v158.0.7 \
  -f source_run="$SOURCE_RUN" -f resume_runs="$BUILD_RUN" -f shards=4

# Once both runs have finished, use the second run ID as PART_RUN.
gh workflow run compile.yml --ref main -f target=macosarm64 -f tag=v158.0.7 \
  -f source_run="$SOURCE_RUN" -f resume_runs="$BUILD_RUN,$PART_RUN"
```

带 `shards` 的运行只保存分片。省略 `shards` 会计算仍缺少的分片，补齐后链接 SDK。如果所有分片都已上传，则直接链接。只复用本仓库 `main` 分支中构建输入匹配、尚未过期的产物。发布时使用最终生成 SDK 的运行 ID。

### 复用成功的平台构建

如果已分别手动运行过三个平台的 `compile.yml`，先用下面的命令找出同一标签对应的三个成功运行，记录各自的 `databaseId`。

```sh
gh run list --workflow compile.yml --branch main --event workflow_dispatch \
  --status success --json databaseId,displayTitle,headSha
```

将各平台的 ID 分别填入下列环境变量。三个 ID 必须同时提供，且来自本仓库的 `main` 分支。请在 SDK 产物过期前使用。

```sh
gh workflow run release.yml --ref main -f tag=v158.0.7 -f publish=false \
  -f macosarm64_run="$MACOSARM64_RUN" -f linux64_run="$LINUX64_RUN" \
  -f windows64_run="$WINDOWS64_RUN"
```

工作流会逐项比较构建提交与待发布提交的 `scripts/build.py`、`patches/`、`scripts/release.py`、`scripts/shards.py`、`.github/actions/host/` 和 `.github/scripts/windows.ps1`。其中 `patches/windows-link/` 只影响 Windows 的最终链接，更新该目录后可复用原有公共产物与分片，重新运行 Windows 链接作业。构建输入有差异时会列出文件，需重建对应平台。每份 `sdk-<平台>` 产物必须只含对应标签、Chromium 版本和平台的一个压缩包。

手动正式发布时，将命令中的 `publish=false` 改为 `publish=true`。三个包全部通过解包检查并复核 SHA-256 后，工作流才会为本次运行启动时的 `main` 提交创建标签。已有标签必须指向该提交。工作流创建 GitHub Release，上传三个包和 `SHA256SUMS`，再从 Release 下载全部文件，与发布前的校验和比较并重新解包检查。

## 打包一个平台

先按 [README](../README.md#构建) 生成 SDK，再为对应平台运行下面的一条命令。Windows 命令行可把 `python3` 换成 `python`。

```sh
python3 scripts/release.py pack --strip --tag v158.0.7 --target macosarm64
python3 scripts/release.py pack --strip --tag v158.0.7 --target linux64
python3 scripts/release.py pack --strip --tag v158.0.7 --target windows64
```

默认读取 `.build/<平台>/cef-deferred_minimal`，将归档写入 `.build/dist/`。可用 `--sdk` 指定 SDK 根目录，用 `--dist` 指定输出目录。不同版本分别存放。已有 SDK 保持原样，归档中的 macOS Framework 可执行文件、动态库和 Linux 库及沙箱保留运行所需的模式位。

GitHub Actions 在各平台打包时启用 `--strip`。macOS 用 `xcrun strip -x` 去掉 Framework 主库和附带动态库中的本地符号，应用打包时仍需按从内到外的顺序签名。Linux 用 `strip --strip-unneeded` 处理共享库和 `chrome-sandbox`。Windows 的 DLL、EXE 和导入库保持原样。手动打包时省略 `--strip` 可保留原有符号。

脚本核对 `include/cef_version.h` 中的 CEF 完整版本、Git 提交和 Chromium 版本。它还检查延迟还帧的 C++ 接口、C API 与 wrapper，CMake 文件、平台运行库、资源和第三方声明。macOS 需要完整 Framework 及 Libraries 和 Resources，Linux 需要 `chrome-sandbox` 和 `libcef.so`，Windows 需要 `libcef.dll`、`libcef.lib`、`bootstrap.exe` 和 `bootstrapc.exe`。

## 校验三个平台

将同一版本的三个压缩包放在一个目录下，使用 Python 3.12 或更新版运行。检查过程在临时目录内依次解包，只有全部通过才写入 `SHA256SUMS`。

```sh
python3 scripts/release.py check --tag v158.0.7 --dist .build/dist
```

要在本地复核已发布的版本，可从仓库根目录执行下面的命令。`--verify-checksums` 对照下载的校验和进行检查，不会覆盖该文件。

```sh
tag=v158.0.7
gh release download "$tag" -D ".build/downloads/$tag" -p '*.tar.gz' -p SHA256SUMS
python3 scripts/release.py check --tag "$tag" --dist ".build/downloads/$tag" --verify-checksums
```
