# 播客电台面板配置与接入指南

> 完整视觉规范、设计红线与 20 集标准验收流程见项目技能：`.agents/skills/gta6-podcast-video/SKILL.md`。

## 运行环境
- 引擎：`scripts/render_podcast_panel.py`
- 推荐解释器：`/Users/liusihang/miniconda3/envs/bio-plot-py/bin/python`（Python 3.11+、Pillow、NumPy、fontTools + 系统 FFmpeg / FFprobe / fontconfig）
- 中文字体随仓携带于 `data/podcast-panel/fonts/`（`NotoSansCJKsc-Bold.otf` / `NotoSansCJKsc-Regular.otf`，许可与校验见 `../fonts/SOURCES.md`）；英文字体走 macOS 系统字库（`Avenir Next Condensed Heavy`、`Helvetica Neue Medium`、`Menlo`、`Apple Symbols`）。

## 节目级配置（`data/podcast-panel/shows/<show>.json`）
以 `drunk-kings.json` 为标准样板，核心字段说明：

| 字段 | 说明 | 默认/锁定建议 |
| :--- | :--- | :--- |
| `name_en` / `name_zh` | 报头英文/中文节目名 | 必填，左对齐锚定报头 |
| `show_artwork` | 官方实机节目徽章（56×56 放报头最左端 `x=96`） | 同档节目各集必须共用同一枚经交叉核实的徽章；尚无可核实素材时记录缺项 |
| `header_meta` | 是否在报头右上角显示 `EP.xxx · 01/08 章节名` | **默认 `false`（关闭）**，保持顶栏极简，章节改写进 MP4 元数据 |
| `radio_subtitle` | 右下角安全区极淡电台落款 | 如 `GTA VI · VICE CITY RADIO`，可设空字符串关闭 |
| `fonts` | 按角色覆盖字体：`display` / `zh` / `body` / `en` / `mono` / `symbol` / `unicode` | 默认沿用 `drunk-kings.json` 的 GTA 官中风格组合 |
| `backdrop` | 当集的游戏截图配置：`image` / `blur_sigma` / `image_opacity` / `veil_opacity` / `vignette` | 每集必填，一集一景；全对白区中文最低对比度低于 `13:1` 会自动报错拦截 |
| `palette` | 全部渐变、薄晕、颗粒、底板、文字与角色色 token | 沿用 Vice Pink 粉暮主调；可按节目微调 |
| `speakers` | 1–3 位说话者数组（`id` / `name` / `channel_label` / `color` / `slot_color` / `portrait` / `crop_focus` / `crop_scale`） | 自动等分 `1728px`；无核实游戏内人物照时填 `"portrait": null` 用频道字章 |

**每集必须匹配与本集内容直接相关的无 HUD GTA VI 游戏截图，一集一景，不跨集复用；同档节目统一使用同一枚经交叉核实的官方实机徽章。** 同档新集复制 show JSON，保留徽章路径，替换为本集底图并据图调参。截图须来自 Rockstar 官方截图、预告、公开实机或仓库已有实机片段，无网站水印，禁用 AI 生成图。将官图直链或本地片段时间、选图理由和核验结果写入 [底图来源登记](../backdrops/SOURCES.md)。

## 单集配置（`data/podcast-panel/episodes/<episode>.json`）
复制 `drunk-kings-402.json` 并按本集替换：
1. `show`、`srt`、`wav`、可选 `audio`（统一响度版）与 `roles_json` 均按单集 JSON 相对路径解析。
2. `chapters`（`[{"start": 秒数, "title": "章节名"}]`）：即使画面右上角关闭了 `header_meta`，`--mode full` 仍会自动将章节写入最终 MP4 元数据供 B 站分段使用。
3. `notes`（`[{"start", "end", "title", "text"}]`）：按需梗注，引擎自动防单字/双字寡行并校对不超 `1160×108` 槽位。
4. 双人接话由 SRT 对话破折号与 `roles_json` 自动识别，无需硬编码 cue 编号；仅对非默认先后顺序的少数 cue 在 `dual_cue_order` 中覆盖。切勿沿用上一集的 `role_overrides` 与时间点。

## 标准命令

```bash
# 1. 静帧 + 390px 手机安全区压测（< 5 秒）
/Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/render_podcast_panel.py \
  --episode data/podcast-panel/episodes/drunk-kings-402.json \
  --mode stills \
  --out-dir 'outputs/Drunk-Kings-402-视频试片/制作/v2-review'

# 2. 15-22 秒动态切片预览（含过渡抽帧）
/Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/render_podcast_panel.py \
  --episode data/podcast-panel/episodes/drunk-kings-402.json \
  --mode clip \
  --out-dir 'outputs/Drunk-Kings-402-视频试片/制作/v2-review'

# 3. 推荐：在局域网 GPU 服务器 `em`（RTX 2080 Ti NVENC）一键渲染完整成片并自动拉回本机
/Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/render_on_em.py \
  --episode data/podcast-panel/episodes/drunk-kings-402.json \
  --mode full \
  --out-dir 'outputs/Drunk-Kings-402-视频试片/制作/v2-review' \
  --output 'outputs/Drunk-Kings-402-视频试片/Drunk-Kings-402-Family_A-电台面板-v2.mp4'
```
