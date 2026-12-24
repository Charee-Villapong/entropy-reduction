"""第2層：相反の方向判定（SPEC §10.2 / C2 / C6）.

入力は ``contradictions`` と方向の証拠（``conversation_records``／
``runtime_facts``）。証拠の収集は実行するエージェント（削減係）
が担い、本ユニットは証拠と主張の一致だけで機械的に判定する。
主張の一致は §10.1 の主張キー（単位換算・分母の正規化込み）で
判定する。

判定の優先順位（Issue #2 で改訂）：
①時間軸つきの実態優先（日付つきの実態の最新日付が発言の最新
日付より新しく、その日付の実態だけで一意に決まる場合）→
②本人の過去の会話・発言（conversation）→ ③実行側の実態
（runtime）。支持数の多数決は使わず、新旧だけで決まるケースも
自動修正の根拠にせず escalate とし、本人の判断に上げる。

出力（resolutions）は contracts で検証する。decided では winner
と basis が必須、escalate では両方 null（fail-closed）。
"""

import datetime

from . import contracts
from . import contradictions as contradictions_unit
from .cli import run_cli


def _validate_date(value, context):
    """日付が YYYY-MM-DD 形式であることを検証する。

    新旧を文字列の大小で比べるため、ゼロ埋めの無い日付は受け付けない。
    """
    try:
        valid = datetime.date.fromisoformat(value).isoformat() == value
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{context}.date は YYYY-MM-DD 形式ではありません: {value!r}")


def _evidence_claim_key(entry, context):
    """証拠エントリの claim を検証して主張キーを返す。"""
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
    per = claim.get("per")
    if per is not None:
        if form != "value" or not isinstance(per, dict):
            raise ValueError(f"{context}.claim.per が不正です: {claim!r}")
        per_value = per.get("value")
        if not isinstance(per_value, (int, float)) or isinstance(per_value, bool):
            raise ValueError(f"{context}.claim.per.value が不正です: {per_value!r}")
        per_unit = per.get("unit")
        if per_unit not in contradictions_unit.TIME_UNIT_SECONDS:
            raise ValueError(f"{context}.claim.per.unit が不正です: {per_unit!r}")
    return contradictions_unit.claim_key(claim)


def _side_keys(item):
    return {
        "a": contradictions_unit.claim_key(item["sides"][0]["claim"]),
        "b": contradictions_unit.claim_key(item["sides"][1]["claim"]),
    }


def _parse_records(item, records):
    """発言記録を検証し、片側を支持する (date, side) の列にする。"""
    side_keys = _side_keys(item)
    dated = []
    for index, record in enumerate(records):
        context = f"conversation_records[{index}]"
        date = record.get("date") if isinstance(record, dict) else None
        if not isinstance(date, str) or date == "":
            raise ValueError(f"{context} に date がありません: {record!r}")
        _validate_date(date, context)
        key = _evidence_claim_key(record, context)
        for side, side_key in side_keys.items():
            if key == side_key:
                dated.append((date, side))
    return dated


def _parse_facts(item, facts):
    """実態を検証し、片側を支持する (date または None, side) の列にする。"""
    side_keys = _side_keys(item)
    parsed = []
    for index, fact in enumerate(facts):
        context = f"runtime_facts[{index}]"
        key = _evidence_claim_key(fact, context)
        date = fact.get("date")
        if date is not None and (not isinstance(date, str) or date == ""):
            raise ValueError(f"{context}.date が不正です: {date!r}")
        if date is not None:
            _validate_date(date, context)
        for side, side_key in side_keys.items():
            if key == side_key:
                parsed.append((date, side))
    return parsed


def _decide(item, conversation_records, runtime_facts):
    """優先順位に沿って (winner, basis) を返す。決まらなければ (None, None)。"""
    dated_records = _parse_records(item, conversation_records)
    parsed_facts = _parse_facts(item, runtime_facts)

    # ① 時間軸つきの実態優先：発言より後に実態が変わった形跡が
    # あれば、古い発言で実態を否定しない。
    dated_facts = [(date, side) for date, side in parsed_facts if date is not None]
    if dated_facts:
        latest_fact_date = max(date for date, _ in dated_facts)
        latest_record_date = max((date for date, _ in dated_records), default=None)
        if latest_record_date is None or latest_fact_date > latest_record_date:
            winners = {side for date, side in dated_facts if date == latest_fact_date}
            if len(winners) == 1:
                return winners.pop(), "runtime"

    # ② 本人の過去の会話・発言（最新の日付の記録で決める）。
    if dated_records:
        latest = max(date for date, _ in dated_records)
        winners = {side for date, side in dated_records if date == latest}
        if len(winners) == 1:
            return winners.pop(), "conversation"

    # ③ 実行側の実態（日付の有無を問わず全体で一意に決まる場合）。
    winners = {side for _, side in parsed_facts}
    if len(winners) == 1:
        return winners.pop(), "runtime"

    # 支持数の多数決は使わず、新旧だけでも決めない（escalate）。
    return None, None


_REASONS = {
    "conversation": "本人の過去の発言・決定の記録と一致する側を正とした",
    "runtime": "実行側の実態と一致する側を正とした",
    None: "過去の発言・実行の実態のいずれでも決められなかった"
    "（支持数・新旧だけでは決めない）",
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
