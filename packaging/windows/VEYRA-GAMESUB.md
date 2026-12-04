# 本地打包 Veyra GameSub Edition

2026-12-04 源码已使用可选 Qt Quick 显示包。`scripts/package_windows.py` 和宿主的 `scripts/gamesub/stage_runtime.py` 自动将当前显示代码放入 `GameSub/ui/`；完整打包器要求新的 HUD 宿主属性并携带该目录，具体显示文件不再随宿主的 `qml/Veyra/` 部署。只更新显示或后端代码时，使用 `integrations/Veyra-GameSub/scripts/gamesub/package_hud.py`，见[显示包说明](../../integrations/Veyra-GameSub/scripts/gamesub/HUD.md)。需要先构建包含加载入口的新宿主，不能把独立显示 ZIP 直接用于旧 EXE。

从 [Veyra v2.2.2 正式发布](https://github.com/Likely7/Veyra-NRVideo/releases/tag/v2.2.2) 获取需要的 NVIDIA/AMD 便携 ZIP 和 `SHA256SUMS.txt`。使用真实编译的 GameSub 版 `veyra_qml_ui.exe` 和同一次构建的 `shaders/`。后端 ZIP 必须已包含 `veyra-worker` 命令。本轮宿主源码来自 `integrations/Veyra-GameSub`（[源码 Fork](https://github.com/liusihang/Veyra-GameSub)），源代码补丁以官方 `main` 的 `f8e88cd` 为基线；二进制运行库仍用正式发布的 v2.2.2 包。两者之间的上游提交只改了文档和图表。

从项目根目录执行。可将下例中的 `NVIDIA` 改为 `AMD`；同一个原生宿主可使用不同 GPU 供体运行库。下例同时允许 OpenSSL 与 libass 的本地运行库，脚本只打入 EXE 导入及其依赖实际需要的 DLL；未启用 libass 的构建可省略相应两项。

先从同一份项目源码制作后端：`python3 scripts/package_windows.py --db outputs/GameSub-library.sqlite --output local/veyra-build/GameSub-sync-Windows-x64.zip`（首次需准备 Windows 嵌入运行时和 wheels；参见该脚本的 `--prepare`）。随后再将它与宿主一起打包，打包器会逐个核对 Python 模块，拒绝混入旧版后端。

```sh
python3 scripts/package_veyra_gamesub.py \
  --donor local/veyra-build/downloads/Veyra-2.2.2-NVIDIA-win64-portable.zip \
  --sha256sums local/veyra-build/downloads/SHA256SUMS.txt \
  --exe local/veyra-build/out/veyra_qml_ui.exe \
  --backend local/veyra-build/GameSub-sync-Windows-x64.zip \
  --extra-runtime-dir local/veyra-build/ossl/Library/bin \
  --extra-licenses-dir openssl=local/veyra-build/ossl/info/licenses \
  --extra-runtime-dir local/veyra-build/ass/bin \
  --extra-licenses-dir libass=local/veyra-build/ass/licenses
```

脚本校验供体的发布摘要和文件，拒绝旧版官方 EXE、与当前翻译目录不匹配的 EXE 及旧后端。QML 放在 `qml/Veyra/`；翻译目录由 Qt 直接打进 EXE。按官方 GPU 供体对应的清单同步当前构建产出的着色器并校验输出。只有着色器源码完全未改且有明确需求时，才使用 `--reuse-donor-shaders`。要先核对输入而不生成 ZIP，追加 `--check-inputs`。

包在 `dist/` 中单独生成，根目录平铺，解压后直接运行 `veyra_qml_ui.exe`。只有新宿主，不部署供体启动器、更新器和更新信任文件。`GameSub/` 保留本地指纹库、字幕、Python 程序和运行库，不含 GTA 原声、归档、旧版设置与演示素材。随包保留上游和各组件许可说明、作为对应源码的补丁，以及再构建说明。此包用于私下测试；没有发布或签名为 Veyra 官方版本。
