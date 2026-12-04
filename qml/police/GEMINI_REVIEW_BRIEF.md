# Veyra 警用电台 UI：Gemini 审阅材料

截至 2026-12-04，依据当前本机 QML 源码和已保存的 Qt Quick 实际渲染结果整理。请先阅读约束，再审阅图片和源码。

## 当前数量与范围

- 1 套警用电台 UI 方案。
- 3 个显示区域：常驻状态栏、短暂重大警情条、逐句警频字幕。
- 6 类核心信息：目视与搜索、位置方向、载具与移动方式、按人外观、电子追踪、警力部署。
- 3 档响应式密度：full、compact、minimal。阈值以实际 videoRect 为准。
- 审阅修订后保留 19 张场景验收帧，另有 10 张纯警用 UI 透明帧（含完整长句的 4 页、compact 和无新坐标），共 29 张当前主预览图。这是预览数量，不是 29 套样式或 29 种互斥状态；部分画面故意重复以验证不同合同。拼图和透明像素测试截图不计入这个数量。

## 不能改变的已确认需求

1. 使用 Veyra 原生 Qt Quick 6 / QML，共用字幕与 HUD 显示层。视频仍由 D3D12 绘制，不建议 HTML/浏览器源替代。
2. 左上为警用信息区；底部为现有 GameSub 电台/播客字幕和视频内原生对白。后续可能继续添加其他 HUD。
3. 警频字幕必须忠实显示匹配到的实际警用原声的定稿译文。不能把当前状态栏信息重新总结、拼接成一段字幕。原文可选、默认关闭；全信息图特意开启英文以展示该能力。
4. 常驻状态栏是从已确认播报中归并的警方已知情报，不能用玩家实际状态或视频中看到的衣着替代。逐句字幕与长期状态职责不同。
5. 仅有暂定匹配的字幕不能更新已确认状态；不要将本方案理解为在线 ASR 逐字修正流程。
6. 两人的外观分开保留、分开计时。姓名必须有可靠身份确认，不能按数组顺序、he/she 或主角名单硬猜；未知归属显示“未归属”。只通报一人就只显示一人。
7. 失去目视、继续搜索、追踪信号、追踪器新坐标是相互独立的事实。不能把信号恢复变成恢复目视，也不能默认刷新最后位置。
8. 频道静默或通报陈旧不代表警方忘记线索、失去目视或取消通缉。车辆、位置、外观保持独立时间戳。45 秒是新鲜度阈值，不是警方记忆期限。
9. 请求、命令、批准、调派、在途、到场、不可用、撤离必须区分，不能把请求支援画成支援已到场。
10. 不恢复“1 人被捕／1 人仍在逃”人数切片，用户已明确取消。
11. 保留已确认的整体风格、分区与操作行为。审阅可提出有依据的局部修改，不做无理由的整体审美回滚。

## 状态与表现维度

各行是可独立组合的维度，不把枚举数相加当作系统总状态数。

| 信息维度 | 当前实现 |
|---|---|
| 目视 | 5 个基础值：visual（报告目视）、regained（恢复目视）、lost（失去目视）、reported（接报发现）、suspected（疑似发现）。reported 按来源可显示“监控发现”。陈旧时保留“末次：”加原状态与对应图形。缺失信息不推断为失视。 |
| 搜索 | 3 个基础值：active（继续搜索）、ordered（已下达搜索指令）、standdown（已下达撤回指令）。可缺省。 |
| 电子追踪 | 3 个信号值：active、restored、lost；另有 hasNewLocation 的有/无新坐标维度；陈旧通报保留历史限定。 |
| 位置方向 | 7 种主要标签规则：报告位置、最后报告、追踪位置、监控发现、前往地点、离开地点、经过地点。来源有 officer / witness / cctv / tracker，方向箭头支持八方位。地名及地址是数据文本，不是有限状态。 |
| 车辆与移动 | 车辆/交通方式描述、换车/弃车等变更提示、独立时间。当前组件以数据文本呈现，没有完整车辆事件枚举。 |
| 人物外观 | 按人显示。身份未确认为 A/B，确认后显示姓名，无对应为未归属；一人/两人展示；衣着、标记、时间归属独立。穿戴关系由归并器形成描述文本。 |
| 嫌犯摘要 | 3 个基础值：identified（身份已确认）、multiple（多名嫌犯）、split（分头行动）。不包含已删除的抓捕/在逃人数切片。 |
| 持械与风险 | 当前为已带限定的文本标签，如“可能持械”“确认持械”。不是预设了所有武器状态的完整枚举。 |
| 警力部署 | 11 个阶段：requested、ordered、authorized、dispatched、en_route、arriving、on_scene、expected、unavailable、withdrawing、withdrawn。full/compact 最多展示 2 个优先单位；minimal 最多展示 1 个到场/正在到场单位。 |
| 重大警情 | 2 类视觉强调：一般重大变化、警员倒地等紧急变化；事件文案可变。默认 6.5 秒后退场。 |
| 警频字幕 | 3 个生命周期表现：无播报时隐藏、已确认字幕、暂定匹配候选；可选英文原句。不是 3 种内容来源。 |
| 时间与密度 | 各条独立计时，按新鲜程度改变文字权重；full/compact/minimal 改变信息密度，不整体缩成小字。 |

另外，共享 GameSub 显示层支持译文优先、仅原文、双语 3 种设置；这属于共享字幕功能，不能再计作 3 套警用 UI 方案。

## 主预览清单

先看 `qml/police/previews-aligned/police-only/01_full_info.png`：透明背景、仅警用 UI 的全信息图。
再看 `qml/police/previews-aligned/status-overview.png`：身份与双人衣着更新的四图对比。
其余完整场景用于判断在视频、通缉星、小地图和多个字幕通道中的遮挡与注意力影响。

| 序号 | 场景 | 实际密度 | 核查重点 | 图片 |
|---|---|---|---|---|
| 01 | 报告目视，初始衣着 | full | 目视与初始线索层级 | `qml/police/previews-aligned/01_tracking_appearance_day_1080p.png` |
| 02 | 关闭字幕，失视与追踪器恢复 | full | 只看状态栏也能判断；恢复信号不等于新坐标 | `qml/police/previews-aligned/02_lost_tracker_nocaption_night_1080p.png` |
| 03 | 多种警力与多声道共存 | full | 调派阶段、风险标签和底部字幕避让 | `qml/police/previews-aligned/03_multi_units_coexist_day_1080p.png` |
| 04 | 频道静默与重大变化 | full | 字幕消失后保留情报与原计时 | `qml/police/previews-aligned/04_silent_major_event_night_1080p.png` |
| 05 | 黑边小窗 | minimal | 锚定实际视频矩形，按实际尺寸进入 minimal | `qml/police/previews-aligned/05_compact_letterbox.png` |
| 06 | 暂定候选与顶部电台字幕 | full | 候选不改状态，警频字幕位置避让 | `qml/police/previews-aligned/06_candidate_top_gamesub_1080p.png` |
| 07 | CCTV 线索与搜索指令 | full | 监控发现与警员目视区分，指令与执行区分 | `qml/police/previews-aligned/07_cctv_search_request_day_1080p.png` |
| 08 | 追踪信号丢失 | full | 丢失信号仍保留明确历史状态 | `qml/police/previews-aligned/08_tracker_signal_lost_night_1080p.png` |
| 09 | 通报陈旧 | full | 陈旧标记不代表警方忘记线索 | `qml/police/previews-aligned/09_stale_reports_night_1080p.png` |
| 10 | 最小窗口 | minimal | 保留主要事实，省略次级信息 | `qml/police/previews-aligned/10_minimal_letterbox.png` |
| 11 | 单人外观更新 | full | 更新 A 不刷新 B、位置或车辆计时 | `qml/police/previews-aligned/11_appearance_update_day_1080p.png` |
| 12 | compact 窗口 | compact | 中间密度及两个单位的阶段 | `qml/police/previews-aligned/12_compact_window.png` |
| 13 | 追踪器新位置 | full | 新坐标不等于恢复目视 | `qml/police/previews-aligned/13_tracker_new_location_night_1080p.png` |
| 14 | 两人身份未确认 | full | 嫌犯 A/B 的衣着和计时分开 | `qml/police/previews-aligned/14_two_people_unknown_day_1080p.png` |
| 15 | 两人身份确认 | full | 可靠确认后显示姓名；衣着计时不刷新 | `qml/police/previews-aligned/15_two_people_identified_day_1080p.png` |
| 16 | 一人衣着更新与染料标记 | full | 姓名、衣物、标记、时间归属正确 | `qml/police/previews-aligned/16_one_person_updated_night_1080p.png` |
| 17 | 双人小窗 | minimal | 两人仍保留，先去计时与标题 | `qml/police/previews-aligned/17_two_people_minimal.png` |
| 18 | 仅通报一人 | full | 不补第二人占位；与第1帧构图相同是有意的验证 | `qml/police/previews-aligned/18_only_one_person_reported.png` |
| 19 | 小窗双人与标记 | minimal | 短标记附在对应人行内，不覆盖原生对白 | `qml/police/previews-aligned/19_two_people_marked_minimal.png` |

## 建议重点审阅

- 第一眼能否判断警方是否仍有目视、是否有独立电子追踪，以及最新掌握的位置/车辆/衣着？
- 全信息场景是否过密？哪些信息应降低权重、合并或延后显示？建议须说明不会丢失哪些关键区别。
- 两人的姓名、衣着、标记和计时是否一眼能对应，是否可能错配？
- 实线/虚线、图形、文案与颜色是否一致；失视/接报/CCTV/追踪器是否容易混淆？
- 11 种部署阶段的文案、图形与强弱是否符合即时威胁程度？
- 暂定、已确认、陈旧、静默能否区分，是否产生“警方忘记了我”等错误暗示？
- 小窗减法是否保住最有用的信息，是否仍有重叠、截断、字号或对比度问题？
- 警频字幕是否保持翻译职责，并与常驻摘要在层级上区分？

## 请按以下格式返回

1. 先给出最值得改的 3–5 个问题；若没有足够依据，明确说未发现。
2. 每个问题写：优先级（P0/P1/P2）、对应场景/组件、具体证据、对玩家判断的影响、最小修改建议。
3. 单独列出应保留的设计，避免在修复时回滚已确认行为。
4. 区分“当前源码能确认的问题”“图片中能确认的问题”和“需要实机/动态测试才能确认的疑点”。
5. 本轮先审阅，不直接重写实现；不要用新的 HTML 方案取代 QML。

## 实现与验证边界

本包使用实际 QML 组件生成图片，Qt 6.12.1 软件/offscreen 渲染。修订后 19 帧的 603 项 UI 检查、共享层 122 项检查，以及 10 张纯 UI 透明帧的完整分页与边界检查已通过；这不等于动态可用性测试或 Windows D3D12 合成验收。full-info 中的中英文播报为演示文案，并未对应真实录音，正式字幕必须读取实际录音的定稿译文。

生产结构化事件归并器尚未连接到 HUD；示例状态不代表实机识别结果。Windows 编译、全屏/DPI/菜单层级和点击透传尚待真实包验收。此 ZIP 是审阅材料，不是完整可运行的 Veyra 工程；QML 场景的外部背景素材不包含在包中，已有渲染帧可直接审阅。

## 收到第一轮审阅后的实现

已按核实后的问题修订末次目视、失联追踪器、新坐标显示、地点角色、身份标签层级、威胁确定程度与部署阶段，以及顶部长 GameSub 的避让。警频定稿译文采用双行和必要的原文顺序分页，按句长延长阅读期限，新播报立即替换。小窗极密场景将字幕放到状态卡右侧，避免高度超标。请结合纯 UI 第 5–8 帧检查全部页面。上次 ZIP 保留为历史审阅快照，本文件和 previews-reviewed 是当前修订状态。

## 对齐精修后的验收

采用现有 impeccable/polish 技能统一标签/图标/内容/时间网格，文本与行内徽标使用基线对齐，胶囊共用高度，页码居中。pure UI JSON 包含 106 项实测几何差值，三档密度的当前最大偏差为 0 逻辑像素。保留 previews-reviewed 为此前修订，当前以 previews-aligned 及其 JSON 为准。
