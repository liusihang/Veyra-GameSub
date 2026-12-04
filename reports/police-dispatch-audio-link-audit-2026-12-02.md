# 程序化警用电台的人声音频对应核查（2026-12-02）

> 2026-12-03 更新：已通过缓存区结构与解码内容定位并提取警用人声，见 [原声资产报告](police-voice-assets-2026-12-03.md)。本页保留的是此前按已解析命名与 voice/context 查找的历史结果；全量 grammar 与音频逐条映射仍未完成。

本次没有确认任何“动态 grammar 模板或词项 → 具体人声 stream”的可靠对应。整理翻译材料时，应将语法文本视为已取得来源的待译内容；对应的人声音频地址应保留为“未确认”，不将普通警员 dispatch 对话、玩家警用回复或无线电背景声混入该集合。

## 检查范围

只读检查当前原始 [audio.rpf](/Volumes/sata12T/Music/audio.rpf) 与已有索引：

- [audio_audio.json.gz](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/six/index/audio_audio.json.gz)：7,160 个 bank、1,606,241 个 stream，归档长度 28,543,454,672 字节。
- [audio_voices_audio.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/six/index/audio_voices_audio.json)：1,014 个已解析 voice。
- [audio_containers_audio.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/six/index/audio_containers_audio.json) 与 [audio_bank_groups_audio.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/six/index/audio_bank_groups_audio.json)。
- 已解析的两个 `data.rpf` grammar，以及官方警用语句所在英文表 `data.rpf@11f4010`。

本次未运行 ASR、未下载或外发音频、未调用外部模型、未修改原始归档。除了索引交叉检查，对一条普通 speech 资源直接回读原始 `ADAT` 头和 name-tag，验证方法能够定位真实资源。

context 与 voice/container 的解析规则来自现有 [audiometa.rs](/tmp/gamesub-sixng-src/crates/sixng-core/src/audiometa.rs:572)；其 hash 计算与项目 [language.py](/Users/liusihang/Documents/ChatGPT/GTA6Sub/scripts/language.py:8) 一致。本次以实际索引和原始头核验这些规则，没有把第三方解析器推断直接当成游戏运行时证明。

## 已知 pack 名与 voice/group 检查

原始 pack 列表确实包含 `Core.Dispatch.Dispatch_central` 与 `Core.Dispatch.Dispatch_heli`。仅有 pack 名不能直接确定它们的 bank 偏移；container 的命名还包含具体 bank 名。

对这两个实际完整名称及去掉 `Core.` 的实际层级名称进行 joaat 精确核对：

| 名称 | joaat | 在现有 voice 键中 | bank-list group 中的条目 |
|---|---|---|---:|
| `Core.Dispatch.Dispatch_central` | `282f39e0` | 无 | 0 |
| `Core.Dispatch.Dispatch_heli` | `de052197` | 无 | 0 |
| `Dispatch.Dispatch_central` | `2539f827` | 无 | 0 |
| `Dispatch.Dispatch_heli` | `0342c14a` | 无 | 0 |
| `dispatch_central` | `40da89d3` | 无 | 0 |
| `dispatch_heli` | `265ecb02` | 无 | 0 |

这些结果只说明当前已解析的 voice/group 索引没有按这些名称给出直接入口。它们不证明归档中没有动态电台录音，也不排除 bank 位于未知名称、其他命名规则或尚未解析的元数据中。

## 不能把 dispatch 名称一律当成动态调度录音

已存储的 wave 名称中，有 6,938 条含 `dispatch`：其中 6,239 条归属于 `speech.ped` group（`23d1d81c`），699 条属于 `speech.player` group（`42231ebd`）。这些是通用 speech 系统中的事件名称，不因含有 `dispatch` 就自动属于 `Core.Dispatch.*` 的组合式电台语法。

搜索 `dispatch_heli` 的前缀会得到 29 条流记录，但它们的实际名称只是 `dispatch_helicopter_chase_01` 至 `_09`，没有找到实际名称含 `dispatch_central`、`speechscanner` 或 `scanner` 的已命名 stream。前缀命中不能作为 `Core.Dispatch.Dispatch_heli` 的连接证据。

一条独立核验的普通 speech 对照为：

| 项目 | 值 |
|---|---|
| bank | `audio.rpf@306966000` |
| stream index / id | `0` / `00006d02` |
| 存储 wave 名称 | `dispatch_motorcycle_chase_01` |
| 名称完整 joaat | `20006d02`，低 29 位等于 stream id |
| context | `dispatch_motorcycle_chase`，未终混 joaat `b472b3e1` |
| voice | `1464f868` |
| container | `d373d29a` |
| voice 中该 context 的 take 数 | 9 |

回读原始归档验证：`ADAT` version 1、2,281 个流，stream 0 的 id 与索引一致；其 `0x5c` name-tag 同时包含准确名称和完整 joaat。这说明“voice → context → container → bank → stream”的链可以对普通 speech 资源工作。但本次没有证据将这条资源对应到动态 grammar 中任一特定模板。未听校其实际语音内容。

详细证据：[ordinary-speech-control.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/police-dispatch-audio-link-audit/ordinary-speech-control.json)。

## grammar 与 context 的定向匹配

从两个 grammar 中取实际出现的规则名与字面文本，不造录音名、不进行大规模组合猜测，共检查 9,144 个不同实际字符串。将其按既有 speech 规则计算未终混 joaat，并与全部已解析 voice 的 context 键比较。

只发现通用词项 `fight`（`cbc17d77`）命中 500 个 voice 的常规 context。没有发现能据以连接动态电台模板的特异性 context。`fight` 出现在大量一般语音中，不能作为动态电台映射证据。

## 官方警用文字 label 与 stream 的检查

先检查五条之前核验过官方简繁中文的警用原句：

| label | 英文 |
|---|---|
| `00205731` | 615, subject now fleeing in a boat. |
| `349d43a6` | 615, lost visual, still searching. |
| `5c93b867` | 391, suspect has some heavy weaponry. |
| `3b3a9dd7` | Dispatch, we're ahead of the suspect vehicle and ready to stop them. |
| `000885e9` | This is the police! Come out now with your hands in the air! |

它们的 label 低 29 位在整个现有 audio stream 索引中均没有候选。随后把 `11f4010` 表的 1,895 个 label 一次性检查，只有 5 个 label 的低 29 位能遇到流候选：

| label | 官方文本 | 候选 bank | 候选 stream id |
|---|---|---|---|
| `b3e2f6a9` | Hey, can't run here. Where do you think you are? | `3f3e0000` | `13e2f6a9` |
| `d10dc78f` | You need to pull over right now! | `9a028000` | `110dc78f` |
| `cdf4c8a6` | 10-29 in progress. | `c9b9f000` | `0df4c8a6` |
| `3847726e` | Don't fucking move! | `102c30000` | `1847726e` |
| `233fbd2b` | 442, nothing here. | `2db949000` | `033fbd2b` |

这五条候选都没有存储的 wave 名称可做完整 32 位哈希校验。前四个 bank 无已解析 container，第五个有 `513c20b5`，但再通过该 container 的 voice/context/take 数据推算，也没有得到匹配候选。故这五条仅属于未确认的低 29 位碰撞/候选，全部不纳入准确音频样本。

这个检查也说明，不宜把“文本表 label 可直接掩码成 wave id”作为当前警用语音表的通用映射规则。

## 其他已知资源的边界

此前已定位的 `resident.policescanner` group（`c268d7dc`）只有 10 个 bank，名称是 `boat_engine`、`car_engine`、`foot_chase`、`gunfight`、`helicopter`、`siren` 等及其组合。它们是背景声资源，不用作动态电台播报人声样本。

`speechscanner_common` 对应的现有 schema-18 导出 `audio.rpf@11e3000` 仅有两个小对象（class 0 与 class 4），没有已解析 voice。该事实仅限当前解析结果，不足以推断其全部运行时用途。

## 整理翻译材料时的处理

本次确认的动态 grammar 人声音频连接数为 **0**，准确状态为 **未确认**。已有 grammar 文本、模板来源与官方词条可以独立整理和翻译；当前不提供假定录音地址，也不按 `dispatch*` 名称批量导出普通 speech 录音冒充动态调度。

后续要加入准确音频，应取得至少一条能把 grammar 事件/片段标识连接到实际 bank/stream 的明确元数据或命名证据，再验证 stream 头及实际内容。本次已按定向范围收束，不继续无界猜名称。

机器可读摘要：[summary.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/police-dispatch-audio-link-audit/summary.json)。完整候选与检查：[audit.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/police-dispatch-audio-link-audit/audit.json)、[followup.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/police-dispatch-audio-link-audit/followup.json)。
