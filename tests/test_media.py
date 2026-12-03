"""X 配图压缩：小图直传、压缩不可用时回退原图。"""

import os
import stat

from app.providers import media


def test_small_image_is_passed_through(tmp_path):
    path = tmp_path / "small.jpg"
    path.write_bytes(b"\xff\xd8\xff" + b"0" * 1024)
    assert media.prepare_x_image(path, max_bytes=10_000) == path


def test_missing_image_is_passed_through(tmp_path):
    path = tmp_path / "missing.jpg"
    assert media.prepare_x_image(path) == path


def test_gif_is_not_converted(tmp_path):
    path = tmp_path / "anim.gif"
    path.write_bytes(b"GIF89a" + b"0" * 400_000)
    assert media.prepare_x_image(path, max_bytes=1000) == path


def test_large_image_uses_sips(tmp_path, monkeypatch):
    source = tmp_path / "large.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 400_000)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_sips = fake_bin / "sips"
    fake_sips.write_text(
        "#!/bin/sh\n"
        "out=\"\"\n"
        "while [ $# -gt 0 ]; do\n"
        "  if [ \"$1\" = \"--out\" ]; then out=\"$2\"; shift 2; else shift; fi\n"
        "done\n"
        "printf 'small' > \"$out\"\n",
        encoding="utf-8",
    )
    fake_sips.chmod(fake_sips.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ.get('PATH','')}")

    result = media.prepare_x_image(source, max_bytes=1000)

    assert result != source
    assert result.suffix == ".jpg"
    assert result.stat().st_size <= 1000
