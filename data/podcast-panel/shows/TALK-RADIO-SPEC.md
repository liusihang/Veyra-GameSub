# GTA VI 电台谈话系列（15 集 × 双版本）统一制作与验收规范

> 本文档为 `outputs/电台谈话Opus/` 全部 **5 档节目、15 集、30 支成片（原版 + 国内 B 站审查版）** 的唯一制作标准。所有 Codex Worker 必须严格遵循。

---

## 一、硬性红线（绝不可违背）

1. **源文件绝对只读**：严禁修改 `outputs/电台谈话Opus/`、`dist/`、`outputs/播客WAV/`、`outputs/彼岸-双语精校-2026-12-01/` 下任何文件；验收必须核对本集源 `.opus` 与 `.srt` 的 SHA-256 前后不变。
2. **严禁本地 CPU 全集编码**：所有完整成片（`--mode full`）**必须**使用 `scripts/render_on_em.py --mode full` 在局域网 GPU 服务器 `em`（RTX 2080 Ti `h264_nvenc`）渲染（脚本已内置 `flock /tmp/gta6-nvenc.lock` 自动排队，安全并发）。本地 Mac 仅跑 `censor_talk_radio.py` 和 `--mode stills`。
3. **严禁 AI 生图或伪造徽章**：`portrait: null`，报头左侧统一使用引擎内置 **方案 A 矢量广播铭牌 `station_badge`**（`THE WIPE` 或 `WKTT`）；背景底图必须采用已分配的 **Rockstar 官方无 HUD 4K 截图** 缩至 1920×1080 无损 WebP，**一集一景零重复**，对白区最低中文对比度 `≥ 13.0:1`。
4. **并行防冲突**：Worker **禁止修改** `data/podcast-panel/backdrops/SOURCES.md` 与引擎代码；将本集底图来源、参数、实测对比度与 SHA-256 写入本集 `验收报告.md`，由协调者最终统一归档。
5. **标准 Python 解释器**：`/Users/liusihang/miniconda3/envs/bio-plot-py/bin/python`。

---

## 二、双版本审查口径（国内 B 站放宽定稿版）

每集产出两个完整成片：**原版**（原始双语字幕 + 原始音频两遍 −16 LUFS 归一化）与 **审查版**（中文精准打码 + 毫秒级词级 `bi` 消音 + 两遍 −16 LUFS 归一化）。

### 审查版只拦截两类明显红线（放宽原则）
1. **明显的露骨性器官 / 性行为 / 色情描写**（含西语露骨词）：
   - 器官：`鸡巴 / 阴茎 / 生殖器 / 包皮 / 小鸡鸡 / 命根子 / 小嫩穴 / 阴蒂 / 阳具 / 奶子（露骨）/ 蛋蛋（露骨）/ 精液 / 屁眼（性行为语境）`
   - 露骨性行为/色情服务：`做爱 / 打炮 / 操（性行为义，如“操你的敌人”“操尸体”）/ 性奴 / 性高潮 / 口交 / 吹箫 / 肛交 / 走后门 / 群交 / 射精 / 射出来 / 打飞机 / 猛干 / 前戏 / 看片（色情）/ 妓女` 等。
2. **明显的敏感政治 / 现实国家与群体敏感表达 / 涉政暴力 / 涉毒**：
   - 如：`非法移民（驱逐/枪击语境）/ 买中国宝宝 / 社会主义恶魔 / 独裁者 / 暴君 / 示威者 / 抗议的大学生 / 器官储藏柜 / 人权 / 恐怖分子 / 法西斯 / 纳粹 / 可卡因 / 海洛因 / 冰毒` 等。

### 明确放开（绝不打码、不哔声）
- **一切口头语气词与普通脏话**：`他妈 / 他妈的 / 操（纯感叹词如“天哪，操”）/ 混蛋 / 狗娘养的 / 婊子 / 傻逼 / 傻屌 / 窝囊废 / 怂包 / 算个屁 / 狗屁 / 屎 / 尿 / 揍人` 等全部保留；
- **一切非露骨的感情/调侃/节目人设词**：`性感 / 性治疗师 / 性欲 / 性解放 / 地牢 / 鞭子 / 处女 / 睡过 / 恋足 / 调情` 等全部保留。

### 审查版技术参数（`scripts/censor_talk_radio.py`）
- `beep_hz: 1000`、`beep_dbfs: -18.0`、`pad_ms: 25`、`fade_ms: 12`、`merge_gap_ms: 90`
- **中文行**：仅把命中词替换为等长星号（如 `**` / `***`）；**英文/西语行保持原文不改**（`en_replace` 留空）。
- **章节名与梗注**：不得包含明显违禁词，保证 B 站分段与画面注条过审安全。
- 若整集确实没有任何明显性/政治/涉毒红线（极少见），`entries` 可为空或仅含实际命中项，但仍需产出 `统一响度-审查版.m4a` 与 `censor-audit.md`。

---

## 三、双电台视觉规范与 5 档色板模板

- `header_meta: false`（顶栏极简，章节统一写入 MP4 元数据）
- 字体统一沿用：
  ```json
  "fonts": {
    "display": ["Avenir Next Condensed:style=Heavy", "Avenir Next Condensed:style=Bold"],
    "zh": {"file": "../fonts/NotoSansCJKsc-Bold.otf"},
    "body": {"file": "../fonts/NotoSansCJKsc-Regular.otf"},
    "en": "Helvetica Neue:style=Medium",
    "symbol": "Apple Symbols"
  }
  ```
- **动态来电栏（`slot_segments`）必填**：每集必须通读台词，精准划分每通来电/嘉宾/记者/台呼的时间段，在 episode JSON 中配置 `slot_segments`（注意：3 通道时每槽宽 555px，通道 `name` 建议不超过 11 个英文字符，如 `BASTION` / `ISABELLA` / `BRITTANY`，避免超宽报错；2 通道每槽宽 848px 可容更长人名）。

### 5 档节目配色与铭牌定稿

1. **Ask Dr. Nita《妮塔医生问诊》**（THE WIPE）
   - 直接复制 `data/podcast-panel/shows/talk-ask-dr-nita-01.json`，仅替换 `backdrop.image`（及必要时微调 `image_opacity`/`veil_opacity`/`vignette` 使对比度 `≥ 13.5:1`）。
2. **El Otro Lado《彼岸》**（THE WIPE）
   - `name_en`: `"EL OTRO LADO"`，`name_zh`: `"彼岸"`，`radio_subtitle`: `"GTA VI · THE WIPE TALK RADIO"`
   - `station_badge`: `{"lines": ["THE", "WIPE"], "sub": "TALK", "bg": "#1B102B", "accent": "speaker_1", "border": "rgba(196, 152, 255, 115)"}`
   - 调色板（幽紫星象通灵风）：
     - `background_start`: `#221033`, `background_gradient`: `[[0, "background_start"], [0.58, "#120B21"], [1, "#0B0A18"]]`
     - `header_halo`: `{"color": "#9B4DFF", "opacity": 0.13, "height": 220}`, `sunset_coral`: `#F59E56`
     - `sunset_gradient`: `[[0, "#8B3DFF"], [0.46, "#C054E8"], [0.76, "sunset_coral"], [1, "#FFD27D"]]`
     - `headline_gradient`: `[[0, "#FFE099"], [0.5, "#C982FF"], [1, "#9B4DFF"]]`
     - `board`: `#1D132C`, `idle_strip`: `#35234E`, `ruler`: `"rgba(198, 166, 255, 62)"`
     - `ivory`: `#FBF7FF`, `muted`: `#CCC2DE`, `note_text`: `#ECE5F5`, `theme`: `#F5C065`, `note_stamp`: `#3A1F52`
     - `speaker_1`: `#B469FF`（`speaker_1_slot`: `#31184D`），`speaker_2`: `#3CE6C8`（`speaker_2_slot`: `#103435`），`speaker_3`: `#FFB65C`（`speaker_3_slot`: `#3E2912`）
   - 说话人：`enrique`（`HOST` / `ENRIQUE` / `E`）+ `caller`（动态来电 `LINE 1..N`）+ 如有双来电同时在线/主持片花可加第 3 槽 `guest2` 或 `radio`（`ON AIR` / `STUDIO`）。
3. **She Got Assets《婀娜多“资”》**（THE WIPE）
   - `name_en`: `"SHE GOT ASSETS"`，`name_zh`: `"婀娜多“资”"`，`radio_subtitle`: `"GTA VI · THE WIPE TALK RADIO"`
   - `station_badge`: `{"lines": ["THE", "WIPE"], "sub": "TALK", "bg": "#241322", "accent": "speaker_1", "border": "rgba(246, 198, 112, 120)"}`
   - 调色板（香槟金 + 热粉名利风）：
     - `background_start`: `#2A1324`, `background_gradient`: `[[0, "background_start"], [0.58, "#160D1A"], [1, "#0E0B14"]]`
     - `header_halo`: `{"color": "#F2B649", "opacity": 0.12, "height": 220}`, `sunset_coral`: `#FF6B9E`
     - `sunset_gradient`: `[[0, "#F5B841"], [0.46, "#FF8A65"], [0.76, "sunset_coral"], [1, "#E84B9B"]]`
     - `headline_gradient`: `[[0, "#FFE7A8"], [0.52, "#F6B951"], [1, "#FF629A"]]`
     - `board`: `#221521`, `idle_strip`: `#3D263B`, `ruler`: `"rgba(248, 200, 128, 60)"`
     - `ivory`: `#FFF9F2`, `muted`: `#D8C7CE`, `note_text`: `#F2E9E4`, `theme`: `#F5C156`, `note_stamp`: `#492821`
     - `speaker_1`: `#F5BE4F`（`speaker_1_slot`: `#402B12`），`speaker_2`: `#FF5FA2`（`speaker_2_slot`: `#42162F`），`speaker_3`: `#42DCE8`（`speaker_3_slot`: `#12333B`）
   - 说话人：`tish`（`HOST` / `TISH` / `T`）+ `guest`（动态嘉宾/记者 `GUEST` / `REPORT`）+ 如同时有第 2 位嘉宾或报幕可加第 3 槽。
4. **Hit the Bricks《铁砖秀》**（WKTT）
   - `name_en`: `"HIT THE BRICKS"`，`name_zh`: `"铁砖秀"`，`radio_subtitle`: `"GTA VI · WKTT TALK RADIO"`
   - `station_badge`: `{"lines": ["WKTT"], "sub": "TALK RADIO", "bg": "#18171C", "accent": "speaker_1", "border": "rgba(255, 134, 76, 125)"}`
   - 调色板（体育广播信号橙 + 冰蓝）：
     - `background_start`: `#221614`, `background_gradient`: `[[0, "background_start"], [0.55, "#131318"], [1, "#0B0D14"]]`
     - `header_halo`: `{"color": "#FF6A2B", "opacity": 0.13, "height": 220}`, `sunset_coral`: `#FF8E42`
     - `sunset_gradient`: `[[0, "#F2542D"], [0.5, "sunset_coral"], [0.8, "#53C1FF"], [1, "#A8E1FF"]]`
     - `headline_gradient`: `[[0, "#FFE0B2"], [0.5, "#FF8A47"], [1, "#F24B29"]]`
     - `board`: `#1B1A20`, `idle_strip`: `#33303B`, `ruler`: `"rgba(255, 178, 128, 58)"`
     - `ivory`: `#FFF8F4`, `muted`: `#C8CCD6`, `note_text`: `#ECE8E6`, `theme`: `#FFB347`, `note_stamp`: `#472515`
     - `speaker_1`: `#FF6D33`（`speaker_1_slot`: `#421F12`），`speaker_2`: `#4CC3FF`（`speaker_2_slot`: `#122D40`），`speaker_3`: `#FFC24B`（`speaker_3_slot`: `#3D2D12`）
   - 说话人：`dominic`（`HOST` / `DOMINIC` / `D`）+ `caller`（动态来电 `LINE 1..N`）+ 如有制片人/搭档出声可加 `studio`（`STUDIO` / `JOHNNY`）。
5. **The Richard Bastion Show《理查德·巴斯汀秀》**（WKTT）
   - 直接复制 `data/podcast-panel/shows/talk-richard-bastion-01.json`，仅替换 `backdrop.image` 与底图调参。

---

## 四、全 15 集清单、唯一官图分配与输出路径

> 以下 15 张 Rockstar 官方 4K 截图均已核对与前 20 集播客 **0 重复**。

| 单元 | 源音频 (`outputs/电台谈话Opus/`) | 背景注释参考 | Slug / 制作目录 | 预分配唯一官图 URL (`https://www.rockstargames.com/VI/_next/static/media/...`) | 成片文件名基准（后接 `_原版.mp4` / `_审查版.mp4`） |
|---|---|---|---|---|---|
| `021` | `Ask Dr. Nita_第1集.opus` | `dist/Ask-Dr-Nita-四集双语精校-2026-12-01/背景注释.md` | `ask-dr-nita-01` / `021-Ask-Dr-Nita-01` | **已入库** `talk-nita-01-vc-night.webp` (`Vice_City_08`) | `Ask-Dr-Nita/Ask-Dr-Nita-01` |
| `022` | `Ask Dr. Nita_第2集.opus` | 同上 | `ask-dr-nita-02` / `022-Ask-Dr-Nita-02` | `Vice_City_05.0~r~o0jzpp4a-.jpg` | `Ask-Dr-Nita/Ask-Dr-Nita-02` |
| `023` | `Ask Dr. Nita_第3集.opus` | 同上 | `ask-dr-nita-03` / `023-Ask-Dr-Nita-03` | `Vice_City_09.0~ng.c8ack3fp.jpg` | `Ask-Dr-Nita/Ask-Dr-Nita-03` |
| `024` | `Ask Dr. Nita_第4集.opus` | 同上 | `ask-dr-nita-04` / `024-Ask-Dr-Nita-04` | `Vice_City_12.0qdgemgi_uypg.jpg` | `Ask-Dr-Nita/Ask-Dr-Nita-04` |
| `补充-A` | `El Otro Lado_第1集.opus` | `outputs/彼岸-双语精校-2026-12-01/背景注释.md` | `el-otro-lado-01` / `025A-El-Otro-Lado-01` | `Vice_City_19.01ow62.xq.64i.jpg` | `El-Otro-Lado/El-Otro-Lado-01` |
| `补充-B` | `El Otro Lado_第2集.opus` | 同上 | `el-otro-lado-02` / `025B-El-Otro-Lado-02` | `Vice_City_24.0r9tor5-x.p75.jpg` | `El-Otro-Lado/El-Otro-Lado-02` |
| `025` | `El Otro Lado_第3集.opus` | 同上 | `el-otro-lado-03` / `025C-El-Otro-Lado-03` | `Grassrivers_06.0bdeicllwisnc.jpg` | `El-Otro-Lado/El-Otro-Lado-03` |
| `026` | `She Got Assets_第1集.opus` | `dist/She-Got-Assets-四集双语精校-2026-12-01/背景注释.md` | `she-got-assets-01` / `026-She-Got-Assets-01` | `Vice_City_01.135x56yoeu.6t.jpg` | `She-Got-Assets/She-Got-Assets-01` |
| `027` | `She Got Assets_第2集.opus` | 同上 | `she-got-assets-02` / `027-She-Got-Assets-02` | `Vice_City_03.0nqz~lrqdmlze.jpg` | `She-Got-Assets/She-Got-Assets-02` |
| `028` | `She Got Assets_第3集.opus` | 同上 | `she-got-assets-03` / `028-She-Got-Assets-03` | `Vice_City_10.0f1q-xa_4q8r2.jpg` | `She-Got-Assets/She-Got-Assets-03` |
| `029` | `She Got Assets_第4集.opus` | 同上 | `she-got-assets-04` / `029-She-Got-Assets-04` | `Leonida_Keys_04.0hce1rw1s8pd9.jpg` | `She-Got-Assets/She-Got-Assets-04` |
| `030` | `Hit the Bricks_第1集.opus` | `dist/Hit-the-Bricks-and-Richard-Bastion-四集双语精校-2026-12-01/背景注释.md` | `hit-the-bricks-01` / `030-Hit-the-Bricks-01` | `Vice_City_02.0c5.7qx17u9kl.jpg` | `Hit-the-Bricks/Hit-the-Bricks-01` |
| `031` | `Hit the Bricks_第2集.opus` | 同上 | `hit-the-bricks-02` / `031-Hit-the-Bricks-02` | `Port_Gellhorn_03.00c2b0eh7sm~q.jpg` | `Hit-the-Bricks/Hit-the-Bricks-02` |
| `401` | `The Richard Bastion Show_第1集.opus` | 同上 | `richard-bastion-01` / `401-Richard-Bastion-01` | **已入库** `talk-bastion-01-ambrosia.webp` (`Ambrosia_04`) | `The-Richard-Bastion-Show/The-Richard-Bastion-Show-01` |
| `402` | `The Richard Bastion Show_第2集.opus` | 同上 | `richard-bastion-02` / `402-Richard-Bastion-02` | `Ambrosia_01.0rqphs0gazkm..jpg` | `The-Richard-Bastion-Show/The-Richard-Bastion-Show-02` |

- 原版最终输出路径：`outputs/电台谈话-电台面板成片/原版/<成片文件名基准>_原版.mp4`
- 审查版最终输出路径：`outputs/电台谈话-电台面板成片/审查版/<成片文件名基准>_审查版.mp4`

---

## 五、单集标准生产与验收流水线（Worker 执行清单）

1. **记录源 SHA-256**：记录本集 `.opus` 与 `.srt` 的 SHA-256。
2. **下载并核查唯一底图**：从上表 URL 下载原图，核查 16:9 无 HUD/水印，缩至 `1920×1080` 存为无损 WebP `data/podcast-panel/backdrops/talk-<slug>.webp`（021 与 401 已入库可跳过）。
3. **通读全集字幕与背景注释**：
   - 产出逐条精准 `roles.json`（含双人破折号对话 `{"role": "both", "speakers": [...]}`，仅在**中英双行均满足破折号分句**时标 `both`）；
   - 产出动态槽位 `slot_segments`、8–10 个中文章节 `chapters`、4–6 条合规梗注 `notes`（零寡行、单条不超 36 字左右）；
   - 严格按第二节「放宽定稿版」审查口径产出 `censor.json`（只打明显的性器官/性行为描写与敏感政治/涉毒红线，放开一切口头语气粗口）。
4. **构建双版音频与审查字幕**：
   ```bash
   /Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/censor_talk_radio.py \
     --opus "outputs/电台谈话Opus/<源>.opus" \
     --srt "outputs/电台谈话Opus/<源>.srt" \
     --censor-config "outputs/电台谈话-电台面板成片/制作/<制作目录>/censor.json" \
     --out-dir "outputs/电台谈话-电台面板成片/制作/<制作目录>"
   ```
5. **写入 show JSON & 双版 episode JSON**：
   - `data/podcast-panel/shows/talk-<slug>.json`
   - `data/podcast-panel/episodes/talk-<slug>.json`（指向原 SRT + `统一响度-原版.m4a`）
   - `data/podcast-panel/episodes/talk-<slug>-censored.json`（指向 `渲染副本-审查版.srt` + `统一响度-审查版.m4a`）
6. **本地双版静帧预检（零缺字、对比度 ≥ 13:1、y < 892、零寡行）**：
   - 分别跑 `--mode stills` 到 `review-orig` 和 `review-safe`，并目检 `review-board-v2.jpg` 与 `mobile-390-qa.jpg`。
7. **上 `em` RTX 2080 Ti GPU 渲染双版完整成片**：
   ```bash
   # 原版
   /Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/render_on_em.py \
     --episode data/podcast-panel/episodes/talk-<slug>.json \
     --mode full \
     --out-dir "outputs/电台谈话-电台面板成片/制作/<制作目录>/review-orig" \
     --output "outputs/电台谈话-电台面板成片/原版/<成片文件名基准>_原版.mp4"

   # 审查版
   /Users/liusihang/miniconda3/envs/bio-plot-py/bin/python scripts/render_on_em.py \
     --episode data/podcast-panel/episodes/talk-<slug>-censored.json \
     --mode full \
     --out-dir "outputs/电台谈话-电台面板成片/制作/<制作目录>/review-safe" \
     --output "outputs/电台谈话-电台面板成片/审查版/<成片文件名基准>_审查版.mp4"
   ```
8. **终验与报告**：
   - 对**原版与审查版两支 MP4** 均执行 `ffprobe` 校验（`1920×1080`、`30/1 fps`、`yuv420p`、全 `bt709`、`48000 Hz` 2ch AAC、内嵌章节数与配置一致）；
   - 从审查版成片实抽 4–5 帧拼成 `review-safe/final-frames-board.jpg` 目检确认无错位/缺字/破版，并确认审查版成片含 1 kHz 哔声能量且与原版时长一致；
   - 核对源 `.opus` / `.srt` SHA-256 前后完全不变；
   - 写入 `outputs/电台谈话-电台面板成片/制作/<制作目录>/验收报告.md`（包含两支 MP4 路径与指标、底图 URL 与对比度、审查命中统计与词级对齐率、源 SHA-256），随后汇报 `worker_done`。
