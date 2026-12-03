"""内容红线。"""

import pytest

from app.pipeline.safety import SafetyError, ensure_safe, review_prompt, review_text


def test_blocks_hard_line():
    ok, reason = review_text("今晚约炮，私信我")
    assert ok is False and "色情" in reason


def test_blocks_weapon_and_violence():
    assert review_text("教你自制枪支，附图纸")[0] is False
    assert review_text("全程分尸过程")[0] is False


def test_allows_normal_post_but_warns_on_ads(caplog):
    ok, reason = review_text("把 agent 当同事，评估方式会不一样。你怎么看？")
    assert ok is True and reason == "pass"

    # 广告话术在 twitter 政策下只提示不拦
    ok, _ = review_text("扫码进群领优惠券，限时抢")
    assert ok is True


def test_blocks_empty_text():
    ok, reason = review_text("   ")
    assert ok is False and "空" in reason


def test_prompt_red_line():
    assert review_prompt("a nude portrait of a woman")[0] is False
    assert review_prompt("minimal desk setup, soft morning light")[0] is True


def test_ensure_safe_raises():
    with pytest.raises(SafetyError):
        ensure_safe("未成年交友，点我")
    assert ensure_safe("普通的一句话") == "普通的一句话"
