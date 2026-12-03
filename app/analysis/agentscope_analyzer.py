"""AgentScope 分析器：analyst + editor 两个 Agent（延迟导入 agentscope）。

模块顶层**不 import agentscope**，这样 `STUDIO_ANALYZER=llm` 时不需要装它也能跑。
"""

from __future__ import annotations

import asyncio

from ..core.config import settings
from . import AnalysisFailed
from .prompts import SYSTEM_ANALYST, SYSTEM_EDITOR, analyst_prompt, editor_prompt
from .schemas import EditorOutput, QualityReport


class AgentScopeAnalyzer:
    name = "agentscope"

    def __init__(self, model_name: str | None = None):
        # 只有构造时才导入：装不上就在这里抛 ImportError，由 get_analyzer 转成 AnalyzerUnavailable
        from agentscope.credential import DeepSeekCredential
        from agentscope.model import DeepSeekChatModel

        if not settings.deepseek_api_key.strip():
            raise RuntimeError("未配置 DEEPSEEK_API_KEY")
        self._model_name = model_name or settings.analyze_model or settings.deepseek_model
        self._credentials = DeepSeekCredential(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
        )

    # ── 低层：跑一个 Agent 拿结构化输出 ────────────────────────
    def _run(self, *, name: str, system: str, content: str, schema):
        from agentscope.agent import Agent
        from agentscope.message import UserMsg
        from agentscope.model import DeepSeekChatModel

        async def _inner():
            # 每次调用新建 model：它的 httpx 客户端会绑定到当前事件循环，
            # 复用实例会在第二次 asyncio.run 时报 "Event loop is closed"
            model = DeepSeekChatModel(
                credential=self._credentials, model=self._model_name, stream=False
            )
            agent = Agent(name=name, system_prompt=system, model=model)
            result = await agent.reply(
                UserMsg(name="user", content=content), structured_schema=schema
            )
            if result.finished_reason != "completed" or result.structured_output is None:
                raise AnalysisFailed(f"AgentScope 未返回结构化结果：{result.finished_reason}")
            return schema.model_validate(result.structured_output)

        try:
            return asyncio.run(_inner())
        except AnalysisFailed:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AnalysisFailed(f"AgentScope 调用失败：{exc}") from exc

    # ── 对外 ──────────────────────────────────────────────────
    def analyze(self, *, author: str, text: str, metrics: dict | None = None) -> QualityReport:
        return self._run(
            name="quality_analyst",
            system=SYSTEM_ANALYST,
            content=analyst_prompt(author=author, text=text, metrics=metrics),
            schema=QualityReport,
        )

    def edit(self, *, text: str, angle: str, hook: str) -> EditorOutput:
        return self._run(
            name="quality_editor",
            system=SYSTEM_EDITOR,
            content=editor_prompt(text=text, angle=angle, hook=hook),
            schema=EditorOutput,
        )
