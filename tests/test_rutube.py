from __future__ import annotations

import pytest

from conftest import load_json
from collectors.base import CollectionStatus, NotFoundError, Platform
from collectors.rutube import (
    RutubeCollector,
    channel_id_from_url,
    curl_json,
    video_id_from_url,
)

VIDEO_URL = "https://rutube.ru/video/cb06aa27332bfea7d7667d566c4c0515/"
CHANNEL_URL = "https://rutube.ru/channel/23788890/"


def test_video_id_from_url() -> None:
    assert video_id_from_url(VIDEO_URL) == "cb06aa27332bfea7d7667d566c4c0515"


def test_channel_id_from_url() -> None:
    assert channel_id_from_url(CHANNEL_URL) == "23788890"


def test_bad_url_is_parse_error() -> None:
    collector = RutubeCollector(json_fetcher=lambda url: load_json("rutube_video.json"))

    record = collector.collect("https://rutube.ru/video/not-a-real-id/")

    assert record.status is CollectionStatus.PARSE_ERROR
    assert record.views is None


def test_collect_video() -> None:
    collector = RutubeCollector(json_fetcher=lambda url: load_json("rutube_video.json"))

    record = collector.collect(VIDEO_URL)

    assert record.platform is Platform.RUTUBE
    assert record.status is CollectionStatus.OK
    assert record.external_id == "cb06aa27332bfea7d7667d566c4c0515"
    assert record.title == "Новая столовая «Зарядка» в МИЭТэ"
    assert record.author == "МИЭТ"
    assert record.views == 149
    assert record.comments == 3
    assert record.published_at == "2026-11-09T19:01:52"
    # лайки API не отдаёт: это null, а не ноль
    assert record.likes is None
    assert any("лайки" in warning for warning in record.warnings)


def test_collect_video_without_hits_is_parse_error() -> None:
    collector = RutubeCollector(json_fetcher=lambda url: {"title": "Без просмотров"})

    record = collector.collect(VIDEO_URL)

    assert record.status is CollectionStatus.PARSE_ERROR
    assert record.views is None


def test_not_found_maps_to_no_data() -> None:
    def fetcher(url: str):
        raise NotFoundError("Rutube: видео или канал не найден")

    record = RutubeCollector(json_fetcher=fetcher).collect(VIDEO_URL)

    assert record.status is CollectionStatus.NO_DATA
    assert record.views is None


def test_collect_channel_keeps_order_and_limit() -> None:
    requested: list[str] = []

    def fetcher(url: str):
        requested.append(url)
        if "/person/" in url:
            return load_json("rutube_channel.json")
        return load_json("rutube_video.json")

    records = RutubeCollector(json_fetcher=fetcher).collect_channel(CHANNEL_URL, limit=2)

    assert len(records) == 2
    assert all(record.status is CollectionStatus.OK for record in records)
    assert [record.url for record in records] == [
        "https://rutube.ru/video/cb06aa27332bfea7d7667d566c4c0515/",
        "https://rutube.ru/video/aa11bb22cc33dd44ee55ff6677889900/",
    ]
    assert requested[0].startswith("https://rutube.ru/api/video/person/23788890/")


def test_collect_channel_stops_at_empty_page() -> None:
    def fetcher(url: str):
        if "/person/" in url:
            return {"results": [], "has_next": True}
        return load_json("rutube_video.json")

    assert RutubeCollector(json_fetcher=fetcher).collect_channel(CHANNEL_URL, limit=5) == []


def test_collect_channel_rejects_bad_url() -> None:
    record = RutubeCollector(json_fetcher=lambda url: {}).collect(
        "https://rutube.ru/video/cb06aa27332bfea7d7667d566c4c0515/"
    )
    assert record.status is CollectionStatus.PARSE_ERROR


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://rutube.ru/channel/1/", "1"),
        ("rutube.ru/channel/23788890", "23788890"),
    ],
)
def test_channel_id_variants(url: str, expected: str) -> None:
    assert channel_id_from_url(url) == expected


def test_curl_json_requires_curl_cffi(monkeypatch: pytest.MonkeyPatch) -> None:
    # transport подменять не будем: проверяем, что ошибка импорта объяснима
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "curl_cffi" or name.startswith("curl_cffi."):
            raise ImportError("no curl_cffi")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    with pytest.raises(Exception) as excinfo:
        curl_json("https://rutube.ru/api/video/x/")

    assert "curl_cffi" in str(excinfo.value)
