"""Точка входа сборщика Rutube (issue #4).

Запуск из корня репозитория:

    python -m parsers.rutube_main

Канал задаётся RUTUBE_CHANNEL_ID — число из ссылки rutube.ru/channel/XXXXXXX.
"""

import json

from parsers.rutube import RutubeCollector

RUTUBE_CHANNEL_ID = 23788890
LIMIT = 10
OUTPUT_FILE = "rutube_metrics.json"


def main():
    collector = RutubeCollector()

    try:
        metrics = collector.collect_channel(RUTUBE_CHANNEL_ID, LIMIT)
    except Exception as e:
        print(f"[Rutube] Критическая ошибка: {e}")
        return

    results = [m.to_dict() for m in metrics]

    print("\n=== РЕЗУЛЬТАТЫ СБОРА (RUTUBE) ===")
    print(json.dumps(results, ensure_ascii=False, indent=2))

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\nСохранено {len(results)} записей в файл {OUTPUT_FILE}")


if __name__ == "__main__":
    main()