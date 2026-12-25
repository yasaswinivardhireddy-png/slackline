"""Client for any OpenAI-compatible model server: llama.cpp, vLLM, NVIDIA NIM or a hosted API.

RTL is confidential, so the default is a server on the same machine.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Reply:
    text: str
    calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0
    message: dict[str, Any] = field(default_factory=dict)


class ChatModel(Protocol):
    name: str

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, **options: Any
    ) -> Reply: ...


class ModelError(RuntimeError):
    pass


class OpenAIModel:
    def __init__(self, url: str | None = None, name: str | None = None, timeout: float = 1500.0) -> None:
        self.url = (url or os.environ.get("SLACKLINE_LLM_URL", "http://127.0.0.1:8080/v1")).rstrip("/")
        self.name = name or os.environ.get("SLACKLINE_LLM_MODEL", "local")
        self.key = os.environ.get("SLACKLINE_LLM_KEY", "none")
        self.timeout = timeout

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, **options: Any) -> Reply:
        body: dict[str, Any] = {"model": self.name, "messages": messages, "temperature": 0.0, "max_tokens": 2048, **options}
        if tools:
            body["tools"] = tools
        started = time.perf_counter()
        data = self._post("/chat/completions", body)
        choice = data["choices"][0]["message"]
        text = re.sub(r"<think>.*?</think>", "", choice.get("content") or "", flags=re.S).strip()
        calls = []
        for i, call in enumerate(choice.get("tool_calls") or []):
            calls.append(ToolCall(call.get("id") or f"call_{i}", call["function"]["name"], _arguments(call)))
        usage = data.get("usage", {})
        message: dict[str, Any] = {"role": "assistant", "content": text}
        if calls:
            message["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                for c in calls
            ]
        return Reply(
            text, calls, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), time.perf_counter() - started, message
        )

    def _post(self, path: str, body: dict[str, Any], attempts: int = 3) -> dict[str, Any]:
        request = urllib.request.Request(
            self.url + path,
            json.dumps(body).encode(),
            {"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"},
        )
        for attempt in range(attempts):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data: dict[str, Any] = json.load(response)
                    return data
            except urllib.error.HTTPError as error:
                detail = error.read().decode(errors="replace")[:500]
                if error.code < 500 and error.code != 429:
                    raise ModelError(f"{error.code}: {detail}") from error
                problem = f"{error.code}: {detail}"
            except TimeoutError as error:  # The answer is too long. Asking again would take just as long.
                raise ModelError(f"no answer within {self.timeout:.0f} s") from error
            except (urllib.error.URLError, ConnectionError) as error:
                if isinstance(getattr(error, "reason", None), TimeoutError):
                    raise ModelError(f"no answer within {self.timeout:.0f} s") from error
                problem = str(error)
            time.sleep(2.0 * (attempt + 1))
        raise ModelError(f"no answer from {self.url}: {problem}")


def _arguments(call: dict[str, Any]) -> dict[str, Any]:
    raw = call["function"].get("arguments") or "{}"
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError:
        return {"_invalid": raw}
    return parsed if isinstance(parsed, dict) else {"_invalid": raw}
