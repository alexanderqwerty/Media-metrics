from __future__ import annotations

import pytest

from collectors.base import Platform
from collectors.platforms import PlatformResolver


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.tiktok.com/@nasa/video/7685144199716408589", Platform.TIKTOK),
        ("https://m.tiktok.com/@nasa/video/7685144199716408589", Platform.TIKTOK),
        ("tiktok.com/@nasa/video/7685144199716408589", Platform.TIKTOK),
        ("https://t.me/UniversitetMIET/6062", Platform.TELEGRAM),
        ("https://telegram.me/chan/42", Platform.TELEGRAM),
        ("https://www.instagram.com/reel/DeTUk4sDSp-/", Platform.INSTAGRAM),
        ("instagram.com/p/DeO4ZwFDUxH/", Platform.INSTAGRAM),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", Platform.YOUTUBE),
        ("https://youtu.be/dQw4w9WgXcQ", Platform.YOUTUBE),
        ("https://www.youtube.com/@MIETuniversity", Platform.YOUTUBE),
        ("https://vk.com/miet.university", Platform.VK),
        ("https://vkvideo.ru/@miet.university", Platform.VK),
        ("https://m.vk.com/miet.university", Platform.VK),
        ("https://rutube.ru/video/cb06aa27332bfea7d7667d566c4c0515/", Platform.RUTUBE),
        ("rutube.ru/channel/23788890/", Platform.RUTUBE),
        ("https://example.com/post/1", None),
        ("", None),
    ],
)
def test_resolve(url: str, expected: Platform | None) -> None:
    assert PlatformResolver.resolve(url) is expected


def test_normalize() -> None:
    assert (
        PlatformResolver.normalize("t.me/UniversitetMIET/6062#comments")
        == "https://t.me/UniversitetMIET/6062"
    )
