"""CLI: собрать метрики и напечатать JSON.

Два режима:

* адреса публикаций — ``python main.py <url> [<url> ...]``;
* последние публикации канала — ``python main.py --channel <url> --limit 10``.

Площадка определяется по домену адреса (:class:`PlatformResolver`), поэтому
порядок аргументов не важен. Все сборщики возвращают один и тот же
``MetricRecord``, независимо от того, парсится HTML, дёргается API или
открывается браузер.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Sequence

from .base import (
    CollectionStatus,
    MetricRecord,
    NotFoundError,
    Platform,
    UnavailableError,
)
from .http import FetchError, RetryPolicy, make_session
from .instagram import InstagramCollector
from .platforms import PlatformResolver
from .rutube import RutubeCollector
from .telegram import TelegramCollector
from .tiktok import TikTokCollector
from .vk import VKCollector
from .youtube import YouTubeCollector

EXAMPLES = (
    "https://www.tiktok.com/@nasa/video/7685144199716408589",
    "https://t.me/UniversitetMIET/6062",
    "https://www.instagram.com/reel/DeTUk4sDSp-/",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "https://rutube.ru/video/cb06aa27332bfea7d7667d566c4c0515/",
)

CHANNEL_EXAMPLES = (
    "https://www.youtube.com/@MIETuniversity",
    "https://vkvideo.ru/@miet.university",
    "https://rutube.ru/channel/23788890/",
)


def _format_value(value: int | None) -> str:
    if value is None:
        return "—"
    return f"{value:,}".replace(",", "\u202f")


def _print_record(record: MetricRecord) -> None:
    print(f"[{record.status.value.upper()}] {record.platform.value}  {record.url}")
    if record.title:
        print(f"    {record.title}")
    if record.author:
        print(f"    автор: {record.author}")
    print(
        "    просмотры={views}  лайки={likes}  комментарии={comments}  "
        "репосты={shares}  реакции={reactions}".format(
            views=_format_value(record.views),
            likes=_format_value(record.likes),
            comments=_format_value(record.comments),
            shares=_format_value(record.shares),
            reactions=_format_value(record.reactions),
        )
    )
    for warning in record.warnings:
        print(f"    ! {warning}")
    print()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Сбор метрик публикаций и каналов: TikTok, Telegram, Instagram, "
            "YouTube, VK, Rutube. Результат — единый JSON (schema_version=0.1), "
            "Twenty CRM пока не подключена."
        ),
        epilog=(
            "Примеры публикаций:\n  "
            + "\n  ".join(EXAMPLES)
            + "\n\nПримеры каналов:\n  "
            + "\n  ".join(CHANNEL_EXAMPLES)
            + "\n\nПример: python main.py "
            + " ".join(EXAMPLES[:2])
            + "\nПример: python main.py --channel "
            + CHANNEL_EXAMPLES[0]
            + " --limit 5 --out metrics.json"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("urls", nargs="*", help="адреса публикаций")
    parser.add_argument(
        "--channel",
        metavar="URL",
        help="собрать последние публикации канала/сообщества (YouTube, VK, Rutube)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="сколько публикаций канала собирать (по умолчанию 10)",
    )
    parser.add_argument(
        "--json-only",
        action="store_true",
        help="печатать только JSON (удобно для перенаправления в файл)",
    )
    parser.add_argument(
        "--out",
        metavar="FILE",
        help="записать JSON в файл",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="таймаут одного HTTP-запроса, секунд (по умолчанию 15)",
    )
    parser.add_argument(
        "--attempts",
        type=int,
        default=3,
        help="число попыток запроса (по умолчанию 3)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="пауза между адресами, секунд (по умолчанию 0.5)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="вернуть код 1, если были ошибки сбора или неподдерживаемые адреса",
    )
    return parser


def _make_collectors(retry: RetryPolicy) -> dict[Platform, object]:
    session = make_session()
    shared = {"session": session, "retry": retry}
    return {
        Platform.TIKTOK: TikTokCollector(**shared),
        Platform.TELEGRAM: TelegramCollector(**shared),
        Platform.INSTAGRAM: InstagramCollector(**shared),
        Platform.YOUTUBE: YouTubeCollector(**shared),
        Platform.VK: VKCollector(**shared),
        Platform.RUTUBE: RutubeCollector(**shared),
    }


def _status_for(exc: Exception) -> CollectionStatus:
    if isinstance(exc, NotFoundError):
        return CollectionStatus.NO_DATA
    if isinstance(exc, (UnavailableError, FetchError)):
        return CollectionStatus.UNAVAILABLE
    return CollectionStatus.PARSE_ERROR


def _collect_urls(
    urls: Sequence[str],
    collectors: dict[Platform, object],
    args: argparse.Namespace,
) -> tuple[list[MetricRecord], list[str]]:
    records: list[MetricRecord] = []
    unsupported: list[str] = []

    for index, raw_url in enumerate(urls):
        url = PlatformResolver.normalize(raw_url)
        platform = PlatformResolver.resolve(url)

        if platform is None:
            unsupported.append(url)
            if not args.json_only:
                print(f"[SKIP] неподдерживаемая площадка: {url}\n")
            else:
                print(f"SKIP: неподдерживаемая площадка: {url}", file=sys.stderr)
            continue

        if index > 0 and args.delay > 0:
            time.sleep(args.delay)

        record = collectors[platform].collect(url)
        records.append(record)

        if not args.json_only:
            _print_record(record)

    return records, unsupported


def _collect_channel(
    channel: str,
    collectors: dict[Platform, object],
    args: argparse.Namespace,
) -> list[MetricRecord] | None:
    url = PlatformResolver.normalize(channel)
    platform = PlatformResolver.resolve(url)

    if platform is None:
        print(f"неподдерживаемая площадка: {url}", file=sys.stderr)
        return None

    collector = collectors[platform]
    if not getattr(collector, "CHANNEL_SUPPORTED", False):
        print(
            f"{platform.value} не поддерживает сбор по каналу: "
            "передайте адреса отдельных публикаций",
            file=sys.stderr,
        )
        return None

    try:
        records = collector.collect_channel(url, limit=max(1, args.limit))
    except Exception as exc:
        records = [
            MetricRecord(
                platform=platform,
                url=url,
                status=_status_for(exc),
                warnings=[str(exc) or exc.__class__.__name__],
            )
        ]

    if not args.json_only:
        for record in records:
            _print_record(record)

    return records


def _emit(records: list[MetricRecord], args: argparse.Namespace) -> None:
    payload = [record.to_dict() for record in records]
    text = json.dumps(payload, ensure_ascii=False, indent=2)

    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"JSON записан в {args.out}", file=sys.stderr)

    if args.json_only:
        print(text)
    else:
        print("=== JSON ===")
        print(text)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.channel and args.urls:
        parser.error("--channel нельзя сочетать с адресами публикаций")
    if not args.channel and not args.urls:
        parser.print_help()
        return 2

    retry = RetryPolicy(timeout=args.timeout, attempts=max(1, args.attempts))
    collectors = _make_collectors(retry)

    unsupported: list[str] = []
    if args.channel:
        records = _collect_channel(args.channel, collectors, args)
        if records is None:
            return 2
    else:
        records, unsupported = _collect_urls(args.urls, collectors, args)

    _emit(records, args)

    if args.strict:
        has_errors = bool(unsupported) or any(
            record.status
            in (CollectionStatus.UNAVAILABLE, CollectionStatus.PARSE_ERROR)
            for record in records
        )
        if has_errors:
            return 1

    return 0
