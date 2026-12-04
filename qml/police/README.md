# Veyra 警用频道与共享字幕显示层

沿用左上角信息柱、警频字幕与底部 GameSub/原生对白分离的布局。状态栏围绕六项信息：目视与搜索、最后报告位置、已知车辆、已知外观、警力部署。外观按嫌犯分别显示，各人保留独立更新时间和衣物标记。

按用户最新要求，已移除“1人被捕／1人仍在逃”切片及相关演示开关。身份确认、明确的多人/分头行动仍可作为按需标签，但不提供被捕/在逃人数面板。

## 预览与运行

```bash
uv run --with PySide6-Essentials python3 qml/police/render_preview.py --run
uv run --with PySide6-Essentials python3 qml/police/render_preview.py
uv run --with PySide6-Essentials python3 qml/police/render_police_only.py
```

第二条命令使用真正的 Qt Quick 软件渲染，默认输出到 `previews-feedback/`；`status-overview.png` 是四张原始状态栏渲染的无缩放细节拼图。`validation.json` 记录 Qt 版本、图片尺寸、视频矩形边界、每人衣着与状态检查。渲染时冻结过渡动画并完成布局后再测量边界。第三条命令输出 10 张透明背景、仅警用 UI 的预览到 `previews-feedback/police-only/`，其中 4 张展示同一句长译文的全部双行页面。原 `previews/`、`previews-v2/`、`previews-unified/`、`previews-people/` 保留为之前版本的验收记录。

场景包含：正常追踪与外观、关字幕后失视与信号恢复、地面/空中单位并存、频道静默与重大事件、黑边小窗、暂定指纹候选与顶部 GameSub 避让、CCTV 与搜索指令、追踪信号丢失、通报陈旧、最小窗口、独立外观更新、不同画面缩放，以及追踪器报告新位置但未恢复目视。新增双人身份未确认、确认姓名、只更新其中一人、小窗双人、仅通报一人和小窗带标记场景。

白天背景为既有示意场景，夜间为既有背景素材及警灯效果；画面中的通报由演示时间线驱动。此处验证 UI，不代表实际游戏音频识别或 Windows Veyra D3D12 集成验收。

## 组件数据接口

`PoliceChannelOverlay.qml` 接收 `videoRect`、`currentTimeSec`、`caption`、`status` 和显示开关，不自行识别音频或读取大规模 CSV。`videoRect` 使用组件坐标系中的实际视频内容区域，不含黑边。

匹配确认后直接读取离线定稿译文，默认无需逐字 ASR。`caption.provisional=true` 仅表示暂定匹配候选。候选字幕不修改状态；识别器与事件归并模块只将已确认匹配的结果传入 `status`。匹配已确认也不等于内容已执行：定稿的“请求支援”仍然是 requested。

```js
caption = {
    visible: true, provisional: false,
    text: "当前无可用空中单位。",
    sourceText: "No air units currently available.",
    updatedAt: 20
}
status = {
    visual: { state: "lost", updatedAt: 8 },
    search: { state: "active", updatedAt: 8 },
    mobility: { mode: "car", description: "红色轿车", updatedAt: 0 },
    location: {
        place: "滨海车道", direction: "北向", heading: "N",
        source: "officer", role: "last_seen", updatedAt: 0
    },
    appearances: [
        { subjectId: "suspect_a", description: "蓝色上衣 · 黑帽", updatedAt: 0 },
        { subjectId: "suspect_b", description: "红色外套 · 深色长裤", updatedAt: 4 }
    ],
    tracker: {
        state: "restored", hasNewLocation: false,
        label: "车辆追踪器信号已恢复", updatedAt: 14
    },
    deployments: [
        { unit: "战术单位", stage: "en_route", updatedAt: 18 },
        { unit: "空中单位", stage: "unavailable", updatedAt: 20 }
    ]
}
```

可选信息为每个 `appearances[]` 条目的 `marking`、`threat`、`suspects` 的身份/分头行动摘要，以及 `majorEvent`。所有时间戳与 `currentTimeSec` 使用同一时钟；未来时间戳的事实不会提前展示。

`appearances` 是按人归并后的完整状态快照。`subjectId=suspect_a/suspect_b` 对应稳定的“嫌犯 A/B”，不能按数组下标或 he/she 给人分配身份。只有 `identityConfirmed=true` 且有 `name` 时显示姓名；身份确认本身不改衣着的 `updatedAt`。没有明确人物归属的条目显示“未归属”。更新 A 时要在快照中保留 B，B 的文字、标记和时间不能随 A 刷新。仅通报一人就只显示一人，不补第二人占位。换衣但尚未被警方通报时，继续显示旧通报。

每人的 `description` 与 `marking` 在同一行组中呈现，不使用无人物归属的全局标记。full 显示“警方掌握的外观”标题和逐人计时，compact/minimal 先收起标题与计时，两个人的衣着仍各占一行。minimal 将详细标记缩为该人行内的“染料/标记”，不额外增高压住游戏对白。旧的 `appearance` 单对象输入仍可显示，但归为“未归属”；一旦提供 `appearances` 数组，就以数组为准，`[]` 会清空全部衣着行，不回退到旧描述。

- `visual.state`：visual、regained、lost、reported、suspected；reported 使用 `source` 区分 CCTV 或来电，不使用锁定眼图形。
- `search.state`：active、ordered、standdown，独立于目视。只有 lost 的消息不会自动补“继续搜索”。
- `tracker.state`：active、restored、lost。该字段保留输入兼容，但不再渲染独立追踪器条。`hasNewLocation` 表示该条通报是否提供新位置，信号恢复本身不刷新 location。
- `location.source`：officer、witness、cctv、tracker；未知来源可省略。`role=passed/destination/departure_location` 显示经过/前往/离开地点，不能作为目标当前所在地。
- `deployments[].stage`：requested、ordered、authorized、dispatched、en_route、arriving、on_scene、expected、unavailable、withdrawing、withdrawn。`label` 可覆盖默认文案以表达明确的战术动作。并行保存多个单位，UI full/compact 最多显示两个优先项目，minimal 最多一个到场/正在到场项目。
- `suspects.state` 仅接受 identified、multiple、split；无被捕/在逃人数切片。未提供人数时不会补数字。
- `threat` 使用已带语义限定的标签，例如“可能持械”。`appearances[].description` 应由对应嫌犯逐件衣物状态归并而来，不把未穿/未识别的条目当作当前穿着。

## 时间与状态约束

`factExpireSec=45` 是高亮/新鲜程度阈值，不是警方记忆期限。频道静默后，车辆、位置、外观等仍保留原时间戳并减弱显示；目视过时显示“末次：”加原状态，并保留对应图形，电子信号过时注明“旧通报”。不可把静默变成失视、无追踪或已脱离通缉。

重大事件按自身 `updatedAt` 计算，默认 6.5 秒后退场。车辆翻覆只表达翻覆，不自动推断道路受阻。调派、在途、正在到场、已到场与不可用都有不同文案。

外部归并模块须先按同一次警情/目标对齐事实，保留来源、主体与不确定范围，不能把全部频道记录都绑定到玩家。1.1 字段中的 unresolved_fields 是转录/分析限制，不代表警方缺少情报。

## 响应式与集成边界

警频 HUD 使用 1920×1080 游戏基准画布，以 min(videoRect.width/1920, videoRect.height/1080) 统一缩放字号、卡片、边距和图标。窗口缩小不删减信息、不切换布局、不改换行或分页；黑边不参与缩放。

正式组件现在位于 `integrations/Veyra-GameSub/qml/Veyra/overlay/`。本目录的 `PoliceChannelOverlay.qml` 是兼容入口，演示与 Veyra 直接复用同一份实现。`PoliceChannelDemo.qml` 使用 `VideoOverlayLayer` 同时渲染 GameSub 与警频；原先示意用的独立 GameSub Text 已移除。

Veyra 源码接入了 `Main.qml` 中的透明附属 Window、C++ 原始字幕数据桥和视频几何投影。GameSub 的电台/播客与警频字幕都走 Qt Quick，保留原文、译文、双语和原来的位置/大小设置。多频道输入按类型分区，不再把警频拼入底部电台字幕。普通字幕轨、ASS/PGS 和既有实时翻译保留原来的专用绘制路径。

共享层无焦点、无输入处理，未来 HUD 可通过 `hudItems` 默认插槽加入，坐标原点对应视频内容矩形。原生视频仍由 D3D12 绘制；透明 Window 不需要回读视频像素，也不改 Veyra 的界面绘制设置。现有菜单/对话框的遮罩会同时裁剪叠加窗口。

当前完成的是本机源码接入、Qt Quick 实际渲染和可移植几何测试。未构建或安装 Windows 播放器，未验收 D3D12 实际合成、Windows DPI/全屏和真实音频识别链路。警用 HUD 的结构化 `status` 接口可用；生产 Main.qml 当前接入的是字幕，事件归并器到 `policeStatus` 的实时连接仍待下一步实现。详见嵌套 Veyra 源码中的 `docs/VIDEO_OVERLAY.md`。

## 2026-12-04 审阅修订

失去目视与继续搜索在同时通报时合为首行；时间不同则保留搜索的独立计时。追踪信号丢失时隐藏“未报新位置”，失联/旧通报的时间与底色一起降权。地点角色在所有画面尺寸中使用同一规则，前往/离开/经过优先于来源；新鲜的追踪器和 CCTV 地点不受旧目视状态染暗，载具只依自身更新时间衰减。

身份已确认的通报在 full 外观标题旁低调显示，保留自己的时间，不因某一人已有姓名就删除整个身份事实。`threat.certainty=confirmed` 与 possible 分级；在途/调派用琥珀提示，到场/正在到场保留红系形状和文字，陈旧时仅降低亮度，不推断为撤离。

警频定稿译文按实际字体宽度排成双行，过长时原顺序分页，页码显示在警频徽标下，最后一页停留；不总结、不删词。新播报的 `caption.identity` 重置分页。每页显示时长按文字长度计算；Veyra sidecar 对明确标注 police 的通道将总阅读期限延长为 4–60 秒，取原声音频结束与阅读期限的较晚值，同一句不会因重复匹配续命。新确认播报立即替换，RESET/GAP、切源和暂停仍清空；电台/播客原有时序不改。

警频字幕始终按同一游戏基准布局置于状态卡下方，窗口缩小只等比缩放；双行分页由内容决定，保持原生对白避让。顶部 GameSub 的区域避让在 C++ 投影和 QML 默认布局之后统一计算，不能覆盖警用状态卡；正式布局为空时仍保持隐藏。

## 2026-12-04 对齐精修

按已安装的 impeccable/polish 指导统一了标签栏、图标栏、内容栏和时间栏。车辆、地点与两人衣着使用同一内容起点；人物标签、首行衣着、标记和时间采用真实文字基线对齐。追踪底板向内边距外延，内部文字仍落在公共网格，时间与其他行共用右边界。底部状态胶囊共用高度，来源/车辆变化/无新坐标徽标与所在行文字基线对齐；警频徽标、正文首行与页码列也按基线或中线对齐。

当前结果在 previews-aligned/：19 场景、603 项原回归通过；共享层 122 项检查通过；10 张纯警用图覆盖 full/compact/minimal、信号丢失、陈旧通报和恢复信号但无新坐标。render-info.json 记录 106 项实测列边界/文字基线/胶囊高度差值，当前最大为 0 个逻辑像素（允许误差 0.75）。previews-reviewed/ 保留为对齐前的审阅修订版本。

## 统一网页预览

`review-web/index.html` 集中查看当前 29 张预览，支持尺寸筛选、状态搜索、背景切换、缩放与双图对照。可直接离线打开，也可按 review-web/README.md 启动本地 HTTP 服务。页面使用 QML 实际渲染 PNG；重新渲染后运行 `python3 qml/police/review-web/build_catalog.py` 更新目录。

## 2026-12-04 浏览器批注修订

警频角色通过 `caption.speakerRole` 显式传入：dispatcher 显示“中央调度”与耳麦图形，officer 显示“警员”与对讲机图形；未分类时保留“警频”，不根据字幕内容猜测角色。角色栏宽固定，换人播报不挪动右侧译文起点；角色名称不随窗口大小改行。两种角色的底板按各自内容宽度收紧，图标和名称整体在框内水平、垂直居中；底板左缘、图标起点及正文起点固定，底板上缘对齐正文首行字形上缘。C++ channel map 保留 speaker_role/speaker 字段到 speakerRole，供 QML 判断。

移除独立车辆追踪器提示条，位置行仍可以标明追踪器来源。状态卡右侧内边距固定 10 逻辑像素，不再由两套隐式宽度累加；左侧短划线统一为 9 高、5 间隔并垂直居中，两端留白相等。卡片和字幕底板高度向上取整，并以独立前景描边确保底边不被子项或小数像素削弱。

当前预览在 previews-feedback/；网页目录已同步到新图，增加图片版本参数避免浏览器旧缓存。previews-aligned/ 保留为上一个版本。


## 2026-12-04 GTA VI HUD Skill 样式

依据项目 `.agents/skills/gta6-hud-design/SKILL.md` 精修警频原生 QML：面板 2px/徽标 1px 小圆角、中性白灰事实文字、低对比 1px 前景描边；角色标识减淡底色并保留蓝色通道图形，图标与名称仍在各自框内居中。元信息 1080p 设计字号下限 11px，进出场采用 150/200ms，减少动态效果时归零。静默只降低状态内容与标记亮度，87% 哑光底板保持稳定；原声译文、双行分页、独立计时、人物归属及来源语义沿用。

29 张网页预览已更新至 `previews-feedback/`；前版保留于 `previews-before-native/`。180 项几何检查最大偏差 0.375px，6 组角色像素居中检查小于 1px，603 项场景、127 项共享显示/窗口、21 项 C++ 几何、25 项独立显示包检查通过。样式实测与日夜裁图在 `review-web/qa/native-style-*`。未构建或安装 Windows 播放器。


## 当前缩放规则（用户确认，2026-12-04）

后续以游戏内占比一致为准，取代此前 full/compact/minimal 三档响应式方案。1080p 状态卡宽 354，960×540 中宽 177，480×270 中宽 88.5，4K 中宽 708；字号、线宽、边距同步缩放，卡片始终约占 16:9 视频画面宽度的 18.44%。内容、来源、逐项时间、人物标记、英文偏好与字幕页码均不因缩放改变。topInset/bottomInset 先换算到基准画布，statusBounds 回传实际显示坐标；D3D12 挖洞宿主已按场景矩形缩放圆角。

网页第 5/6 张为同一画面的 50%/25% 尺寸，第 9 张为黑边视频。10 张透明帧中的 200 项对齐检查通过；1080p、半尺寸、四分之一尺寸、黑边与 4K 的归一化位置/尺寸和文本一致；131 项共享层与分页回归、19 场景 603 项、25 项独立包检查通过。设计 Skill 与 Tokens 文档已同步本规则。
