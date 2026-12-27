# 发布 CEF SDK

[构建脚本](../scripts/build.py) 固定 CEF `158.0.7`、提交 `89004482e7003e635a6178275ac8c294c1512103` 和 Chromium `158.0.8127.108`。Git 标签使用 `v158.0.7`。同一上游版本再次发布补丁时，可加 `-scoop.1`、`-scoop.2` 等后缀。后缀由英文字母和数字组成，可用点或连字符分段。升级上游时同时更新构建脚本、补丁和版本测试。

每个 Release 都有 `SHA256SUMS` 和三个压缩包。以首个版本为例。

| 主机 | Release 资产 |
| --- | --- |
| Apple silicon Mac | `scoop-cef-v158.0.7-chromium-158.0.8127.108-macosarm64.tar.gz` |
| Linux x86-64 | `scoop-cef-v158.0.7-chromium-158.0.8127.108-linux64.tar.gz` |
| Windows x64 | `scoop-cef-v158.0.7-chromium-158.0.8127.108-windows64.tar.gz` |

每份归档解包后都有同名根目录 `cef-deferred_minimal/`，需分别解压。带后缀时，文件名中的 `v158.0.7` 整段替换成对应标签，例如 `v158.0.7-scoop.1`。下载时保留 SDK 的 `LICENSE.txt` 和 `CREDITS.html`。

## 打包一个平台

先按 [README](../README.md#构建) 生成 SDK，再为对应平台运行下面的一条命令。Windows 命令行可把 `python3` 换成 `python`。

```sh
python3 scripts/release.py pack --tag v158.0.7 --target macosarm64
python3 scripts/release.py pack --tag v158.0.7 --target linux64
python3 scripts/release.py pack --tag v158.0.7 --target windows64
```

默认读取 `.build/<平台>/cef-deferred_minimal`，将归档写入 `.build/dist/`。可用 `--sdk` 指定 SDK 根目录，用 `--dist` 指定输出目录。不同版本分别存放。已有 SDK 保持原样，归档中的 macOS Framework 可执行文件、动态库和 Linux 库及沙箱保留运行所需的模式位。

脚本核对 `include/cef_version.h` 中的 CEF 完整版本、Git 提交和 Chromium 版本。它还检查延迟还帧的 C++ 接口、C API 与 wrapper，CMake 文件、平台运行库、资源和第三方声明。macOS 需要完整 Framework 及 Libraries 和 Resources，Linux 需要 `chrome-sandbox` 和 `libcef.so`，Windows 需要 `libcef.dll`、`libcef.lib`、`bootstrap.exe` 和 `bootstrapc.exe`。

## 校验三个平台

将同一版本的三个压缩包放在一个目录下，使用 Python 3.12 或更新版运行。检查过程在临时目录内依次解包，只有全部通过才写入 `SHA256SUMS`。

```sh
python3 scripts/release.py check --tag v158.0.7 --dist .build/dist
```

[发布工作流](../.github/workflows/release.yml) 使用 GitHub 托管运行器构建和验证。要在本地复核已发布的版本，可从仓库根目录执行下面的命令。`--verify-checksums` 对照下载的校验和进行检查，不会覆盖该文件。

```sh
tag=v158.0.7
gh release download "$tag" -D ".build/downloads/$tag" -p '*.tar.gz' -p SHA256SUMS
python3 scripts/release.py check --tag "$tag" --dist ".build/downloads/$tag" --verify-checksums
```
