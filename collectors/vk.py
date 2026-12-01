"""Сборщик VK Видео через браузер (Playwright).

Страница VK собирается JavaScript, поэтому простого HTTP-запроса мало:
используется управляемый Chromium с persistent context. Профиль браузера
сохраняется в ``VK_BROWSER_PROFILE_DIR``, поэтому сессия авторизации живёт
между запусками — часть роликов доступна только после входа (ТЗ, п. 4.4).

Настройки берутся из окружения (``VK_HEADLESS``, ``VK_BROWSER_PROFILE_DIR``,
``VK_WAIT_MS``); ``VK_HEADLESS=0`` нужен только для первого входа в аккаунт.

Разбор чисел («1,2 тыс. просмотров», «12 комментариев», ``data-count`` у
кнопки лайка) вынесен в чистые функции и покрыт тестами на фикстуре страницы.
Браузерная часть в тестах заменяется объектом-заглушкой, реализующим
:class:`VKPage`.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from .base import (
    BaseCollector,
    CollectionStatus,
    MetricRecord,
    Platform,
    UnavailableError,
)
from .extractors import as_int, parse_count

VIDEO_ID_RE = re.compile(r"/video(-?\d+_\d+)")
VIEWS_RE = re.compile(r"([\d\s\u00a0\u202f.,]+)\s*(тыс\.?|млн\.?)?\s*просмотр", re.I)
COMMENTS_RE = re.compile(r"([\d\s\u00a0\u202f]+)\s*комментар", re.I)

LIKE_SELECTOR = '[data-testid="video_page_like_button"]'
VIDEO_LINK_SELECTOR = 'a[href*="/video"]'
WAIT_MS_DEFAULT = 6000


def parse_views(text: str) -> int | None:
    """«1,2 тыс. просмотров» → 1200, «149 просмотров» → 149."""
    match = VIEWS_RE.search(text or "")
    if not match:
        return None
    number = (match.group(1) or "") + " " + (match.group(2) or "")
    return parse_count(number)


def parse_comments(text: str) -> int | None:
    """«12 комментариев» → 12."""
    match = COMMENTS_RE.search(text or "")
    if not match:
        return None
    return as_int(re.sub(r"\D", "", match.group(1)))


def parse_likes(value: str | None) -> int | None:
    """Значение ``data-count`` у кнопки «Нравится»."""
    return parse_count(value)


def video_ids_from_hrefs(hrefs: list[str], limit: int = 10) -> list[str]:
    """Ссылки со страницы сообщества → id видео владельца страницы.

    На странице сообщества бывают репосты чужих видео, поэтому владелец
    определяется по самому частому префиксу ``<owner_id>_``. Порядок
    сохраняется, дубликаты убираются.
    """
    ids: list[str] = []
    seen: set[str] = set()

    for href in hrefs or []:
        match = VIDEO_ID_RE.search(href or "")
        if not match:
            continue
        video_id = match.group(1)
        if video_id in seen:
            continue
        seen.add(video_id)
        ids.append(video_id)

    if not ids:
        return []

    owners = Counter(video_id.split("_", 1)[0] for video_id in ids)
    owner, _count = owners.most_common(1)[0]
    own_videos = [video_id for video_id in ids if video_id.split("_", 1)[0] == owner]
    return own_videos[: max(1, limit)]


def build_record(
    url: str,
    *,
    title: str | None,
    body_text: str,
    like_attr: str | None,
    source: str,
) -> MetricRecord:
    """Текст страницы + ``data-count`` → ``MetricRecord`` VK."""
    match = VIDEO_ID_RE.search(url)
    external_id = match.group(1) if match else None

    views = parse_views(body_text)
    likes = parse_likes(like_attr)
    comments = parse_comments(body_text)

    warnings: list[str] = []
    if views is None:
        warnings.append(
            "VK не отдал просмотры: изменилась вёрстка или видео скрыто"
        )
    if likes is None:
        warnings.append("VK не отдал лайки: у кнопки нет data-count")
    if comments is None:
        warnings.append("VK не отдал комментарии")

    has_metrics = any(value is not None for value in (views, likes, comments))

    return MetricRecord(
        platform=Platform.VK,
        url=url,
        status=CollectionStatus.OK if has_metrics else CollectionStatus.NO_DATA,
        external_id=external_id,
        title=title,
        views=views,
        likes=likes,
        comments=comments,
        shares=None,
        reactions=None,
        source=source,
        warnings=warnings,
    )


class VKPage:
    """То, что сборщику нужно от страницы браузера.

    Наследник для Playwright — :class:`PlaywrightPage`; в тестах используется
    такая же заглушка без браузера.
    """

    def open(self, url: str) -> None:  # pragma: no cover - интерфейс
        raise NotImplementedError

    def title(self) -> str | None:  # pragma: no cover - интерфейс
        raise NotImplementedError

    def body_text(self) -> str:  # pragma: no cover - интерфейс
        raise NotImplementedError

    def like_count_attr(self) -> str | None:  # pragma: no cover - интерфейс
        raise NotImplementedError

    def video_hrefs(self) -> list[str]:  # pragma: no cover - интерфейс
        raise NotImplementedError


class PlaywrightPage(VKPage):
    """Адаптер над page из Playwright."""

    def __init__(self, page: Any, *, wait_ms: int = WAIT_MS_DEFAULT) -> None:
        self._page = page
        self._wait_ms = wait_ms

    def open(self, url: str) -> None:
        try:
            self._page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception as exc:
            raise UnavailableError(f"VK: страница не открылась ({exc})") from exc
        self._page.wait_for_timeout(self._wait_ms)

    def title(self) -> str | None:
        try:
            value = (self._page.title() or "").strip()
        except Exception:
            return None
        return value or None

    def body_text(self) -> str:
        return self._page.locator("body").inner_text()

    def like_count_attr(self) -> str | None:
        button = self._page.locator(LIKE_SELECTOR)
        if button.count() == 0:
            return None
        return button.first.get_attribute("data-count")

    def video_hrefs(self) -> list[str]:
        return self._page.locator(VIDEO_LINK_SELECTOR).evaluate_all(
            "(elements) => elements.map((element) => element.href)"
        )


@contextmanager
def playwright_page(
    *, headless: bool, profile_dir: str, wait_ms: int = WAIT_MS_DEFAULT
) -> Iterator[VKPage]:
    """Браузер с сохранённым профилем; закрывается вместе с контекстом."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise UnavailableError(
            "нет playwright: pip install playwright && playwright install chromium"
        ) from exc

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            headless=headless,
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            yield PlaywrightPage(page, wait_ms=wait_ms)
        finally:
            context.close()


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # без python-dotenv работают только переменные окружения
        return
    load_dotenv()


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in ("0", "false", "no")


class VKCollector(BaseCollector):
    platform = Platform.VK
    source = "vkvideo.ru (playwright)"
    CHANNEL_SUPPORTED = True

    def __init__(
        self,
        *,
        page_factory: Callable[[], Any] | None = None,
        headless: bool | None = None,
        profile_dir: str | None = None,
        wait_ms: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        _load_dotenv()
        self.headless = _env_flag("VK_HEADLESS", True) if headless is None else headless
        self.profile_dir = profile_dir or os.getenv(
            "VK_BROWSER_PROFILE_DIR", "vk_browser_data"
        )
        self.wait_ms = (
            wait_ms
            if wait_ms is not None
            else int(os.getenv("VK_WAIT_MS", str(WAIT_MS_DEFAULT)))
        )
        self._page_factory = page_factory or self._default_page_factory

    def _default_page_factory(self) -> Any:
        return playwright_page(
            headless=self.headless,
            profile_dir=self.profile_dir,
            wait_ms=self.wait_ms,
        )

    def _record(self, page: VKPage, url: str) -> MetricRecord:
        page.open(url)
        return build_record(
            url,
            title=page.title(),
            body_text=page.body_text(),
            like_attr=page.like_count_attr(),
            source=self.source,
        )

    # --- одна публикация -----------------------------------------------

    def _collect(self, url: str) -> MetricRecord:
        with self._page_factory() as page:
            return self._record(page, url)

    # --- сообщество ----------------------------------------------------

    def collect_channel(self, channel: str, limit: int = 10) -> list[MetricRecord]:
        """Последние ``limit`` видео сообщества.

        Один браузер на весь сбор: список открывается один раз, дальше —
        переходы по видео.
        """
        records: list[MetricRecord] = []
        with self._page_factory() as page:
            page.open(channel)
            video_ids = video_ids_from_hrefs(page.video_hrefs(), limit=limit)

            for video_id in video_ids:
                url = f"https://vkvideo.ru/video{video_id}"
                try:
                    records.append(self._record(page, url))
                except Exception as exc:  # сбой одного видео не роняет сбор
                    records.append(
                        self._failed(url, CollectionStatus.PARSE_ERROR, exc)
                    )

        return records
