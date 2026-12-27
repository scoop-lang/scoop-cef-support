# CEF 延迟归还帧

补丁基于 [CEF 8900448](https://github.com/chromiumembedded/cef/tree/89004482e7003e635a6178275ac8c294c1512103)，匹配 Chromium 158.0.8127.108。改动集中在 CEF 的四个文件，无需为这个功能改写 Chromium 的代码。

[原版 OnAcceleratedPaint](https://github.com/chromiumembedded/cef/blob/8900448/include/cef_render_handler.h#L149-L171) 的纹理只在回调期间有效。[视频消费端](https://github.com/chromiumembedded/cef/blob/8900448/libcef/browser/osr/video_consumer_osr.cc) 在回调结束后发送 Done，允许 Viz 复用像素。单独持有 IOSurface、DXGI 句柄或 dma-buf 的引用无法阻止生产者改写这块内存。

这里的零拷贝指 CEF 已交付的共享资源 到 Skia 采样这一段。上游 [Chromium Viz 的离屏捕获](https://github.com/chromium/chromium/blob/158.0.8127.108/components/viz/service/frame_sinks/video_capture/frame_sink_video_capturer_impl.cc#L1177-L1202) 仍可能把合成结果写入捕获表面。

## 生命周期

1. 实验性回调 `OnAcceleratedPaintWithFrame` 同时传递纹理元数据和 `CefAcceleratedPaintFrame`。帧对象持有原始共享缓冲区句柄和归还通知。旧 API 或返回 false 的处理器走原来的回调。
2. 消费者在回调内复制必要的元数据，保留帧对象。macOS 使用 IOSurface，Linux 使用 dma-buf，Windows 使用 DXGI 共享句柄。主画面和菜单弹层拥有独立的帧。未使用的帧在被替换时即可归还。
3. 以可见矩形采样，保留帧对象直到 GPU 读完。在 Scoop 中，这个时机由 `scoop.graphics` 的 `NativeGpuImageOwner.release` 通知。其他消费者也可以用各自图形 API 的完成通知。
4. 最后一个引用可以在任意线程释放。CEF 把析构切回 UI 线程，发送一次 Done。退出时先卸载视图，继续驱动消息循环，等待浏览器关闭和未归还的共享帧释放，再调用 `CefShutdown`。

## SDK 一致性

这个回调使用 CEF 的实验性 API。由 [构建脚本](../scripts/build.py) 调用 CEF 上游工具重生成版本、C API 和 C++ wrapper。消费者同时使用产物中的头文件、wrapper 源码和动态库。CMake 构建 wrapper 时去掉显式 `api_version`，使用 CEF 的实验性 API 默认值。只向官方 SDK 复制新头文件会造成二进制布局不匹配。

## 验证共享路径

构建完成后可在同级的 `scoop-cef` 仓库运行 `python3 scripts/test.py --offline --require-deferred`。首次下载 Scoop 包时移除 `--offline`。测试对主画面与菜单逐帧检查来源，任何软件回退或额外纹理复制都将失败。此验证需要能显示和聚焦窗口的桌面，以及支持相应导入路径的 GPU。
