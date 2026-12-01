"""Сбор метрик VK Видео через Playwright.

Запуск из корня репозитория:

    python -m src.vk.vk_parser

Настройки берутся из переменных окружения (см. src/vk/.env.example):
VK_GROUP_URL, VK_GROUP_ID, VK_BROWSER_PROFILE_DIR, VK_OUTPUT_FILE,
VK_VIDEO_LIMIT, VK_HEADLESS.
"""

import json
import os
import re
import time

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

load_dotenv()  # подхватываем .env из корня репозитория, если он есть


# Настройки
VK_GROUP_URL = os.getenv("VK_GROUP_URL", "https://vkvideo.ru/@miet.university")
GROUP_ID = os.getenv("VK_GROUP_ID", "-33509")
PROFILE_DIR = os.getenv("VK_BROWSER_PROFILE_DIR", "vk_browser_data")
OUTPUT_FILE = os.getenv("VK_OUTPUT_FILE", "vk_video_stats.json")
VIDEO_LIMIT = int(os.getenv("VK_VIDEO_LIMIT", "10"))

# headless=1 (по умолчанию) — для запуска на сервере/Docker.
# Для первого входа в аккаунт поставьте VK_HEADLESS=0, авторизуйтесь в открытом
# окне: сессия сохранится в PROFILE_DIR и дальше можно работать без окна.
HEADLESS = os.getenv("VK_HEADLESS", "1").strip().lower() not in ("0", "false", "no")


def get_video_ids(page):
    """Получает первые 10 уникальных видео сообщества."""

    print("Открываем список видео сообщества...")
    page.goto(VK_GROUP_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(7000)

    links = page.locator('a[href*="/video"]').evaluate_all(
        "(elements) => elements.map(el => el.href)"
    )

    video_ids = []
    seen = set()

    for link in links:
        match = re.search(r"/video(-?\d+_\d+)", link)

        if not match:
            continue

        video_id = match.group(1)

        if not video_id.startswith(GROUP_ID + "_"):
            continue

        if video_id not in seen:
            seen.add(video_id)
            video_ids.append(video_id)

        if len(video_ids) == VIDEO_LIMIT:
            break

    return video_ids


def extract_video_stats(page, video_id):
    """Собирает статистику одного видео."""

    url = f"https://vkvideo.ru/video{video_id}"

    print(f"\nОбрабатываем видео: {video_id}")

    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)

        # Название видео
        title = None

        title_selectors = [
            'h1',
            '[data-testid="video_page_title"]'
        ]

        for selector in title_selectors:
            element = page.locator(selector).first

            if element.count() > 0:
                text = element.inner_text().strip()

                if text:
                    title = text
                    break

        # Если заголовок не найден, используем заголовок вкладки
        if not title:
            title = page.title()

        # Количество просмотров
        views = None
        body_text = page.locator("body").inner_text()

        views_match = re.search(
            r"([\d\s.,\xa0]+)\s*(тыс\.?|млн\.?)?\s*просмотр",
            body_text,
            re.IGNORECASE
        )

        if views_match:
            number = views_match.group(1).replace("\xa0", "").replace(" ", "")
            number = number.replace(",", ".")

            multiplier = views_match.group(2)

            try:
                views = float(number)

                if multiplier:
                    multiplier = multiplier.lower()

                    if multiplier.startswith("тыс"):
                        views *= 1000
                    elif multiplier.startswith("млн"):
                        views *= 1000000

                views = int(views)

            except ValueError:
                views = None

        # Количество лайков
        likes = None
        like_button = page.locator(
            '[data-testid="video_page_like_button"]'
        )

        if like_button.count() > 0:
            count = like_button.first.get_attribute("data-count")

            if count is not None:
                try:
                    likes = int(count)
                except ValueError:
                    likes = None

        # Количество комментариев
        comments = None

        comments_match = re.search(
            r"([\d\s\xa0]+)\s*комментар",
            body_text,
            re.IGNORECASE
        )

        if comments_match:
            try:
                comments = int(
                    comments_match.group(1).replace("\xa0", "").replace(" ", "")
                )
            except ValueError:
                comments = None

        # Количество репостов пока недоступно
        reposts = None

        return {
            "url": url,
            "title": title,
            "views": views,
            "likes": likes,
            "comments": comments,
            "reposts": reposts
        }

    except PlaywrightTimeoutError:
        print("Не удалось дождаться загрузки видео.")
        return {
            "url": url,
            "title": None,
            "views": None,
            "likes": None,
            "comments": None,
            "reposts": None
        }


def main():
    with sync_playwright() as p:

        context = p.chromium.launch_persistent_context(
            user_data_dir=PROFILE_DIR,
            headless=HEADLESS
        )

        page = context.pages[0] if context.pages else context.new_page()

        try:
            video_ids = get_video_ids(page)

            print(f"\nНайдено видео: {len(video_ids)}")

            if not video_ids:
                print("Видео не найдены. Проверь доступ к странице сообщества.")
                return

            results = []

            print("\nНачинаем сбор статистики...")

            for index, video_id in enumerate(video_ids, start=1):
                print(f"\n===== ВИДЕО {index}/{len(video_ids)} =====")

                stats = extract_video_stats(page, video_id)
                results.append(stats)

                print(json.dumps(
                    stats,
                    ensure_ascii=False,
                    indent=4
                ))

                time.sleep(2)

            # Сохранение результатов
            with open(OUTPUT_FILE, "w", encoding="utf-8") as file:
                json.dump(
                    results,
                    file,
                    ensure_ascii=False,
                    indent=4
                )

            print("\n===== ИТОГ =====")
            print(f"Обработано видео: {len(results)}")
            print(f"Данные сохранены в {OUTPUT_FILE}")

        finally:
            context.close()


if __name__ == "__main__":
    main()
