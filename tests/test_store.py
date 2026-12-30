from pathlib import Path

import pytest

from kilter_board import KilterError, store


def test_data_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("KILTER_DATA", str(tmp_path / "x"))
    assert store.data_dir() == (tmp_path / "x").resolve()
    monkeypatch.delenv("KILTER_DATA")
    assert store.data_dir().name == "data" and (store.data_dir().parent / "pyproject.toml").exists()


def test_a_worktree_uses_the_main_copys_data(tmp_path):
    main, tree = tmp_path / "main", tmp_path / "tree"
    (main / ".git" / "worktrees" / "tree").mkdir(parents=True)
    (main / "pyproject.toml").touch()
    tree.mkdir()
    (tree / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'tree'}\n")
    assert store._main_checkout(tree) == main.resolve()
    assert store._main_checkout(main) == main


def test_settings(data):
    store.save_settings(a=1, b=2)
    store.save_settings(a=None, c=3)
    assert store.settings() == {"b": 2, "c": 3}
    (data / "settings.json").write_text("{")
    with pytest.raises(KilterError, match="not valid JSON"):
        store.settings()
    (data / "settings.json").write_text("[]")
    with pytest.raises(KilterError, match="does not hold what"):
        store.settings()


def test_unwritable(monkeypatch, tmp_path):
    (tmp_path / "file").touch()
    monkeypatch.setenv("KILTER_DATA", str(tmp_path / "file" / "data"))
    with pytest.raises(KilterError, match="KILTER_DATA"):
        store.save_settings(a=1)


def test_nothing_personal_can_be_committed():
    ignored = (Path(__file__).parents[1] / ".gitignore").read_text().splitlines()
    assert {"/data/", "*.db", "*.sqlite3"} <= set(ignored)
