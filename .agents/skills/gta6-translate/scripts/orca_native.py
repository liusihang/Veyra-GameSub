"""Version-matched Orca CLI calls and model/session evidence for this project."""

import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from episode import ASSETS, CFG, ROOT, require


class NativeError(RuntimeError):
    def __init__(self, message, receipt=None):
        super().__init__(message)
        self.receipt = receipt or {}


def command():
    return os.environ.get("ORCA_CLI_COMMAND") or "orca"


def orca(*args):
    argv = [command(), *args, "--environment", "local", "--json"]
    try:
        process = subprocess.run(argv, cwd=ROOT, text=True, capture_output=True, timeout=50)
        reply = json.loads(process.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise NativeError(f"{' '.join(args[:2])} 未取得可核实回执：{type(exc).__name__}") from exc
    data = reply.get("result") or {}
    if not reply.get("ok") or process.returncode != 0:
        error = reply.get("error") or {}
        code = error.get("code") or data.get("failedStage") or "exit_" + str(process.returncode)
        raise NativeError(f"{' '.join(args[:2])}：{code}", {**data, "error": error})
    return data


def local_output(argv):
    cp = subprocess.run(argv, cwd=ROOT, text=True, capture_output=True, timeout=20)
    require(cp.returncode == 0, f"{Path(argv[0]).name} {argv[-1]} 检查失败（{cp.returncode}）")
    return cp.stdout


def preflight():
    """Read-only: catalogs and real binaries, no worker/session creation or inference."""
    blockers, routes, models = [], {}, {}
    versions = {}
    for binary in (command(), "codex", "claude"):
        try:
            require(shutil.which(binary), f"未找到 {binary}")
            versions[Path(binary).name] = local_output([binary, "--version"]).strip()
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            blockers.append(str(exc))
    try:
        available = {r["id"] for r in orca("agent", "installed")["agents"]}
        blockers.extend(f"Orca 未安装 {agent}" for agent in ("codex", "claude") if agent not in available)
    except (NativeError, KeyError) as exc:
        blockers.append(f"无法读取 Orca agent 名单：{exc}")
    catalog = Path.home() / ".codex/orca-external-models/catalog.py"
    for route in ("codex", "claude"):
        try:
            require(catalog.is_file(), f"缺少本机路由目录助手：{catalog}")
            data = json.loads(local_output([sys.executable, str(catalog), route]))
            require(data.get("agent") == route, f"{route} 目录返回了另一条路由")
            routes[route] = {r["id"]: r for r in data["models"]}
        except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
            blockers.append(f"{route} 模型目录不可确认：{exc}")
    try:
        claude_flags = local_output(["claude", "--help"])
    except (ValueError, OSError, subprocess.SubprocessError):
        claude_flags = ""
    for role, expected in CFG["models"].items():
        agent, model, effort = (expected[k] for k in ("agent", "model", "effort"))
        found = routes.get(agent, {}).get(model)
        evidence = None
        if found is not None:
            if agent == "codex" and effort in found.get("codexEfforts", []):
                evidence = "Codex catalog and Sub2API model directory"
            if agent == "claude":
                # The private Messages /models endpoint can omit effort metadata.
                # Require the real CLI's effort enum; if Orca advertises a per-model
                # list, honor its restriction. Also confirm Orca's selected options at dispatch.
                enum = re.search(r"--effort[^\n]*\n\s*\(([^)]*)\)", claude_flags)
                if enum and effort in [x.strip() for x in enum[1].split(",")] and (
                    found.get("orcaEfforts") is None or effort in found["orcaEfforts"]
                ):
                    evidence = "private Messages model directory + Claude Code effort enum"
        models[role] = {**expected, "available": bool(evidence), "evidence": evidence}
        if not evidence:
            blockers.append(f"{role}: {model} / {effort} 没有确证的目录或 CLI 支持")
    for key in ("official_memory", "series_terms", "localization_readme", "translation_research"):
        if not ASSETS[key].is_file():
            blockers.append(f"缺少项目资料：{ASSETS[key]}")
    return {"ok": not blockers, "versions": versions, "models": models, "blockers": blockers}


def codex_turn():
    thread = os.environ.get("CODEX_THREAD_ID", "")
    require(re.fullmatch(r"[0-9a-fA-F-]{36}", thread), "没有当前 Codex 会话身份")
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
    paths = list((home / "sessions").glob(f"*/*/*/*{thread}.jsonl"))
    require(len(paths) == 1, "找不到唯一的当前 Codex 会话日志")
    turn = None
    with paths[0].open(encoding="utf-8") as stream:
        for line in stream:
            if '"turn_context"' not in line:
                continue
            record = json.loads(line)
            if record.get("type") == "turn_context":
                turn = record["payload"]
    require(turn and turn.get("model") and turn.get("effort"), "Codex 当前轮没有可核实的 model/effort")
    return {"agent": "codex", "model": turn["model"], "effort": turn["effort"],
            "provider_session_id": thread, "evidence": "Codex turn_context"}


def argument(argv, flag):
    result = None
    for index, part in enumerate(argv):
        if part.startswith(flag + "="):
            result = part.split("=", 1)[1]
        elif part == flag and index + 1 < len(argv):
            result = argv[index+1]
    return result


def claude_process():
    # This is called by Claude's own Bash tool. Only return the two public launch
    # flags from its ancestry; never show or persist raw process commands.
    pid = os.getppid()
    for _ in range(12):
        cp = subprocess.run(["ps", "-ww", "-p", str(pid), "-o", "ppid=", "-o", "command="],
                            capture_output=True, text=True, timeout=3)
        top = cp.stdout.strip().split(maxsplit=1)
        if len(top) != 2 or not top[0].isdigit():
            break
        parent, process_cmd = int(top[0]), top[1]
        try:
            args = shlex.split(process_cmd)
        except ValueError:
            args = []
        # Standalone Claude binary, or Node with the package's CLI script.
        names = [part for part in args[:3] if Path(part).name == "claude" or
                 "/claude-code/cli." in part or part.endswith("/bin/claude")]
        if names and args and Path(args[0]).name not in {"zsh", "bash", "sh", "fish"}:
            model, effort = argument(args, "--model"), argument(args, "--effort")
            require(model and effort, "Claude Code 进程缺少显式 model/effort")
            env_effort = os.environ.get("CLAUDE_CODE_EFFORT_LEVEL")
            require(env_effort in {None, "", effort}, "Claude Code 的环境档位与启动参数不一致")
            require(os.environ.get("MAX_THINKING_TOKENS") != "0", "Claude Code 环境关闭了思考")
            directories = {Path.home() / ".claude", ROOT / ".claude"}
            if os.environ.get("CLAUDE_CONFIG_DIR"):
                directories.add(Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser())
            for directory in directories:
                for filename in ("settings.json", "settings.local.json", "managed-settings.json"):
                    if (path := directory / filename).is_file():
                        cap = json.loads(path.read_text(encoding="utf-8")).get("maxEffortLevel")
                        require(not cap or cap in {"max", "ultra"} or effort != "max",
                                "Claude Code 配置的档位上限低于 max")
            return {"agent": "claude", "model": model, "effort": effort,
                    "evidence": "Claude Code process flags and local effort caps"}
        if parent <= 1 or parent == pid:
            break
        pid = parent
    raise ValueError("无法从当前 Bash 工具的上级进程确证 Claude Code 的 model/effort")


def verify_settings(observed, expected):
    actual = {k: observed.get(k) for k in ("agent", "model", "effort")}
    require(actual == expected, f"实际 Agent 配置 {actual} 与要求 {expected} 不符")


def coordinator():
    caller = os.environ.get("ORCA_AGENT_SESSION_ID") or os.environ.get("ORCA_TERMINAL_HANDLE")
    require(caller, "请在 GTA6Sub 的 Orca Codex 会话中运行；当前没有 Orca 会话身份")
    observed = codex_turn()
    verify_settings(observed, CFG["models"]["coordinator"])
    observed["orca_caller"] = caller
    return observed


def terminal_session(handle, agent):
    # Only use Orca's inventory metadata, never the worker's terminal transcript.
    inventory = orca("terminal", "list", "--worktree", f"path:{ROOT}", "--limit", "100")
    matches = [t for t in inventory["terminals"] if t.get("handle") == handle]
    require(len(matches) == 1 and matches[0].get("connected"), "原 Worker 终端不可核实或已关闭")
    terminal = matches[0]
    # A retained background PTY can be absent from the renderer layout. Its
    # exact recorded pane and unchanged incarnation still bind the Orca session.
    pane = terminal.get("recordedPaneKey") or f"{terminal['tabId']}:{terminal['leafId']}"
    visible = orca("agent", "list", "--worktree", f"path:{ROOT}")
    require(not visible.get("truncated"), "Agent 名单不完整")
    candidates = [a for a in visible["agents"] if a.get("paneKey") == pane and a.get("agent") == agent
                  and a.get("kind") == "terminal" and a.get("orcaSessionId")]
    require(len(candidates) == 1, "没有唯一、可核实的原 Orca Worker 会话")
    found = candidates[0]
    return {"handle": handle, "pane": pane, "orca_session_id": found["orcaSessionId"],
            "agent_state": found["state"], "incarnation": terminal.get("incarnationId") or terminal.get("ptyId")}


def chat_session(handle, agent):
    result = orca("agent", "show", handle)
    places = [entry for entry in result["places"] if entry.get("agent") == agent and entry.get("kind") == "chat"]
    require(len(places) == 1, "没有唯一、可核实的原 Orca 聊天会话")
    item = places[0]
    return {"handle": handle, "pane": item["paneKey"], "orca_session_id": result["orcaSessionId"],
            "agent_state": item["state"], "incarnation": None}


def chat_settings(session_id, agent, *, started=True):
    # Read the local Orca structured session's options. Reuse the
    # owner's existing authenticated IPC helper; never expose its token or config.
    local = Path.home() / ".codex/orca-external-models/catalog.py"
    require(local.is_file(), "缺少本机 Orca 目录与 IPC 助手")
    spec = importlib.util.spec_from_file_location("gta_local_orca_catalog", local)
    catalog = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(catalog)
    result = catalog.rpc("agentSession.options", {"sessionId": session_id})
    require(not started or result.get("sessionNeverStarted") is False, "原生会话尚未启动，无法证实档位")
    options = result["current"]
    return {"agent": agent, "model": options.get("model"), "effort": options.get("effort"),
            "evidence": "Orca native chat selected options"}
