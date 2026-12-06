"""选择模型：与界面无关的纯逻辑。"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ..core.models import JunkItem
from ..core.util import human_size


class SelectionModel:
    def __init__(self) -> None:
        self._items: Dict[str, JunkItem] = {}
        self._order: List[str] = []
        self._cats: Dict[str, List[str]] = {}
        self._selected: Set[str] = set()

    def load(self, items: Sequence[JunkItem]) -> None:
        self._items = {i.id: i for i in items}
        self._order = [i.id for i in items]
        self._cats = {}
        for item in items:
            self._cats.setdefault(item.category, []).append(item.id)
        self._selected.clear()

    def remove(self, ids: Iterable[str]) -> None:
        drop = set(ids)
        for item_id in list(drop):
            self._items.pop(item_id, None)
            self._selected.discard(item_id)
        self._order = [i for i in self._order if i not in drop]
        for cat in list(self._cats):
            self._cats[cat] = [i for i in self._cats[cat] if i not in drop]
            if not self._cats[cat]:
                self._cats.pop(cat, None)

    def get(self, item_id: str) -> Optional[JunkItem]:
        return self._items.get(item_id)

    def all_items(self) -> List[JunkItem]:
        return [self._items[i] for i in self._order if i in self._items]

    def categories(self) -> List[Tuple[str, str]]:
        seen: Dict[str, str] = {}
        for item_id in self._order:
            item = self._items.get(item_id)
            if item and item.category not in seen:
                seen[item.category] = item.category_label
        return list(seen.items())

    def category_ids(self, category: str) -> List[str]:
        return list(self._cats.get(category, []))

    def category_label(self, category: str) -> str:
        for item_id in self._cats.get(category, []):
            item = self._items.get(item_id)
            if item:
                return item.category_label
        return category

    def is_selectable(self, item_id: str) -> bool:
        item = self._items.get(item_id)
        return bool(item and item.selectable)

    def is_selected(self, item_id: str) -> bool:
        return item_id in self._selected

    def set_selected(self, item_id: str, value: bool) -> bool:
        if not self.is_selectable(item_id):
            return False
        if value:
            self._selected.add(item_id)
        else:
            self._selected.discard(item_id)
        return self.is_selected(item_id)

    def toggle(self, item_id: str) -> bool:
        return self.set_selected(item_id, not self.is_selected(item_id))

    def toggle_category(self, category: str) -> None:
        ids = [i for i in self.category_ids(category) if self.is_selectable(i)]
        target = self.category_state(category) != "all"
        for item_id in ids:
            self.set_selected(item_id, target)

    def category_state(self, category: str) -> str:
        ids = [i for i in self.category_ids(category) if self.is_selectable(i)]
        if not ids:
            return "none"
        chosen = sum(1 for i in ids if self.is_selected(i))
        if chosen == 0:
            return "none"
        if chosen == len(ids):
            return "all"
        return "partial"

    def clear(self) -> None:
        self._selected.clear()

    def selected_ids(self) -> List[str]:
        return [i for i in self._order if i in self._selected]

    def selected_items(self) -> List[JunkItem]:
        return [self._items[i] for i in self.selected_ids() if i in self._items]

    def selected_count(self) -> int:
        return len(self._selected)

    def selected_size(self) -> int:
        return sum(self._items[i].size for i in self._selected if i in self._items)

    def summary_text(self) -> str:
        return f"已勾选 {self.selected_count()} 项 / {human_size(self.selected_size())}"
