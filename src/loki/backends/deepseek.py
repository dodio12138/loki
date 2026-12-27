"""DeepSeek API 后端（OpenAI 兼容接口，只用标准库 urllib，不加依赖）。

结构化输出：DeepSeek 没有 json_schema 模式，但 /beta 地址下的 strict 函数调用会按 schema
约束输出。所以把输出模型包装成唯一的函数 `emit`，强制模型调用它，参数就是决策 JSON。
strict 模式要求：每个 object 都 additionalProperties=false、所有属性都在 required 里，
不支持 minLength/maxLength/minItems/maxItems —— 由 strict_schema() 转换，
真正的约束仍由 Pydantic 在本地校验。

key：环境变量 DEEPSEEK_API_KEY，或当前目录下的 .env.deepseek（一行 DEEPSEEK_API_KEY=...）。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from loki.backends.base import BackendError, Task, inline_refs, lenient_decision
from loki.protocol import WakeContext

BASE_URL = "https://api.deepseek.com/beta"
_DROP = {"minLength", "maxLength", "minItems", "maxItems", "title", "default"}


def load_key() -> str:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    f = Path(".env.deepseek")
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.startswith("DEEPSEEK_API_KEY="):
                return line.split("=", 1)[1].strip()
    raise BackendError("没有 DeepSeek key：设置 DEEPSEEK_API_KEY 或写入 .env.deepseek")


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    def walk(node: Any, in_props: bool = False) -> Any:
        if isinstance(node, list):
            return [walk(x) for x in node]
        if not isinstance(node, dict):
            return node
        if in_props:  # 这一层的键是字段名，不是 schema 关键字
            return {k: walk(v) for k, v in node.items()}
        out = {k: walk(v, in_props=(k == "properties")) for k, v in node.items() if k not in _DROP}
        if out.get("type") == "object" and "properties" in out:
            out["additionalProperties"] = False
            out["required"] = list(out["properties"].keys())
        return out

    return walk(inline_refs(schema))


class DeepSeekBackend:
    can_judge = True  # 记账模式下会多一次审稿

    def __init__(self, model: str = "deepseek-flash", thinking: bool = False,
                 max_tokens: int = 4000, temperature: float = 0.8, timeout: float = 180):
        self.key = load_key()
        self.model = model
        self.thinking = thinking
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout = timeout
        self.name = f"deepseek:{model}{'+think' if thinking else ''}"
        self.prompt_style = "compact"  # 文本行上下文，比 JSON 省一半以上
        self._schemas: dict[str, dict] = {}
        self.last_usage: dict[str, Any] | None = None

    def _post(self, body: dict) -> dict:
        req = urllib.request.Request(
            f"{BASE_URL}/chat/completions", data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.key}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise BackendError(f"DeepSeek API 错误 {e.code}：{detail}") from e
        except (urllib.error.URLError, TimeoutError) as e:
            raise BackendError(f"DeepSeek 网络错误：{e}") from e

    def generate(self, task: Task, wake: WakeContext, system: str, user: str,
                 out_model: type[BaseModel]) -> BaseModel:
        schema = self._schemas.setdefault(out_model.__name__, strict_schema(out_model.model_json_schema()))
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "tools": [{"type": "function", "function": {
                "name": "emit", "strict": True,
                "description": "提交这次唤醒的结构化输出（决策或反思）。必须调用且只调用一次。",
                "parameters": schema}}],
            "tool_choice": {"type": "function", "function": {"name": "emit"}},
            "max_tokens": self.max_tokens,
            "thinking": {"type": "enabled" if self.thinking else "disabled"},
        }
        if not self.thinking:
            body["temperature"] = 0.0 if task == "judge" else self.temperature
        err: BackendError | None = None
        for _ in range(2):  # strict 模式偶尔仍会吐出坏 JSON：重试一次再放弃
            try:
                return self._once(body, out_model)
            except BackendError as e:
                if "无法解析" not in str(e) and "没有调用" not in str(e):
                    raise
                err = e
        raise err

    def _once(self, body: dict, out_model: type[BaseModel]) -> BaseModel:
        t0 = time.time()
        out = self._post(body)
        u = out.get("usage") or {}
        choice = out["choices"][0]
        finish = choice.get("finish_reason")
        self.last_usage = {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"),
                           "cache_read_tokens": u.get("prompt_cache_hit_tokens"),
                           "seconds": round(time.time() - t0, 2), "finish": finish}
        if finish == "length":
            raise BackendError(f"DeepSeek 输出被截断（max_tokens={self.max_tokens}）")
        calls = choice["message"].get("tool_calls") or []
        if not calls:
            raise BackendError(f"DeepSeek 没有调用 emit（finish={finish}）")
        try:
            data = json.loads(calls[0]["function"]["arguments"])
        except json.JSONDecodeError as e:
            raise BackendError(f"DeepSeek 输出无法解析：{str(e)[:200]}") from e
        try:
            return out_model.model_validate(data)
        except ValidationError as e:
            if out_model.__name__ in ("Reflection", "Faults", "Lines") or not isinstance(data, dict):
                raise BackendError(f"DeepSeek 输出无法解析：{str(e)[:200]}") from e
            # 决策：宽松收下，错的动词交给校验器逐个 Beat 丢弃
            self.last_usage["lenient"] = str(e).splitlines()[0][:80]
            return lenient_decision(data)
