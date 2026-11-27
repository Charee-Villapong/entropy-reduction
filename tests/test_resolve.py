"""resolve unit -- SPEC §10.2 / §10.6 (C2, C4).

方向判定の優先順位：①本人の過去の会話（conversation）→
②実行側の実態（runtime）→ ③文書内の整合（consistency）→
④修正の新旧（recency）。どれでも決められなければ escalate。
"""

import pytest


def _claim(form, value, unit):
    return {"form": form, "value": value, "unit": unit, "literal": "x"}


def _contradictions(support_a=1, support_b=1, modified_a=None, modified_b=None):
    return {
        "kind": "contradictions",
        "version": 1,
        "items": [
            {
                "id": "contra-1",
                "type": "cross_section",
                "sides": [
                    {
                        "target": "docs/a.md",
                        "section": "企画",
                        "line": 3,
                        "claim": _claim("value", 3, "件"),
                    },
                    {
                        "target": "docs/b.md",
                        "section": "企画",
                        "line": 3,
                        "claim": _claim("value", 5, "件"),
                    },
                ],
                "similarity": 0.9,
                "support": {"a": support_a, "b": support_b},
                "related": [],
                "modified_days_ago": {"a": modified_a, "b": modified_b},
            }
        ],
    }


def _payload(contradictions, **extra):
    payload = {"contradictions": contradictions}
    payload.update(extra)
    return payload


def _only_item(result):
    assert result["kind"] == "resolutions"
    assert result["version"] == 1
    assert len(result["items"]) == 1
    return result["items"][0]


def test_conversation_record_decides_first(unit):
    resolve = unit("resolve")
    payload = _payload(
        _contradictions(support_a=1, support_b=3),
        conversation_records=[
            {"date": "2026-11-20", "claim": {"form": "value", "value": 3, "unit": "件"}}
        ],
    )
    item = _only_item(resolve.process(payload, {}))
    # 支持数では b が勝つが、本人の発言が最優先で a が正。
    assert item["status"] == "decided"
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_latest_conversation_record_wins(unit):
    resolve = unit("resolve")
    payload = _payload(
        _contradictions(),
        conversation_records=[
            {
                "date": "2026-11-01",
                "claim": {"form": "value", "value": 5, "unit": "件"},
            },
            {
                "date": "2026-11-20",
                "claim": {"form": "value", "value": 3, "unit": "件"},
            },
        ],
    )
    item = _only_item(resolve.process(payload, {}))
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_runtime_fact_decides_when_no_conversation(unit):
    resolve = unit("resolve")
    payload = _payload(
        _contradictions(support_a=3, support_b=1),
        runtime_facts=[{"claim": {"form": "value", "value": 5, "unit": "件"}}],
    )
    item = _only_item(resolve.process(payload, {}))
    assert item["winner"] == "b"
    assert item["basis"] == "runtime"


def test_consistency_decides_by_support(unit):
    resolve = unit("resolve")
    payload = _payload(_contradictions(support_a=1, support_b=3))
    item = _only_item(resolve.process(payload, {}))
    assert item["status"] == "decided"
    assert item["winner"] == "b"
    assert item["basis"] == "consistency"


def test_recency_decides_when_support_ties(unit):
    resolve = unit("resolve")
    payload = _payload(
        _contradictions(support_a=2, support_b=2, modified_a=30, modified_b=2)
    )
    item = _only_item(resolve.process(payload, {}))
    assert item["winner"] == "b"
    assert item["basis"] == "recency"


def test_escalate_when_nothing_decides(unit):
    resolve = unit("resolve")
    payload = _payload(_contradictions(support_a=1, support_b=1))
    item = _only_item(resolve.process(payload, {}))
    assert item["status"] == "escalate"
    assert item["winner"] is None
    assert item["basis"] is None


def test_escalate_when_same_day_records_support_both_sides(unit):
    resolve = unit("resolve")
    payload = _payload(
        _contradictions(support_a=1, support_b=1),
        conversation_records=[
            {
                "date": "2026-11-20",
                "claim": {"form": "value", "value": 3, "unit": "件"},
            },
            {
                "date": "2026-11-20",
                "claim": {"form": "value", "value": 5, "unit": "件"},
            },
        ],
    )
    item = _only_item(resolve.process(payload, {}))
    assert item["status"] == "escalate"


def test_unrelated_conversation_record_is_ignored(unit):
    resolve = unit("resolve")
    payload = _payload(
        _contradictions(support_a=1, support_b=2),
        conversation_records=[
            {"date": "2026-11-20", "claim": {"form": "value", "value": 9, "unit": "件"}}
        ],
    )
    item = _only_item(resolve.process(payload, {}))
    # 一致しない記録は根拠にならず、整合性（支持数）で決まる。
    assert item["winner"] == "b"
    assert item["basis"] == "consistency"


def test_output_validates_with_contracts(unit):
    from entropy_reduction import contracts

    resolve = unit("resolve")
    result = resolve.process(_payload(_contradictions()), {})
    assert contracts.validate(result) is None


def test_invalid_inputs_raise_value_error(unit):
    resolve = unit("resolve")
    with pytest.raises(ValueError):
        resolve.process(
            {"contradictions": {"kind": "candidates", "version": 1, "items": []}}, {}
        )
    with pytest.raises(ValueError):
        resolve.process("not-a-dict", {})
    with pytest.raises(ValueError):
        resolve.process(
            _payload(
                _contradictions(),
                conversation_records=[
                    {"claim": {"form": "value", "value": 3, "unit": "件"}}
                ],
            ),
            {},
        )
