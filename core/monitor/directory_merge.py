# -*- coding: utf-8 -*-
"""目录监控任务内合并缓冲。

只包含与时钟相关的纯状态逻辑，每个 DirectoryMonitor 实例持有独立缓冲，
便于按任务隔离和进行确定性的时钟测试。
"""

import heapq
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass
class MergeItem:
    key: Tuple[str, str]
    change: Any
    signature: Tuple[Any, ...]
    entry: Any
    stable_at: float
    confirmed_at: Optional[float] = None

    @property
    def confirmation_time(self) -> float:
        return self.stable_at if self.confirmed_at is None else self.confirmed_at


class DirectoryMergeBuffer:
    def __init__(
        self,
        quiet: float = 150.0,
        max_wait: float = 600.0,
        min_interval: float = 600.0,
    ):
        self.quiet = max(0.0, float(quiet))
        self.max_wait = max(0.0, float(max_wait))
        self.min_interval = max(0.0, float(min_interval))
        self._items: Dict[Tuple[str, str], MergeItem] = {}
        self._versions: Dict[Tuple[str, str], int] = {}
        self._min_heap: List[Tuple[float, int, Tuple[str, str]]] = []
        self._max_heap: List[Tuple[float, int, Tuple[str, str]]] = []
        self._next_version = 0
        self._last_flush_at: Optional[float] = None

    @property
    def first_stable_at(self) -> Optional[float]:
        return self._peek_min()

    @property
    def last_stable_at(self) -> Optional[float]:
        return self._peek_max()

    @property
    def last_flush_at(self) -> Optional[float]:
        return self._last_flush_at

    def __bool__(self) -> bool:
        return bool(self._items)

    def __len__(self) -> int:
        return len(self._items)

    def contains(self, key: Tuple[str, str]) -> bool:
        return key in self._items

    def get(self, key: Tuple[str, str]) -> Optional[MergeItem]:
        return self._items.get(key)

    def keys(self) -> List[Tuple[str, str]]:
        return list(self._items.keys())

    def paths(self) -> Set[str]:
        return {key[1] for key in self._items.keys()}

    def items(self) -> List[MergeItem]:
        return list(self._items.values())

    def add(
        self,
        key: Tuple[str, str],
        change: Any,
        signature: Tuple[Any, ...],
        entry: Any,
        now: float,
        confirmed_at: Optional[float] = None,
    ) -> MergeItem:
        item = MergeItem(
            key=key,
            change=change,
            signature=signature,
            entry=entry,
            stable_at=float(now),
            confirmed_at=(
                float(confirmed_at)
                if confirmed_at is not None
                else None
            ),
        )
        self._items[key] = item
        self._next_version += 1
        version = self._next_version
        self._versions[key] = version
        heapq.heappush(self._min_heap, (item.stable_at, version, key))
        heapq.heappush(self._max_heap, (-item.stable_at, version, key))
        self._compact_if_needed()
        return item

    def discard(self, key: Tuple[str, str]) -> Optional[MergeItem]:
        item = self._items.pop(key, None)
        if item is not None:
            self._versions.pop(key, None)
            self._compact_if_needed()
        return item

    def discard_path(self, path: str) -> List[MergeItem]:
        removed = [item for key, item in self._items.items() if key[1] == path]
        for item in removed:
            self._items.pop(item.key, None)
            self._versions.pop(item.key, None)
        if removed:
            self._compact_if_needed()
        return removed

    def clear(self):
        self._items.clear()
        self._versions.clear()
        self._min_heap.clear()
        self._max_heap.clear()

    def reset(self):
        self.clear()
        self._last_flush_at = None

    def _peek_min(self) -> Optional[float]:
        while self._min_heap:
            stable_at, version, key = self._min_heap[0]
            item = self._items.get(key)
            if item is not None and self._versions.get(key) == version:
                return stable_at
            heapq.heappop(self._min_heap)
        return None

    def _peek_max(self) -> Optional[float]:
        while self._max_heap:
            neg_stable_at, version, key = self._max_heap[0]
            item = self._items.get(key)
            if item is not None and self._versions.get(key) == version:
                return -neg_stable_at
            heapq.heappop(self._max_heap)
        return None

    def _compact_if_needed(self):
        # 批量删除后按需重建堆，保证堆空间与摊销耗时为线性。
        if len(self._min_heap) <= 2 * len(self._items) + 64:
            return
        self._min_heap = []
        self._max_heap = []
        for key, item in self._items.items():
            version = self._versions.get(key, 0)
            heapq.heappush(self._min_heap, (item.stable_at, version, key))
            heapq.heappush(self._max_heap, (-item.stable_at, version, key))

    def ready_at(self, has_pending: bool) -> Optional[float]:
        first_stable_at = self._peek_min()
        last_stable_at = self._peek_max()
        if not self._items or first_stable_at is None or last_stable_at is None:
            return None
        max_wait_at = first_stable_at + self.max_wait
        quiet_at = last_stable_at + self.quiet
        ready = max_wait_at if has_pending else min(quiet_at, max_wait_at)
        if self._last_flush_at is not None:
            ready = max(ready, self._last_flush_at + self.min_interval)
        return ready

    def is_due(self, now: float, has_pending: bool) -> bool:
        ready = self.ready_at(has_pending)
        return ready is not None and float(now) >= ready - 1e-9

    def mark_flushed(self, now: float):
        self._last_flush_at = float(now)
