"""素材质量分析：六维评分 + 二次加工。

两个引擎（`STUDIO_ANALYZER`）：
- `agentscope`（默认）：AgentScope + DeepSeek 结构化输出，延迟导入；
- `llm`：直连 DeepSeek JSON，不依赖 agentscope（装不上也能跑）。
"""

from ..core.config import settings


class AnalysisFailed(RuntimeError):
    """模型没按 schema 返回（解析失败重试后仍失败）。"""


class AnalyzerUnavailable(RuntimeError):
    """引擎初始化失败（没装 agentscope / 没配 key）。路由映射 503。"""


def get_analyzer(name: str | None = None):
    """按配置返回实现；agentscope 初始化失败时抛出带指引的 AnalyzerUnavailable。"""
    engine = (name or settings.analyzer or "agentscope").strip().lower()
    if engine == "llm":
        from .llm_analyzer import LLMAnalyzer

        return LLMAnalyzer()
    if engine == "agentscope":
        try:
            from .agentscope_analyzer import AgentScopeAnalyzer

            return AgentScopeAnalyzer()
        except ImportError as exc:  # 没装 agentscope
            raise AnalyzerUnavailable(
                f"AgentScope 未安装（{exc}）；改用 STUDIO_ANALYZER=llm"
            ) from exc
        except Exception as exc:  # 初始化失败（key/网络/版本）
            raise AnalyzerUnavailable(
                f"AgentScope 初始化失败（{exc}）；改用 STUDIO_ANALYZER=llm"
            ) from exc
    raise AnalyzerUnavailable(f"未知的分析引擎 `{engine}`；可选 agentscope / llm")


__all__ = ["AnalysisFailed", "AnalyzerUnavailable", "get_analyzer"]
