from __future__ import annotations

from contextlib import nullcontext

from conftest import load_text
from collectors.base import CollectionStatus, Platform
from collectors.vk import (
    VKCollector,
    VKPage,
    build_record,
    parse_comments,
    parse_likes,
    parse_views,
    video_ids_from_hrefs,
)

VIDEO_URL = "https://vkvideo.ru/video-33509_456245018"
CHANNEL_URL = "https://vkvideo.ru/@miet.university"


class FakePage(VKPage):
    """Страница без браузера: словарь url → содержимое."""

    def __init__(self, pages: dict[str, dict]) -> None:
        self._pages = pages
        self._current: dict = {}

    def open(self, url: str) -> None:
        self._current = self._pages[url]

    def title(self) -> str | None:
        return self._current.get("title")

    def body_text(self) -> str:
        return self._current.get("body", "")

    def like_count_attr(self) -> str | None:
        return self._current.get("likes")

    def video_hrefs(self) -> list[str]:
        return self._current.get("hrefs", [])


def make_collector(page: FakePage) -> VKCollector:
    return VKCollector(page_factory=lambda: nullcontext(page), headless=True)


def test_parse_views() -> None:
    assert parse_views("149 просмотров") == 149
    assert parse_views("1 234 просмотра") == 1234
    assert parse_views("1,2 тыс. просмотров") == 1200
    assert parse_views("3 млн просмотров") == 3_000_000
    assert parse_views("нет просмотров") is None


def test_parse_comments() -> None:
    assert parse_comments("12 комментариев") == 12
    assert parse_comments("1 комментарий") == 1
    assert parse_comments("комментарии отключены") is None


def test_parse_likes() -> None:
    assert parse_likes("42") == 42
    assert parse_likes(None) is None
    assert parse_likes("") is None


def test_video_ids_filter_foreign_reposts() -> None:
    hrefs = [
        "https://vkvideo.ru/video-33509_456245018",
        "https://vkvideo.ru/video-33509_456245018",  # дубликат
        "https://vkvideo.ru/video-777_123",  # чужое видео в ленте
        "https://vkvideo.ru/video-33509_456245019",
        "https://vkvideo.ru/@miet.university",  # ссылка не на видео
    ]

    assert video_ids_from_hrefs(hrefs, limit=10) == [
        "-33509_456245018",
        "-33509_456245019",
    ]


def test_video_ids_respect_limit_and_empty() -> None:
    hrefs = [f"https://vkvideo.ru/video-33509_{index}" for index in range(5)]

    assert video_ids_from_hrefs(hrefs, limit=2) == ["-33509_0", "-33509_1"]
    assert video_ids_from_hrefs([], limit=10) == []
    assert video_ids_from_hrefs(["https://vkvideo.ru/@miet"], limit=10) == []


def test_build_record_from_page_text() -> None:
    record = build_record(
        VIDEO_URL,
        title="Новая столовая «Зарядка» в МИЭТэ",
        body_text=load_text("vk_video_body.txt"),
        like_attr="42",
        source="vkvideo.ru (playwright)",
    )

    assert record.platform is Platform.VK
    assert record.status is CollectionStatus.OK
    assert record.external_id == "-33509_456245018"
    assert record.views == 149
    assert record.likes == 42
    assert record.comments == 12
    assert record.warnings == []


def test_build_record_without_metrics_is_no_data() -> None:
    record = build_record(
        VIDEO_URL,
        title="Пусто",
        body_text="",
        like_attr=None,
        source="vkvideo.ru (playwright)",
    )

    assert record.status is CollectionStatus.NO_DATA
    assert record.views is None
    assert record.likes is None
    assert len(record.warnings) == 3


def test_collect_video_through_page() -> None:
    page = FakePage(
        {
            VIDEO_URL: {
                "title": "Новая столовая «Зарядка» в МИЭТэ",
                "body": load_text("vk_video_body.txt"),
                "likes": "42",
            }
        }
    )

    record = make_collector(page).collect(VIDEO_URL)

    assert record.status is CollectionStatus.OK
    assert record.views == 149
    assert record.likes == 42


def test_collect_channel_walks_videos() -> None:
    page = FakePage(
        {
            CHANNEL_URL: {
                "hrefs": [
                    "https://vkvideo.ru/video-33509_456245018",
                    "https://vkvideo.ru/video-33509_456245019",
                    "https://vkvideo.ru/video-777_1",  # чужое
                ]
            },
            "https://vkvideo.ru/video-33509_456245018": {
                "title": "Видео 1",
                "body": "149 просмотров\n12 комментариев",
                "likes": "42",
            },
            "https://vkvideo.ru/video-33509_456245019": {
                "title": "Видео 2",
                "body": "1,2 тыс. просмотров\n3 комментария",
                "likes": "7",
            },
        }
    )

    records = make_collector(page).collect_channel(CHANNEL_URL, limit=10)

    assert [record.url for record in records] == [
        "https://vkvideo.ru/video-33509_456245018",
        "https://vkvideo.ru/video-33509_456245019",
    ]
    assert [record.views for record in records] == [149, 1200]
    assert all(record.status is CollectionStatus.OK for record in records)


def test_channel_failure_of_one_video_does_not_stop_collection() -> None:
    class ExplodingPage(FakePage):
        def open(self, url: str) -> None:
            if url.endswith("456245018"):
                raise RuntimeError("страница не открылась")
            super().open(url)

    page = ExplodingPage(
        {
            CHANNEL_URL: {
                "hrefs": [
                    "https://vkvideo.ru/video-33509_456245018",
                    "https://vkvideo.ru/video-33509_456245019",
                ]
            },
            "https://vkvideo.ru/video-33509_456245019": {
                "title": "Видео 2",
                "body": "10 просмотров\n1 комментарий",
                "likes": "2",
            },
        }
    )

    records = make_collector(page).collect_channel(CHANNEL_URL, limit=10)

    assert len(records) == 2
    assert records[0].status is CollectionStatus.PARSE_ERROR
    assert records[1].status is CollectionStatus.OK
    assert records[1].views == 10


def test_env_overrides_headless(monkeypatch) -> None:
    monkeypatch.setenv("VK_HEADLESS", "0")

    collector = VKCollector()

    assert collector.headless is False
