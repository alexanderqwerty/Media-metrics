# АС «МедиаМетрика»

Автоматизированная система сбора и консолидации метрик медиаконтента


## 🎯 Цель лабораторной работы №3
Настройка системы контроля версий и подготовка инфраструктуры проекта:
1. Хранение UML-моделей (PlantUML) в репозитории наравне с исходным кодом.
2. Организация структуры проекта для последующей генерации кода и рефакторинга.
3. Подготовка конфигураций для развёртывания (Docker Compose, архитектура `linux/arm64`).

## Описание
Система предназначена для автоматического периодического сбора показателей видеопубликаций с площадок VK, YouTube, TikTok, Rutube, Telegram и MAX, и передачи их в Twenty CRM (self-hosted). Решает проблему отсутствия единого документа для подтверждения объёма и результативности работы подразделения медиапроизводства вуза.

## Команда разработчиков
**Организация:** НИУ МИЭТ, Кафедра СПИНТех, г. Зеленоград, 2026  
**Группа:** ПИН-31  
**Руководитель работы:** Федоров А.Р.  

**Исполнители:**
- Дудукин А.С.
- Пивоваров А.А.
- Снетков М.А.

## Стек технологий
- **Язык:** Python 3.11+
- **Контейнеризация:** Docker / Docker Compose (образы `linux/arm64`)
- **База данных:** PostgreSQL 15+
- **CRM-система:** Twenty CRM (self-hosted, REST/GraphQL API)
- **ОС сервера:** Debian GNU/Linux (Raspberry Pi OS, aarch64)

## Поддерживаемые площадки и собираемые метрики
| Площадка | Извлекаемые показатели |
|----------|------------------------|
| VK | просмотры, лайки, комментарии, репосты |
| YouTube | просмотры, лайки, комментарии |
| TikTok | просмотры, лайки, комментарии, репосты |
| Rutube | просмотры, лайки, комментарии |
| Telegram | просмотры, реакции, пересылки |
| MAX | просмотры, реакции |

Instagram собирается дополнительно, в ТЗ его нет: просмотры публично не отдаются, счётчики из
`og:description` могут быть округлены. MAX пока не реализован — см. issue #11.

## Особенности архитектуры
- Сбор данных путём парсинга HTML-страниц (и API, где доступно).
- Идемпотентность записи в Twenty CRM (исключение дубликатов при повторном запуске).
- Изоляция отказов: сбой парсинга одной площадки не останавливает остальные.
- Соблюдение 152-ФЗ: тексты комментариев и персональные данные не сохраняются, собираются только количественные показатели.

## 📂 Структура кода

Все площадки живут в одном пакете и возвращают один и тот же `MetricRecord`:

| Путь | Что это |
|------|---------|
| `main.py` | единая точка входа (CLI) |
| `collectors/base.py` | контракт: `MetricRecord`, `Platform`, `BaseCollector`, статусы сбора |
| `collectors/http.py` | HTTP-слой: сессия, повторы с нарастающей задержкой, `FetchError` |
| `collectors/extractors.py` | разбор чисел («1,2 тыс.»), дат и текста |
| `collectors/platforms.py` | определение площадки по домену адреса |
| `collectors/tiktok.py`, `telegram.py`, `instagram.py` | сбор по адресу публикации (HTML) |
| `collectors/youtube.py` | YouTube Data API v3, сбор по видео и по каналу |
| `collectors/vk.py` | VK Видео через Playwright (JS-страница) |
| `collectors/rutube.py` | Rutube через внутренний JSON-API (`curl_cffi`) |
| `collectors/cli.py` | разбор аргументов, печать и запись JSON |
| `tests/` | тесты на фикстурах, без обращения к сети |
| `docs/` | разведка источников и ограничения площадок |

## 🚀 Запуск

```bash
pip install -r requirements.txt
```

Два режима, площадка определяется по домену адреса:

```bash
# отдельные публикации
python main.py 'https://t.me/<channel>/<post>' 'https://www.tiktok.com/@user/video/<id>'

# последние публикации канала — YouTube, VK, Rutube
python main.py --channel https://www.youtube.com/@MIETuniversity --limit 10 --out metrics.json
python main.py --channel https://vkvideo.ru/@miet.university --limit 10
python main.py --channel https://rutube.ru/channel/23788890/ --limit 10
```

Полезные флаги: `--json-only` (только JSON в stdout), `--out FILE` (записать JSON),
`--strict` (код 1 при ошибках сбора), `--timeout` и `--attempts` (повторы HTTP).

TikTok, Telegram и Instagram работают без ключей. YouTube, VK и Rutube требуют настроек
в переменных окружения (файл `.env` в корне репозитория, в индекс не попадает):

| Переменная | Для чего |
|------------|----------|
| `YOUTUBE_API_KEY` | ключ YouTube Data API v3 (без него YouTube отдаёт `unavailable`) |
| `VK_HEADLESS` | `1` — без окна браузера (сервер, Docker), `0` — первый вход в аккаунт |
| `VK_BROWSER_PROFILE_DIR` | каталог профиля браузера с сохранённой сессией |
| `VK_WAIT_MS` | сколько ждать отрисовки страницы VK, мс (по умолчанию 6000) |

Сообщество VK и канал Rutube задаются самим адресом в `--channel`, поэтому отдельных
переменных для них больше нет.

Подробности по источникам данных: [docs/parsers-tiktok-telegram-instagram.md](docs/parsers-tiktok-telegram-instagram.md),
[docs/rutube.md](docs/rutube.md).

## ⚠️ Единый формат данных

`None` (в JSON — `null`) означает «показатель недоступен», а не ноль: ноль — это измеренный ноль.
Контракт описан в `collectors/base.py`; `MetricRecord.to_dict()` даёт `schema_version: 0.1` и одну
форму для всех шести площадок:

```json
{
  "schema_version": "0.1",
  "platform": "rutube",
  "url": "https://rutube.ru/video/<id>/",
  "status": "ok",
  "collected_at": "2026-11-30T16:05:25+00:00",
  "publication": {"id": "...", "title": "...", "author": "...", "published_at": "..."},
  "metrics": {"views": 149, "likes": null, "comments": 3, "shares": null, "reactions": null},
  "source": "rutube.ru/api",
  "meta": {},
  "warnings": ["Rutube API не отдаёт лайки: likes = null"]
}
```

Статусы: `ok` — данные собраны, `no_data` — публикация есть, счётчиков нет,
`parse_error` — ответ не разобрался, `unavailable` — нужен вход/токен или площадка закрыла доступ.

## 🧪 Тесты и CI

```bash
pip install -r requirements-dev.txt
pytest -q
```

Тесты не ходят в сеть: ответы площадок лежат в `tests/fixtures/`. GitHub Actions прогоняет
`pytest` и проверяет импорты всех сборщиков на каждый push и pull request
(`.github/workflows/tests.yml`).
