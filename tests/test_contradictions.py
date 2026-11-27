"""contradictions unit -- SPEC §10.1 / §10.6 (C1, C4).

検出段（第1層）は判断を入れない。埋め込みは話題キーワードの
カウントで作る決定的なフェイクに差し替えて検証する（実モデルは
使わない）。同じ話題の文は高い類似度に、違う話題の文はほぼ0に
なる。相対マージン方式（既存 select_pairs）のため、各文書には
話題の違うフィラー文を入れて平均類似度を薄めている。
"""

import copy
import re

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

FILLER_REPORT = "週次報告は週1回行う。"
FILLER_BUDGET = "予算は最大300円とする。"


def _fake_embed(texts, model_name):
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
    # フェイクのベクトルは低次元で圧縮不要のため、pca_reduce は
    # 恒等写像に差し替える（pca_reduce 自体は test_embeddings が
    # numpy のある環境で検証する。既存テストと同じ切り分け）。
    monkeypatch.setattr(embeddings, "pca_reduce", lambda vectors, n: vectors)
    return embeddings


def _doc(target, text, **extra):
    document = {"target": target, "text": text}
    document.update(extra)
    return document


def _payload(documents):
    return {"documents": documents}


def _rule_doc(target, statement, filler=FILLER_REPORT, **extra):
    text = f"# 企画\n\n{statement}\n\n## 補足\n\n{filler}\n"
    return _doc(target, text, **extra)


RULE_3 = "企画は最大3件に絞って上長審査へ進める。"
RULE_5 = "企画は最大5件に絞って上長審査へ進める。"
RULE_NO_LIMIT = "企画考案と上長審査では、案を絞らない。"


def test_detects_within_section_contradiction(unit, fake_embeddings):
    contradictions = unit("contradictions")
    text = (
        "# 企画会議\n"
        "\n"
        "## 進め方\n"
        "\n"
        f"{RULE_3}\n"
        f"{RULE_5}\n"
        "\n"
        "## 補足\n"
        "\n"
        f"{FILLER_REPORT}\n"
        f"{FILLER_BUDGET}\n"
    )
    result = contradictions.process(
        _payload([_doc("docs/design.md", text)]), dict(EMBEDDING_CONFIG)
    )
    assert result["kind"] == "contradictions"
    assert result["version"] == 1
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["type"] == "within_section"
    sides = item["sides"]
    assert len(sides) == 2
    values = sorted(side["claim"]["value"] for side in sides)
    assert values == [3, 5]
    assert all(side["claim"]["unit"] == "件" for side in sides)
    assert all(side["target"] == "docs/design.md" for side in sides)
    assert all(side["section"] == "企画会議 > 進め方" for side in sides)


def test_detects_cross_section_contradiction_in_one_document(unit, fake_embeddings):
    contradictions = unit("contradictions")
    text = (
        "# 企画会議\n"
        "\n"
        "## 進め方\n"
        "\n"
        f"{RULE_3}\n"
        "\n"
        "## 例外\n"
        "\n"
        f"{RULE_5}\n"
        "\n"
        "## 補足\n"
        "\n"
        f"{FILLER_REPORT}\n"
        f"{FILLER_BUDGET}\n"
    )
    result = contradictions.process(
        _payload([_doc("docs/design.md", text)]), dict(EMBEDDING_CONFIG)
    )
    assert len(result["items"]) == 1
    assert result["items"][0]["type"] == "cross_section"


def test_detects_cross_file_contradiction(unit, fake_embeddings):
    contradictions = unit("contradictions")
    doc_a = _rule_doc("docs/a.md", RULE_3)
    doc_b = _rule_doc("docs/b.md", RULE_5, filler=FILLER_BUDGET)
    result = contradictions.process(_payload([doc_a, doc_b]), dict(EMBEDDING_CONFIG))
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["type"] == "cross_section"
    targets = sorted(side["target"] for side in item["sides"])
    assert targets == ["docs/a.md", "docs/b.md"]


def test_detects_limit_vs_no_limit_like_the_real_case(unit, fake_embeddings):
    # 組織設計書 §2.1 に実在した相反（最大3件に絞る／案を絞らない）。
    contradictions = unit("contradictions")
    doc_a = _rule_doc("docs/design.md", RULE_3)
    doc_b = _rule_doc("docs/rules.md", RULE_NO_LIMIT, filler=FILLER_BUDGET)
    result = contradictions.process(_payload([doc_a, doc_b]), dict(EMBEDDING_CONFIG))
    assert len(result["items"]) == 1
    forms = sorted(side["claim"]["form"] for side in result["items"][0]["sides"])
    assert forms == ["no_limit", "value"]


def test_no_contradiction_when_values_agree(unit, fake_embeddings):
    contradictions = unit("contradictions")
    doc_a = _rule_doc("docs/a.md", RULE_3)
    doc_b = _rule_doc("docs/b.md", RULE_3, filler=FILLER_BUDGET)
    result = contradictions.process(_payload([doc_a, doc_b]), dict(EMBEDDING_CONFIG))
    assert result["items"] == []


def test_no_contradiction_across_unrelated_topics(unit, fake_embeddings):
    contradictions = unit("contradictions")
    doc_a = _doc("docs/a.md", f"# 予算\n\n{FILLER_BUDGET}\n")
    doc_b = _rule_doc("docs/b.md", RULE_5)
    result = contradictions.process(_payload([doc_a, doc_b]), dict(EMBEDDING_CONFIG))
    assert result["items"] == []


def test_leftover_classification_by_support_and_age(unit, fake_embeddings):
    # 新しい値（5件）が2文書にあり、古い値（3件）が古い文書にだけ残る。
    contradictions = unit("contradictions")
    doc_new1 = _rule_doc("docs/new1.md", RULE_5, modified_days_ago=1)
    doc_new2 = _rule_doc(
        "docs/new2.md", RULE_5, filler=FILLER_BUDGET, modified_days_ago=2
    )
    doc_old = _rule_doc("docs/old.md", RULE_3, modified_days_ago=40)
    result = contradictions.process(
        _payload([doc_new1, doc_new2, doc_old]), dict(EMBEDDING_CONFIG)
    )
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["type"] == "leftover"
    support = item["support"]
    assert sorted(support.values()) == [1, 2]


def test_leftover_classification_by_removed_literal_history(unit, fake_embeddings):
    contradictions = unit("contradictions")
    doc_old = _rule_doc("docs/old.md", RULE_3)
    doc_new = _rule_doc(
        "docs/new.md",
        RULE_5,
        filler=FILLER_BUDGET,
        removed_literals=["最大3件"],
    )
    result = contradictions.process(
        _payload([doc_old, doc_new]), dict(EMBEDDING_CONFIG)
    )
    assert len(result["items"]) == 1
    assert result["items"][0]["type"] == "leftover"


def test_output_shape_d4_and_no_verdict(unit, fake_embeddings):
    from entropy_reduction import contracts

    contradictions = unit("contradictions")
    doc_a = _rule_doc("docs/a.md", RULE_3)
    doc_b = _rule_doc("docs/b.md", RULE_5, filler=FILLER_BUDGET)
    result = contradictions.process(_payload([doc_a, doc_b]), dict(EMBEDDING_CONFIG))
    assert contracts.validate(result) is None
    for item in result["items"]:
        assert "winner" not in item
        assert "verdict" not in item
        assert set(item.keys()) == {
            "id",
            "type",
            "sides",
            "similarity",
            "support",
            "modified_days_ago",
            "related",
        }
        for side in item["sides"]:
            assert set(side.keys()) == {"target", "section", "line", "claim"}
            assert set(side["claim"].keys()) == {
                "form",
                "value",
                "unit",
                "literal",
                "per",
            }


def test_deterministic_output(unit, fake_embeddings):
    contradictions = unit("contradictions")
    payload = _payload(
        [
            _rule_doc("docs/a.md", RULE_3),
            _rule_doc("docs/b.md", RULE_5, filler=FILLER_BUDGET),
        ]
    )
    first = contradictions.process(copy.deepcopy(payload), dict(EMBEDDING_CONFIG))
    second = contradictions.process(copy.deepcopy(payload), dict(EMBEDDING_CONFIG))
    assert first == second
    assert first["items"][0]["id"] == "contra-1"


def test_empty_documents_produce_no_items(unit, fake_embeddings):
    contradictions = unit("contradictions")
    result = contradictions.process(_payload([]), dict(EMBEDDING_CONFIG))
    assert result["items"] == []


def test_invalid_inputs_raise_value_error(unit, fake_embeddings):
    contradictions = unit("contradictions")
    with pytest.raises(ValueError):
        contradictions.process({"documents": "not-a-list"}, dict(EMBEDDING_CONFIG))
    with pytest.raises(ValueError):
        contradictions.process(
            _payload([{"target": "docs/a.md"}]), dict(EMBEDDING_CONFIG)
        )
    with pytest.raises(ValueError):
        contradictions.process("not-a-dict", dict(EMBEDDING_CONFIG))


def test_embedding_config_keys_are_required(unit, fake_embeddings):
    contradictions = unit("contradictions")
    payload = _payload(
        [
            _rule_doc("docs/a.md", RULE_3),
            _rule_doc("docs/b.md", RULE_5, filler=FILLER_BUDGET),
        ]
    )
    with pytest.raises(ValueError):
        contradictions.process(payload, {"embedding_model": "cl-nagoya/ruri-v3-310m"})
