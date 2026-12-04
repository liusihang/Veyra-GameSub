# GTA6Sub / GameSub 开发源码

本分支保存独立的 GameSub 后端、字幕制作与打包工具、警用 HUD 预览源码、歌词校对网页和测试。GameSub 从游戏音频定位电台、播客、歌曲和路人语音，再按原录音时间显示对应字幕。

Veyra 宿主按版本分开保存：

- [Veyra 2.2.2 集成](https://github.com/liusihang/Veyra-LocalizationPlus/tree/codex/bundle-subtitles-222)
- [Veyra 2.2.3 GameSub VFG r4](https://github.com/liusihang/Veyra-LocalizationPlus/tree/codex/veyra-2.2.3-gamesub-r4)

独立后端可用 `python -m pip install -r requirements.txt` 安装依赖，再用 `python -m gamesub --help` 查看命令。识别需要另配音频指纹及字幕数据库；公开简繁电台与播客字幕数据库在 [GTAVI-Radio-ZH](https://github.com/liusihang/GTAVI-Radio-ZH)。Veyra 打包脚本期望对应版本的宿主源码位于 `integrations/Veyra-GameSub`。r4 的配套数据版本见[便携资源清单](packaging/windows/veyra-2.2.3-r4.resources.json)。

歌词校对网站的运行命令见[开发说明](web/lyrics/README.md)，运行时通过 `--source` 和 `--state` 指定已有素材和工作目录。警用预览、播客面板和封面脚本使用外部原图、字体或录音；这些素材、渲染成品、数据库、运行库及安装包需另行提供。依赖真实素材的验收也需准备相应输入。
