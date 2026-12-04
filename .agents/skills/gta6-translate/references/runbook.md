# 启动和检查

Orca 运行在本机。在 Orca 登记 GTA6Sub 现有目录即可；素材保留在原工作区，不创建 Git worktree。使用 GPT‑6.1 Sol / High 的 Orca Codex 主会话输入，例如：

```text
$gta6-translate 翻译 corrected-020。等待 Orca 事件并推进至最终验收。
```

也可从 shell 用 `workflow.py enqueue <audio_id...>` 先排队；这一步不会发模型请求。打开主会话后让它执行 `advance` 并等待 Orca 唤醒。队列和每集的 `workflow.json` 默认在项目 `outputs/gta6-translate`。用 `--output /绝对路径` 建独立试跑目录；后续该 Run 的命令使用同一参数。Native Run ID 不使用“当前 Run”推测，每个调用指定对应的 ID。不要让两位协调者接同一集。

## 按待翻译清单入队

在项目根目录运行 `python3 .agents/skills/gta6-translate/scripts/batch.py`。默认只读检查 `outputs/GameSub-待翻译文件清单.md`；可用 `--list` 指定清单，用 `--unit 022`、`--category talk`（两项可重复）或 `--limit` 缩小范围，用 `--show-jobs` 查看任务 ID。`--refresh-list` 从纠错包重新生成清单，`--prepare` 只生成 Stage 0，`--enqueue` 才写队列。三者均不启动翻译。

清单的正文、字幕 ID、匿名说话人和各段的独立时间轴均来自 `outputs/GameSub-纠错最终版`（与 `dist/GameSub-corrected-source.zip` 同版）。旧语料仅提供音频资源和官方节目元数据；旧转录的词时间只有在整条词序列仍与纠错后原文一致时才用于切分。「暂缓」的缺段单元和清单中已勾选的条目不参与批量入队。任务 ID 为 `corrected-<单元号>`；用某段音频 ID 入队也会选中它所属的整集。已完成的旧版试译仍保留在原目录。

## Orca Automations 接入口

需要按时段取待办时，使用 Orca 原生项目 Automation，选择 GTA6Sub 已有工作区和 Codex，设置每次新会话与附加启动参数 `--model gpt-6.1-sol --effort high`。启动提示词用 `在本项目读取并使用 $gta6-translate，执行 advance 接收已入队的节目；每次 Worker 完成由 Orca 继续唤醒这个协调会话。` 定时预检指向 `python3 /实际项目根/.agents/skills/gta6-translate/scripts/workflow.py queue-ready`；仅有待办、没有在途/受阻节目且模型预检通过时返回 0。具体周期由用户指定。手动 Run now 绕过 Orca 的定时预检，`advance` 内仍检查实际模型、队列上限和协调身份。

## 项目素材

资料源自 [设计 GTA 6 字幕翻译流程](codex://threads/01a22bb9-297c-7a40-b14f-6bf1ac19cfd2)，实际位置见 `config.json` 的 `assets`：

- 官方本地化 SQLite：`outputs/GameSub-官方本地化/官方翻译记忆.sqlite`。在原项目保留实库，只读使用。需要搬迁时一并复制这份运行资料，或按 `reports/translation-prep.md` 恢复；Git 不携带这份 SQLite。系列译名另在 `data/gta-series-terms.json`。
- 项目研究：`reports/translation-prep.md`、`reports/translation-benchmark-2026-11-30.md`。截图或历史聊天无须传给 Worker。
- GameSub 音频 ID 和源坐标来自 `outputs/GameSub-source`；原 Opus 和 Qwen 词时间留在 `local/language/audio`、`local/qwen`。独立 SRT 如果没有本地音频，只有在已知确证音频长度时才可显式提供 `--duration-ms`。没有可靠词级时间则保留原边界。
- 初译读取 `stage0/source_en.txt` 和 `stage0/official_context.json`；后者的 `database` 提供完整可查的官方中英库，`track_ranges` 标明分段。带 `corrected_source` 的任务以包内原语为底稿，残留错误有明确依据才同步改原语和中文，改动写入 ASR 记录，存疑只标注。脚本把校准后新命中的译名写入复核差异。原音频和时间资料留给脚本。
- 新任务给每集字幕从 `1` 起连续编号。`stage0/cue_map.jsonl` 的 `id` 对应原始 `source_id` 及时间轴。原 ID 始终留在底稿。非纠错包的独立稿中，有出处的歌词可用 `♪` 保留；确认应省略的歌词或 ASR 幻觉由原译者登记为 `non_dialogue`；最终来源映射用 `dropped_reason` 记录，存疑的条目不省略。

## 确认与恢复

- `preflight` 读取本机模型目录和 CLI。新任务由协调脚本读取原生聊天选项，确认模型和档位；核查阶段沿用原译者会话。切分者负责 `episode.py finish`，其余角色不运行会话检查或产物校验命令。
- 三个角色各保留一个 Orca 原生聊天。事实核查用 `worker-start --terminal orca_session_id:<id>` 向初译的同一个聊天附接第二个原生 Task；旧任务仍可在原终端继续。关闭工作会话、清除会话或改模型都会使严格的继续条件无法证明。
- 润色者只读 `stage1/polish_input.jsonl`。复核的原译者默认只读 `stage2/polish_diff.md`，只交纠错补丁和报告。协调脚本合回润色稿和核查稿。切分者只读 `stage4/seg_view.jsonl`，其中包含校准英文可切的词序号；实际时间由脚本映射。已经创建的 Task 沿用原生规格，已完成任务不重编号。
- 若回执未知，先 `reconcile` 读 Run/Task/Dispatch 清单。未知的 Agent 启动按 Orca 返回的 operation ID 和恢复说明处理，不自动重新启动。失败重跑只在原 Dispatch 已确证结束、原会话空闲可用时进行。重跑保留上游结果和旧产物，影响其下游时按依赖重新执行；不重置 Run。若中止导致原会话无法继续，这一集的旧 Run 保留作证据。
- 切分者用 `episode.py finish` 生成 SRT 并检查时间轴、ID 覆盖和两语文字一致。400 ms 只提示切分者审视停顿，脚本不会因超过该值打回。Stage 6 的协调者只接收最终 SRT，不重复渲染或验收。涉及真实字幕的首集试跑通过前，调度器只允许一个节目在途。
