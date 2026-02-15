from __future__ import annotations
from abc import ABC, abstractmethod
from typing import List
from newsfeed.core.models import ContentItem


class Collector(ABC):
    @abstractmethod
    def collect(self) -> List[ContentItem]:
        raise NotImplementedError
