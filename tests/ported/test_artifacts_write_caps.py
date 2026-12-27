"""The store caps what `write_one` and `create(page=...)` take, whoever calls them (the nix.artifacts v1 writes)."""
import pytest

from backend.adapters.git import store
from backend.domain.rules import MESSAGE_MAX


def test_write_one_refuses_a_file_over_the_cap(tmp_path):
    store.create(tmp_path, "caps", "Caps")
    with pytest.raises(ValueError, match="bytes"):
        store.write_one(tmp_path, "caps", "big.txt", "x" * (store.FILE_BYTES_MAX + 1), "Write big.txt")
    assert not (tmp_path / "caps" / "big.txt").exists()


def test_write_one_refuses_a_long_message(tmp_path):
    store.create(tmp_path, "caps", "Caps")
    with pytest.raises(ValueError, match="message"):
        store.write_one(tmp_path, "caps", "a.txt", "a", "m" * (MESSAGE_MAX + 1))


def test_write_one_at_the_caps_still_writes(tmp_path):
    store.create(tmp_path, "caps", "Caps")
    assert store.write_one(tmp_path, "caps", "a.txt", "x" * store.FILE_BYTES_MAX, "m" * MESSAGE_MAX)


def test_create_refuses_a_page_over_the_cap(tmp_path):
    with pytest.raises(ValueError, match="bytes"):
        store.create(tmp_path, "caps", "Caps", page="x" * (store.FILE_BYTES_MAX + 1))
    assert not (tmp_path / "caps").exists()
