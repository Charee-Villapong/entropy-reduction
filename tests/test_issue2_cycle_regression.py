"""cycle 配線の回帰テスト -- SPEC §10.5 / C9（実装係の追加分）.

scan-contradictions が cycle_state_dir の
contradiction_suppressions.json を contradictions の
suppressed_pairs として受け渡すための読み取りヘルパーを押さえる。
受け入れテスト（test_issue2_acceptance.py）とは別に、配線層の
読み取り意味論だけを対象とする。
"""

import pytest


def _config(tmp_path):
    return {"cycle_state_dir": str(tmp_path)}


def test_missing_suppressions_file_means_no_suppression(unit, tmp_path):
    cycle = unit("cycle")
    assert cycle._load_contradiction_suppressions(_config(tmp_path)) is None


def test_suppressions_file_is_loaded_as_a_list(unit, tmp_path):
    cycle = unit("cycle")
    path = tmp_path / "contradiction_suppressions.json"
    path.write_text(
        '[{"a": {"form": "value", "value": 3, "unit": "件"},'
        ' "b": {"form": "value", "value": 5, "unit": "件"}}]',
        encoding="utf-8",
    )
    loaded = cycle._load_contradiction_suppressions(_config(tmp_path))
    assert isinstance(loaded, list)
    assert len(loaded) == 1


def test_broken_suppressions_file_raises(unit, tmp_path):
    cycle = unit("cycle")
    path = tmp_path / "contradiction_suppressions.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError):
        cycle._load_contradiction_suppressions(_config(tmp_path))


def test_non_list_suppressions_file_raises(unit, tmp_path):
    cycle = unit("cycle")
    path = tmp_path / "contradiction_suppressions.json"
    path.write_text('{"a": {}}', encoding="utf-8")
    with pytest.raises(ValueError):
        cycle._load_contradiction_suppressions(_config(tmp_path))
