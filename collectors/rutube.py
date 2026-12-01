"""Сборщик Rutube через внутренний JSON-API сайта.

Официального публичного API у Rutube нет, но сайт (и yt-dlp) ходит в
внутренний JSON-API:

* ``/api/video/person/{channel_id}/`` — постраничный список видео канала;
* ``/api/video/{video_id}/`` — карточка видео: ``title``, ``created_ts``,
  ``hits`` (просмотры), ``comments_count``.

Cloudflare отбивает обычные запросы с 403, поэтому транспорт — ``curl_cffi``
с ``impersonate="chrome"``: запрос выглядит как запрос браузера. Разбор ответа
и статусы ошибок — общие для проекта (``MetricRecord``, ``BaseCollector``).

Лайки Rutube через API не отдаёт (их нет и у yt-dlp), поэтому ``likes``
всегда ``None`` с предупреждением: это «неизвестно», а не ноль.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable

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
from .http import FetchError

API_VIDEO = "https://rutube.ru/api/video/{video_id}/?format=json"
API_CHANNEL = "https://rutube.ru/api/video/person/{channel_id}/?page={page}&format=json"

VIDEO_ID_RE = re.compile(r"/video/([0-9a-f]{32})")
CHANNEL_ID_RE = re.compile(r"/channel/(\d+)")

RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})


def video_id_from_url(url: str) -> str:
    """``https://rutube.ru/video/<32 hex>/`` → id."""
    match = VIDEO_ID_RE.search(url or "")
    if not match:
        raise CollectorError(
            "Не удалось извлечь id видео Rutube. Ожидается "
            "https://rutube.ru/video/<32 hex-символа>/"
        )
    return match.group(1)


def channel_id_from_url(url: str) -> str:
    """``https://rutube.ru/channel/23788890/`` → ``23788890``."""
    match = CHANNEL_ID_RE.search(url or "")
    if not match:
        raise CollectorError(
            "Не удалось извлечь id канала Rutube. Ожидается "
            "https://rutube.ru/channel/<число>/"
        )
    return match.group(1)


def curl_json(
    url: str,
    *,
    timeout: float = 15.0,
    attempts: int = 3,
    base_delay: float = 0.8,
) -> Any:
    """JSON через curl_cffi: обход Cloudflare + те же правила повторов.

    Повторяем сетевые ошибки, 429 и 5xx; 401/403/404 — сразу наверх.
    """
    try:
        from curl_cffi import requests as curl_requests
    except ImportError as exc:  # pragma: no cover - защита от неполного venv
        raise UnavailableError(
            "нет curl_cffi: pip install curl_cffi (Rutube блокирует обычный requests)"
        ) from exc

    last_error: FetchError | None = None

    for attempt in range(1, attempts + 1):
        try:
            response = curl_requests.get(url, impersonate="chrome", timeout=timeout)
        except Exception as exc:  # curl_cffi не наследует requests.RequestException
            last_error = FetchError(f"сетевая ошибка Rutube: {exc}", url=url)
        else:
            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    raise FetchError(
                        "Rutube вернул не JSON", url=url, status=200
                    ) from exc

            if response.status_code == 404:
                raise NotFoundError("Rutube: видео или канал не найден")

            if response.status_code in (401, 403):
                raise UnavailableError(
                    f"Rutube закрыл доступ (HTTP {response.status_code}): "
                    "нужен запуск из RU-сегмента без VPN"
                )

            last_error = FetchError(
                "Rutube вернул ошибку", url=url, status=response.status_code
            )
            if response.status_code not in RETRYABLE_STATUSES:
                raise last_error

        if attempt < attempts:
            time.sleep(base_delay * (2 ** (attempt - 1)))

    assert last_error is not None
    raise last_error


class RutubeCollector(BaseCollector):
    platform = Platform.RUTUBE
    source = "rutube.ru/api"
    CHANNEL_SUPPORTED = True

    def __init__(
        self,
        *,
        json_fetcher: Callable[[str], Any] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._api_json = json_fetcher or curl_json

    # --- одна публикация -----------------------------------------------

    def _collect(self, url: str) -> MetricRecord:
        video_id = video_id_from_url(url)
        data = self._api_json(API_VIDEO.format(video_id=video_id))
        if not isinstance(data, dict):
            raise CollectorError("Rutube вернул не объект JSON")

        views = as_int(data.get("hits"))
        if views is None:
            raise CollectorError(
                "в ответе Rutube нет hits (просмотры) — структура API изменилась"
            )

        author = data.get("author")
        author_name = author.get("name") if isinstance(author, dict) else None

        return MetricRecord(
            platform=self.platform,
            url=f"https://rutube.ru/video/{video_id}/",
            status=CollectionStatus.OK,
            external_id=video_id,
            title=data.get("title"),
            author=author_name,
            published_at=data.get("created_ts"),
            views=views,
            likes=None,
            comments=as_int(data.get("comments_count")),
            shares=None,
            reactions=None,
            source=self.source,
            meta={
                "duration": data.get("duration"),
                "is_hidden": data.get("is_hidden"),
            },
            warnings=["Rutube API не отдаёт лайки: likes = null"],
        )

    # --- канал ---------------------------------------------------------

    def collect_channel(self, channel: str, limit: int = 10) -> list[MetricRecord]:
        """Последние ``limit`` видео канала.

        Список видео отдаёт внутренний API, но комментариев в нём нет —
        по каждому видео делается отдельный запрос карточки.
        """
        channel_id = channel_id_from_url(channel)
        records: list[MetricRecord] = []
        page = 1

        while len(records) < limit:
            data = self._api_json(API_CHANNEL.format(channel_id=channel_id, page=page))
            if not isinstance(data, dict):
                raise CollectorError("Rutube вернул не объект JSON для канала")

            items = data.get("results") or []
            for item in items:
                if len(records) >= limit:
                    break
                video_id = item.get("id") if isinstance(item, dict) else None
                if not video_id:
                    continue
                records.append(self.collect(f"https://rutube.ru/video/{video_id}/"))

            if not items or not data.get("has_next"):
                break
            page += 1

        return records
