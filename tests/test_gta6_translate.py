"""Contract and data checks for the project-local Orca subtitle Skill."""

import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

SKILL_SCRIPTS = Path(__file__).resolve().parents[1] / ".agents/skills/gta6-translate/scripts"
sys.path.insert(0, str(SKILL_SCRIPTS))

import episode as ep
import workflow as flow


def fake_input(base, audio_id="example"):
    job = base / audio_id
    srt = job / "input.srt"
    ep.put(srt, "1\n00:00:00,000 --> 00:00:02,000\nI did not call.\n\n"
               "2\n00:00:02,100 --> 00:00:03,900\nRead the sign.\n\n")
    cues = [
        {"id": f"{audio_id}:00001", "number": "1", "timecode": "00:00:00,000 --> 00:00:02,000",
         "start_ms": 0, "end_ms": 2000, "speaker": "one", "original_en": "I did not call."},
        {"id": f"{audio_id}:00002", "number": "2", "timecode": "00:00:02,100 --> 00:00:03,900",
         "start_ms": 2100, "end_ms": 3900, "speaker": "two", "original_en": "Read the sign."},
    ]
    src = ep.folder(job, 0)
    ep.put_json(src / "input.json", {"audio_id": audio_id, "srt": str(srt), "srt_sha256": ep.digest(srt),
                                     "duration_ms": 4300})
    ep.put(src / "source_en.txt", ep.corrected_text([{"id": c["id"], "en": c["original_en"]} for c in cues]))
    ep.put_rows(src / "cue_map.jsonl", cues)
    ep.put_rows(src / "word_times.jsonl", [
        {"id": cues[0]["id"], "after_words": 3, "left_end_ms": 900, "right_start_ms": 1000},
    ])
    ep.put_json(src / "official_context.json", {"locked_cues": {}})
    return job, cues


def mock_products(job, cues, stage, mode="valid", *, managed=False):
    items = [{"id": c["id"], "en": c["original_en"], "zh": zh}
             for c, zh in zip(cues, ["我没打过电话。", "看告示。"], strict=True)]
    dest = ep.folder(job, stage)
    if stage == 1:
        ep.put_rows(dest / "bilingual_draft.jsonl", items)
        if not managed:
            ep.local_action(job, "corrected")
        ep.put_rows(dest / "asr_corrections.jsonl", [])
        ep.put(dest / "translation_notes.md", "模拟整集底稿。\n")
    if stage == 2:
        if managed:
            id_ = items[0]["id"] if mode == "valid" else "unknown"
            ep.put_rows(dest / "polish_edits.jsonl", [{"id": id_, "zh": "我打过电话。"}])
            ep.put(dest / "polish_report.md", "试译中新增了一处需要事实复核的改动。\n")
        else:
            changed = [dict(items[0], zh="我打过电话。"), items[1]]
            ep.put_rows(dest / "bilingual_polished.jsonl", changed if mode == "valid" else changed[:1])
    if stage == 3:
        ep.put_rows(dest / "bilingual_verified.jsonl", items)
        ep.put(dest / "factcheck_report.md", "恢复润色阶段丢失的否定。\n")
        ep.put_rows(dest / "factcheck_changes.jsonl",
                    [{"id": items[0]["id"], "before": "我打过电话。", "after": items[0]["zh"],
                      "reason": "漏了 not", "type": "negation"}])
    if stage == 5:
        ep.put_rows(dest / "segmentation.jsonl", [])
        ep.put(dest / "segmentation_report.md", "原切分可保留。\n")
        if not managed:
            ep.local_action(job, "render")


class TestSubtitleFiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job, self.cues = fake_input(Path(temp.name))
        for stage in (1, 2, 3):
            mock_products(self.job, self.cues, stage)
        ep.local_action(self.job, "map")

    def test_anchored_split_does_not_skip_silence(self):
        ep.put_rows(ep.folder(self.job, 5) / "segmentation.jsonl", [
            {"source_ids": [self.cues[0]["id"]], "reason": "映射到已知词边界",
             "parts": [{"en": "I did not", "zh": "我没"}, {"en": "call.", "zh": "打过电话。"}]},
        ])
        ep.put(ep.folder(self.job, 5) / "segmentation_report.md", "第一条使用词边界。\n")
        ep.local_action(self.job, "render")
        for stage in ep.ARTIFACTS:
            ep.validate(self.job, stage)
        final = ep.parse_srt((ep.folder(self.job, 5) / "final_bilingual.srt").read_text())
        self.assertEqual([c.timecode for c in final],
                         ["00:00:00,000 --> 00:00:00,900", "00:00:01,000 --> 00:00:02,000",
                          "00:00:02,100 --> 00:00:03,900"])
        self.assertIn("我没打过电话。", (ep.folder(self.job, 4) / "bilingual_draft.srt").read_text())

    def test_reject_unanchored_cut_and_mixed_speakers(self):
        dest = ep.folder(self.job, 5) / "segmentation.jsonl"
        ep.put_rows(dest, [{"source_ids": [self.cues[0]["id"]], "reason": "试切",
                            "parts": [{"en": "I did", "zh": "我"}, {"en": "not call.", "zh": "没打过电话。"}]}])
        with self.assertRaisesRegex(ValueError, "没有可核实"):
            ep.local_action(self.job, "render")
        ep.put_rows(dest, [{"source_ids": [c["id"] for c in self.cues], "reason": "误合并",
                            "parts": [{"en": "I did not call. Read the sign.", "zh": "我没打过电话。看告示。"}]}])
        with self.assertRaisesRegex(ValueError, "不同说话人"):
            ep.local_action(self.job, "render")

    def test_gap_is_not_a_timing_rejection_for_same_speaker(self):
        self.cues[1].update(speaker="one", start_ms=2640, timecode="00:00:02,640 --> 00:00:03,900")
        ep.put_rows(ep.folder(self.job, 0) / "cue_map.jsonl", self.cues)
        dest = ep.folder(self.job, 5)
        ep.put_rows(dest / "segmentation.jsonl", [{"source_ids": [c["id"] for c in self.cues],
                    "reason": "同一说话人继续句意", "parts": [
                        {"en": "I did not call. Read the sign.", "zh": "我没打过电话。看告示。"}]}])
        ep.put(dest / "segmentation_report.md", "同一说话人。\n")
        ep.local_action(self.job, "render")
        ep.validate(self.job, 5)
        self.assertEqual(len(ep.parse_srt((dest / "final_bilingual.srt").read_text())), 1)

    def test_reject_undocumented_text_changes(self):
        ep.put_rows(ep.folder(self.job, 3) / "factcheck_changes.jsonl", [])
        with self.assertRaisesRegex(ValueError, "没有覆盖"):
            ep.validate(self.job, 3)
        ep.put_rows(ep.folder(self.job, 5) / "segmentation.jsonl", [
            {"source_ids": [self.cues[0]["id"]], "reason": "未经授权的重译",
             "parts": [{"en": "I called.", "zh": "我没打过电话。"}]},
        ])
        with self.assertRaisesRegex(ValueError, "改变了英文"):
            ep.local_action(self.job, "render")

    def test_corrected_release_requires_evidence_for_each_remaining_asr_fix(self):
        ep.put_json(ep.folder(self.job, 0) / "official_context.json",
                    {"locked_cues": {}, "corrected_source": {"pending_ids": [self.cues[0]["id"]]}})
        ep.validate(self.job, 1)
        stage = ep.folder(self.job, 1)
        draft = list(ep.rows(stage / "bilingual_draft.jsonl"))
        before = draft[0]["en"]
        draft[0]["en"] = "I did not call!"
        ep.put_rows(stage / "bilingual_draft.jsonl", draft)
        ep.local_action(self.job, "corrected")
        with self.assertRaisesRegex(ValueError, "没有覆盖全部实际修改"):
            ep.validate(self.job, 1)
        fix = {"id": draft[0]["id"], "status": "corrected", "before": before,
               "after": draft[0]["en"], "reason": "独立原文对照确认感叹语气"}
        ep.put_rows(stage / "asr_corrections.jsonl", [fix])
        with self.assertRaisesRegex(ValueError, "ASR 修正缺少证据"):
            ep.validate(self.job, 1)
        fix["sources"] = ["测试用的官方对照行 A01"]
        ep.put_rows(stage / "asr_corrections.jsonl", [fix])
        ep.validate(self.job, 1)
        skip = {"id": draft[1]["id"], "status": "non_dialogue", "kind": "lyric", "action": "drop",
                "reason": "模拟非对白决定", "sources": ["测试对照 A02"]}
        ep.put_rows(stage / "asr_corrections.jsonl", [fix, skip])
        with self.assertRaisesRegex(ValueError, "保留所有原条目"):
            ep.validate(self.job, 1)

    def test_locked_line_and_changed_original_are_rejected(self):
        ep.put_json(ep.folder(self.job, 0) / "official_context.json",
                    {"locked_cues": {self.cues[1]["id"]: {"text": "官方整句。"}}})
        with self.assertRaisesRegex(ValueError, "官方整句"):
            ep.validate(self.job, 2)
        ep.put(self.job / "input.srt", "someone changed the source")
        with self.assertRaisesRegex(ValueError, "原始 SRT"):
            ep.validate(self.job, 0)

    def test_new_jobs_require_and_seal_the_polish_handoff(self):
        path = ep.folder(self.job, 0) / "input.json"
        self.assertNotIn("polish_report.md", ep.validate(self.job, 2))
        ep.put_json(path, {**ep.read_json(path), "artifact_schema": 2})
        with self.assertRaisesRegex(ValueError, "缺少 polish_report.md"):
            ep.validate(self.job, 2)
        report = ep.folder(self.job, 2) / "polish_report.md"
        ep.put(report, "")
        with self.assertRaisesRegex(ValueError, "不能为空"):
            ep.validate(self.job, 2)
        ep.put(report, "请核对 example:00001 的否定。\n")
        self.assertEqual(ep.validate(self.job, 2)["polish_report.md"], ep.digest(report))

    def test_short_ids_preserve_source_identity_anchors_and_locks(self):
        src = ep.folder(self.job, 0)
        first = dict(self.cues[0], audio_id="first")
        second = dict(self.cues[1], id="second:00001", audio_id="second", number="1")
        ep.write_stage0(src, [first, second], [{"id": second["id"], "after_words": 1}],
                        ep.read_json(src / "input.json"), {"locked_cues": {second["id"]: {"text": "定稿。"}}})
        self.assertEqual((src / "source_en.txt").read_text(), "1\tI did not call.\n2\tRead the sign.\n")
        self.assertEqual([(c["id"], c["source_id"], c["timecode"]) for c in ep.rows(src / "cue_map.jsonl")],
                         [("1", first["id"], first["timecode"]), ("2", second["id"], second["timecode"])])
        self.assertEqual(list(ep.rows(src / "word_times.jsonl")), [{"id": "2", "after_words": 1}])
        self.assertEqual(ep.read_json(src / "official_context.json")["locked_cues"],
                         {"2": {"text": "定稿。", "cue_id": "2"}})
        ep.validate(self.job, 0)


class TestCompactProtocol(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.job, cues = fake_input(root)
        database = root / "official.sqlite"
        with sqlite3.connect(database) as db:
            db.execute("CREATE TABLE term (normalized, english, zh_hans, origin, confidence, source, kind, accepted)")
            db.execute("INSERT INTO term VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       ("vapid", "Vapid", "威皮", "gta6_archive", 1, "archive", "brand", 1))
        self.enterContext(patch.dict(ep.ASSETS, official_memory=database))
        src = ep.folder(self.job, 0)
        points = [{"id": cues[0]["id"], "after_words": k, "left_end_ms": k * 300,
                   "right_start_ms": k * 300 + 70} for k in (2, 3)]
        ep.write_stage0(src, cues, points, ep.read_json(src / "input.json"), {"locked_terms": {}, "locked_cues": {}})
        self.draft = [{"id": "1", "en": "I did not text.", "zh": "我没发短信。"},
                      {"id": "2", "en": "Read the sign.", "zh": "看告示。"}]
        self.asr = [{"id": "1", "status": "corrected", "before": "I did not call.", "after": "I did not text.",
                     "reason": "模拟纠音", "sources": ["fixture"]},
                    {"id": "2", "status": "non_dialogue", "kind": "hallucination", "action": "drop",
                     "reason": "模拟证据确认该条不是对话", "sources": ["fixture"]}]

    def write(self, stage, name, data):
        path = ep.folder(self.job, stage) / name
        (ep.put if isinstance(data, str) else ep.put_rows)(path, data)
        return path

    def prepare_translation(self):
        self.write(1, "bilingual_draft.jsonl", self.draft)
        self.write(1, "asr_corrections.jsonl", self.asr)
        self.write(1, "translation_notes.md", "模拟译注。\n")
        ep.local_action(self.job, "corrected")
        ep.validate(self.job, 1)

    def prepare_polish(self, edits):
        self.write(2, "polish_edits.jsonl", edits)
        self.write(2, "polish_report.md", "模拟润色。\n")
        ep.local_action(self.job, "polish")
        ep.validate(self.job, 2)

    def test_compact_handoffs_keep_non_dialogue_evidence_and_verified_time(self):
        self.prepare_translation()
        source = ep.folder(self.job, 1) / "polish_input.jsonl"
        self.assertEqual([r["id"] for r in ep.rows(source)], ["1"])
        with self.assertRaisesRegex(ValueError, "新增分号或正文括注"):
            self.prepare_polish([{"id": "1", "zh": "我发的是 Text（短信）；"}])
        self.prepare_polish([{"id": "1", "zh": "我可发了短信。"}])
        preview = (ep.folder(self.job, 2) / "polish_diff.md").read_text()
        self.assertIn('"polished_zh":"我可发了短信。"', preview)
        self.assertNotIn("Read the sign.", preview)
        self.write(3, "factcheck_report.md", "按英文恢复否定。\n")
        patch = {"id": "1", "before": "我可发了短信。", "after": "我可没发短信。",
                 "type": "negation", "reason": "英语有 not"}
        self.write(3, "factcheck_changes.jsonl", [dict(patch, id="2", before="看告示。")])
        with self.assertRaisesRegex(ValueError, "超出待审范围"):
            ep.local_action(self.job, "verified")
        self.write(3, "factcheck_changes.jsonl", [patch])
        ep.local_action(self.job, "verified")
        ep.local_action(self.job, "map")
        view = list(ep.rows(ep.folder(self.job, 4) / "seg_view.jsonl"))
        self.assertEqual([(r["id"], r["zh"], r["cuts_after_words"]) for r in view], [("1", patch["after"], [2])])
        self.write(5, "segmentation.jsonl", [{"source_ids": ["1"], "reason": "使用未改动片段中的合法切点",
                   "parts": [{"en": "I did", "zh": "我可"}, {"en": "not text.", "zh": "没发短信。"}]}])
        self.write(5, "segmentation_report.md", "模拟切分。\n")
        ep.local_action(self.job, "render")
        for stage in ep.ARTIFACTS:
            ep.validate(self.job, stage)
        final = ep.parse_srt((ep.folder(self.job, 5) / "final_bilingual.srt").read_text())
        self.assertEqual([c.timecode for c in final], ["00:00:00,000 --> 00:00:00,600", "00:00:00,670 --> 00:00:02,000"])
        mapping = list(ep.rows(ep.folder(self.job, 5) / "final_cue_map.jsonl"))
        self.assertEqual(mapping[-1]["source_ids"], ["2"])
        self.assertIn("dropped_reason", mapping[-1])

    def test_new_official_match_is_reviewable_even_without_polish_edit(self):
        self.draft[0].update(en="Meet Vapid tomorrow.", zh="明天去见瓦匹德。")
        self.asr[0]["after"] = self.draft[0]["en"]
        self.prepare_translation()
        self.prepare_polish([])
        refresh = ep.read_json(ep.folder(self.job, 1) / "official_context_refreshed.json")
        self.assertEqual(refresh["newly_matched_terms"], [{"en": "Vapid", "zh": "威皮", "ids": ["1"]}])
        self.assertIn('"official":{"Vapid":"威皮"}', (ep.folder(self.job, 2) / "polish_diff.md").read_text())
        self.write(3, "factcheck_changes.jsonl", [{"id": "1", "before": self.draft[0]["zh"],
                   "after": "明天去见威皮。", "type": "name", "reason": "采用本地官方译名"}])
        ep.local_action(self.job, "verified")
        actual = list(ep.rows(ep.folder(self.job, 3) / "bilingual_verified.jsonl"))
        self.assertEqual(actual[0], {**self.draft[0], "zh": "明天去见威皮。"})


class FakeOrca:
    def __init__(self):
        self.launches, self.started, self.tasks, self.finished = [], [], [], set()
        self.task_names, self.renames = [], []
        self.handles, self.next_run = {}, 0

    def __call__(self, *args):
        flags = {args[i]: args[i+1] for i in range(2, len(args)-1) if args[i].startswith("--")}
        verb = args[1]
        if verb == "run-create":
            self.next_run += 1
            return {"run": {"id": f"run-{self.next_run}"}}
        if verb == "task-create":
            task = f"task-{len(self.tasks)+1}"
            self.tasks.append((task, json.loads(flags["--deps"])))
            self.task_names.append((flags["--task-title"], flags["--display-name"]))
            return {"task": {"id": task}}
        if verb == "launch":
            handle = f"terminal-{len(self.launches)+1}"
            self.launches.append((handle, flags["--model"], flags["--effort"]))
            if flags["--surface"] == "chat":
                return {"outcome": {"kind": "structured", "sessionId": handle}}
            return {"outcome": {"kind": "terminal", "handle": handle}}
        if verb == "worker-start":
            d = f"dispatch-{len(self.started)+1}"
            self.started.append((flags["--task"], flags["--terminal"], d))
            return {"taskId": flags["--task"], "dispatchId": d, "state": "ready"}
        if verb == "worker-show":
            task, term, d = next(x for x in self.started if x[2] == flags["--dispatch"])
            completed = d in self.finished
            return {"dispatch": {"id": d, "taskId": task},
                    "worker": {"agentTerminalHandle": term, "state": "succeeded" if completed else "running",
                               "stage": "settled" if completed else "working"},
                    "projection": {"liveness": {"verdict": "live"}}}
        if verb == "worker-read":
            _, handle, _ = next(x for x in self.started if x[2] == flags["--dispatch"])
            return {"sourceIdentity": f"transcript:{handle}", "provider": "codex"}
        if verb == "task-update":
            return {}
        if verb == "rename":
            target = flags.get("--session") or flags["--terminal"]
            self.renames.append((target, flags.get("--name") or flags["--title"]))
            return {}
        raise AssertionError(args)

    def evidence(self, handle, agent):
        return {"handle": handle, "pane": f"pane:{handle}", "orca_session_id": self.handles.setdefault(
            handle, handle.removeprefix("orca_session_id:")), "incarnation": "inc", "agent_state": "done"}

    def settings(self, session_id, agent, *, started=True):
        _, model, effort = next(row for row in self.launches if session_id == row[0])
        return {"agent": agent, "model": model, "effort": effort}


class TestCoordinator(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.job, self.cues = fake_input(self.base)
        with patch.object(flow, "prepare", return_value=self.job):
            flow.queue(self.base, self.job.name)
        self.fake = FakeOrca()
        self.enterContext(patch.object(flow, "orca", self.fake))
        self.enterContext(patch.object(flow, "terminal_session", self.fake.evidence))
        self.enterContext(patch.object(flow, "chat_session", self.fake.evidence))
        self.enterContext(patch.object(flow, "chat_settings", self.fake.settings))
        self.owner = {"provider_session_id": "unit-owner", **ep.CFG["models"]["coordinator"]}

    def advance(self):
        return flow.advance(self.base, self.owner, None)[0]

    def settle(self, stage, mode="valid"):
        state = ep.read_json(self.job / flow.STATE)
        self.fake.finished.add(state["current"][str(stage)])
        mock_products(self.job, self.cues, stage, mode, managed=True)
        if stage == 5:
            ep.local_action(self.job, "render")
            ep.validate(self.job, 5)

    def test_native_dag_with_readable_roles_and_same_translator(self):
        self.advance()
        self.assertEqual(len(self.fake.started), 1)
        self.assertNotIn("worker-gate", (ep.folder(self.job, 1) / "task.md").read_text())
        self.advance()
        self.assertEqual(len(self.fake.started), 1)
        self.settle(1)
        self.advance()
        self.settle(2)
        self.advance()
        draft = list(ep.rows(ep.folder(self.job, 1) / "bilingual_draft.jsonl"))
        polished = list(ep.rows(ep.folder(self.job, 2) / "bilingual_polished.jsonl"))
        self.assertEqual(polished, [dict(draft[0], zh="我打过电话。"), draft[1]])
        self.assertNotIn("corrected_en.txt", (ep.folder(self.job, 2) / "task.md").read_text())
        self.settle(3)
        self.advance()
        self.settle(5)
        with patch.object(flow, "local_action", side_effect=AssertionError("coordinator must not render")), \
                patch.object(flow, "validate", side_effect=AssertionError("coordinator must not revalidate")):
            result = self.advance()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(set(ep.read_json(self.job / flow.STATE)["accepted"]["5"]), {"final_bilingual.srt"})
        self.assertEqual([x[1] for x in self.fake.started],
                         ["orca_session_id:terminal-1", "orca_session_id:terminal-2",
                          "orca_session_id:terminal-1", "orca_session_id:terminal-3"])
        self.assertEqual([x[1] for x in self.fake.tasks], [[], ["task-1"], ["task-2"], ["task-3"]])
        self.assertEqual(len(self.fake.launches), 3)
        self.assertEqual(self.fake.task_names, [(n, n) for n in flow.TITLES.values()])
        self.assertEqual(self.fake.renames, [
            ("terminal-1", "译者与事实审校 · example"),
            ("terminal-2", "中文对白润色 · example"),
            ("terminal-3", "字幕切分与时间轴校对 · example"),
        ])
        self.assertEqual(self.fake.launches[-1][1:], ("gpt-6.1-terra", "xhigh"))
        flow.rerun(self.job, ep.read_json(self.job / flow.STATE), 5)
        result = self.advance()
        self.assertEqual(result["validated"], [0, 1, 2, 3, 4])
        self.assertEqual(self.fake.started[-1][:2], ("task-4", "orca_session_id:terminal-3"))
        self.assertEqual(len(self.fake.launches), 3)

    def test_reject_bad_handoff_and_replaced_session(self):
        self.advance()
        self.settle(1)
        self.advance()
        self.settle(2, mode="unknown cue")
        failed = self.advance()
        self.assertEqual(failed["status"], "blocked")
        self.assertIn("润色改动的 ID", failed["problem"])
        self.assertEqual(len(self.fake.started), 2)
        flow.rerun(self.job, ep.read_json(self.job / flow.STATE), 2)
        self.advance()
        self.settle(2)
        self.fake.handles["orca_session_id:terminal-1"] = "different"
        failed = self.advance()
        self.assertIn("原会话", failed["problem"])
        self.assertEqual(len(self.fake.launches), 2)
        self.assertEqual(len(self.fake.started), 3)

    def test_checks_requested_options_without_involving_worker(self):
        with patch.object(flow, "chat_settings", return_value={**ep.CFG["models"]["translator"], "effort": "low"}):
            failed = self.advance()
        self.assertEqual(failed["status"], "blocked")
        self.assertIn("实际 Agent 配置", failed["problem"])
        self.assertEqual(self.fake.started, [])

    def test_dispatches_new_chat_without_requiring_an_active_pane(self):
        with patch.object(flow, "chat_session", side_effect=ValueError("no visible pane")) as active:
            result = self.advance()
        self.assertEqual(result["status"], "running")
        self.assertEqual(len(self.fake.started), 1)
        active.assert_not_called()

    def test_batch_admission_waits_for_first_accepted_episode(self):
        capacity = flow.CFG["max_parallel_episodes"]
        for number in range(capacity + 1):
            audio_id = f"queued-{number:02d}"
            job, _ = fake_input(self.base, audio_id)
            with patch.object(flow, "prepare", return_value=job):
                flow.queue(self.base, audio_id)
        self.advance()
        self.assertEqual(len(self.fake.launches), 1)
        self.assertEqual(len([s for _, s in flow.inventory(self.base) if s["status"] == "queued"]), capacity + 1)
        for stage in (1, 2, 3, 5):
            self.settle(stage)
            self.advance()
        states = [s for _, s in flow.inventory(self.base)]
        self.assertEqual([s["status"] for s in states], ["complete"] + ["running"] * capacity + ["queued"])
        self.assertEqual(len({s["run_id"] for s in states if s["run_id"]}), 1 + capacity)
        self.assertEqual(len({w["handle"] for s in states for w in s["workers"].values()}), 3 + capacity)
        self.advance()
        self.assertEqual(len(self.fake.launches), 3 + capacity)

    def test_retry_legacy_polisher_only_when_native_reports_no_delivery(self):
        self.advance()
        self.settle(1)
        self.advance()
        state = ep.read_json(self.job / flow.STATE)
        state["workers"][ep.ROLE[2]].update(surface="terminal", session=None)
        old_dispatch = state["current"]["2"]
        with patch.object(flow, "observation", return_value=({"state": "starting", "stage": "awaiting_agent"}, {})):
            with self.assertRaisesRegex(ValueError, "尚未确证"):
                flow.retry_undelivered(self.job, state, 2)
        orphan = {"state": "failed", "stage": "agent_readiness",
                  "lastError": "Its agent wasn't ready within 10 min, so Orca never typed its brief."}
        with patch.object(flow, "observation", return_value=(orphan, {})):
            flow.retry_undelivered(self.job, state, 2)
        self.assertEqual(state["retry_of"]["2"], old_dispatch)
        self.assertEqual(state["tasks"]["2"], "task-2")
        self.assertEqual(state["workers"][ep.ROLE[1]]["handle"], "orca_session_id:terminal-1")
        self.assertNotIn(ep.ROLE[2], state["workers"])

    def test_segmentation_recovery_does_not_stop_an_assigned_dispatch(self):
        self.advance()
        for stage in (1, 2, 3):
            self.settle(stage)
            self.advance()
        state = ep.read_json(self.job / flow.STATE)
        state["workers"][ep.ROLE[5]].update(surface="terminal", session=None)
        started = {"state": "starting", "stage": "awaiting_agent"}
        with patch.object(flow, "observation", return_value=(started, {"liveness": {"verdict": "live"}})):
            with patch.object(flow, "orca", return_value={
                "dispatch": {"status": "dispatched", "assigneeHandle": state["workers"][ep.ROLE[5]]["handle"]},
            }) as native:
                with self.assertRaisesRegex(ValueError, "原 Dispatch 已投递"):
                    flow.retry_undelivered(self.job, state, 5)
                self.assertEqual(native.call_count, 1)
                self.assertEqual(native.call_args.args[1], "worker-show")

    def test_legacy_translator_session_loads_without_rewriting_record(self):
        self.advance()
        self.settle(1)
        self.advance()
        path = self.job / flow.STATE
        state = ep.read_json(path)
        old_session = state["workers"].pop(ep.ROLE[1])
        state["workers"]["A"] = old_session
        ep.put_json(path, state)
        old_checksum = ep.digest(path)
        loaded = flow.load_state(self.job)
        self.assertEqual(loaded["workers"][ep.ROLE[1]], old_session)
        self.assertEqual(flow.existing_worker(loaded, ep.ROLE[1]), old_session["handle"])
        self.assertEqual(ep.digest(path), old_checksum)


if __name__ == "__main__":
    unittest.main()
