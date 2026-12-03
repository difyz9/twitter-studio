"""配置解析：STUDIO_WEB_ORIGINS 的环境变量语义（空串回落默认，非空按逗号切分）。"""

from app.core.config import DEFAULT_WEB_ORIGINS, Settings


def test_empty_web_origins_falls_back_to_defaults(monkeypatch):
    monkeypatch.setenv("STUDIO_WEB_ORIGINS", "")
    assert Settings().web_origins == DEFAULT_WEB_ORIGINS


def test_web_origins_parses_comma_list(monkeypatch):
    monkeypatch.setenv("STUDIO_WEB_ORIGINS", "http://localhost:3000,http://127.0.0.1:3100")
    assert Settings().web_origins == ["http://localhost:3000", "http://127.0.0.1:3100"]


def test_web_origins_use_defaults_when_unset(monkeypatch):
    monkeypatch.delenv("STUDIO_WEB_ORIGINS", raising=False)
    assert Settings().web_origins == DEFAULT_WEB_ORIGINS
