"""統合（merge）で内容を失わないことのテスト。"""

import subprocess

import pytest


@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def _add(repo, name, data):
    (repo / name).write_bytes(data)
    subprocess.run(["git", "-C", str(repo), "add", name], check=True)


def _payload(target, destination):
    row = {
        "task": "t",
        "status": "未着手",
        "reason": "",
        "check_method": "",
        "due_date": "2026-11-15",
        "link": "cand-1",
        "updated_at": "2026-11-08",
        "candidate_id": "cand-1",
        "target": target,
        "action": "merge",
        "user_decision": "merge",
        "migration_target": destination,
    }
    return {"kind": "ledger_rows", "version": 1, "rows": [row]}


@pytest.mark.parametrize("same", ["a.md", "./a.md", "x/../a.md"])
def test_merge_into_itself_is_refused_and_keeps_file(unit, repo, same):
    _add(repo, "a.md", b"# A\n")
    with pytest.raises(ValueError, match="同じ"):
        unit("execute").process(_payload("a.md", same), {"execute_root": str(repo)})
    assert (repo / "a.md").read_bytes() == b"# A\n"


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"last line", b"last line\n# A\n"),
        (b"last line\n", b"last line\n# A\n"),
        (b"", b"# A\n"),
    ],
)
def test_merge_starts_on_a_new_line(unit, repo, before, after):
    _add(repo, "a.md", b"# A\n")
    _add(repo, "b.md", before)
    result = unit("execute").process(
        _payload("a.md", "b.md"), {"execute_root": str(repo)}
    )
    assert result["items"][0]["result"] == "done"
    assert (repo / "b.md").read_bytes() == after
    assert not (repo / "a.md").exists()


@pytest.mark.parametrize("edited", ["a.md", "b.md"])
def test_merge_skips_files_with_unstaged_changes(unit, repo, edited):
    """git に登録していない編集は、消すと戻せないので触らない。"""
    _add(repo, "a.md", b"# A\n")
    _add(repo, "b.md", b"# B\n")
    (repo / edited).write_bytes(b"edited\n")
    before = {name: (repo / name).read_bytes() for name in ("a.md", "b.md")}
    result = unit("execute").process(
        _payload("a.md", "b.md"), {"execute_root": str(repo)}
    )
    assert result["items"][0]["result"] == "skipped_uncommitted"
    assert {name: (repo / name).read_bytes() for name in before} == before


def test_two_merges_into_one_destination_both_run(unit, repo):
    """自分の追記を「未登録の変更」と取り違えない。"""
    for name in ("a.md", "b.md", "c.md"):
        _add(repo, name, f"# {name}\n".encode())
    payload = _payload("a.md", "c.md")
    second = dict(payload["rows"][0], candidate_id="cand-2", link="cand-2")
    second["target"] = "b.md"
    payload["rows"].append(second)
    result = unit("execute").process(payload, {"execute_root": str(repo)})
    assert [item["result"] for item in result["items"]] == ["done", "done"]
    assert (repo / "c.md").read_bytes() == b"# c.md\n# a.md\n# b.md\n"
