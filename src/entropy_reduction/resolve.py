"""第2層：相反の方向判定（SPEC §10.2 / C2）.

入力は ``contradictions`` と方向の証拠（``conversation_records``／
``runtime_facts``）。証拠の収集は実行するエージェント（削減係）
が担い、本ユニットは証拠と主張の一致だけで機械的に判定する。

判定の優先順位（Issue #1 の要件2）：
①本人の過去の会話・発言（conversation）→ ②実行側の実態
（runtime）→ ③文書内の整合（consistency、支持数の多い側）→
④修正の新旧（recency、文書の新しい側）。どれでも決められない
場合だけ escalate とし、本人の判断に上げる。

出力（resolutions）は contracts で検証する。decided では winner
と basis が必須、escalate では両方 null（fail-closed）。
"""

from . import contracts
from .cli import run_cli


def _claim_key(claim):
    return (claim.get("form"), claim.get("value"), claim.get("unit"))


def _evidence_claim(entry, context):
    """証拠エントリの claim を検証して (form, value, unit) を返す。"""
    if not isinstance(entry, dict):
        raise ValueError(f"{context} は dict でなければなりません: {entry!r}")
    claim = entry.get("claim")
    if not isinstance(claim, dict):
        raise ValueError(f"{context} に claim がありません: {entry!r}")
    form = claim.get("form")
    if form not in contracts.CLAIM_FORMS:
        raise ValueError(f"{context}.claim.form が不正です: {form!r}")
    value = claim.get("value")
    unit = claim.get("unit")
    if form == "value":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"{context}.claim.value が不正です: {value!r}")
        if not isinstance(unit, str) or unit == "":
            raise ValueError(f"{context}.claim.unit が不正です: {unit!r}")
    else:
        if value is not None or unit is not None:
            raise ValueError(f"{context}.claim は no_limit の形が不正です: {claim!r}")
    return (form, value, unit)


def _conversation_winner(item, records):
    """本人の発言記録から勝ち側を決める。決められなければ None。"""
    side_keys = {
        "a": _claim_key(item["sides"][0]["claim"]),
        "b": _claim_key(item["sides"][1]["claim"]),
    }
    dated = []
    for index, record in enumerate(records):
        context = f"conversation_records[{index}]"
        date = record.get("date") if isinstance(record, dict) else None
        if not isinstance(date, str) or date == "":
            raise ValueError(f"{context} に date がありません: {record!r}")
        key = _evidence_claim(record, context)
        for side, side_key in side_keys.items():
            if key == side_key:
                dated.append((date, side))
    if not dated:
        return None
    latest = max(date for date, _ in dated)
    winners = {side for date, side in dated if date == latest}
    if len(winners) != 1:
        return None
    return winners.pop()


def _facts_winner(item, facts, context_name):
    """実行側の実態（claim の列）から勝ち側を決める。"""
    side_keys = {
        "a": _claim_key(item["sides"][0]["claim"]),
        "b": _claim_key(item["sides"][1]["claim"]),
    }
    winners = set()
    for index, fact in enumerate(facts):
        key = _evidence_claim(fact, f"{context_name}[{index}]")
        for side, side_key in side_keys.items():
            if key == side_key:
                winners.add(side)
    if len(winners) != 1:
        return None
    return winners.pop()


def _decide(item, conversation_records, runtime_facts):
    """優先順位に沿って (winner, basis) を返す。決まらなければ (None, None)。"""
    winner = _conversation_winner(item, conversation_records)
    if winner is not None:
        return winner, "conversation"
    winner = _facts_winner(item, runtime_facts, "runtime_facts")
    if winner is not None:
        return winner, "runtime"
    support = item["support"]
    if support["a"] != support["b"]:
        return ("a" if support["a"] > support["b"] else "b"), "consistency"
    ages = item["modified_days_ago"]
    age_a, age_b = ages["a"], ages["b"]
    if age_a is not None and age_b is not None and age_a != age_b:
        return ("a" if age_a < age_b else "b"), "recency"
    return None, None


_REASONS = {
    "conversation": "本人の過去の発言・決定の記録と一致する側を正とした",
    "runtime": "実行側の実態と一致する側を正とした",
    "consistency": "文書全体で支持の多い側（孤立していない側）を正とした",
    "recency": "修正の新しい側を正とした",
    None: "過去の発言・実行の実態・支持数・新旧のいずれでも決められなかった",
}


def process(payload, config):
    """contradictions と証拠から resolutions を組み立てる。"""
    if not isinstance(payload, dict):
        raise ValueError("入力は dict でなければなりません")
    contradictions = payload.get("contradictions")
    if contradictions is None:
        raise ValueError("入力に contradictions がありません")
    contracts.validate_contradictions(contradictions)

    conversation_records = payload.get("conversation_records") or []
    if not isinstance(conversation_records, list):
        raise ValueError("conversation_records はリストでなければなりません")
    runtime_facts = payload.get("runtime_facts") or []
    if not isinstance(runtime_facts, list):
        raise ValueError("runtime_facts はリストでなければなりません")

    items = []
    for item in contradictions["items"]:
        winner, basis = _decide(item, conversation_records, runtime_facts)
        if winner is None:
            items.append(
                {
                    "contradiction_id": item["id"],
                    "status": "escalate",
                    "winner": None,
                    "basis": None,
                    "reason": _REASONS[None],
                }
            )
        else:
            items.append(
                {
                    "contradiction_id": item["id"],
                    "status": "decided",
                    "winner": winner,
                    "basis": basis,
                    "reason": _REASONS[basis],
                }
            )

    result = {"kind": "resolutions", "version": 1, "items": items}
    contracts.validate_resolutions(result)
    return result


if __name__ == "__main__":
    raise SystemExit(run_cli(process))
