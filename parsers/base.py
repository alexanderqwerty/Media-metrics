from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from typing import Optional


@dataclass
class RawMetrics:
    """Единый формат данных для всех площадок (подготовка к JSON)."""
    platform: str
    url: str
    title: Optional[str] = None
    published_at: Optional[str] = None
    views: Optional[int] = None
    likes: Optional[int] = None
    comments: Optional[int] = None
    collected_at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


class BaseCollector(ABC):
    @abstractmethod
    def collect(self, url: str) -> RawMetrics:
        """Сбор метрик одной публикации по ссылке."""
        ...

    @abstractmethod
    def collect_channel(self, channel, limit: int = 10) -> list:
        """Сбор метрик по N последним публикациям канала."""
        ...