"""格式规则：归一化与正文推断。"""

from app.pipeline.styles import infer_style, normalize_style


def test_normalize_style():
    assert normalize_style("TIP") == "tip"
    assert normalize_style("progress") == "progress"
    assert normalize_style("nope") == "other"
    assert normalize_style(None) == "other"


def test_infer_progress_first():
    assert infer_style("第 6 天｜曝光 25,979，粉丝 2,205→2,484") == "progress"


def test_infer_choice():
    assert infer_style("发 10 条精品，还是 35 条流水账？") == "choice"
    assert infer_style("如果让你选：曝光重要，还是评论重要") == "choice"


def test_infer_tip_and_showcase():
    assert infer_style("这套 AI 插画工作流的提示词拆解，三个步骤就够") == "tip"
    assert infer_style("这张插画的构图和配色，我更喜欢冷一点的光") == "showcase"


def test_infer_falls_back_to_other():
    assert infer_style("今天天气不错。") == "other"
    assert infer_style("") == "other"
