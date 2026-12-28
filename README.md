# scoop-cef-support

在 macOS、Linux 和 Windows 的本机构建机上，从 Chromium 源码构建带[延迟还帧接口](patches/README.md)的 CEF minimal SDK。输出包含 CEF 本体、运行资源、头文件、CMake 文件和匹配的 C++ wrapper 源码。构建过程无需 Scoop、Skia 或应用仓库。

| 主机 | SDK 目录名 | 附加构建目标 |
| --- | --- | --- |
| macOS ARM64 | `macosarm64` | Framework |
| Linux x86-64 | `linux64` | `chrome_sandbox` |
| Windows x64 | `windows64` | `bootstrap` 和 `bootstrapc` |

版本固定为 [CEF 158.0.7，提交 8900448](https://github.com/chromiumembedded/cef/tree/89004482e7003e635a6178275ac8c294c1512103) 和 [Chromium 158.0.8127.108](https://chromium.googlesource.com/chromium/src/+/refs/tags/158.0.8127.108)。[depot_tools 版本](https://github.com/chromiumembedded/cef/blob/89004482e7003e635a6178275ac8c294c1512103/CHROMIUM_BUILD_COMPATIBILITY.txt) 跟随这次 CEF 提交。补丁改动 CEF 的渲染处理器及离屏捕获代码，保留原版回调。

## 准备

按 [CEF 构建说明](https://chromiumembedded.github.io/cef/branches_and_building) 准备 Git、Python 3、curl、tar 和编译依赖。需要可访问 GitHub、Chromium Git、Google Storage 和 CIPD。使用短路径的独立工作区，预留数百 GB 的 SSD 空间。上游工具会修改工作区内的 Chromium、CEF 和 depot_tools。脚本不更改全局 Git 设置。

- macOS 需要完整 Xcode。先用 `xcrun metal --version` 检查 Metal 工具链，缺少时执行 `xcodebuild -downloadComponent MetalToolchain`。
- Linux 使用 Chromium 的 amd64 sysroot。参见 [Linux 构建依赖](https://chromium.googlesource.com/chromium/src/+/refs/tags/158.0.8127.108/docs/linux/build_instructions.md)。
- Windows 使用 Git for Windows、带 ATL 的本地 Visual Studio C++ 工具链和 64 位 Python。脚本从 Git 的 `usr/bin` 查找 `patch.exe`，仅对本次构建添加路径。Windows 11 系统 tar 在解包官方源码时可能无法读取个别文件名，脚本在工作目录中选用 CEF 自带的 Python 解包分支。这个 Chromium 版本指定 [Windows SDK 10.0.28000.0 和 Debugging Tools](https://github.com/chromium/chromium/blob/158.0.8127.108/build/vs_toolchain.py)。非默认的 VS 2026 安装位置可通过 `vs2026_install` 指定。

## 构建

在对应平台的仓库根目录运行。首次执行会下载并校验约 4 GB 的官方源码压缩包，再通过 CEF 的 [automate-git.py](https://github.com/chromiumembedded/cef/blob/89004482e7003e635a6178275ac8c294c1512103/tools/automate/automate-git.py) 解包和拉取依赖。可用 `-j` 限制并行编译任务数。

三个平台默认生成非组件 Release，设置 `symbol_level=0`、`is_official_build=true`、`use_thin_lto=true` 和 `chrome_pgo_phase=2`。配置前，Chromium 的 `tools/update_pgo_profiles.py` 根据源码中的 `chrome/build/{mac-arm,linux,win64}.pgo.txt` 下载当前平台的 PGO 数据。主库沿用 CEF 默认的 ThinLTO 链接级别 O0，编译阶段保留优化。自定义 `GN_DEFINES` 会覆盖整组默认参数。

Windows 使用源码包时，脚本会将遮挡 `python3.exe` 的 Linux 解释器改名为 `python3.elf`，并按 Chromium 的 `DEPS` 补齐源码包缺少的 gperf、DirectX-Headers、multimedia-redirection、webauthn 和 Perl。已准备好的工作区会复用这些依赖。

```sh
# macOS 或 Linux
python3 scripts/build.py --work "$HOME/cef158"
```

```powershell
# Windows
python scripts/build.py --work D:\cef158
```

这个版本的 CEF 在 Windows 非组件开发构建中启用 Chromium 的 `InstanceTracer`。释放跟踪记录时，分配器回调可能再次进入同一个追踪器，导致启动挂起。[Windows 补丁](patches/windows-link/instance-tracer.patch)在锁内取出记录、在锁外销毁，保留实例追踪和内存保护功能。本地 `all` 和 `build` 在调用 Ninja 前应用补丁，托管构建在最终链接阶段应用并重新编译该对象文件。

| 子命令 | 工作内容 |
| --- | --- |
| `all` | 默认。准备、构建、打包、检查产物 |
| `prepare` | 下载版本匹配的源代码和工具，生成工作区，应用补丁 |
| `configure` | 执行 `prepare` 后生成 GN / Ninja 构建文件，供分片编译使用 |
| `build` | 从已准备的工作区生成项目，增量编译并打包 |
| `package` | 从已有 Release 构建目录再生成 SDK |
| `verify` | 检查 SDK 的平台库、匹配版本和延迟还帧接口 |

重新执行时指定相同的 `--work`。源码已解压但同步依赖或 hooks 中断时重跑 `prepare`。构建阶段的失败可直接重跑 `build`。已有官方源码包可用 `--archive /path/to/chromium-158.0.8127.108.tar.xz`。已有匹配的上游目录时，`--work` 指向同时包含 `depot_tools` 和 `chromium/src/cef` 的父目录。源码压缩包和构建中间文件保留在工作区内，便于增量构建。

## 使用产物

SDK 默认位于 `.build/<平台>/cef-deferred_minimal`。使用 `--output` 可改变这个 SDK 目录的父目录。把整个 SDK 交给应用，保留 `LICENSE.txt` 和 `CREDITS.html`。脚本默认启用 `generate_about_credits=true` 生成 Chromium 的第三方声明。设置自己的 `GN_DEFINES` 时也应保留该选项。在同级的 `scoop-cef` 仓库中，`scripts/build.py` 会自动识别本机 SDK。若两仓库未并排存放，显式指定 `--sdk` 或 `CEF_ROOT`。

```sh
python3 scripts/build.py verify
cd ../scoop-cef
python3 scripts/test.py --require-deferred
```

SDK 目录可单独保留。在删除专用临时工作区前确认 SDK 已输出到工作区以外。

## 持续集成和发布

[CI](.github/workflows/ci.yml) 在主分支和 PR 中检查固定版本的 CEF 上游、补丁、分片编译与 SDK 打包脚本。三个平台均使用 GitHub 托管运行器构建。[发布说明](docs/release.md) 介绍怎样分阶段编译、复用成功的平台构建、演练发布和校验下载的 SDK。SDK 通过 GitHub Releases 分发，[scoop-cef](https://github.com/scoop-lang/scoop-cef) 独立发布 Scoop 库。

## 许可

本仓库的原创代码可按 [MIT](LICENSE-MIT) 或 [Apache-2.0](LICENSE-APACHE) 许可使用。上游 CEF、Chromium 和随附依赖保留各自的许可，详见 SDK 中的 `LICENSE.txt` 与 `CREDITS.html`。
