---
name: gta6-translate
description: 在 GTA6Sub 项目的 Orca 中调度整集 GTA VI SRT 的 ASR 校准、简中翻译、润色、事实复核和双语字幕切分；也用于排队、恢复和重跑已有翻译任务。
---

# GTA VI 字幕翻译

在本项目的 Orca Codex 主会话中协调。读取 [协调提示词](prompts/coordinator.md) 和 [config.json](config.json)，并按本机 `orca skills get orchestration --full` 处理原生事件。主会话不翻译。没有精确匹配的模型、会话或档位时停止相应工作。

从项目根目录运行 `python3 .agents/skills/gta6-translate/scripts/workflow.py <命令>`：

1. 新请求：先运行 `preflight`。用 `enqueue <corrected-单元号或音频ID> [...]` 从 Omni 纠错包准备整集并登记任务。独立 SRT 用 `enqueue <任务ID> --srt <绝对路径> --audio <原音频路径>`。按 Markdown 清单批量处理时，先用同目录 `batch.py` 只读检查；只准备字幕输入用 `--prepare`，入队才用 `--enqueue`。用户要求开跑时再运行 `advance`；定时入口接待办时只运行 `advance`。
2. 收到 Orca 的 `worker_done` 时运行一次不带 `--audio-id` 的 `advance`，扫描本协调会话下所有就绪集。原生唤醒通知要求读 mail 时，按通知运行一次对应的 `orca orchestration check`，按顺序处理整批；Python 不消费 mail。对 `escalation` 先核对对应 Dispatch 的失败/失联证据，再按原生文档处理。无需轮询；没有可推进的任务时结束当前轮，等待 Orca 唤醒。
3. 查看 `status [--audio-id <id>]`。恢复时在原协调会话调用 `advance`；有未知 Orca 回执先执行 `reconcile <audio_id>`。仅在用户要求重跑时调用 `rerun <audio_id> <1|2|3|4|5>`，再 `advance`。重跑保留原 Worker 和上游结果，受影响的下游重新验收。不能证明原会话仍可安全重用时停止。

每集一个 Run，四个阶段是**转录校准与初译 → 中文对白润色 → 事实与语义核查 → 字幕切分与时间轴校对**。两轮需要核对原文的任务都由同一个「译者与事实审校」会话处理。协调脚本负责会话核对、中间产物拼合和验收；最后由字幕切分者运行 `episode.py finish` 生成并验收最终 SRT。没有一集通过完整验收前只调度一集；之后按配置并行推进多个独立 Run。

协调者只接收并交付 `stage5/final_bilingual.srt`（多段节目各段保存在 `stage5/parts/<audio_id>/final_bilingual.srt`）。译注、各阶段报告和待核对词句仍按字幕 ID 留档。输入资料、产物约定、接入 Orca Automations 与恢复边界见 [运行参考](references/runbook.md)。
