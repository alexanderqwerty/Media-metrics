from __future__ import annotations

import pytest

from conftest import fake_json, load_json
from collectors.base import CollectionStatus, Platform
from collectors.youtube import (
    YouTubeCollector,
    channel_ref,
    video_id_from_url,
)

VIDEO_URL = "https://www.youtube.com/watch?v=vid00000001"
CHANNEL_URL = "https://www.youtube.com/@MIETuniversity"


def api_routes() -> dict[str, object]:
    return {
        "channels": load_json("youtube_channel.json"),
        "playlistItems": load_json("youtube_playlist.json"),
        "/videos": load_json("youtube_videos.json"),
    }


def test_video_id_variants() -> None:
    assert video_id_from_url("https://youtu.be/vid00000001") == "vid00000001"
    assert (
        video_id_from_url("https://www.youtube.com/shorts/vid00000001")
        == "vid00000001"
    )


def test_bad_video_url_is_parse_error() -> None:
    collector = YouTubeCollector(api_key="test", json_fetcher=fake_json(api_routes()))

    record = collector.collect("https://www.youtube.com/@MIETuniversity")

    assert record.status is CollectionStatus.PARSE_ERROR


def test_channel_ref_handle_and_id() -> None:
    assert channel_ref("https://www.youtube.com/@MIETuniversity") == (
        "handle",
        "@MIETuniversity",
    )
    assert channel_ref("https://www.youtube.com/channel/UCheXK8TJadYHM_fOzFM_a7Q") == (
        "id",
        "UCheXK8TJadYHM_fOzFM_a7Q",
    )


def test_collect_video() -> None:
    collector = YouTubeCollector(api_key="test", json_fetcher=fake_json(api_routes()))

    record = collector.collect(VIDEO_URL)

    assert record.platform is Platform.YOUTUBE
    assert record.status is CollectionStatus.OK
    assert record.external_id == "vid00000001"
    assert record.title == "День открытых дверей МИЭТ"
    assert record.author == "НИУ МИЭТ"
    assert record.views == 12345
    assert record.likes == 678
    assert record.comments == 9
    assert record.published_at == "2026-11-20T10:00:00Z"


def test_hidden_counters_are_null_not_zero() -> None:
    collector = YouTubeCollector(api_key="test", json_fetcher=fake_json(api_routes()))

    record = collector.collect("https://www.youtube.com/watch?v=vid00000002")

    assert record.views == 777
    assert record.likes is None
    assert record.comments is None
    assert any("likeCount" in warning for warning in record.warnings)


def test_collect_channel_order() -> None:
    collector = YouTubeCollector(api_key="test", json_fetcher=fake_json(api_routes()))

    records = collector.collect_channel(CHANNEL_URL, limit=2)

    assert [record.external_id for record in records] == [
        "vid00000001",
        "vid00000002",
    ]
    assert all(record.platform is Platform.YOUTUBE for record in records)


def test_channel_limit_is_capped() -> None:
    collector = YouTubeCollector(api_key="test", json_fetcher=fake_json(api_routes()))

    records = collector.collect_channel(CHANNEL_URL, limit=500)

    assert len(records) == 2  # в фикстуре плейлиста всего два видео


def test_missing_key_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)
    collector = YouTubeCollector(api_key="", json_fetcher=fake_json(api_routes()))

    record = collector.collect(VIDEO_URL)

    assert record.status is CollectionStatus.UNAVAILABLE
    assert any("YOUTUBE_API_KEY" in warning for warning in record.warnings)


def test_api_error_is_unavailable() -> None:
    collector = YouTubeCollector(
        api_key="test",
        json_fetcher=fake_json(
            {"videos": {"error": {"code": 403, "message": "quotaExceeded"}}}
        ),
    )

    record = collector.collect(VIDEO_URL)

    assert record.status is CollectionStatus.UNAVAILABLE
    assert any("quotaExceeded" in warning for warning in record.warnings)


def test_unknown_channel_is_no_data() -> None:
    from collectors.base import NotFoundError

    collector = YouTubeCollector(
        api_key="test", json_fetcher=fake_json({"channels": {"items": []}})
    )

    with pytest.raises(NotFoundError):
        collector.collect_channel(CHANNEL_URL)
