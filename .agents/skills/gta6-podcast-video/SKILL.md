---
name: gta6-podcast-video
description: 在 GTA6Sub 项目中批量制作和验收 GTA VI 游戏内播客的 1080p 电台面板视频（覆盖 Drunk Kings、Final Act、Fuck, Marry, Murder、The Safe Trap、Vice City True Stories 全部 20 集），统一视觉规范、配置接入、手机端安全区校验与成片输出流程。
---

# GTA VI 播客电台面板成片规范与批量生产技能

本技能沉淀自 `Drunk Kings #402 - Family` A 版 v2.3 的多轮视觉评审与实测验收，适用于 `outputs/播客WAV/` 下全部 5 档节目、20 集播客视频的标准化连更。**任何新集或新节目都必须先复用通用引擎和本规范，严禁退回“暗黑圆角卡片 SaaS 仪表盘”风格，也严禁改动原始交付 WAV / SRT。**

---

## 一、核心引擎与目录约定

- **通用渲染引擎**：`scripts/render_podcast_panel.py`（模块位于 `scripts/podcast_panel/`）
- **Python 环境**：`/Users/liusihang/miniconda3/envs/bio-plot-py/bin/python`（含 Pillow、NumPy、fontTools，依赖系统 FFmpeg / FFprobe / fontconfig）
- **共享资产目录**：
  - 节目配置：`data/podcast-panel/shows/<show-slug>.json`（模板参照 `drunk-kings.json`，字段详解见 `data/podcast-panel/shows/README.md`）
  - 单集配置：`data/podcast-panel/episodes/<episode-slug>.json`（模板参照 `drunk-kings-402.json`）
  - 字体原件：`data/podcast-panel/fonts/`（随仓携带 `NotoSansCJKsc-Bold.otf` / `NotoSansCJKsc-Regular.otf`，见 `fonts/SOURCES.md`）
  - 游戏氛围底图：`data/podcast-panel/backdrops/`（见 `backdrops/SOURCES.md`）
  - 节目标识与头像：`data/podcast-panel/artwork/`、`data/podcast-panel/portraits/`（必须登记 `portraits/SOURCES.md`）

---

## 二、已锁定的视觉设计铁律（严禁走样）

### 1. 版式骨架（1920×1080，去 AI 卡片化）
- **严禁使用**：16px 圆角描边大卡片、`正在说话`/`中英双语`/`节目声波`/`双人接话`/`联合主持` 等胶囊药丸或说明书微标签、独立全宽声波条、贴底自定义进度条与时间戳、模糊外发光、漂浮星尘粒子、双人紫色声波、简笔画矢量小人头像。
- **报头极简规范**：
  - 顶部 `y: 0–8` 为全宽 `8px` 硬边 GTA VI 日落色带（Vice 粉前 45% → 火烈鸟粉 → 珊瑚橘 → 夕阳金）。
  - 报头左端（`x = 96`）依次排布：`56×56` 游戏内节目徽章 → 英文台名 → `1px` 竖隔线 → 中文台名。**同档节目各集统一使用同一枚经交叉核实的官方实机徽章**；徽章尚无可核实来源时，记录缺项，勿用替代标识冒充。
  - **报头右上角默认留白（`"header_meta": false`）**：不在画面右上角堆叠 `EP.402 FAMILY · 02/08 章节名`；章节信息统一写入 MP4 封装章节元数据（`--mode full` 自动内嵌）供 B 站分段展示。
- **多声道条（`y: 148–272`）**：
  - 按 `speakers` 数量自动等分 `1728px` 宽度（支持 **1 人独白 / 2 人双主持 / 3 人含嘉宾**，沟槽 `32px`）。
  - 每条声道内嵌右侧独立频段电平条，顶部 `4px` 实色灯带表达激活态。
- **贴身梗注槽（`y: 356–464`）**：平时完全留空不画框；有注释时在 `x = 140` 紧贴台词正上方整块淡入淡出 + 10px 轻移（**禁止半截裁切动画**），内置防单字/双字寡行校验。
- **对白主舞台（`y: 448–892`）**：
  - **单人**：左对齐 `x = 140`，紧贴 `6px` 角色色竖条与 `22px` 人名引标，垂直稳居黄金中段（`y = 468–840` 内居中偏上，绝不沉底留黑洞）。
  - **双人重叠接话**：按上方声道位置分左右两列阶梯排布（先说 `y = 470`，后接 `y = 542`），去掉行首多余破折号；**顶栏双声道与下方两列高亮必须 100% 同步**（主讲 100%，同框搭档保持 75% 次亮，绝不熄成死灰）。
- **B 站底部安全区（`y: 892–1080`，17.4%）**：强制留空避开手机与桌面播放器控件，仅在右下角 `y = 1036` 留极淡电台落款。

### 2. GTA VI Vice Pink 配色与底图规范
- **主色系**：粉紫暮色对角基底（`#2A1130 → #140B20 → #0E0C1C`）+ 报头 `#FF338B` 11% 晚霞薄晕 + 2% 静态细颗粒；次表面底板 `#22132D`；角色强调色默认 **Vice 火烈鸟粉 `#FF4D9A`**（CH 01）、**Vice 棕榈青 `#2EE6D6`**（CH 02）、**日落珊瑚橘 `#FF8A47`**（CH 03）；梗注/片头主题 `#FFC971`（左侧 4px 粉金渐变条）。
- **正文高对比防糊字铁律**：中文一律用 `#FFF5F9`、英文一律用 `#D2C2DA`，**严禁整句涂染高饱和彩色**（规避 B 站 H.264 4:2:0 压缩糊边）。
- **游戏氛围底图（`backdrop`）**：
  - **每集必须匹配一张与当集内容直接相关的 GTA VI 游戏截图，一集一景，不跨集复用底图。** 优先核查 Rockstar 官图、官方预告或公开实机，其次用已入库的本地实机帧。整幅画面不得有 HUD 或网站水印，严禁 AI 生成图。
  - 原图以 1920×1080 无损或高质量 WebP 入库；在 `backdrops/SOURCES.md` 记录逐集选图理由、官图直链或本地片段时间、无 HUD／水印核验。柔焦、暮色罩层、暗角均由引擎合成，按图调参。
  - **硬门槛**：全亮中文对整个对白区最亮像素的亮度对比度必须 **`≥ 13.0:1`**（引擎自动拦截不达标配置）。

### 3. GTA 官中风格字体规范
- 英文大标 / 主持名 / 字章：`Avenir Next Condensed Heavy`（回退 `Bold`）
- 中文主字幕 / 标题：`data/podcast-panel/fonts/NotoSansCJKsc-Bold.otf`（思源黑体官方原件）
- 梗注正文：`data/podcast-panel/fonts/NotoSansCJKsc-Regular.otf`
- 英文字幕正文：`Helvetica Neue Medium`
- 元数据与标签：`Menlo`
- 音乐符号（`♪` 等）：`Apple Symbols` 优先回退，引擎启动前强制扫描整集 SRT 确保 **0 缺字**。

### 4. 头像与素材真实性红线
- 严禁 AI 编造人物假脸，严禁退回几何矢量小人。
- 若有可核实的游戏内角色肖像，填入 `portrait` 与 `crop_focus`（说话态 100% 原彩，静默态 150ms 平滑降至 18% 饱和 / 42% 亮度），并在 `portraits/SOURCES.md` 登记来源；无核实肖像时显式写 `"portrait": null`，使用统一风格频道字章。

---

## 三、新集 / 新节目标准生产流程（4 步验收制）

1. **准备配置（不改引擎代码）**
   - 同节目新集：复制 `data/podcast-panel/episodes/drunk-kings-402.json`，更新 `srt`、`wav`（或响度统一版 `audio`）、`roles_json`、`chapters`、`notes`、`preview_timestamps` 与 `clip_segments`（删除旧集的 `role_overrides` 和 `dual_cue_order`，按本集实际重写）。复制同档节目配置为本集所用的 show JSON，保留已核实的 `show_artwork`，为本集单独设置 `backdrop`。
   - 新档节目（如 `Final Act`、`Fuck, Marry, Murder`、`The Safe Trap`、`Vice City True Stories`）：用 `data/podcast-panel/shows/drunk-kings.json` 作模板，设定 1–3 位 `speakers`，替换为该档节目核实过的 `show_artwork`，为首集另选底图；保持 `"header_meta": false`。
2. **先跑静帧预检（`--mode stills`，耗时 <5 秒）**
   ```bash
   /Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/render_podcast_panel.py \
     --episode data/podcast-panel/episodes/<episode>.json \
     --mode stills \
     --out-dir <episode-work-dir>/review
   ```
   检查 `preflight.json`（缺字 = 0、梗注寡行 = 0、底图对比度 ≥ 13:1、字幕底边 < 892）并目检 `review-board-v2.jpg` 与 `mobile-390-qa.jpg`（390×220 手机半屏 + 17% 底部安全区遮罩）。
3. **可选 15–22 秒动态切片复核（`--mode clip`）**
   针对含高频双人抢话或新节目首集，先跑 `--mode clip` 检查电平节奏、声道交接与梗注淡入淡出。
4. **在局域网 GPU 服务器 `em`（RTX 2080 Ti NVENC）一键渲染完整成片并抽帧终验（`--mode full`）**
   - **渲染算力红线**：**禁止在本机 Mac 跑整集长视频 CPU 软编**；一律通过 `scripts/render_on_em.py` 自动同步素材到局域网 `em`（`192.168.1.164`，SSH 别名 `em`，RTX 2080 Ti `h264_nvenc`）用 GPU 硬件加速编码，完成后自动拉回本机 `outputs/`。本机仅可跑 3 秒级的 `--mode stills` 静帧预检。
   ```bash
   /Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/render_on_em.py \
     --episode data/podcast-panel/episodes/<episode>.json \
     --mode full \
     --out-dir <episode-work-dir>/review \
     --output <final-mp4-path>
   ```
   - `render_on_em.py` 会自动调用 `em` 的 `~/gta6-render/.venv/bin/python` 与 RTX 2080 Ti `h264_nvenc`（`-preset p6 -tune hq -rc constqp -qp 16 -spatial-aq 1 -temporal-aq 1`），配合 **2× 矢量超采样字体渲染**、`scale=out_color_matrix=bt709:flags=lanczos+accurate_rnd+full_chroma_int`、完整 BT.709 三项标记、无损拷贝 `.m4a` 统一响度音轨与自动内嵌 MP4 章节元数据。
   - 成片完成后，用 `ffprobe` 核验时长、音视频流与章节数，并从最终 MP4 抽取片头/单人/双人/梗注/尾声 5 帧目检无异常即可交付。
   - **安全红线**：严禁修改 `outputs/播客WAV/` 下任何源 WAV / SRT，新渲染成片不得覆盖已归档的旧对比版本。
