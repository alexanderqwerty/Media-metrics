import re
from datetime import datetime, timezone

from curl_cffi import requests  # impersonate="chrome" обходит Cloudflare (ошибка 403)

from .base import BaseCollector, RawMetrics


class RutubeCollector(BaseCollector):
    API_VIDEO = "https://rutube.ru/api/video/{video_id}/?format=json"
    API_CHANNEL_VIDEOS = (
        "https://rutube.ru/api/video/person/{channel_id}/?page={page}&format=json"
    )

    def _get_json(self, url: str) -> dict:
        resp = requests.get(url, impersonate="chrome", timeout=15)
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _to_int(value):
        return int(value) if value is not None else None

    @staticmethod
    def _extract_video_id(url: str) -> str:
        match = re.search(r"/video/([0-9a-f]{32})", url)
        if not match:
            raise ValueError(f"Не удалось извлечь video_id из URL: {url}")
        return match.group(1)

    def collect(self, url: str) -> RawMetrics:
        """Метрики одного видео по ссылке."""
        video_id = self._extract_video_id(url)
        try:
            data = self._get_json(self.API_VIDEO.format(video_id=video_id))
            return RawMetrics(
                platform="rutube",
                url=url,
                title=data.get("title"),
                published_at=data.get("created_ts"),
                views=self._to_int(data.get("hits")),            # hits = просмотры
                likes=None,  # публичный API Rutube лайки не отдаёт
                comments=self._to_int(data.get("comments_count")),
                collected_at=datetime.now(timezone.utc).isoformat(),
            )
        except Exception as e:
            print(f"[Rutube] Ошибка при сборе {url}: {e}")
            return RawMetrics(
                platform="rutube", url=url,
                collected_at=datetime.now(timezone.utc).isoformat(),
            )

    def collect_channel(self, channel_id: int, limit: int = 10) -> list:
        """Аналог get_video_ids() у коллег: последние N видео канала.

        channel_id — число из URL канала вида rutube.ru/channel/123456
        """
        results = []
        page = 1
        while len(results) < limit:
            data = self._get_json(
                self.API_CHANNEL_VIDEOS.format(channel_id=channel_id, page=page)
            )
            items = data.get("results") or []
            if not items:
                break
            for item in items:
                video_url = f"https://rutube.ru/video/{item['id']}/"
                results.append(self.collect(video_url))  # дозапрашиваем видео — там есть comments
                if len(results) == limit:
                    break
            if not data.get("has_next"):
                break
            page += 1
        return results