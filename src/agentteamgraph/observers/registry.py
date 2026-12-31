"""Registry aggregating read-only session observers into a unified live monitor snapshot."""

from __future__ import annotations

from collections import deque
from typing import Any

from agentteamgraph.observers.base import (
    BaseSessionObserver,
    ObservedSessionDetail,
    ObservedSessionStatus,
    ObservedSessionSummary,
)
from agentteamgraph.observers.utils import filter_active_hierarchy


def _subtree_sort_key(root: ObservedSessionSummary) -> tuple[bool, float]:
    """Order roots with active members first, then by freshest activity anywhere in the subtree."""
    has_active = root.status == ObservedSessionStatus.ACTIVE
    min_sec = root.seconds_since_activity
    queue: deque[ObservedSessionSummary] = deque(root.children)
    seen: set[str] = {root.session_id}
    while queue:
        cur = queue.popleft()
        if cur.session_id in seen:
            continue
        seen.add(cur.session_id)
        if cur.status == ObservedSessionStatus.ACTIVE:
            has_active = True
        if cur.seconds_since_activity < min_sec:
            min_sec = cur.seconds_since_activity
        queue.extend(cur.children)
    return (not has_active, min_sec)


class ObserverRegistry:
    """Aggregates one or more `BaseSessionObserver` strategies into tree + summary snapshots."""

    def __init__(self, observers: list[BaseSessionObserver] | None = None) -> None:
        self._observers: dict[str, BaseSessionObserver] = {}
        for obs in observers or ():
            self.register(obs)

    def register(self, observer: BaseSessionObserver) -> None:
        self._observers[observer.source_id] = observer

    def list_sources(self) -> list[dict[str, Any]]:
        return [obs.source_status().model_dump(mode="json") for obs in self._observers.values()]

    def snapshot(
        self,
        *,
        limit: int = 30,
        active_only: bool = False,
        source: str | None = None,
    ) -> dict[str, Any]:
        flat: list[ObservedSessionSummary] = []
        source_filter = source.strip().lower() if source and source.strip() else None
        for sid, obs in self._observers.items():
            if source_filter and sid != source_filter:
                continue
            flat.extend(obs.list_sessions(limit=limit, active_only=active_only))

        # Deduplicate by session_id keeping the most recently active entry.
        flat.sort(key=lambda s: s.seconds_since_activity)
        deduped: list[ObservedSessionSummary] = []
        seen_ids: set[str] = set()
        for item in flat:
            if item.session_id in seen_ids:
                continue
            seen_ids.add(item.session_id)
            deduped.append(item)

        if active_only:
            deduped = filter_active_hierarchy(deduped)

        by_id: dict[str, ObservedSessionSummary] = {
            item.session_id: item.model_copy(update={"children": []}) for item in deduped
        }

        attached_parent: dict[str, str] = {}

        def _creates_cycle(child_id: str, parent_id: str) -> bool:
            if child_id == parent_id:
                return True
            visited: set[str] = {child_id}
            cur: str | None = parent_id
            while cur is not None:
                if cur in visited:
                    return True
                visited.add(cur)
                cur = attached_parent.get(cur)
            return False

        roots: list[ObservedSessionSummary] = []
        for item in deduped:
            node = by_id[item.session_id]
            parent_id = item.parent_session_id
            if parent_id and parent_id in by_id and not _creates_cycle(item.session_id, parent_id):
                by_id[parent_id].children.append(node)
                attached_parent[item.session_id] = parent_id
            elif item.is_subagent and item.status != ObservedSessionStatus.ACTIVE:
                # Hide detached historical subagents whose parent fell out of the recent window.
                continue
            else:
                roots.append(node)

        for node in by_id.values():
            node.children.sort(key=lambda c: c.seconds_since_activity)
        roots.sort(key=_subtree_sort_key)

        active_count = sum(1 for s in deduped if s.status == ObservedSessionStatus.ACTIVE)
        subagent_count = sum(1 for s in deduped if s.is_subagent)
        error_count = sum(1 for s in deduped if s.status == ObservedSessionStatus.ERROR)

        return {
            "total_sessions": len(deduped),
            "root_count": len(roots),
            "active_count": active_count,
            "subagent_count": subagent_count,
            "error_count": error_count,
            "sources": self.list_sources(),
            "sessions": [node.model_dump(mode="json") for node in roots],
            "flat_sessions": [s.model_dump(mode="json") for s in deduped],
        }

    def get_session(
        self,
        session_id: str,
        *,
        events_limit: int = 80,
    ) -> ObservedSessionDetail | None:
        for obs in self._observers.values():
            detail = obs.get_session(session_id, events_limit=events_limit)
            if detail is not None:
                return detail
        return None


__all__ = ["ObserverRegistry"]
