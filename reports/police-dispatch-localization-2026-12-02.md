# 警用语音官方中文覆盖核查（2026-12-02）

当前 `data.rpf` 的本地化表中，确有警员喊话及带呼号的完整警用无线电句子的官方简体、繁体中文。对前次解析出的两份程序化警用电台语法，尚未找到能覆盖其特异性固定长句的官方整句对应。因此，已有警用中文可以复用，但不能据此认为动态电台的全部模板已经获得可直接导入的官方中文。

## 范围与方法

- 语法：[dispatch.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/police-dispatch-data/dispatch/dispatch.json)，来自 `data.rpf@1ad43000` 与 `data.rpf@1ad85000`。
- 本地化：[gta6.sqlite](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/localization-memory/gta6.sqlite)，以 SQLite `mode=ro` 只读打开；查询 `tm` 中的同 `table_id`、同 `label_hash` 中英记录。
- 从全部非查表语法规则中提取不含任何动态槽的固定模板，规范化去重后共 708 条。
- 完整扫描 `tm` 的 323,915 条非空英文原文，并额外比较 `~sl` 时间标记分隔的文本段。规范化与项目已有实现一致：清理格式标记、统一 Unicode/大小写、比较词序；因此标点差异不阻止命中。
- `phrase` 索引只纳入至少 6 个词、至少 5 个不同词的文本。本次结果基于原始 `tm` 全长度扫描，短句没有因索引过滤而漏查。
- 对下列明确警用句子的数据库结果，再逐个 label 回读英文、简中、繁中三份原始导出 JSON。

完整查询结果及每条模板的来源、命中记录保存在 [localization-evidence.json](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/police-dispatch-data/localization-evidence.json)。

## 确定存在官方中文的警用句子

以下五条均来自英文表 `data.rpf@11f4010`，通过相同 label 集合对应简中 `data.rpf@26f9010`、繁中 `data.rpf@31d1010`；三表共享 1,895 个 label。每个示例的三语字符串均已与原始 JSON 逐 label 核对。

| label | 英文原文 | 官方简中 | 官方繁中 | 内容判断 |
|---|---|---|---|---|
| `00205731` | 615, subject now fleeing in a boat. | 615报告，嫌犯现在正乘船逃跑。 | 615 回報，嫌犯搭船逃逸中。 | 带呼号的无线电汇报 |
| `349d43a6` | 615, lost visual, still searching. | 615报告，失去目标，仍在搜寻。 | 615 回報，目標消失，還在搜索中。 | 带呼号的无线电汇报 |
| `5c93b867` | 391, suspect has some heavy weaponry. | 391报告，嫌犯携带重型武器。 | 391 回報，嫌犯持有重型武器。 | 带呼号的无线电汇报 |
| `3b3a9dd7` | Dispatch, we're ahead of the suspect vehicle and ready to stop them. | 调度中心，我们已经到达嫌犯载具前方，准备拦截。 | 調度中心，已在嫌犯載具前方，準備攔停。 | 对调度中心的无线电汇报 |
| `000885e9` | This is the police! Come out now with your hands in the air! | 警察！立即双手举高走出来！ | 警察！馬上給我把手舉高走出來！ | 普通警员现场喊话 |

来源：[英文原始表](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/official/raw/text/data/11f4010.json)、[简中原始表](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/official/raw/text/data/26f9010.json)、[繁中原始表](/Users/liusihang/Documents/ChatGPT/GTA6Sub/local/official/raw/text/data/31d1010.json)。表中繁体呼号后的不间断空格为便于阅读显示为普通空格；证据 JSON 保留原字符串。

这些证据充分说明“警用相关语音全部需要重新翻译”不成立。它们尚未建立 label 与具体 `audio.rpf` 录音地址、程序化 grammar 事件的对应关系，不能据此把同一段中文自动套给相似意思的动态模板。

## 程序化语法固定句的匹配结果

708 条固定模板中，只有 11 条短文本在规范化后精确命中，共找到 121 条本地化记录。11 条分别是：`Subject is in custody.`、`That's a negative.`、`Subject is down.`、`Air unit down.`、`In the trees.`、`Affirmative.`、`Copy that.`、`Confirmed.`、`Negative.`、`I see 'em.`、`Copy.`。

例如 `Subject is in custody.` 在 `data.rpf@11f4010` 的 `022a5f6f` 对应简中“嫌犯已被拘捕。”、繁中“已拘捕嫌犯。”。这证明该文本有官方译法，但不能仅靠文本重合确认它就是 `dispatch: one suspect in custody` 规则对应的录音或 UI 字幕。其余短句同理，尤其 `Copy that`、`In the trees` 等可出现于许多普通 NPC 对话中，不构成整套电台语法已翻译的证据。

708 条中有 421 条符合 `phrase` 索引的长度与词数要求，均未命中。以下是语义较特异的原句核查样本；它们都来自实际 grammar，均未在本次完整 `tm` 扫描中找到规范化整句对应：

| 语法事件 | 原始固定模板 | 本次结果 |
|---|---|---|
| `commentary: cruisers wrecked` | We have several cruisers taken out of commission, responding units proceed with caution. | 未找到 |
| `commentary: kills a cop with a heavy weapon` | We have an officer downed by heavy weaponry. | 未找到 |
| `dispatch: lost tracker ping` | Tracker signal no longer updating. | 未找到 |
| `dispatch: lost tracker ping` | We've lost the signal on suspect's vehicle. | 未找到 |
| `commentary: executing pit manoeuvre` | Units executing pit maneuver. | 未找到 |
| `commentary: bad weather` | Dealing with bad weather up here, standby. | 未找到 |

这里的“未找到”只针对这两份 grammar 的固定模板、当前本地化库及当前精确匹配方法。未对所有带槽句子做穷举展开，也没有用模糊相似度把不同原句强行配对。不能从该结果断言游戏没有警用电台字幕，或 Rockstar 从未翻译相应内容。

## 专名与功能名称

主线程另已核对部分可复用词条：`Shore Dr`（`data.rpf@19be010/76c94be8`）对应简中“滨海车道”、繁中“海岸大道”；`Vice-Dale County` 对应“罪恶戴尔郡”；`Police Scanner`（`data.rpf@1b285d0/cbbc1170`）对应“警方无线电”。因此即使需要补译动态模板，也应优先沿用已核实的官方专名。

已有 UI 数据中的 `PHONE_SCANNER`、`CELLPHONE/PLUGIN_SCANNER` 能证明警方无线电相关功能标识存在，不能独立证明是否显示自动字幕。

## 对是否还需翻译的判断

已有准确 label 或后续能够确认录音对应关系的完整警用句子，应直接提取并复用官方中文。程序化播报中尚未取得准确官方对应的模板，若要制作独立中文字幕，目前仍需要补充中文句式与必要的拼接处理，并复用已核实的官方词条。中文词序与英文槽顺序可能不同，不能只给英文碎片逐个加中文就视为完成翻译。
