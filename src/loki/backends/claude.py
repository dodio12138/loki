"""Claude API 后端：结构化输出（messages.parse + Pydantic），系统提示走缓存。"""

from __future__ import annotations

from pydantic import BaseModel

from loki.backends.base import BackendError, Task
from loki.protocol import WakeContext

# 支持服务端拒答回退（server-side fallbacks）的模型
_FALLBACK_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2")


class ClaudeBackend:
    def __init__(self, model: str = "claude-opus-5-5", effort: str = "medium", max_tokens: int = 16000):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise BackendError("需要安装 anthropic：uv pip install -e '.[api]'") from e
        self._anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.name = f"claude:{model}"
        self.last_usage: dict | None = None

    def generate(self, task: Task, wake: WakeContext, system: str, user: str,
                 out_model: type[BaseModel]) -> BaseModel:
        import time
        a = self._anthropic
        t0 = time.time()
        kwargs = {}
        if self.model in _FALLBACK_MODELS:
            kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            resp = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=self.max_tokens,
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": user}],
                output_format=out_model,
                output_config={"effort": self.effort},
                **kwargs,
            )
        except a.RateLimitError as e:
            raise BackendError(f"限流：{e.message}") from e
        except a.APIStatusError as e:
            raise BackendError(f"API 错误 {e.status_code}：{e.message}") from e
        except a.APIConnectionError as e:
            raise BackendError("网络错误") from e
        u = resp.usage
        self.last_usage = {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                           "cache_read_tokens": getattr(u, "cache_read_input_tokens", None),
                           "seconds": round(time.time() - t0, 2), "finish": resp.stop_reason}
        if resp.stop_reason == "refusal":
            raise BackendError("模型拒绝了这次请求")
        if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
            raise BackendError(f"输出不完整（stop_reason={resp.stop_reason}）")
        return resp.parsed_output
