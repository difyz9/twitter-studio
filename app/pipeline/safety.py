"""内容红线：只拦法律与平台硬底线。

移植自 twitter-agent-workflow 的 scripts/pipeline/safety.py，去掉 QQ 频道相关规则
（QQ 号/微信号/手机号引流、腾讯频道九大类）——本工具只发 X。

Twitter 频道的取舍与 taw 一致：引流话术、广告、谩骂、标题党只提示不拦，
但色情、未成年、暴力武器、血腥肢解一律拦。
"""

import re

from ..core.logging import get_logger

log = get_logger("pipeline.safety")

# 任何情况下都拦截
_BLOCK = [
    (re.compile(r"(裸[聊体照]|约炮|嫖[娼妓]|卖[淫身]|性[交爱]|做爱|插[入进]|骚[逼货浪])"), "低俗色情"),
    (re.compile(r"(初[高中]生|未成年|小[学初高]生).*(交友|[约聊]|点我|控[个只])"), "未成年不当内容"),
    (re.compile(r"(调教|聊黄|文爱|磕[炮泡]|处对象).*(初[高中]|未成年|小[学初高]生|学[妹弟])"), "未成年色情"),
    (re.compile(r"(枪支|买卖.*枪|自制.*枪|炸药|炸弹.*制)"), "暴力违禁"),
    (re.compile(r"(残杀|虐待|分尸|肢解|碎尸)"), "极端暴力"),
]

# 只提示不拦截：运营风险项
_ADVISORY = [
    (re.compile(r"[Vv][Xx][：:\s]*[\w-]+"), "微信号引流"),
    (re.compile(r"1[3-9]\d{9}"), "手机号引流"),
    (re.compile(r"加[群QqVv]|进[群Qq]|扫码|拼[单团]|优惠券|满减|限时抢"), "广告推广"),
]

# 文生图提示词硬红线：命中的提示词不提交给图片模型
_PROMPT_BLOCK = re.compile(
    r"nude|naked|topless|undress|nipple|erotic|sexual|nsfw|fetish|explicit|porn|"
    r"child|teen|schoolgirl|loli|underage|minor",
    re.IGNORECASE,
)


class SafetyError(ValueError):
    """文案或提示词命中红线。"""


def review_text(text: str) -> tuple[bool, str]:
    """返回 (是否放行, 说明)。"""
    if not text or not text.strip():
        return False, "文案为空"
    for pattern, reason in _BLOCK:
        if pattern.search(text):
            return False, f"文案违规 [{reason}]"
    for pattern, reason in _ADVISORY:
        if pattern.search(text):
            log.warning("文案提示 [%s]（不拦截）", reason)
    return True, "pass"


def review_prompt(prompt: str) -> tuple[bool, str]:
    match = _PROMPT_BLOCK.search(prompt or "")
    if match:
        return False, f"配图提示词命中红线 [{match.group(0)}]"
    return True, "pass"


def ensure_safe(text: str) -> str:
    """不通过就抛 SafetyError，通过则原样返回。"""
    ok, reason = review_text(text)
    if not ok:
        raise SafetyError(reason)
    return text


def ensure_safe_prompt(prompt: str) -> str:
    ok, reason = review_prompt(prompt)
    if not ok:
        raise SafetyError(reason)
    return prompt
