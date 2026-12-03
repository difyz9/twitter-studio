"""文本工具：去重指纹、话题提取、长度与钩子校验。纯函数。"""

import hashlib
import re

_WHITESPACE = re.compile(r"\s+")
_TCO_LINK = re.compile(r"https://t\.co/\S+")
_CODE_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_QUOTE_WRAP = re.compile(r'^["“”\']+|["“”\']+$')
_LABEL_PREFIX = re.compile(r"^(文案|正文|帖子|回复|post|tweet)\s*[:：]\s*", re.IGNORECASE)
_HASHTAG = re.compile(r"#([^\s#]{1,30})")
_LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{2,}")


class TextRejected(ValueError):
    """文案不满足长度/格式约束。"""


def normalize_text(text: str) -> str:
    """去掉 X 追加的 t.co 媒体链接，压缩空白。"""
    return _WHITESPACE.sub(" ", _TCO_LINK.sub(" ", str(text or ""))).strip()


def fingerprint(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def sanitize_llm_output(raw: str) -> str:
    """模型常带代码块、引号或「文案：」前缀，去掉后再校验。"""
    text = (raw or "").strip()
    text = _CODE_FENCE.sub("", text)
    text = _LABEL_PREFIX.sub("", text.strip())
    text = _QUOTE_WRAP.sub("", text.strip())
    return text.strip()


def extract_topics(text: str, limit: int = 5) -> list[str]:
    """话题标签优先，其次取较长的英文词；都没有时退回正文前 12 个字符。"""
    topics: list[str] = []
    for tag in _HASHTAG.findall(text or ""):
        if tag not in topics:
            topics.append(tag)
    for word in _LATIN_WORD.findall(text or ""):
        if word.lower() not in {item.lower() for item in topics}:
            topics.append(word)
    if not topics:
        head = normalize_text(text)[:12]
        if head:
            topics.append(head)
    return topics[:limit]


def check_length(text: str, max_chars: int = 280) -> tuple[bool, str]:
    length = len(normalize_text(text))
    if length == 0:
        return False, "文案为空"
    if length > max_chars:
        return False, f"文案 {length} 字，超过上限 {max_chars}"
    return True, "ok"


def has_hook(text: str) -> bool:
    """结尾是问句，或正文含数字/冒号——用来挡住平铺直叙的流水账。"""
    body = normalize_text(text)
    if not body:
        return False
    if body.endswith(("?", "？")):
        return True
    return bool(re.search(r"[:：]", body) or re.search(r"\d", body))


_CHOICE_MARKERS = ("还是", "选哪个", "哪一个", "你会选", "你选")


def ends_with_prompt(text: str) -> bool:
    """结尾是问句，或末尾出现二选一/选择问句。用于标注「是否强制对话」。"""
    body = normalize_text(text)
    if not body:
        return False
    if body.endswith(("?", "？")):
        return True
    tail = body[-60:]
    return any(marker in tail for marker in _CHOICE_MARKERS)


def ensure_post(text: str, max_chars: int = 280) -> str:
    ok, reason = check_length(text, max_chars)
    if not ok:
        raise TextRejected(reason)
    return normalize_text(text)


def ensure_reply(text: str, max_chars: int = 80) -> str:
    body = normalize_text(text)
    if not 4 <= len(body) <= max_chars:
        raise TextRejected(f"评论长度不合适（{len(body)} 字，要求 4-{max_chars}）")
    if re.search(r"https?://|@\w", body):
        raise TextRejected("评论不能包含链接或 @")
    return body
