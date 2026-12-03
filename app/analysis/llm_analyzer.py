"""直连 DeepSeek 的分析器：要求严格 JSON，解析失败重试 1 次。

不依赖 agentscope —— `STUDIO_ANALYZER=llm` 时用它。
"""

from __future__ import annotations

import json
import re

from ..providers import llm
from . import AnalysisFailed, AnalyzerUnavailable
from .prompts import SYSTEM_ANALYST, SYSTEM_EDITOR, analyst_prompt, editor_prompt
from .schemas import EditorOutput, QualityReport

_JSON_BLOCK = re.compile(r"\{.*\}", re.S)


def _parse_json(raw: str) -> dict:
    match = _JSON_BLOCK.search(raw or "")
    if not match:
        raise ValueError("模型输出里没有 JSON")
    return json.loads(match.group(0))


class LLMAnalyzer:
    name = "llm"

    def __init__(self, client=None):
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = llm.get_client()
        if not getattr(self._client, "configured", False):
            raise AnalyzerUnavailable("未配置 DEEPSEEK_API_KEY")
        return self._client

    def _call(self, system: str, prompt: str, model_cls):
        client = self.client
        last: Exception | None = None
        for attempt in range(2):  # 首次 + 重试 1 次
            try:
                raw = client.chat(prompt, system=system, max_tokens=800, temperature=0.2)
                return model_cls.model_validate(_parse_json(raw))
            except Exception as exc:  # noqa: BLE001 - 统一转成 AnalysisFailed
                last = exc
        raise AnalysisFailed(f"结构化解析失败（已重试 1 次）：{last}") from last

    def analyze(self, *, author: str, text: str, metrics: dict | None = None) -> QualityReport:
        return self._call(SYSTEM_ANALYST, analyst_prompt(author=author, text=text, metrics=metrics),
                          QualityReport)

    def edit(self, *, text: str, angle: str, hook: str) -> EditorOutput:
        return self._call(SYSTEM_EDITOR, editor_prompt(text=text, angle=angle, hook=hook),
                          EditorOutput)
