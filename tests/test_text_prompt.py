"""出稿结尾检测：问句或二选一才算「强制对话」。"""

from app.pipeline.text import ends_with_prompt


def test_question_ending():
    assert ends_with_prompt("先写检索日志再谈长期记忆，你平时怎么做？")


def test_choice_ending_without_question_mark():
    assert ends_with_prompt("发 10 条精品，还是 35 条流水账")
    assert ends_with_prompt("如果让你选：曝光重要，还是评论重要")


def test_plain_statement_is_not_prompt():
    assert not ends_with_prompt("今天试了一套新工作流，返工少了很多。")
    assert not ends_with_prompt("结论先说：量堆得出总曝光，但转化率会掉。")


def test_empty_text():
    assert not ends_with_prompt("   ")
