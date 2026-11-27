"""相反フロー全体の受け入れテスト -- SPEC §10.6 (C1, C2, C3).

組織設計書に実在した相反（最大3件に絞る／案を絞らない）を題材に、
検出 → 本人の過去の発言による方向判定 → 書き換え → 残存確認までを
本人の判断なしに一連で通す。埋め込みは決定的フェイクに差し替える。
"""

import subprocess

import pytest

EMBEDDING_CONFIG = {
    "embedding_model": "cl-nagoya/ruri-v3-310m",
    "embedding_chunk_chars": 800,
    "embedding_pca_components": 64,
    "embedding_top_k": 3,
    "embedding_relative_margin": 0.03,
    "embedding_min_similarity": 0.5,
}

_TOPIC_GROUPS = (("絞", "審査", "企画"), ("予算", "円"), ("報告", "週"))


def _fake_embed(texts, model_name):
    import re

    vectors = []
    for text in texts:
        dims = [
            float(sum(text.count(keyword) for keyword in group))
            for group in _TOPIC_GROUPS
        ]
        digits = re.search(r"\d+(?:\.\d+)?", text)
        jitter = (float(digits.group()) % 7) * 0.05 if digits else 0.0
        vectors.append(dims + [jitter])
    return vectors


@pytest.fixture
def fake_embeddings(monkeypatch):
    import entropy_reduction.embeddings as embeddings

    monkeypatch.setattr(embeddings, "embed_texts", _fake_embed)
    monkeypatch.setattr(embeddings, "pca_reduce", lambda vectors, n: vectors)
    return embeddings


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


def test_full_flow_detect_resolve_fix_verify(unit, fake_embeddings, tmp_path):
    contradictions_unit = unit("contradictions")
    resolve_unit = unit("resolve")
    fix_unit = unit("fix")

    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "test")

    design_text = (
        "# 組織\n\n## 企画会議\n\n企画は最大3件に絞って上長審査へ進める。\n"
        "\n## 補足\n\n週次報告は週1回行う。\n"
    )
    rules_text = (
        "# 進め方\n\n企画考案と上長審査では、案を絞らない。\n"
        "\n## 補足\n\n予算は最大300円とする。\n"
    )
    for relative, text in (
        ("docs/design.md", design_text),
        ("docs/rules.md", rules_text),
    ):
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        _git(repo, "add", relative)
    _git(repo, "commit", "-q", "-m", "fixture")

    # 1. 検出（C1）
    documents = [
        {"target": "docs/design.md", "text": design_text},
        {"target": "docs/rules.md", "text": rules_text},
    ]
    detected = contradictions_unit.process(
        {"documents": documents}, dict(EMBEDDING_CONFIG)
    )
    assert len(detected["items"]) == 1

    # 2. 方向判定（C2）：本人の過去の発言「案を絞らない」が最優先の根拠。
    resolutions = resolve_unit.process(
        {
            "contradictions": detected,
            "conversation_records": [
                {
                    "date": "2026-11-23",
                    "claim": {"form": "no_limit", "value": None, "unit": None},
                }
            ],
        },
        {},
    )
    item = resolutions["items"][0]
    assert item["status"] == "decided"
    assert item["basis"] == "conversation"
    winner_side = detected["items"][0]["sides"][0 if item["winner"] == "a" else 1]
    assert winner_side["claim"]["form"] == "no_limit"

    # 3. 書き換え＋残存確認（C2, C3）
    config = dict(EMBEDDING_CONFIG)
    config["execute_root"] = str(repo)
    record = fix_unit.process(
        {"resolutions": resolutions, "contradictions": detected}, config
    )
    assert record["items"][0]["result"] == "fixed"
    assert record["residual_check"]["remaining"] == 0

    updated_design = (repo / "docs/design.md").read_text(encoding="utf-8")
    assert "最大3件" not in updated_design
    # Issue #2（C7）：解消の基本形は削除であり、勝ち側の文が複製
    # されることはない。正しいルールは rules.md 側に残る。
    assert "案を絞らない" not in updated_design
    assert record["items"][0]["method"] == "delete"
    rules_now = (repo / "docs/rules.md").read_text(encoding="utf-8")
    assert "案を絞らない" in rules_now

    # 4. 再検出で相反が消えている（C3）
    updated_documents = [
        {"target": "docs/design.md", "text": updated_design},
        {"target": "docs/rules.md", "text": rules_text},
    ]
    redetected = contradictions_unit.process(
        {"documents": updated_documents}, dict(EMBEDDING_CONFIG)
    )
    assert redetected["items"] == []
