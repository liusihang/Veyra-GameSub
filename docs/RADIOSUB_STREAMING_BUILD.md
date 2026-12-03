# RadioSub.2 串流构建

基线为已发布的 `v2.2.3-RadioSub`（`156252af85dc55376df77f4d95af20fe0cf0823d`）。
本版启用 PS5 Remote Play、Moonlight / Sunshine 与 Xbox 家庭串流，保留现有字幕库接口、显示样式和官方 2.2.3 NVIDIA 组件。

构建在 `.github/workflows/windows-build.yml` 的 GitHub Windows runner 上执行。依赖仍使用项目已有的固定提交及补丁；`scripts/ci/fetch-streaming.py` 验证 Chiaki 和 Moonlight 原始源码及子模块，Xbox 使用现有 vcpkg overlay。主程序及依赖构建并发为 2，原生测试单项超时 300 秒。

`scripts/ci/build-streaming.py` 在配置后核对三项串流编译宏与现有 GPU 功能宏，构建并执行原生协议、模拟主机、DPAPI 档案、字幕策略和字幕绘制测试。测试不连接真实主机。

`scripts/ci/package-streaming.py` 以 SHA-256 固定的官方 2.2.3 NVIDIA 包为供体，替换本次编译的主程序、启动器和着色器，保留官方 GPU 组件并核对其原始校验值。GameSub 的 Python 运行时复用此前的发布包，应用代码使用当前提交；RIFE 使用同版本的已验证运行组件。最终成品不包含字幕数据库、游戏音频或用户配置。

打包后使用程序自带 `--gamesub-self-test` 接口，将合成的 48 kHz PCM 送入音频分接、重采样和字幕进程，检查译文匹配及暂停清除。数据库仅用于这项临时测试，生成发行 ZIP 前移除。

发行同时提供应用源码、固定的 Chiaki/Moonlight 源码（含递归子模块）、Xbox 库原始源码归档和打包配方，以及已有的 FFmpeg 和 Remote Play 依赖源码附件。`BUILD-INFO.json` 记录提交、CI run、已编译功能和验证范围。

真实 PS5 / PC / Xbox 连接、重连、显卡增强效果及端到端字幕同步需要实机验收。CI 成功不代表这些硬件验证已经完成。字幕识别读取串流解码后的共用 PCM 路径，继续支持外部 `Radio_library_CHS.sqlite`、`Radio_library_CHT.sqlite` 和 `library.sqlite`。

如果仅打包失败，可以在手动运行 workflow 时传入 `native_run`，复用该次保存的原生成品。流程要求原生编译、协议测试、后端测试及包内自检均已成功，并逐项检查当前提交与编译提交的应用源码、依赖与编译参数没有变化；`BUILD-INFO.json` 分别记录原生提交和打包提交。重新打包仍需再次通过音频到字幕自检。

Chiaki 含供其他平台使用的目录符号链接，源码归档直接读取 Git 对象并保留链接，避免 Windows 文件访问权限影响对应源码交付。

## AMD 发行包

手动运行时选择 `gpu_package=AMD`，并传入同版已验证的 `native_run`。AMD 与 NVIDIA 使用相同的跨显卡主程序；发行流程以官方 2.2.3 AMD 便携包为供体，保留其 AMD NR、AMD VFG DirectML/ORT 与模型、FSR、XeSS 组件，额外提供通用的 RIFE 和 GameSub 运行时。不会从 NVIDIA 供体复制 CUDA VFG 运行库。

AMD 打包核对主程序实际包含 DirectML VFG 实现，复用上游的 AMD VFG 文件与五个着色器检查，并再次运行包内音频到字幕自检。成功后将 AMD 便携包、对应源码和独立的 `SHA256SUMS-AMD.txt` 加到同一 Release，所有此前的 NVIDIA 与源码附件保持原哈希。
