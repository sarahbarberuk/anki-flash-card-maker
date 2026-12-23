from __future__ import annotations

from pathlib import Path

from anki_flashcard_maker.ai.cache import AICache, cache_key


def test_round_trip_and_persistence(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "cache.sqlite"
    key = cache_key("example", 1, "m", {"lemma": "дом"})
    with AICache(path) as cache:
        assert cache.get(key) is None
        cache.put(key, "example", "m", {"ru": "Это мой дом.", "en": "This is my house."})
    with AICache(path) as cache:
        assert cache.get(key) == {"ru": "Это мой дом.", "en": "This is my house."}


def test_key_depends_on_task_version_model_and_item() -> None:
    base = cache_key("example", 1, "m", {"a": 1, "b": 2})
    assert base == cache_key("example", 1, "m", {"b": 2, "a": 1})  # key order does not matter
    assert base != cache_key("resolve", 1, "m", {"a": 1, "b": 2})
    assert base != cache_key("example", 2, "m", {"a": 1, "b": 2})
    assert base != cache_key("example", 1, "other", {"a": 1, "b": 2})
    assert base != cache_key("example", 1, "m", {"a": 1, "b": 3})


def test_readonly_never_creates_or_writes(tmp_path: Path) -> None:
    path = tmp_path / "none.sqlite"
    with AICache(path, readonly=True) as cache:
        assert cache.get("k") is None
        cache.put("k", "t", "m", {"x": 1})
    assert not path.exists()
    with AICache(path) as cache:
        cache.put("k", "t", "m", {"x": 1})
    with AICache(path, readonly=True) as cache:
        cache.put("k2", "t", "m", {"x": 2})
        assert cache.get("k") == {"x": 1}
        assert cache.get("k2") is None
