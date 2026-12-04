# GTA VI Native Design Tokens 与实机测绘证据

本文档记录 `gta6-hud-design` 技能所依据的一手访谈、PS5 实机截图采样数据、常见设计误区纠偏，以及可直接复用于 `GameSub/ui/` 的 QML Design Tokens。

---

## 一、一手来源与实机像素测绘

### 1. 官方设计原则（TechRadar Gaming 开发者访谈，2026-11）
- **Stuart Petri（Rockstar 2D/UI 设计副总裁）**：
  - 保留系列基因：*Pricedown 字体、小地图、通缉星级、Wasted 界面*。
  - 演进方向：从早期简洁语言演进为 *"far more sophisticated, layered, and considered"*。
  - 核心克制原则：*"It should be there when you need it, but at the same time is not distracting."* / *"The game is what matters most, and the UI is there to serve that experience."*
  - 动态收放：支持按一下方向键（D-pad）最小化 HUD 或展开完整信息。
- **Sam Grosset（Associate UI Director, UI/UX Design）**：
  - 无障碍从早期介入：支持多档字号、极简屏幕体验、字幕开关与背景调节，*“UI 应作为游戏世界的自然延伸，在非必要时不打断沉浸感”*。

### 2. PS5 实机截图像素采样结果

| 实机样本 | 分辨率 | 实测视觉与色彩特征 |
|---|---|---|
| `gta-6-focus-boat.webp`（实机左上操作提示） | 2400×1350 | 面板位置 `x=2.58%`, `y=19.70%`, `w=27.62%`, `h=12.81%`；**0px 锐角**；叠底实测 `#151516`（暗树底）至 `#292C33`（亮天空底）→ 实际本体约 **80%–85% 不透明度深炭灰 `#16171C`**；顶部边缘存在 **1px 细暗边**；内部文字为干净无衬线白字（关键词加粗，**无黑色文字描边**）；世界内目标标为火烈鸟粉小折角箭头 |
| `gta-6-pause-menu.webp`（实机暂停菜单） | 2400×2160 | 主底色精确为 **`#20212C`**，顶条 `#101216`；`VI` 镂空描边实测 **`#EA8AB2`**；选中项（`Map`）为 **0px 直角左白→右半透明银灰水平渐变条**配深色字与细线图标；通知小圆点为暖金 `#EBC668` |
| `gta-6-settings-subtitles.webp` & `local/veyra-fork-check/gta6-caption-reference.webp`（实机设置→UI→字幕） | 2000×1900 / 1200×675 | 背景为梅红→深李紫渐变（右上 `#8D3D85` → 中部 `#5E2C68` → 左上 `#52275D` → 左下 `#351744`）叠加右下棕榈剪影；顶部导航标签为**微右倾平行四边形**（激活态实心白底黑字）；选中行同样采用 **左白→右半透明渐变条 + 细亮描边**；底部字幕预览（Background Off）为裸画面纯白黑边无衬线；官方提供 `Subtitles`（Off/Mission Only/On）、`Closed Captions`、`Size`（3 档）、`Speaker Names`、`Background`（3 档） |
| 实机中文录屏帧（`local/npc-gameplay-video-20261204/`、`local/police-gameplay-validation-20261203/`） | 1080p 缩放帧 | 左下极简半透明小地图（小圆角约 3–4px，无血甲条）；左上角动态血/甲/特平直细条（平时隐藏）；顶中极细罗盘线；右上通缉星/现金/武器弹药；右下裸画面按键提示；底部居中 `76%–86%` 裸画面中文白字黑边原生字幕 |

---

## 二、对常见设计分析稿的 6 项纠偏对照

后续评审设计稿或 AI 生成的 HUD 方案时，对照下表拦截典型失真：

| 常见误区（草案常见写法） | 实机与工程纠偏 |
|---|---|
| 面板统一 `45%–75%` 透明、无边框、文字加黑描边 | **拆成两层**：裸画面字幕用白字+1–2px 黑边无底板；信息面板用 **80%–88% 深炭灰底板 + 1px 细描边**，**内部文字不加黑边** |
| 菜单选中态写成“白色矩形” | 实机标志性语法是 **0px 左白→右透水平渐变条** + **微右倾平行四边形顶栏 Tab** |
| 设置背景给单一低饱和 `#604366` | 实机为 `#8D3D85 → #52275D → #351744` 渐变；若桌面工具主动降饱和，须注明是桌面适配而非原生吸色 |
| 写“普通对话优先于音乐歌词”，把剧情对话纳入插件 | **剧情主线对话由游戏原生渲染在 76%–86% 区域**；插件只处理电台/播客/NPC/警频，并用物理分区避让原生字幕 |
| 建议“识别游戏当前 HUD 状态自动避让” | Veyra 叠加层遵循 **零 D3D12 帧回读**红线，避让必须由 `videoRect`、`layoutData`、`topObstacle` 与音频状态驱动 |
| 直接推荐桌面未预装字体（`Barlow`/`Manrope`/`Pricedown`） | 独立 `GameSub/ui/` 必须提供 Windows/macOS/Linux 系统安全回退链；`Pricedown` 严禁用于中文与日常字幕 |

---

## 三、统一 Design Tokens（QML 落地参考）

建议在 `integrations/Veyra-GameSub/qml/Veyra/overlay/` 中需要跨模块共享样式时，抽离纯 QML 值对象或 `pragma Singleton`（不依赖 Veyra `Theme`）：

```qml
// 1. 实时 HUD 中性材质层（电台通知、通用提示、字幕）
readonly property color inkPrimary:        "#FAFAFA" // 裸画面主字幕 / 面板主文字
readonly property color inkHudPrimary:     "#F5F5F5" // 通用 HUD 正文
readonly property color inkSecondary:      "#E5E5E5" // 裸画面次行（英文原文）
readonly property color inkPanelSecondary: "#C4C4C8" // 面板次要说明
readonly property color inkMuted:          "#8FA2B5" // 弱化元信息 / 标签名
readonly property color inkStale:          "#7A8C9E" // 陈旧事实（>45s）
readonly property color captionOutline:    "#141418" // 裸画面字幕 1-2px 描边色

readonly property color hudPlateBg:        Qt.rgba(0.086, 0.090, 0.114, 0.84) // #16171D @ 84%
readonly property color hudPlateBorder:    Qt.rgba(0.95, 0.96, 0.98, 0.16)    // 1px 低对比细边

// 2. 警用战术 HUD 专用冷石板层（已通过白昼+夜间警灯频闪验收）
readonly property color policePlateBg:     Qt.rgba(0.043, 0.062, 0.090, 0.87)
readonly property color policeCaptionBg:   Qt.rgba(0.039, 0.056, 0.082, 0.86)
readonly property color policeStroke:      Qt.rgba(0.80, 0.89, 0.97, 0.20)
readonly property color policeFrameStroke: Qt.rgba(0.68, 0.79, 0.88, 0.56)
readonly property color policeDivider:     Qt.rgba(0.80, 0.89, 0.97, 0.13)

// 3. 语义状态色（必须与图标/线型双重编码）
readonly property color semanticDanger:    "#FF6E6B" // 目视锁定 / 紧急威胁（深底 rgba(61,23,23,0.92)）
readonly property color semanticDangerAlt: "#B52D36" // 强危险徽标底
readonly property color semanticWarn:      "#F4C152" // 失去目视 / 在途 / 预警（深底 rgba(56,41,15,0.92)）
readonly property color semanticReward:    "#EBC668" // 提示点 / 奖励强调
readonly property color semanticInfo:      "#6BD6EC" // 主动搜索 / 导航信息
readonly property color semanticTracker:   "#5CE1E6" // 电子追踪信号
readonly property color semanticRadio:     "#7FC4EB" // 警频通道标识
readonly property color semanticBrandPink: "#F38DBD" // 电台/播客前缀轻点缀（原机 VI 粉 #EA8AB2）
readonly property color semanticNeutral:   "#9FB1C2" // 撤回 / 不可用 / 中性

// 4. 配套独立设置/菜单层（非游戏内实时 HUD）
readonly property color menuBg:            "#20212C"
readonly property color menuTopBar:        "#101216"
readonly property color menuPurpleFrom:    "#52275D" // 可按桌面端需要适度降饱和至 #4A3550
readonly property color menuPurpleTo:      "#351744"
readonly property color menuSelectStart:   "#FFFFFF" // 选中条左端
readonly property color menuSelectEnd:     Qt.rgba(1.0, 1.0, 1.0, 0.22) // 选中条右端渐隐

// 5. 容器与动效
readonly property int   radiusSharp:       0         // 原生提示/菜单条
readonly property int   radiusMicro:       2         // HUD 面板默认上限（最大不超 4）
readonly property int   animEnterMs:       150       // 入场淡入（reducedMotion 时归 0）
readonly property int   animExitMs:        200       // 退场淡出（reducedMotion 时归 0）
```

---

## 四、字体栈与字号比例（1080p 设计坐标）

```qml
readonly property string uiFont: Qt.platform.os === "osx" ? "PingFang SC"
                               : Qt.platform.os === "windows" ? "Microsoft YaHei UI"
                               : "Noto Sans SC"
readonly property string monoFont: Qt.platform.os === "osx" ? "Menlo"
                                 : Qt.platform.os === "windows" ? "Consolas"
                                 : "monospace"
```

字号均为游戏基准画布上的设计值，警频 HUD 随视频内容整体缩放；表中的下限不限制缩小后实际屏幕字号。窗口大小不改变信息量、换行或分页。

| 层级 | 1080p 推荐字号 | 1080p 设计下限 | 字重 | 用途 |
|---|---|---|---|---|
| 娱乐字幕主行（小/中/大） | `24 / 27 / 32 px` | `12 px` | `Font.DemiBold` | 电台歌词、播客、NPC 译文 |
| 娱乐字幕英文副行 | 主行 `× 0.80` | `10 px` | `Font.Medium` | 双语模式原文（窄窗优先隐藏） |
| 警频字幕主行 | `16–20 px`（`vH × 0.0175`） | `14 px` | `Font.DemiBold` | 左上警频双行分页译文 |
| 状态卡首行标题 | `15–18 px`（`vH × 0.0155`） | `13 px` | `Font.DemiBold` | 目视与搜索核心状态 |
| 状态卡事实正文 | `13–15 px`（`vH × 0.0132`） | `12 px` | `Font.Normal` | 载具、位置、按人衣着 |
| 元数据/标签/计时 | `11–13 px`（`vH × 0.0112`） | `11 px` | `Font.Normal` | 栏名、来源徽标、等宽计时 |
