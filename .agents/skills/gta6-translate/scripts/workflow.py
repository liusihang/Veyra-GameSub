"""Run the GTA VI translation DAG on native Orca workers, one event at a time."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from episode import (
    ARTIFACTS, CFG, DEFAULT_OUTPUT, ROLE, ROOT, SKILL, artifact_names, compact_inputs, digest, final_srt_names, folder, job_path,
    local_action, prepare, put, put_json, read_json, require, source_unchanged, validate,
)
from orca_native import (
    NativeError, chat_session, chat_settings, claude_process, codex_turn, coordinator, orca, preflight,
    terminal_session, verify_settings,
)

TITLES = {1: "转录校准与初译", 2: "中文对白润色", 3: "事实与语义核查", 5: "字幕切分与时间轴校对"}
ROLE_NAMES = {"translator": "译者与事实审校", "dialogue_editor": TITLES[2], "subtitle_editor": TITLES[5]}
LEGACY_TITLES = {1: "A 校准与翻译", 2: "B 中文润色", 3: "A 事实核查", 5: "C 字幕切分"}
STATE = "workflow.json"
SESSION_KEYS = ("orca_session_id", "pane", "incarnation")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@contextmanager
def lock(base):
    base.mkdir(parents=True, exist_ok=True)
    with (base / ".scheduler.lock").open("a") as fd:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield


def save(job, state):
    put_json(job / STATE, state)


def load_state(job):
    state = read_json(job / STATE)
    for legacy, role in zip(("A", "B", "C"), (ROLE[1], ROLE[2], ROLE[5]), strict=True):
        if legacy in state["workers"]:
            saved = state["workers"].pop(legacy)
            require(role not in state["workers"] or state["workers"][role] == saved,
                    f"{ROLE_NAMES[role]} 有互相冲突的会话记录")
            state["workers"][role] = saved
    return state


def queue(base, audio_id, **options):
    job = prepare(base, audio_id, **options)
    return register_prepared(job, audio_id)


def register_prepared(job, audio_id):
    if not (job / STATE).is_file():
        label = read_json(folder(job, 0) / "input.json").get("label")
        save(job, {"audio_id": audio_id, "queued_at": now(), "status": "queued", "run_id": None,
                   **({"label": label} if label else {}),
                   "coordinator": None, "tasks": {}, "workers": {}, "current": {},
                   "accepted": {"0": validate(job, 0)}, "attempts": {}, "pending": None, "problem": None})
    return job


def checked_models():
    result = preflight()
    require(result["ok"], "预检失败：" + "；".join(result["blockers"]))
    return result


def validate_seals(job, state):
    source_path = folder(job, 0) / "input.json"
    source = read_json(source_path)
    source_unchanged(source)
    for stage, files in state["accepted"].items():
        for filename, sha in files.items():
            path = folder(job, int(stage)) / filename
            require(path.is_file() and digest(path) == sha, f"已验收的 Stage {stage} 文件发生变化：{filename}")


def seal(job, state, stage):
    if stage == 5 and state.get("worker_finishes_srt"):
        # Timeline validation has already been run by the subtitle editor.
        # The coordinator only registers the delivered SRT files.
        result = {}
        for name in final_srt_names(job):
            path = folder(job, stage) / name
            require(path.is_file(), f"切分者未交付最终字幕：{name}")
            result[name] = digest(path)
    else:
        result = validate(job, stage)
        if stage in ROLE:
            result["worker_session.json"] = digest(folder(job, stage) / "worker_session.json")
    state["accepted"][str(stage)] = result
    save(job, state)


def native_mutation(job, state, kind, target, args, apply):
    require(not state["pending"], "上一次 Orca 修改尚未对账；先执行 reconcile")
    state["pending"] = {"kind": kind, "target": target, "since": now()}
    save(job, state)
    try:
        result = orca(*args)
    except NativeError as exc:
        # Full worker-start can exit nonzero while a Dispatch is known and may
        # already be running. Save that identity; never re-send an unknown turn.
        if kind == "dispatch" and exc.receipt.get("dispatchId"):
            result = exc.receipt
        else:
            state["pending"]["code"] = str(exc)
            save(job, state)
            raise
    apply(result)
    state["pending"] = None
    save(job, state)
    return result


def start_run(job, state):
    objective = f"gta6-translate {state['audio_id']} {state['queued_at']}"
    native_mutation(job, state, "run", objective,
                    ("orchestration", "run-create", "--objective", objective, "--full"),
                    lambda r: state.update(run_id=r["run"]["id"]))


def stage_spec(job, stage):
    spec = (SKILL / "prompts" / f"stage{stage}.md").read_text(encoding="utf-8")
    if stage == 1:
        context = read_json(folder(job, 0) / "official_context.json")
        if context.get("approved_cues"):
            spec = ("## 本集的用户定稿（优先于下文的全量输出要求）\n\n"
                    "照常读整集 source_en.txt；official_context.json 中的 approved_cues 是用户定稿的中英对白，"
                    "只作上下文，统一用语参照 approved_style。bilingual_draft.jsonl 只输出不在 approved_cues 中的 ID，"
                    "保留这些 ID 原编号和顺序；不要在 ASR 记录中写入已定稿 ID。"
                    "协调脚本会自动接回定稿，最终保留其原时间码和全部文字。\n\n" + spec)
    return (spec.replace("{JOB}", str(job)).replace("{MERGE_GAP_REVIEW_MS}", str(CFG["merge_gap_review_ms"]))
            .replace("{FINISH_COMMAND}", shlex.join(["python3", str(SKILL / "scripts/episode.py"), "finish", str(job)])))


def create_task(job, state, stage):
    s = str(stage)
    dest = folder(job, stage)
    spec = dest / "task.md"
    put(spec, stage_spec(job, stage))
    previous = {1: None, 2: 1, 3: 2, 5: 3}[stage]
    deps = [state["tasks"][str(previous)]] if previous is not None else []
    title = TITLES[stage]
    args = ("orchestration", "task-create", "--run", state["run_id"], "--task-title", title, "--display-name", title,
            "--spec-file", str(spec), "--deps", json.dumps(deps), "--full")
    state.setdefault("script_managed", {})[s] = True
    if stage == 5:
        state["worker_finishes_srt"] = True
    native_mutation(job, state, "task", s, args,
                    lambda r: state["tasks"].__setitem__(s, r["task"]["id"]))


def existing_worker(state, role):
    saved = state["workers"][role]
    previous = saved.get("session")
    name = ROLE_NAMES[role]
    require(previous, f"{name}没有成功记录会话身份，不能重新派发")
    read_session = chat_session if saved.get("surface") == "chat" else terminal_session
    current = read_session(saved["handle"], CFG["models"][role]["agent"])
    require(all(previous.get(k) == current.get(k) for k in SESSION_KEYS),
            f"{name}的原会话或原终端已经变化，禁止新开会话补做")
    require(current["agent_state"] in {"done", "idle"}, f"{name}仍在工作或需要输入")
    return saved["handle"]


def launch_worker(job, state, role):
    model = CFG["models"][role]
    need_agent = ("agent", "launch", "--worktree", f"path:{ROOT}", "--agent", model["agent"],
                  "--model", model["model"], "--effort", model["effort"], "--surface", "chat")

    def record(result):
        outcome = result["outcome"]
        require(outcome["kind"] == "structured" and outcome.get("sessionId"),
                "预期的 Orca 原生聊天未启动；禁止回退到未验证的界面")
        handle = f"orca_session_id:{outcome['sessionId']}"
        require(handle not in {w["handle"] for w in state["workers"].values()},
                "Orca 返回了另一个角色已经使用的会话")
        state["workers"][role] = {"requested": model, "handle": handle, "surface": "chat", "name": ROLE_NAMES[role],
                                  "launch_operation_id": result.get("operationId"), "session": None}

    result = native_mutation(job, state, "launch", role, need_agent, record)
    slot = state["workers"][role]
    title = f"{slot['name']} · {state['audio_id']}"
    try:
        orca("chat", "rename", "--session", result["outcome"]["sessionId"], "--name", title)
    except NativeError as exc:
        # The Task already has its readable label; do not restart a session over its tab title.
        slot["rename_warning"] = str(exc)
        save(job, state)
    return slot["handle"]


def record_dispatch(job, state, stage, result):
    s = str(stage)
    task, dispatch = result.get("taskId"), result.get("dispatchId")
    require(task == state["tasks"][s] and dispatch, "Worker 回执与当前 Task 不匹配")
    files = final_srt_names(job) if stage == 5 and state.get("worker_finishes_srt") else artifact_names(job, stage)
    tracked = {"dispatch_id": dispatch, "task_id": task, "state": result["state"],
               "handle": state["workers"][ROLE[stage]]["handle"],
               "started_at": now(), "receipt_next": result.get("nextCommands") or result.get("next"),
               "failed_stage": result.get("failedStage"),
               "task_name": TITLES[stage], "artifacts": [str(folder(job, stage) / p) for p in files]}
    state["current"][s] = dispatch
    state["attempts"].setdefault(s, []).append(tracked)


def dispatch_stage(job, state, stage):
    s, role = str(stage), ROLE[stage]
    created = s not in state["tasks"]
    if created:
        create_task(job, state, stage)
    previous_attempts = state["attempts"].get(s, [])
    managed = state.get("script_managed", {}).get(s)
    slot = state["workers"].get(role)
    if slot is None:
        require(stage != 3, "没有能复用的译者与事实审校会话")
        handle = launch_worker(job, state, role)
    elif managed and stage != 3 and not previous_attempts and slot["session"] is None:
        # Orca has recorded the exact launched chat and launch settings, but
        # agent show can have no places before the first prompt is delivered.
        handle = slot["handle"]
    else:
        handle = existing_worker(state, role)
    if managed:
        slot = state["workers"][role]
        require(slot["surface"] == "chat", "新任务需要 Orca 原生聊天")
        expected = CFG["models"][role]
        session_id = handle.removeprefix("orca_session_id:")
        verify_settings(chat_settings(session_id, expected["agent"], started=bool(slot["session"])), expected)
    retry = state.get("retry_of", {}).get(s)
    if previous_attempts and not retry and not created:
        # This branch is reachable only after an explicit rerun cleared current.
        native_mutation(job, state, "reopen", s,
                        ("orchestration", "task-update", "--run", state["run_id"], "--id", state["tasks"][s],
                         "--status", "ready", "--full"), lambda _: None)
    args = ("orchestration", "worker-start", "--run", state["run_id"], "--task", state["tasks"][s],
            "--terminal", handle, "--keep-open", "--timeout-ms", "35000", "--full")
    if retry:
        args += ("--retry-of", retry)
    native_mutation(job, state, "dispatch", s, args, lambda r: record_dispatch(job, state, stage, r))
    if retry:
        del state["retry_of"][s]
        save(job, state)


def gate_worker(job, stage):
    # Only immutable Tasks dispatched before script-managed verification call this.
    state = load_state(job)
    role = ROLE[stage]
    slot = state["workers"][role]
    expected = CFG["models"][role]
    if slot.get("surface") == "chat":
        session = os.environ.get("ORCA_AGENT_SESSION_ID")
        handle = f"orca_session_id:{session}"
        require(handle == slot["handle"], "不是本集指定的 Orca Worker 聊天")
        current = chat_session(handle, expected["agent"])
        actual = codex_turn() if expected["agent"] == "codex" else chat_settings(session, "claude")
    else:
        handle = os.environ.get("ORCA_TERMINAL_HANDLE")
        require(handle == slot["handle"], "不是本集指定的 Worker 终端")
        actual = codex_turn() if expected["agent"] == "codex" else claude_process()
        current = terminal_session(handle, expected["agent"])
    verify_settings(actual, expected)
    current.update(actual)
    if previous := slot["session"]:
        for k in (*SESSION_KEYS, "provider_session_id"):
            require(previous.get(k) == current.get(k), f"原 Worker 会话的 {k} 已变化")
    elif stage == 3:
        raise ValueError("没有初译的会话证据，不能进行事实核查")
    put_json(folder(job, stage) / "worker_session.json", current)
    print(json.dumps(current, ensure_ascii=False))


def observation(state, stage):
    s = str(stage)
    dispatch = state["current"][s]
    show = orca("orchestration", "worker-show", "--dispatch", dispatch, "--full")
    native = show.get("dispatch") or {}
    require(native.get("id") == dispatch and native.get("taskId") == state["tasks"][s],
            "Orca Worker 查询与已记录的身份不符")
    worker = show.get("worker") or {}
    require(state["workers"][ROLE[stage]]["handle"] in {
                worker.get("agentTerminalHandle"), native.get("assigneeHandle")},
            "Orca Worker 查询显示终端已易主")
    return worker, show.get("projection") or {}


def transcript_identity(dispatch):
    seen = orca("orchestration", "worker-read", "--dispatch", dispatch, "--source", "transcript", "--limit", "1")
    require(seen.get("sourceIdentity") and seen.get("provider") == "codex",
            "Orca 未提供可验证的译者会话来源")
    return seen["sourceIdentity"]


def settle(job, state, stage):
    s = str(stage)
    worker, projection = observation(state, stage)
    attempt = state["attempts"][s][-1]
    attempt.update(state=worker["state"], native_stage=worker["stage"],
                   liveness=(projection.get("liveness") or {}).get("verdict"))
    if worker["state"] in {"failed", "start_unknown", "abandoned", "stopped"}:
        raise ValueError(f"Stage {stage} 的 Dispatch {attempt['dispatch_id']} 为 {worker['state']}；先检查 Orca 回执")
    if worker["state"] != "succeeded":
        save(job, state)
        return False
    slot = state["workers"][ROLE[stage]]
    managed = state.get("script_managed", {}).get(s)
    record = folder(job, stage) / "worker_session.json"
    if managed:
        agent = slot["requested"]["agent"]
        session = chat_session(slot["handle"], agent)
        session.update(chat_settings(session["orca_session_id"], agent))
        if stage in (1, 3):
            same = (slot["session"] or {}).get("transcript_identity")
            if stage == 3 and not same:
                same = transcript_identity(state["current"]["1"])
            session["transcript_identity"] = transcript_identity(state["current"][s])
            require(not same or session["transcript_identity"] == same, "Orca 译者的原会话来源发生变化")
    else:
        session = read_json(record)
    require(session.get("handle") == slot["handle"] and session.get("orca_session_id"),
            "Worker 会话证据缺失或与派发目标不符")
    verify_settings(session, slot["requested"])
    if slot["session"]:
        keys = SESSION_KEYS if managed else (*SESSION_KEYS, "provider_session_id")
        require(all(session.get(k) == slot["session"].get(k)
                    for k in keys),
                "Worker 使用的不是本集保存的原会话")
    slot["session"] = session
    attempt.update(session=session, settled_at=now())
    if managed:
        put_json(record, session)
        if action := {1: "corrected", 2: "polish", 3: "verified" if compact_inputs(job) else None,
                      5: None if state.get("worker_finishes_srt") else "render"}.get(stage):
            local_action(job, action)
        files = final_srt_names(job) if stage == 5 and state.get("worker_finishes_srt") else artifact_names(job, stage)
        attempt["artifacts"] = [str(folder(job, stage) / p) for p in files]
    seal(job, state, stage)
    return True


def finalize_attempt_history(state):
    """Refresh superseded starts whose final native outcome wasn't yet recorded."""
    for attempts in state["attempts"].values():
        for attempt in attempts[:-1]:
            if attempt["state"] not in {"starting", "ready", "outcome_unknown"}:
                continue
            try:
                show = orca("orchestration", "worker-show", "--dispatch", attempt["dispatch_id"], "--full")
                native, worker = show["dispatch"], show["worker"]
                if native.get("id") == attempt["dispatch_id"] and native.get("taskId") == attempt["task_id"]:
                    attempt.update(state=worker["state"], native_stage=worker["stage"],
                                   settled_at=native.get("completedAt"), last_error=worker.get("lastError"))
            except (NativeError, KeyError, TypeError):
                # Prior dispatch metadata cannot invalidate the accepted files.
                continue


def advance_job(job, state, owner):
    if state["status"] in {"complete", "blocked"}:
        return
    if state["coordinator"] is not None:
        require(state["coordinator"] == owner, "本集属于另一 Orca 协调会话；请在那里恢复")
    else:
        state["coordinator"] = owner
    state["status"] = "running"
    save(job, state)
    validate_seals(job, state)
    if state["pending"]:
        raise ValueError("存在未知 Orca 修改；先执行 reconcile")
    if not state["run_id"]:
        start_run(job, state)
    for stage in (1, 2, 3, 4, 5):
        s = str(stage)
        if s in state["accepted"]:
            continue
        if stage == 4:
            local_action(job, "map")
            seal(job, state, stage)
        elif s in state["current"]:
            if not settle(job, state, stage):
                return
        else:
            dispatch_stage(job, state, stage)
            return
    if not state.get("worker_finishes_srt"):
        for stage in ARTIFACTS:
            validate(job, stage)
    validate_seals(job, state)
    finalize_attempt_history(state)
    multi = len(read_json(folder(job, 0) / "input.json").get("tracks", ())) > 1
    state.update(status="complete", completed_at=now(),
                 final=str(folder(job, 5) / ("parts" if multi else "final_bilingual.srt")))
    save(job, state)


def inventory(base):
    if not base.is_dir():
        return []
    jobs = [(p.parent, load_state(p.parent)) for p in base.glob(f"*/{STATE}")]
    return sorted(jobs, key=lambda pair: pair[1]["queued_at"])


def overview(job, state):
    return {"audio_id": state["audio_id"], "status": state["status"], "run_id": state["run_id"],
            **({"label": state["label"]} if "label" in state else {}),
            "validated": sorted(map(int, state["accepted"])), "dispatches": state["current"],
            "pending": state["pending"], "problem": state["problem"], "directory": str(job),
            "final": state.get("final")}


def advance(base, owner, wanted):
    jobs = inventory(base)
    if wanted:
        require(any(s["audio_id"] == wanted for _, s in jobs), f"没有排队记录：{wanted}")
    # A real, validated first episode unlocks batch starts. Advance existing
    # active jobs before admitting new ones; do not exceed the local capacity.
    cap = CFG["max_parallel_episodes"] if any(s["status"] == "complete" for _, s in jobs) else 1
    active = sum(s["status"] in {"running", "blocked"} and bool(s["run_id"]) for _, s in jobs)
    result = []
    for job, state in sorted(jobs, key=lambda pair: pair[1]["status"] == "queued"):
        if (wanted and state["audio_id"] != wanted) or state["coordinator"] not in (None, owner):
            continue
        if state["status"] == "queued":
            if active >= cap:
                continue
            active += 1
        if state["status"] in {"running", "queued"}:
            try:
                advance_job(job, state, owner)
            except (NativeError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                state.update(status="blocked", problem=str(exc))
                save(job, state)
                if not state["run_id"] and not state["pending"]:
                    active -= 1
            if state["status"] == "complete":
                active -= 1
                cap = CFG["max_parallel_episodes"]
        result.append(overview(job, state))
    return result


def rerun(job, state, stage):
    require(not state["pending"], "先对账 Orca 未知操作")
    validate_seals(job, {**state, "accepted": {s: v for s, v in state["accepted"].items() if int(s) < stage}})
    for s, dispatch in state["current"].items():
        if int(s) < stage:
            continue
        worker, projection = observation(state, int(s))
        require(worker["state"] in {"succeeded", "failed"} and worker["stage"] == "settled",
                f"Dispatch {dispatch} 尚未确证结束，禁止重跑")
        slot = state["workers"][ROLE[int(s)]]
        if slot["session"] is None:
            evidence = folder(job, int(s)) / "worker_session.json"
            require(evidence.exists(), "此前没有确证 Worker 身份；先检查 Orca 原会话")
            slot["session"] = read_json(evidence)
        existing_worker(state, ROLE[int(s)])
    archive = job / "history" / now().replace(":", "-")
    for n in ARTIFACTS:
        if n >= stage and (stage_dir := folder(job, n)).exists():
            archive.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stage_dir), str(archive / stage_dir.name))
            state["accepted"].pop(str(n), None)
            state["current"].pop(str(n), None)
    # Native Tasks keep immutable specs, so restore the actual previous brief.
    for n in ROLE:
        previous = folder(archive, n) / "task.md"
        if n >= stage and previous.is_file():
            put(folder(job, n) / "task.md", previous.read_text(encoding="utf-8"))
    if stage == 5 and not state.get("worker_finishes_srt") and compact_inputs(job) and "5" in state["tasks"]:
        # The original Orca task spec is immutable; keep it and its attempt in
        # history, and send the updated brief to the same subtitle editor.
        state["superseded_final_task"] = state["tasks"].pop("5")
        for name in ("segmentation.jsonl", "segmentation_report.md"):
            previous = folder(archive, 5) / name
            if previous.is_file():
                put(folder(job, 5) / name, previous.read_text(encoding="utf-8"))
    for k in ("final", "completed_at"):
        state.pop(k, None)
    state.update(status="running", problem=None)
    save(job, state)


def retry_undelivered(job, state, stage):
    """Approved recovery for a legacy terminal blocked before it received the brief."""
    s, role = str(stage), ROLE[stage]
    require(not state["pending"] and str(stage-1) in state["accepted"] and s not in state["accepted"] and
            s in state["current"], f"没有可以对账的 Stage {stage} 未投递尝试")
    old = state["workers"][role]
    require(old.get("surface") != "chat" and old["session"] is None and
            not (folder(job, stage) / "worker_session.json").exists(), f"{role} 已开始使用会话")
    dispatch = state["current"][s]
    worker, projection = observation(state, stage)
    known_failure = (worker["state"] == "failed" and worker["stage"] == "agent_readiness" and
                     "never typed its brief" in (worker.get("lastError") or ""))
    if not known_failure:
        require(stage in {1, 5} and worker["state"] == "starting" and worker["stage"] == "awaiting_agent" and
                (projection.get("liveness") or {}).get("verdict") == "live",
                f"Orca 尚未确证 {role} 未投递，禁止启动其他会话")
        # This path is explicitly requested only after seeing Orca's startup
        # UI blocker. Stop the exact undelivered Dispatch, never a terminal in bulk.
        show = orca("orchestration", "worker-show", "--dispatch", dispatch, "--full")
        require(show["dispatch"]["status"] == "pending" and not show["dispatch"]["assigneeHandle"],
                "原 Dispatch 已投递或状态变化，继续原会话")
        native_mutation(job, state, "stop", s,
                        ("orchestration", "worker-stop", "--dispatch", dispatch, "--full"),
                        lambda result: require(result.get("state") == "stopped",
                                               "Orca 不能确证原启动已停止"))
    state["attempts"][s][-1].update(state="failed" if known_failure else "stopped",
                                     native_stage="agent_readiness", settled_at=now(),
                                     last_error=worker.get("lastError"))
    state.setdefault("retired_launches", []).append({"role": role, **old})
    state.setdefault("retry_of", {})[s] = state["current"].pop(s)
    del state["workers"][role]
    state.update(status="running", problem=None)
    save(job, state)


def reconcile(job, state):
    pending = state["pending"]
    require(pending, "没有未对账的 Orca 操作")
    kind, target = pending["kind"], pending["target"]
    if kind == "run":
        reply = orca("orchestration", "run-list", "--limit", "100", "--full")
        found = [r for r in reply["runs"] if r["objective"] == target]
        require(len(found) == 1, "不能确认 Run 是否创建；保留原回执，禁止重新派发")
        state["run_id"] = found[0]["id"]
    elif kind in {"task", "reopen"}:
        reply = orca("orchestration", "task-list", "--run", state["run_id"], "--full")
        if kind == "task":
            titles = {TITLES[int(target)], LEGACY_TITLES[int(target)]}
            found = [r for r in reply["tasks"] if r.get("task_title") in titles and
                     (target != "5" or r["id"] != state.get("superseded_final_task"))]
        else:
            found = [r for r in reply["tasks"] if r.get("id") == state["tasks"][target]]
        require(len(found) == 1, "不能确认 Task，禁止重复创建")
        if kind == "task":
            state["tasks"][target] = found[0]["id"]
        else:
            require(found[0]["id"] == state["tasks"][target] and found[0]["status"] == "ready",
                    "不能确认原 Task 已重新就绪")
    elif kind == "dispatch":
        reply = orca("orchestration", "worker-list", "--run", state["run_id"], "--full")
        older = {r["dispatch_id"] for r in state["attempts"].get(target, [])}
        found = [r for r in reply["workers"] if r["taskId"] == state["tasks"][target]
                 and r["dispatchId"] not in older]
        require(len(found) == 1 and found[0]["agentTerminalHandle"] ==
                state["workers"][ROLE[int(target)]]["handle"], "不能确认唯一的原 Worker Dispatch")
        record_dispatch(job, state, int(target), {**found[0], "state": found[0]["workerState"]})
    else:
        raise ValueError("无法自动对账未知的 Agent 启动；按 Orca 回执查找原操作，勿创建替代会话")
    state.update(pending=None, status="running", problem=None)
    save(job, state)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    subs = cli.add_subparsers(dest="action", required=True)
    subs.add_parser("preflight")
    subs.add_parser("queue-ready")
    for action in ("advance", "status"):
        subs.add_parser(action).add_argument("--audio-id")
    submit = subs.add_parser("enqueue")
    submit.add_argument("audio_ids", nargs="+")
    submit.add_argument("--srt", type=Path)
    submit.add_argument("--audio", type=Path)
    submit.add_argument("--duration-ms", type=int)
    for action in ("rerun", "reconcile", "retry-undelivered"):
        p = subs.add_parser(action)
        p.add_argument("audio_id")
        if action == "rerun":
            p.add_argument("stage", type=int, choices=(1, 2, 3, 4, 5))
        elif action == "retry-undelivered":
            p.add_argument("stage", type=int, choices=(1, 2, 5))
    gate = subs.add_parser("worker-gate")
    gate.add_argument("job", type=Path)
    gate.add_argument("stage", type=int, choices=ROLE)
    args = cli.parse_args()
    out = args.output.expanduser().resolve()
    try:
        match args.action:
            case "preflight":
                result = preflight()
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if result["ok"] else 1
            case "queue-ready":
                jobs = inventory(out)
                return 0 if any(s["status"] == "queued" for _, s in jobs) and not any(
                    s["status"] in {"running", "blocked"} for _, s in jobs
                ) and preflight()["ok"] else 1
            case "worker-gate":
                gate_worker(args.job.resolve(), args.stage)
                return 0
            case "status":
                result = [overview(j, s) for j, s in inventory(out)
                          if not args.audio_id or s["audio_id"] == args.audio_id]
            case "enqueue":
                options = dict(srt=args.srt, audio=args.audio, duration_ms=args.duration_ms)
                require(len(args.audio_ids) == 1 or not any(options.values()), "自定义源文件时请只排一集")
                if args.srt:
                    with lock(out):
                        result = [str(queue(out, args.audio_ids[0], **options))]
                else:
                    from batch import prepare_job, resolve_requests
                    require(not (args.audio or args.duration_ms), "自定义音频和时长需同时指定 --srt")
                    plan = resolve_requests(args.audio_ids)
                    with lock(out):
                        result = [str(register_prepared(prepare_job(out, *item), item[0]["audio_id"])) for item in plan]
            case _:
                owner = coordinator()
                checked_models()
                with lock(out):
                    if args.action == "advance":
                        result = advance(out, owner, args.audio_id)
                    else:
                        job = job_path(out, args.audio_id)
                        state = load_state(job)
                        require(state["coordinator"] == owner, "操作需要原 Orca 协调会话")
                        if args.action == "rerun":
                            rerun(job, state, args.stage)
                        elif args.action == "retry-undelivered":
                            retry_undelivered(job, state, args.stage)
                        else:
                            reconcile(job, state)
                        result = overview(job, state)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, NativeError, OSError, KeyError, subprocess.SubprocessError) as exc:
        cli.exit(1, f"{exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
