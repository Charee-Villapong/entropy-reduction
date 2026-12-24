"""レビューで見つかった不具合の回帰テスト（git を使わない範囲）。"""

import pytest


def _side(target, value, literal):
    claim = {"form": "value", "value": value, "unit": "回", "literal": literal}
    return {"target": target, "section": "会議", "line": 3, "claim": claim}


def _contradictions():
    return {
        "kind": "contradictions",
        "version": 1,
        "items": [
            {
                "id": "contra-1",
                "type": "cross_section",
                "sides": [
                    _side("docs/win.md", 1, "週1回"),
                    _side("docs/lose.md", 2, "週2回"),
                ],
                "similarity": 0.9,
                "support": {"a": 1, "b": 1},
                "modified_days_ago": {"a": 1, "b": 30},
                "related": [],
            }
        ],
    }


@pytest.mark.parametrize("date", ["2026-9-1", "20260901", "2026-13-01", "昨日"])
@pytest.mark.parametrize("source", ["conversation_records", "runtime_facts"])
def test_resolve_rejects_non_iso_dates(unit, date, source):
    """ゼロ埋めの無い日付は、文字列比較で新旧を誤るため受け付けない。"""
    evidence = {
        "date": date,
        "claim": {"form": "value", "value": 1, "unit": "回"},
    }
    payload = {"contradictions": _contradictions(), source: [evidence]}
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        unit("resolve").process(payload, {})


def test_refresh_is_required_when_rewritten_item_fails_residual_check(
    unit, tmp_path, monkeypatch
):
    """残存確認で failed になっても、書き換えたなら再生成を求める（§10.3）。"""
    fix = unit("fix")
    monkeypatch.setattr(fix, "_is_git_tracked", lambda path: True)
    docs = tmp_path / "docs"
    docs.mkdir()
    line = "定例会議は週2回開催する。"
    (docs / "win.md").write_text(
        "# 会議\n\n定例会議は週1回開催する。\n", encoding="utf-8"
    )
    loser = docs / "lose.md"
    before = f"# 会議\n\n{line}\n\n{line}\n"
    loser.write_text(before, encoding="utf-8")
    resolutions = {
        "kind": "resolutions",
        "version": 1,
        "items": [
            {
                "contradiction_id": "contra-1",
                "status": "decided",
                "winner": "a",
                "basis": "conversation",
                "reason": "テスト用の判定",
            }
        ],
    }
    result = fix.process(
        {"resolutions": resolutions, "contradictions": _contradictions()},
        {"execute_root": str(tmp_path)},
    )
    assert loser.read_text(encoding="utf-8") != before
    assert result["items"][0]["result"] == "failed"
    assert result["counts"]["fixed"] == 0
    assert result["requires_preservation_refresh"] is True


def _dead_item(target):
    return {"target": target, "last_used_days_ago": 400}


def test_candidate_ids_do_not_move_to_another_file(
    unit, load_config, make_detect_payload
):
    """先頭の候補が減っても、残りの候補の ID は変わらない。"""
    detect = unit("detect")

    def ids(targets):
        items = [_dead_item(target) for target in targets]
        payload = make_detect_payload(items=items, inventory_candidates=[])
        result = detect.process(payload, load_config())
        return {item["target"]: item["id"] for item in result["items"]}

    first = ids(["docs/a.md", "docs/b.md"])
    second = ids(["docs/b.md", "docs/c.md"])
    assert first["docs/b.md"] == second["docs/b.md"]
    assert first["docs/a.md"] not in second.values()
