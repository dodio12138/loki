"""嵌入式本地模型后端：llama.cpp（GGUF 模型）。

llama.cpp 是 C/C++ 库，可以直接打包进游戏（Unity 用 LLamaSharp，Unreal/C++ 直接链接）。
这里用它的 Python 绑定 llama-cpp-python 做原型。JSON Schema 会被转成语法约束解码，
小模型也只能产出合法结构。

安装：uv pip install -e '.[local]'
  - Apple Silicon：默认启用 Metal
  - Intel Mac + AMD 显卡：llama.cpp 的 Metal 着色器不能在 AMD 上编译，必须关掉 Metal：
    CMAKE_ARGS="-DGGML_METAL=OFF -DGGML_BLAS=ON -DGGML_BLAS_VENDOR=Apple" uv pip install ...
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from pydantic import BaseModel, ValidationError

from loki.backends.base import BackendError, Task, inline_refs
from loki.protocol import WakeContext


class LlamaCppBackend:
    def __init__(self, model_path: str, n_ctx: int = 8192, n_gpu_layers: int = 0,
                 n_threads: int | None = None, temperature: float = 0.7, max_tokens: int = 1500,
                 no_think: bool | None = None, compact_prompt: bool = True):
        try:
            from llama_cpp import Llama
        except ImportError as e:  # pragma: no cover
            raise BackendError("需要安装 llama-cpp-python：uv pip install -e '.[local]'") from e
        t0 = time.time()
        # 线程数 = 物理核数。llama-cpp-python 的 n_threads_batch 默认用逻辑核数（超线程），
        # 在 Intel i9 上实测会让 prompt 处理慢一倍，所以显式设成一样。
        threads = n_threads or max(1, (os.cpu_count() or 2) // 2)
        self.llm = Llama(model_path=model_path, n_ctx=n_ctx, n_gpu_layers=n_gpu_layers,
                         n_threads=threads, n_threads_batch=threads, n_batch=512, verbose=False)
        self.compact_prompt = compact_prompt  # 小模型用精简提示词（见 prompts.user_prompt_small）
        self.load_seconds = time.time() - t0
        self.temperature = temperature
        self.max_tokens = max_tokens
        fname = model_path.rsplit("/", 1)[-1]
        self.name = f"llama.cpp:{fname}"
        # Qwen3 默认会先"思考"；语法约束要求输出从 { 开始，所以用软开关明确关掉思考
        self.no_think = ("qwen3" in fname.lower()) if no_think is None else no_think
        self._schemas: dict[str, dict] = {}
        self.last_usage: dict[str, Any] | None = None

    def generate(self, task: Task, wake: WakeContext, system: str, user: str,
                 out_model: type[BaseModel]) -> BaseModel:
        schema = self._schemas.setdefault(out_model.__name__, inline_refs(out_model.model_json_schema()))
        if self.no_think:
            user = user + "\n/no_think"
        t0 = time.time()
        out = self.llm.create_chat_completion(
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_object", "schema": schema},
            temperature=self.temperature,
            max_tokens=self.max_tokens,
        )
        u = out.get("usage") or {}
        finish = out["choices"][0].get("finish_reason")
        self.last_usage = {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"),
                           "seconds": round(time.time() - t0, 2), "finish": finish}
        if finish == "length":
            raise BackendError(f"本地模型输出被截断（max_tokens={self.max_tokens}）")
        text = out["choices"][0]["message"]["content"] or ""
        try:
            return out_model.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValidationError) as e:
            raise BackendError(f"本地模型输出无法解析：{str(e)[:200]}") from e
