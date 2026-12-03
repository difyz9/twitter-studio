"""分析结果的结构化 schema。"""

from typing import Literal

from pydantic import BaseModel, Field

Verdict = Literal["publish", "maybe", "skip"]


class QualityReport(BaseModel):
    """六个 0–100 维度 + 裁决 + 理由 + 加工角度。"""

    virality: int = Field(ge=0, le=100, description="传播性：话题是否容易被转发")
    heat: int = Field(ge=0, le=100, description="热度：当下讨论量与增速")
    novelty: int = Field(ge=0, le=100, description="新颖度：与常见内容的差异")
    audience_fit: int = Field(ge=0, le=100, description="受众契合：与该账号内容定位的匹配")
    risk: int = Field(ge=0, le=100, description="风险：违规/争议/搬运风险，越高越危险")
    total: int = Field(ge=0, le=100, description="综合分，已扣掉风险")
    verdict: Verdict = Field(description="publish 可直接二创；maybe 观察；skip 不做")
    reason: str = Field(min_length=1, max_length=600, description="为什么是这个裁决")
    angle: str = Field(max_length=300, description="二次加工的角度（publish 时必填）")
    hook: str = Field(max_length=200, description="开头钩子（publish 时必填）")


class EditorOutput(BaseModel):
    """二次加工后的正文。"""

    body: str = Field(min_length=1, max_length=800, description="原创中文正文，不照抄来源")
