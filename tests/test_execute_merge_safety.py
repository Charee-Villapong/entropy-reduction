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
