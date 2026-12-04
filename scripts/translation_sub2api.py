"""The two Sub2API inference routes used by offline subtitle preparation."""

import json
import os
import threading
import time
import tomllib
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler


MODELS = {
    "gpt": ("gpt-6.1-sol", "high", "responses"),
    "deepseek": ("DeepSeek-V4.1-Flash", "max", "messages"),
}


class RequestFailed(RuntimeError):
    def __init__(self, status, retryable=False):
        super().__init__(str(status))
        self.retryable = retryable


class OutputLimit(RequestFailed):
    def __init__(self):
        super().__init__("output_token_limit", retryable=True)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Sub2API:
    def __init__(self, profile, usage_path, *, use_local_config=False):
        self.model, self.effort, self.protocol = MODELS[profile]
        env = "GAMESUB_" + self.protocol.upper()
        base = os.environ.get(env + "_BASE_URL")
        key = os.environ.get(env + "_KEY")
        if not base and not key and use_local_config:
            if self.protocol == "responses":
                path = Path.home() / ".codex/config.toml"
                cfg = tomllib.loads(path.read_text(encoding="utf-8"))
                provider = cfg["model_providers"][cfg["model_provider"]]
                base, key = provider["base_url"], provider["experimental_bearer_token"]
            else:
                path = Path.home() / ".claude/settings.json"
                cfg = json.loads(path.read_text(encoding="utf-8"))["env"]
                base, key = cfg["ANTHROPIC_BASE_URL"], cfg["ANTHROPIC_AUTH_TOKEN"]
        if not base or not key:
            raise ValueError(f"请设置 {env}_BASE_URL 和 {env}_KEY，或显式使用 --local-sub2api")
        url = urlsplit(base)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.query or url.fragment:
            raise ValueError(f"{env}_BASE_URL 必须是有效的 Sub2API 端点")
        base = base.rstrip("/")
        self.url = base + ("" if base.endswith("/v1") else "/v1") + "/" + self.protocol
        self.headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if self.protocol == "messages":
            self.headers["anthropic-version"] = "2023-06-01"
        self.usage_path, self.lock = usage_path, threading.Lock()

    def ask(self, prompt, stage, *, max_output_tokens=None):
        if self.protocol == "responses":
            payload = dict(model=self.model, input=prompt,
                           max_output_tokens=max_output_tokens or 16000, store=False,
                           reasoning={"effort": self.effort})
        else:
            payload = dict(model=self.model, max_tokens=max_output_tokens or 32768,
                           thinking={"type": "adaptive"},
                           output_config={"effort": self.effort},
                           messages=[{"role": "user", "content": prompt}])
        request = Request(self.url, json.dumps(payload, ensure_ascii=False).encode(),
                          self.headers, method="POST")
        t0 = time.monotonic()
        entry = {"stage": stage, "model": self.model, "effort": self.effort, "protocol": self.protocol}
        try:
            with build_opener(NoRedirect()).open(request, timeout=360) as response:
                data = json.load(response)
                entry["request_id"] = response.headers.get("x-request-id") or data.get("id")
            usage = data.get("usage") or {}
            inp, out = usage.get("input_tokens"), usage.get("output_tokens")
            if self.protocol == "responses":
                cached = (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
                reason = (usage.get("output_tokens_details") or {}).get("reasoning_tokens")
                status = data.get("status")
                blocks = [part.get("text", "") for msg in data.get("output", [])
                          if msg.get("type") == "message" for part in msg.get("content", [])
                          if part.get("type") == "output_text"]
                complete = status == "completed"
                length_limited = status == "incomplete" and (
                    data.get("incomplete_details") or {}).get("reason") == "max_output_tokens"
            else:
                cached = usage.get("cache_read_input_tokens", 0)
                if inp is not None:
                    inp += cached + usage.get("cache_creation_input_tokens", 0)
                reason = None
                status = data.get("stop_reason")
                blocks = [part.get("text", "") for part in data.get("content", [])
                          if part.get("type") == "text"]
                complete = status in {"end_turn", "stop_sequence"}
                length_limited = status == "max_tokens"
            entry.update(input_tokens=inp, output_tokens=out, cached_input_tokens=cached,
                         reasoning_tokens=reason, returned_model=data.get("model"), status=status)
            if data.get("model") != self.model:
                raise RequestFailed("unexpected_model")
            if length_limited:
                entry["output_limited"] = True
                raise OutputLimit()
            result = "".join(blocks).strip()
            if not complete or not result:
                raise RequestFailed("incomplete_or_empty_reply", retryable=True)
            entry["ok"] = True
            return result
        except HTTPError as exc:
            entry["status"] = exc.code
            exc.close()
            raise RequestFailed(f"HTTP {exc.code}", exc.code in {408, 429} or exc.code >= 500) from None
        except (URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
            entry["status"] = type(exc).__name__
            raise RequestFailed(entry["status"], retryable=True) from None
        finally:
            entry["elapsed_seconds"] = round(time.monotonic() - t0, 3)
            with self.lock, self.usage_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
