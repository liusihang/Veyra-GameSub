# Veyra 2.2.2 RadioSub.3 NVIDIA / AMD 完整组件版

基于 `v2.2.2`（`52481824847b6ad20c9872af1fa3575ff8b74141`）和此前的 GameSub.2 集成，重新在 GitHub Windows runner 编译。只回移字幕库选择、便携版目录解析及其测试，其他播放器与渲染代码保持 2.2.2 基线。

- 启用 PS5 Remote Play、Moonlight / Sunshine、Xbox 家庭串流。
- 官方 2.2.2 AMD 运行包的 NR、FSR、XeSS、HIP 模型与运行文件逐项保持原哈希。
- NVIDIA 版保留官方 2.2.2 的 DLSS / NR、VFG、VFX 超分、HDR 运行组件与模型。复用已通过原生测试的同一份跨显卡程序及着色器，CI 比较源码与依赖后再次运行 NVIDIA 成品字幕自检；AMD 与对应依赖源码资产保持不变。
- RIFE 运行库、两套模型和许可与已有 2.2.2 打包脚本的固定版本一致。
- 保留粉红色电台/播客前缀、三种字幕位置、三档字号、短暂失锁时的当前句保留及 Shift+F7。
- 支持外部 `Radio_library_CHS.sqlite`、`Radio_library_CHT.sqlite` 和旧名 `library.sqlite`；程序包不带数据库或游戏音频。
- 不将 2.2.3 新增的 AMD VFG 移入本版本。AMD FRC 沿用系统 AMD 驱动提供的 AMF 接口。

GitHub CI 核对实际编译宏、运行原生协议/模拟主机/字幕测试和 Python 后端测试，并使用发行包内的程序与 Python 环境再次完成合成音频到字幕自检。对应应用、FFmpeg、Chiaki 与网络依赖源码随发行提供。软件自检不等同于真实主机和显卡验收。

解压后，将已有 SQLite 字幕库放到根目录 `GameSub` 中，再运行 `Veyra.exe`。官方应用自动更新关闭，数据库更新独立于软件。

另有 `WithSubtitles` 完整包，直接向已编译的 AMD / NVIDIA 成品 ZIP 加入 2026-12-03-r3 简体、繁体数据库，无需重新编译。两库各含 5,056 条识别音轨、33,397 条字幕，完整解压即可使用；数据库仍可单独替换更新。
