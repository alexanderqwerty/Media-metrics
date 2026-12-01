"""Сборщик YouTube через официальный Data API v3.

Страница видео YouTube формируется JavaScript, поэтому вместо разбора HTML
используется официальный API — так надёжнее и не ломается при смене вёрстки.

Что отдаёт API:

* ``snippet.title``, ``snippet.channelTitle``, ``snippet.publishedAt``;
* ``statistics.viewCount`` / ``likeCount`` / ``commentCount``.

Счётчик может отсутствовать, если автор его скрыл или комментарии отключены:
тогда в ``MetricRecord`` остаётся ``None`` и добавляется предупреждение —
подставлять ноль нельзя, ноль означает измеренное значение.

Ключ берётся из переменной окружения ``YOUTUBE_API_KEY`` (файл ``.env`` в
корне репозитория). Без ключа API возвращает 403, поэтому сборщик сразу
сообщает статус ``unavailable``, а не пытается парсить страницу.
"""

from __future__ import annotations

import os
import re
from typing import Any
from urllib.parse import urlsplit

from .base import (
    BaseCollector,
    CollectionStatus,
    CollectorError,
    MetricRecord,
    NotFoundError,
    Platform,
    UnavailableError,
)
from .extractors import as_int

API_ROOT = "https://www.googleapis.com/youtube/v3"

VIDEO_ID_RE = re.compile(r"(?:[?&]v=|/shorts/|/embed/|youtu\.be/)([\w-]{11})")
CHANNEL_ID_RE = re.compile(r"/channel/(UC[\w-]{22})")
CHANNEL_HANDLE_RE = re.compile(r"/@([\w.\-]+)")

MAX_LIMIT = 50  # ограничение одного запроса playlistItems


def video_id_from_url(url: str) -> str:
    """``...watch?v=ID``, ``/shorts/ID``, ``youtu.be/ID`` → ID."""
    match = VIDEO_ID_RE.search(url or "")
    if not match:
        raise CollectorError(
            "Не удалось извлечь id видео YouTube. Ожидается "
            "https://www.youtube.com/watch?v=<id>, /shorts/<id> или youtu.be/<id>"
        )
    return match.group(1)


def channel_ref(url: str) -> tuple[str, str]:
    """Ссылка на канал → ``("handle", "@name")`` или ``("id", "UC...")``."""
    value = url or ""
    match = CHANNEL_ID_RE.search(value)
    if match:
        return "id", match.group(1)

    match = CHANNEL_HANDLE_RE.search(urlsplit(value).path or value)
    if match:
        return "handle", "@" + match.group(1)

    raise CollectorError(
        "Не удалось разобрать адрес канала YouTube. Ожидается "
        "https://www.youtube.com/@handle или /channel/UC..."
    )


def _stat(stats: dict[str, Any], key: str) -> int | None:
    return as_int(stats.get(key))


class YouTubeCollector(BaseCollector):
    platform = Platform.YOUTUBE
    source = "youtube.googleapis.com/youtube/v3"
    CHANNEL_SUPPORTED = True

    def __init__(self, *, api_key: str | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.api_key = api_key or os.getenv("YOUTUBE_API_KEY", "")

    # --- API -----------------------------------------------------------

    def _api(self, endpoint: str, **params: Any) -> dict[str, Any]:
        if not self.api_key:
            raise UnavailableError(
                "нет YOUTUBE_API_KEY: нужен ключ YouTube Data API v3 "
                "(переменная окружения или .env в корне репозитория)"
            )
        params["key"] = self.api_key
        payload = self._get_json(f"{API_ROOT}/{endpoint}", params=params)
        if not isinstance(payload, dict):
            raise CollectorError(f"YouTube вернул не объект JSON на {endpoint}")
        error = payload.get("error")
        if isinstance(error, dict):
            message = error.get("message") or "без описания"
            raise UnavailableError(f"YouTube API: {message}")
        return payload

    # --- одна публикация -----------------------------------------------

    def _collect(self, url: str) -> MetricRecord:
        video_id = video_id_from_url(url)
        payload = self._api("videos", part="snippet,statistics", id=video_id)
        items = payload.get("items") or []
        if not items:
            raise NotFoundError(f"YouTube: видео {video_id} не найдено или удалено")

        for item in items:
            if item.get("id") in (None, video_id):
                return self._record_from_item(item, video_id=video_id)

        raise CollectorError(f"YouTube не вернул статистику для видео {video_id}")

    def _record_from_item(
        self, item: dict[str, Any], *, video_id: str | None = None
    ) -> MetricRecord:
        snippet = item.get("snippet") or {}
        stats = item.get("statistics") or {}
        current_id = item.get("id") or video_id

        warnings: list[str] = []

        views = _stat(stats, "viewCount")
        if views is None:
            warnings.append(
                "YouTube не отдал viewCount: видео скрыто, ещё не обработано "
                "или счётчик закрыт автором"
            )

        likes = _stat(stats, "likeCount")
        if likes is None:
            warnings.append("YouTube не отдал likeCount — автор скрыл оценки")

        comments = _stat(stats, "commentCount")
        if comments is None:
            warnings.append("YouTube не отдал commentCount — комментарии отключены")

        return MetricRecord(
            platform=self.platform,
            url=f"https://www.youtube.com/watch?v={current_id}",
            status=(
                CollectionStatus.OK if views is not None else CollectionStatus.NO_DATA
            ),
            external_id=current_id,
            title=snippet.get("title"),
            author=snippet.get("channelTitle"),
            published_at=snippet.get("publishedAt"),
            views=views,
            likes=likes,
            comments=comments,
            shares=None,
            reactions=None,
            source=self.source,
            meta={
                "channel_id": snippet.get("channelId"),
                "live_broadcast_content": snippet.get("liveBroadcastContent"),
            },
            warnings=warnings,
        )

    # --- канал ---------------------------------------------------------

    def collect_channel(self, channel: str, limit: int = 10) -> list[MetricRecord]:
        """Последние ``limit`` видео канала (не больше :data:`MAX_LIMIT`).

        Порядок — как в плейлисте загрузок: сначала новые.
        """
        limit = max(1, min(limit, MAX_LIMIT))
        kind, ref = channel_ref(channel)

        if kind == "handle":
            payload = self._api("channels", part="contentDetails", forHandle=ref)
        else:
            payload = self._api("channels", part="contentDetails", id=ref)

        items = payload.get("items") or []
        if not items:
            raise NotFoundError(f"YouTube: канал {ref} не найден")

        uploads = (
            (items[0].get("contentDetails") or {})
            .get("relatedPlaylists", {})
            .get("uploads")
        )
        if not uploads:
            raise CollectorError("в ответе YouTube нет relatedPlaylists.uploads")

        playlist = self._api(
            "playlistItems",
            part="contentDetails",
            playlistId=uploads,
            maxResults=limit,
        )
        video_ids = [
            (item.get("contentDetails") or {}).get("videoId")
            for item in playlist.get("items") or []
        ]
        video_ids = [video_id for video_id in video_ids if video_id][:limit]
        if not video_ids:
            return []

        videos = self._api(
            "videos",
            part="snippet,statistics",
            id=",".join(video_ids),
        )
        by_id = {
            item.get("id"): item
            for item in videos.get("items") or []
            if item.get("id")
        }

        return [
            self._record_from_item(by_id[video_id], video_id=video_id)
            for video_id in video_ids
            if video_id in by_id
        ]
