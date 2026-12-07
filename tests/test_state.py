"""Tests for per-conversation locked state store and stale-state GC."""

from __future__ import annotations

import json
import os
import threading
import time

from claude_compat.state import ConversationState, StateStore


def test_concurrent_state_updates_preserve_all_pending_paths(tmp_path):
    store = StateStore(tmp_path / "state")
    conv_id = "conv-concurrent-1"
    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def worker(idx: int) -> None:
        try:
            barrier.wait(timeout=5)
            path = f"/repo/api/file_{idx}.go"

            def mutator(state: ConversationState) -> None:
                state.pending_paths.append(path)

            store.update(conv_id, mutator)
        except BaseException as exc:  # pragma: no cover - surfaced in assertion below
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)

    assert not errors

    final_paths = store.update(conv_id, lambda s: list(s.pending_paths))
    assert sorted(final_paths) == [f"/repo/api/file_{i}.go" for i in range(8)]

    json_files = list((tmp_path / "state").glob("*.json"))
    assert len(json_files) == 1
    parsed = json.loads(json_files[0].read_text(encoding="utf-8"))
    assert sorted(parsed["pending_paths"]) == [f"/repo/api/file_{i}.go" for i in range(8)]
    assert parsed["updated_at"] > 0


def test_gc_stale_removes_old_state_files_and_keeps_fresh(tmp_path):
    state_dir = tmp_path / "state"
    store = StateStore(state_dir)

    store.update("old-conv", lambda s: s.loaded.append("/repo/old.md"))
    store.update("fresh-conv", lambda s: s.loaded.append("/repo/fresh.md"))

    old_json, old_lock = store._paths_for("old-conv")
    fresh_json, fresh_lock = store._paths_for("fresh-conv")
    assert old_json.is_file() and old_lock.is_file()
    assert fresh_json.is_file() and fresh_lock.is_file()

    eight_days_ago = time.time() - (8 * 86400)
    os.utime(old_json, (eight_days_ago, eight_days_ago))
    os.utime(old_lock, (eight_days_ago, eight_days_ago))

    removed = store.gc_stale(max_age_seconds=7 * 86400)
    assert removed == 1
    assert not old_json.exists()
    assert not old_lock.exists()
    assert fresh_json.is_file()


def test_corrupt_json_and_unsafe_conversation_ids_recover_cleanly(tmp_path):
    state_dir = tmp_path / "state"
    store = StateStore(state_dir)

    for tricky_id in ("", "../../etc/passwd", "a/b/c:d?e"):
        json_path, _ = store._paths_for(tricky_id)
        assert json_path.parent == state_dir
        state_dir.mkdir(parents=True, exist_ok=True)
        json_path.write_text("{not valid json", encoding="utf-8")

        loaded = store.update(tricky_id, lambda s: (s.loaded.append("ok.md"), list(s.loaded))[1])
        assert loaded == ["ok.md"]

    tmp_leftovers = [p for p in state_dir.iterdir() if p.suffix == ".tmp"]
    assert tmp_leftovers == []
