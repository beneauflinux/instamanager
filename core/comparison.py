"""Vergleich der Follower- und Following-Listen (reine Funktionen, leicht testbar)."""
from __future__ import annotations

from typing import Iterable

from core.models import ComparisonResult
from core.utils import normalize_username


def _normalized_set(usernames: Iterable[str]) -> set[str]:
    result = set()
    for raw in usernames:
        name = normalize_username(raw)
        if name:
            result.add(name)
    return result


def compare(followers: Iterable[str], following: Iterable[str]) -> ComparisonResult:
    """Bildet die drei Kategorien (Groß-/Kleinschreibung wird ignoriert)."""
    follower_set = _normalized_set(followers)
    following_set = _normalized_set(following)
    return ComparisonResult(
        mutual=sorted(follower_set & following_set),
        not_following_back=sorted(following_set - follower_set),
        fans=sorted(follower_set - following_set),
    )


def split_by_whitelist(usernames: Iterable[str], whitelist: Iterable[str]) -> tuple[list[str], list[str]]:
    """Trennt Benutzernamen in (nicht geschützt, geschützt)."""
    protected_set = _normalized_set(whitelist)
    allowed: list[str] = []
    protected: list[str] = []
    for raw in usernames:
        name = normalize_username(raw)
        if not name:
            continue
        (protected if name in protected_set else allowed).append(name)
    return allowed, protected
