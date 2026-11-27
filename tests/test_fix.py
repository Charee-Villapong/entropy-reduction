"""fix unit -- SPEC §10.3 / §10.6 (C2, C3, C4, C7, C8).

解消は git 追跡対象のファイルに限り、基本形は負け側の文の削除
（4層ガードを満たす場合）。ガードを満たさなければ主張リテラル
だけの部分置換に落ちる。解消後は残存確認（負け側の主張の再検索）
を行う。テストは tmp の git リポジトリで実ファイルに対して行う。
"""

import subprocess

import pytest


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "test")
    return repo


def _commit_file(repo, relative, text):
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(repo, "add", relative)
    _git(repo, "commit", "-q", "-m", "fixture")
    return path


WINNER_TEXT = "企画は最大5件に絞って上長審査へ進める。"
LOSER_TEXT = "企画は最大3件に絞って上長審査へ進める。"


def _claim(form, value, unit, literal):
    return {"form": form, "value": value, "unit": unit, "literal": literal}


def _contradictions(related=None):
    return {
        "kind": "contradictions",
        "version": 1,
        "items": [
            {
                "id": "contra-1",
                "type": "cross_section",
                "sides": [
                    {
                        "target": "docs/b.md",
                        "section": "企画",
                        "line": 3,
                        "claim": _claim("value", 5, "件", "最大5件"),
                    },
                    {
                        "target": "docs/a.md",
                        "section": "企画",
                        "line": 3,
                        "claim": _claim("value", 3, "件", "最大3件"),
                    },
                ],
                "similarity": 0.9,
                "support": {"a": 1, "b": 1},
                "modified_days_ago": {"a": 1, "b": 30},
                "related": related or [],
            }
        ],
    }


def _resolutions(status="decided", winner="a", basis="conversation"):
    return {
        "kind": "resolutions",
        "version": 1,
        "items": [
            {
                "contradiction_id": "contra-1",
                "status": status,
                "winner": winner,
                "basis": basis,
                "reason": "テスト用の判定",
            }
        ],
    }


def _config(repo):
    return {"execute_root": str(repo)}


def _setup_repo(git_repo):
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n- {LOSER_TEXT}\n")
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")


def test_fix_deletes_loser_statement_and_verifies_no_residue(unit, git_repo):
    # Issue #2（C7）：解消の基本形は削除。負け側の行が消え、勝ち側
    # の文が複製されることはない（同じ指示を残すとエントロピーが
    # 上がるため）。
    fix = unit("fix")
    _setup_repo(git_repo)
    result = fix.process(
        {"resolutions": _resolutions(), "contradictions": _contradictions()},
        _config(git_repo),
    )
    assert result["kind"] == "fix_record"
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "delete"
    assert item["target"] == "docs/a.md"
    assert result["counts"] == {"total": 1, "fixed": 1}
    assert result["residual_check"]["performed"] is True
    assert result["residual_check"]["remaining"] == 0
    assert result["requires_preservation_refresh"] is True
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert LOSER_TEXT not in updated
    assert WINNER_TEXT not in updated
    assert "最大3件" not in updated
    winner = (git_repo / "docs/b.md").read_text(encoding="utf-8")
    assert WINNER_TEXT in winner


def test_fix_also_deletes_related_mentions(unit, git_repo):
    fix = unit("fix")
    _setup_repo(git_repo)
    _commit_file(git_repo, "docs/c.md", f"# 企画\n\n{LOSER_TEXT}\n")
    related = [{"target": "docs/c.md", "line": 3, "side": "b"}]
    result = fix.process(
        {
            "resolutions": _resolutions(),
            "contradictions": _contradictions(related=related),
        },
        _config(git_repo),
    )
    assert result["items"][0]["result"] == "fixed"
    assert result["items"][0]["method"] == "delete"
    updated = (git_repo / "docs/c.md").read_text(encoding="utf-8")
    assert LOSER_TEXT not in updated
    assert WINNER_TEXT not in updated
    assert "最大3件" not in updated


def test_escalated_contradiction_is_not_rewritten(unit, git_repo):
    fix = unit("fix")
    _setup_repo(git_repo)
    result = fix.process(
        {
            "resolutions": _resolutions(status="escalate", winner=None, basis=None),
            "contradictions": _contradictions(),
        },
        _config(git_repo),
    )
    assert result["items"][0]["result"] == "escalated"
    assert result["counts"]["fixed"] == 0
    assert result["requires_preservation_refresh"] is False
    unchanged = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert LOSER_TEXT in unchanged


def test_untracked_file_is_skipped_not_in_git(unit, git_repo):
    fix = unit("fix")
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    # a.md は実在するが git に追跡されていない。
    path = git_repo / "docs" / "a.md"
    path.write_text(f"# 企画\n\n- {LOSER_TEXT}\n", encoding="utf-8")
    result = fix.process(
        {"resolutions": _resolutions(), "contradictions": _contradictions()},
        _config(git_repo),
    )
    assert result["items"][0]["result"] == "skipped_not_in_git"
    assert LOSER_TEXT in path.read_text(encoding="utf-8")


def test_target_outside_root_rejects_everything(unit, git_repo):
    fix = unit("fix")
    _setup_repo(git_repo)
    contradictions = _contradictions()
    contradictions["items"][0]["sides"][1]["target"] = "../outside.md"
    with pytest.raises(ValueError):
        fix.process(
            {"resolutions": _resolutions(), "contradictions": contradictions},
            _config(git_repo),
        )


def test_stale_line_is_failed_and_not_rewritten(unit, git_repo):
    fix = unit("fix")
    _setup_repo(git_repo)
    # 検出後にファイルが変わり、記録された行に負け側リテラルが無い。
    _commit_file(git_repo, "docs/a.md", "# 企画\n\n- 別の文に差し替わった。\n")
    result = fix.process(
        {"resolutions": _resolutions(), "contradictions": _contradictions()},
        _config(git_repo),
    )
    assert result["items"][0]["result"] == "failed"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert "別の文に差し替わった" in updated


def test_output_validates_with_contracts(unit, git_repo):
    from entropy_reduction import contracts

    fix = unit("fix")
    _setup_repo(git_repo)
    result = fix.process(
        {"resolutions": _resolutions(), "contradictions": _contradictions()},
        _config(git_repo),
    )
    assert contracts.validate(result) is None


def test_invalid_inputs_raise_value_error(unit, git_repo):
    fix = unit("fix")
    _setup_repo(git_repo)
    with pytest.raises(ValueError):
        fix.process({"resolutions": _resolutions()}, _config(git_repo))
    with pytest.raises(ValueError):
        fix.process(
            {
                "resolutions": {"kind": "resolutions", "version": 1, "items": []},
                "contradictions": _contradictions(),
            },
            _config(git_repo),
        )


def test_residual_check_ignores_loser_literal_inside_winner_value(unit, git_repo):
    """負け側リテラルが勝ち側の値の部分文字列でも残存と数えない（§10.3）.

    負け「3件」／勝ち「13件」の相反を正しく直した場合、勝ち側の文の
    中に文字列として「3件」が含まれていても、主張として3件が残って
    いるわけではないので fixed のままになる。
    """
    fix = unit("fix")
    _commit_file(
        git_repo, "docs/a.md", "# 企画\n\n- 企画は最大3件に絞って上長審査へ進める。\n"
    )
    _commit_file(
        git_repo, "docs/b.md", "# 企画\n\n企画は最大13件に絞って上長審査へ進める。\n"
    )
    contradictions = _contradictions()
    sides = contradictions["items"][0]["sides"]
    sides[0]["claim"] = _claim("value", 13, "件", "13件")
    sides[1]["claim"] = _claim("value", 3, "件", "3件")
    result = fix.process(
        {"resolutions": _resolutions(), "contradictions": contradictions},
        _config(git_repo),
    )
    assert result["items"][0]["result"] == "fixed"
    assert result["residual_check"]["remaining"] == 0
    assert result["requires_preservation_refresh"] is True
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    # 負け側の行は削除され、勝ち側の文（最大13件）は b.md に残る。
    assert "最大3件" not in updated
    winner = (git_repo / "docs/b.md").read_text(encoding="utf-8")
    assert "最大13件" in winner


def test_cross_repository_contradiction_is_escalated_not_fixed(unit, tmp_path):
    """別リポジトリにまたがる相反は decided でも自動修正しない（§10.3）.

    リポジトリが違えば正当に異なるルール同士がありうるため、
    書き換えず escalated（本人行き）として記録する。
    """
    fix = unit("fix")
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    for repo in (repo_a, repo_b):
        repo.mkdir()
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "test@example.invalid")
        _git(repo, "config", "user.name", "test")
    _commit_file(repo_a, "docs/a.md", f"# 企画\n\n- {LOSER_TEXT}\n")
    _commit_file(repo_b, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")

    contradictions = _contradictions()
    sides = contradictions["items"][0]["sides"]
    sides[0]["target"] = "repo-b/docs/b.md"
    sides[1]["target"] = "repo-a/docs/a.md"
    config = {
        "execute_root": str(tmp_path),
        "execute_target_bases": {"repo-a": str(repo_a), "repo-b": str(repo_b)},
    }
    result = fix.process(
        {"resolutions": _resolutions(), "contradictions": contradictions},
        config,
    )
    assert result["items"][0]["result"] == "escalated"
    assert result["counts"]["fixed"] == 0
    assert result["requires_preservation_refresh"] is False
    unchanged = (repo_a / "docs/a.md").read_text(encoding="utf-8")
    assert LOSER_TEXT in unchanged


def test_residual_failure_is_scoped_to_the_item_with_residue(unit, git_repo):
    """残存がある相反だけが failed になり、他の fixed は維持される（§10.3）."""
    fix = unit("fix")
    _setup_repo(git_repo)
    # c.md には負け側の文が2か所ある。記録された行（3行目）は書き
    # 換わるが、related に載っていない5行目が残存確認で残る。
    _commit_file(
        git_repo,
        "docs/c.md",
        "# 会議\n\n定例会議は週2回開催する。\n\n定例会議は週2回開催する。\n",
    )
    _commit_file(git_repo, "docs/d.md", "# 会議\n\n定例会議は週1回開催する。\n")

    contradictions = _contradictions()
    contradictions["items"].append(
        {
            "id": "contra-2",
            "type": "cross_section",
            "sides": [
                {
                    "target": "docs/d.md",
                    "section": "会議",
                    "line": 3,
                    "claim": _claim("value", 1, "回", "週1回"),
                },
                {
                    "target": "docs/c.md",
                    "section": "会議",
                    "line": 3,
                    "claim": _claim("value", 2, "回", "週2回"),
                },
            ],
            "similarity": 0.9,
            "support": {"a": 1, "b": 1},
            "modified_days_ago": {"a": 1, "b": 30},
            "related": [],
        }
    )
    resolutions = _resolutions()
    resolutions["items"].append(
        {
            "contradiction_id": "contra-2",
            "status": "decided",
            "winner": "a",
            "basis": "conversation",
            "reason": "テスト用の判定",
        }
    )
    result = fix.process(
        {"resolutions": resolutions, "contradictions": contradictions},
        _config(git_repo),
    )
    by_id = {item["contradiction_id"]: item for item in result["items"]}
    assert by_id["contra-1"]["result"] == "fixed"
    assert by_id["contra-2"]["result"] == "failed"
    assert result["counts"] == {"total": 2, "fixed": 1}
    assert result["residual_check"]["remaining"] >= 1
    assert result["requires_preservation_refresh"] is True
