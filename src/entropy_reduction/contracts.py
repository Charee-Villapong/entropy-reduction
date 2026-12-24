"""交換形式の検証（SPEC §3 / D4）.

すべての交換形式は ``kind`` と ``version: 1`` を持ち、検証違反は
ValueError とする。正常時は None を返す。

D4: どの形式にも実値（ファイル内容・接続情報・個人情報など）を
含めてはならない。FORBIDDEN_VALUE_FIELDS のキーがペイロードの
どこ（トップレベル・ネスト内部）に現れても違反とする。
"""

import datetime
import re

# D4: 実値を持ちうるキー名（tests/conftest.py の定義と一致させる）。
FORBIDDEN_VALUE_FIELDS = frozenset(
    {
        "content",
        "file_content",
        "raw_text",
        "body",
        "password",
        "token",
        "api_key",
        "secret",
        "private_key",
        "connection_string",
        "connection_info",
        "personal_info",
        "credential",
        "credentials",
    }
)

SNAPSHOT_TOTAL_KEYS = (
    "repos",
    "code_lines",
    "md_lines",
    "crons",
    "hooks",
    "custom_skills",
    "ledger_open_rows",
    "open_issues",
)

CANDIDATE_SOURCES = frozenset({"inventory", "weekly", "embedding"})
CANDIDATE_CATEGORIES = frozenset({"duplicate", "dead", "bloat", "other"})
CANDIDATE_ITEM_KEYS = ("id", "source", "target", "category", "title", "detail")

JUDGED_STATUSES = frozenset({"judged", "needs_check"})
JUDGED_VERDICTS = frozenset({"delete", "merge", "codify", "keep"})
VERDICTS_REQUIRING_MIGRATION_TARGET = frozenset({"merge", "codify"})
VERDICTS_FORBIDDING_MIGRATION_TARGET = frozenset({"delete", "keep"})
JUDGED_ITEM_KEYS = (
    "candidate_id",
    "status",
    "evidence",
    "verdict",
    "migration_target",
    "reason",
)
EVIDENCE_KEYS = ("last_used", "references", "impact")

LEDGER_ROW_KEYS = (
    "task",
    "status",
    "reason",
    "check_method",
    "due_date",
    "link",
    "updated_at",
)

EXECUTION_ITEM_KEYS = ("candidate_id", "action", "result")
EXECUTION_COUNT_KEYS = ("total", "executed")

REMEASURE_REDUCED_KEYS = ("code_lines", "md_lines")
REMEASURE_TREND_KEYS = ("before", "after")

CONTRADICTION_TYPES = frozenset({"within_section", "cross_section", "leftover"})
CONTRADICTION_ITEM_KEYS = (
    "id",
    "type",
    "sides",
    "similarity",
    "support",
    "modified_days_ago",
    "related",
)
CONTRADICTION_SIDE_KEYS = ("target", "section", "line", "claim")
CLAIM_KEYS = ("form", "value", "unit", "literal")
CLAIM_FORMS = frozenset({"value", "no_limit"})
RELATED_KEYS = ("target", "line", "side")

RESOLUTION_STATUSES = frozenset({"decided", "escalate"})
RESOLUTION_BASES = frozenset({"conversation", "runtime", "consistency", "recency"})
RESOLUTION_ITEM_KEYS = ("contradiction_id", "status", "winner", "basis", "reason")
WINNERS = frozenset({"a", "b"})

FIX_ITEM_KEYS = ("contradiction_id", "target", "result", "method")
FIX_RESULTS = frozenset(
    {"fixed", "escalated", "skipped_not_in_git", "skipped_uncommitted", "failed"}
)
FIX_METHODS = frozenset({"delete", "partial_replace"})
FIX_COUNT_KEYS = ("total", "fixed")
RESIDUAL_CHECK_KEYS = ("performed", "remaining")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fail(message):
    raise ValueError(message)


def _check_no_forbidden_fields(value, path="$"):
    """D4: dict のキーを再帰的に走査し、禁止キーがあれば ValueError。

    キーの照合は大文字小文字を無視する（``Password`` や ``API_KEY``
    のような表記ゆれも禁止キーとして検出する）。
    """
    if isinstance(value, dict):
        for key, sub in value.items():
            if isinstance(key, str) and key.lower() in FORBIDDEN_VALUE_FIELDS:
                _fail(f"D4 違反: 実値フィールド {key!r} が {path} に含まれています")
            _check_no_forbidden_fields(sub, f"{path}.{key}")
    elif isinstance(value, list):
        for index, sub in enumerate(value):
            _check_no_forbidden_fields(sub, f"{path}[{index}]")


def _check_common(payload, expected_kind):
    if not isinstance(payload, dict):
        _fail("ペイロードは dict でなければなりません")
    _check_no_forbidden_fields(payload)
    if payload.get("kind") != expected_kind:
        _fail(
            f"kind は {expected_kind!r} でなければなりません: {payload.get('kind')!r}"
        )
    version = payload.get("version")
    if not _is_int(version) or version != 1:
        _fail(f"version は整数の 1 でなければなりません: {version!r}")


def _require_keys(mapping, keys, context):
    if not isinstance(mapping, dict):
        _fail(f"{context} は dict でなければなりません")
    for key in keys:
        if key not in mapping:
            _fail(f"{context} に必須キー {key!r} がありません")


def _check_date_string(value, context):
    if not isinstance(value, str) or not _DATE_RE.match(value):
        _fail(f"{context} は YYYY-MM-DD 形式の文字列でなければなりません: {value!r}")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        _fail(f"{context} は実在する日付でなければなりません: {value!r}")


def _check_rate(value, context):
    if not _is_number(value):
        _fail(f"{context} は数値でなければなりません: {value!r}")
    if not 0 <= value <= 1:
        _fail(f"{context} は 0〜1 の範囲でなければなりません: {value!r}")


def validate_snapshot(payload):
    """snapshot 形式（SPEC §3）を検証する。"""
    _check_common(payload, "snapshot")
    if "taken_at" not in payload:
        _fail("snapshot に必須キー 'taken_at' がありません")
    _check_date_string(payload["taken_at"], "taken_at")
    _require_keys(payload.get("totals"), SNAPSHOT_TOTAL_KEYS, "totals")
    for key in SNAPSHOT_TOTAL_KEYS:
        value = payload["totals"][key]
        if not _is_int(value):
            _fail(f"totals.{key} は整数でなければなりません: {value!r}")
        if value < 0:
            _fail(f"totals.{key} は 0 以上でなければなりません: {value!r}")
    if "sources" not in payload:
        _fail("snapshot に必須キー 'sources' がありません")
    if not isinstance(payload["sources"], list):
        _fail("sources はリストでなければなりません")
    return None


def validate_candidates(payload):
    """candidates 形式（SPEC §3）を検証する。第1層は判定欄を持たない。"""
    _check_common(payload, "candidates")
    items = payload.get("items")
    if not isinstance(items, list):
        _fail("items はリストでなければなりません")
    for index, item in enumerate(items):
        context = f"items[{index}]"
        _require_keys(item, CANDIDATE_ITEM_KEYS, context)
        if "verdict" in item:
            _fail(
                f"{context} に判定欄 verdict を含めてはなりません（第1層は判断しない）"
            )
        if item["source"] not in CANDIDATE_SOURCES:
            _fail(f"{context}.source が不正です: {item['source']!r}")
        if item["category"] not in CANDIDATE_CATEGORIES:
            _fail(f"{context}.category が不正です: {item['category']!r}")
    return None


def validate_judged(payload):
    """judged 形式（SPEC §3 / D3）を検証する。"""
    _check_common(payload, "judged")
    items = payload.get("items")
    if not isinstance(items, list):
        _fail("items はリストでなければなりません")
    for index, item in enumerate(items):
        context = f"items[{index}]"
        _require_keys(item, JUDGED_ITEM_KEYS, context)
        status = item["status"]
        if status not in JUDGED_STATUSES:
            _fail(f"{context}.status が不正です: {status!r}")
        _require_keys(item["evidence"], EVIDENCE_KEYS, f"{context}.evidence")
        if status == "judged":
            evidence = item["evidence"]
            for key in EVIDENCE_KEYS:
                if evidence[key] is None:
                    _fail(
                        f"{context}.evidence.{key} が null の候補は judged になれません"
                    )
            verdict = item["verdict"]
            if verdict not in JUDGED_VERDICTS:
                _fail(f"{context}.verdict が不正です: {verdict!r}")
            migration_target = item["migration_target"]
            if verdict in VERDICTS_FORBIDDING_MIGRATION_TARGET:
                if migration_target is not None:
                    _fail(
                        f"{context}: verdict={verdict} のとき migration_target は "
                        "null でなければなりません"
                    )
            elif verdict in VERDICTS_REQUIRING_MIGRATION_TARGET:
                if migration_target is None:
                    _fail(
                        f"{context}: verdict={verdict} のとき migration_target が "
                        "必要です"
                    )
        else:  # needs_check
            if item["verdict"] is not None:
                _fail(f"{context}: needs_check の verdict は null でなければなりません")
    return None


def validate_ledger_rows(payload):
    """ledger_rows 形式（SPEC §3）を検証する。"""
    _check_common(payload, "ledger_rows")
    rows = payload.get("rows")
    if not isinstance(rows, list):
        _fail("rows はリストでなければなりません")
    for index, row in enumerate(rows):
        _require_keys(row, LEDGER_ROW_KEYS, f"rows[{index}]")
    return None


def validate_execution_record(payload):
    """execution_record 形式（SPEC §3）を検証する。"""
    _check_common(payload, "execution_record")
    if "executed_at" not in payload:
        _fail("execution_record に必須キー 'executed_at' がありません")
    items = payload.get("items")
    if not isinstance(items, list):
        _fail("items はリストでなければなりません")
    for index, item in enumerate(items):
        _require_keys(item, EXECUTION_ITEM_KEYS, f"items[{index}]")
    _require_keys(payload.get("counts"), EXECUTION_COUNT_KEYS, "counts")
    return None


def validate_preservation_result(payload):
    """preservation_result 形式（SPEC §3）を検証する。"""
    _check_common(payload, "preservation_result")
    for key in ("preservation_rate", "reachability", "pass"):
        if key not in payload:
            _fail(f"preservation_result に必須キー {key!r} がありません")
    _check_rate(payload["preservation_rate"], "preservation_rate")
    _check_rate(payload["reachability"], "reachability")
    if payload["pass"] is True and payload["reachability"] != 1.0:
        _fail("pass が true のとき reachability は 1.0 でなければなりません")
    return None


def validate_remeasure_report(payload):
    """remeasure_report 形式（SPEC §3 / D8）を検証する。"""
    _check_common(payload, "remeasure_report")
    for key in ("preservation_pass", "reachability", "reduced", "totals_trend"):
        if key not in payload:
            _fail(f"remeasure_report に必須要素 {key!r} がありません（D8）")
    _require_keys(payload["reduced"], REMEASURE_REDUCED_KEYS, "reduced")
    _require_keys(payload["totals_trend"], REMEASURE_TREND_KEYS, "totals_trend")
    return None


def _check_claim(claim, context):
    _require_keys(claim, CLAIM_KEYS, context)
    form = claim["form"]
    if form not in CLAIM_FORMS:
        _fail(f"{context}.form が不正です: {form!r}")
    if form == "value":
        if not _is_number(claim["value"]):
            _fail(f"{context}.value は数値でなければなりません: {claim['value']!r}")
        if not isinstance(claim["unit"], str) or claim["unit"] == "":
            _fail(f"{context}.unit は空でない文字列でなければなりません")
    else:  # no_limit
        if claim["value"] is not None or claim["unit"] is not None:
            _fail(
                f"{context}: no_limit の主張は value／unit が null でなければなりません"
            )
    if not isinstance(claim["literal"], str) or claim["literal"] == "":
        _fail(f"{context}.literal は空でない文字列でなければなりません")
    # per（分母。§10.1）は任意キー。欠落は null とみなす（旧形式の互換）。
    per = claim.get("per")
    if per is not None:
        if form != "value":
            _fail(f"{context}.per は数値主張だけが持てます")
        if not isinstance(per, dict):
            _fail(f"{context}.per は dict でなければなりません")
        if not _is_number(per.get("value")):
            _fail(
                f"{context}.per.value は数値でなければなりません: {per.get('value')!r}"
            )
        if not isinstance(per.get("unit"), str) or per.get("unit") == "":
            _fail(f"{context}.per.unit は空でない文字列でなければなりません")


def _check_support_block(block, context):
    if not isinstance(block, dict):
        _fail(f"{context} は dict でなければなりません")
    for side in ("a", "b"):
        if side not in block:
            _fail(f"{context} に必須キー {side!r} がありません")


def validate_contradictions(payload):
    """contradictions 形式（SPEC §10.1）を検証する。第1層は判定欄を持たない。"""
    _check_common(payload, "contradictions")
    suppressed_count = payload.get("suppressed_count")
    if suppressed_count is not None and (
        not _is_int(suppressed_count) or suppressed_count < 0
    ):
        _fail(
            f"suppressed_count は0以上の整数でなければなりません: {suppressed_count!r}"
        )
    items = payload.get("items")
    if not isinstance(items, list):
        _fail("items はリストでなければなりません")
    for index, item in enumerate(items):
        context = f"items[{index}]"
        _require_keys(item, CONTRADICTION_ITEM_KEYS, context)
        if "winner" in item or "verdict" in item:
            _fail(f"{context} に判定欄を含めてはなりません（第1層は判断しない）")
        if item["type"] not in CONTRADICTION_TYPES:
            _fail(f"{context}.type が不正です: {item['type']!r}")
        sides = item["sides"]
        if not isinstance(sides, list) or len(sides) != 2:
            _fail(f"{context}.sides は2要素のリストでなければなりません")
        for side_index, side in enumerate(sides):
            side_context = f"{context}.sides[{side_index}]"
            _require_keys(side, CONTRADICTION_SIDE_KEYS, side_context)
            if not isinstance(side["target"], str) or side["target"] == "":
                _fail(f"{side_context}.target は空でない文字列でなければなりません")
            if not isinstance(side["section"], str):
                _fail(f"{side_context}.section は文字列でなければなりません")
            if not _is_int(side["line"]) or side["line"] < 1:
                _fail(f"{side_context}.line は1以上の整数でなければなりません")
            _check_claim(side["claim"], f"{side_context}.claim")
        if not _is_number(item["similarity"]):
            _fail(f"{context}.similarity は数値でなければなりません")
        _check_support_block(item["support"], f"{context}.support")
        for side in ("a", "b"):
            value = item["support"][side]
            if not _is_int(value) or value < 0:
                _fail(f"{context}.support.{side} は0以上の整数でなければなりません")
        _check_support_block(item["modified_days_ago"], f"{context}.modified_days_ago")
        for side in ("a", "b"):
            value = item["modified_days_ago"][side]
            if value is not None and (not _is_int(value) or value < 0):
                _fail(
                    f"{context}.modified_days_ago.{side} は null または "
                    "0以上の整数でなければなりません"
                )
        related = item["related"]
        if not isinstance(related, list):
            _fail(f"{context}.related はリストでなければなりません")
        for rel_index, entry in enumerate(related):
            rel_context = f"{context}.related[{rel_index}]"
            _require_keys(entry, RELATED_KEYS, rel_context)
            if entry["side"] not in WINNERS:
                _fail(f"{rel_context}.side が不正です: {entry['side']!r}")
            if not _is_int(entry["line"]) or entry["line"] < 1:
                _fail(f"{rel_context}.line は1以上の整数でなければなりません")
    return None


def validate_resolutions(payload):
    """resolutions 形式（SPEC §10.2）を検証する。"""
    _check_common(payload, "resolutions")
    items = payload.get("items")
    if not isinstance(items, list):
        _fail("items はリストでなければなりません")
    for index, item in enumerate(items):
        context = f"items[{index}]"
        _require_keys(item, RESOLUTION_ITEM_KEYS, context)
        status = item["status"]
        if status not in RESOLUTION_STATUSES:
            _fail(f"{context}.status が不正です: {status!r}")
        if status == "decided":
            if item["winner"] not in WINNERS:
                _fail(f"{context}.winner が不正です: {item['winner']!r}")
            if item["basis"] not in RESOLUTION_BASES:
                _fail(f"{context}.basis が不正です: {item['basis']!r}")
        else:  # escalate
            if item["winner"] is not None or item["basis"] is not None:
                _fail(
                    f"{context}: escalate の winner／basis は null でなければなりません"
                )
    return None


def validate_fix_record(payload):
    """fix_record 形式（SPEC §10.3）を検証する。"""
    _check_common(payload, "fix_record")
    if "fixed_at" not in payload:
        _fail("fix_record に必須キー 'fixed_at' がありません")
    _check_date_string(payload["fixed_at"], "fixed_at")
    items = payload.get("items")
    if not isinstance(items, list):
        _fail("items はリストでなければなりません")
    for index, item in enumerate(items):
        context = f"items[{index}]"
        _require_keys(item, FIX_ITEM_KEYS, context)
        if item["result"] not in FIX_RESULTS:
            _fail(f"{context}.result が不正です: {item['result']!r}")
        if item["result"] == "fixed":
            if item["method"] not in FIX_METHODS:
                _fail(f"{context}.method が不正です: {item['method']!r}")
        elif item["method"] is not None:
            _fail(f"{context}: fixed でない項目の method は null でなければなりません")
    _require_keys(payload.get("counts"), FIX_COUNT_KEYS, "counts")
    for key in FIX_COUNT_KEYS:
        value = payload["counts"][key]
        if not _is_int(value) or value < 0:
            _fail(f"counts.{key} は0以上の整数でなければなりません: {value!r}")
    _require_keys(payload.get("residual_check"), RESIDUAL_CHECK_KEYS, "residual_check")
    if not isinstance(payload["residual_check"]["performed"], bool):
        _fail("residual_check.performed は bool でなければなりません")
    remaining = payload["residual_check"]["remaining"]
    if not _is_int(remaining) or remaining < 0:
        _fail(
            f"residual_check.remaining は0以上の整数でなければなりません: {remaining!r}"
        )
    if not isinstance(payload.get("requires_preservation_refresh"), bool):
        _fail("requires_preservation_refresh は bool でなければなりません")
    return None


_VALIDATORS = {
    "snapshot": validate_snapshot,
    "candidates": validate_candidates,
    "judged": validate_judged,
    "ledger_rows": validate_ledger_rows,
    "execution_record": validate_execution_record,
    "preservation_result": validate_preservation_result,
    "remeasure_report": validate_remeasure_report,
    "contradictions": validate_contradictions,
    "resolutions": validate_resolutions,
    "fix_record": validate_fix_record,
}


def validate(payload):
    """kind で振り分けて交換形式を検証する。違反は ValueError。"""
    if not isinstance(payload, dict):
        _fail("ペイロードは dict でなければなりません")
    kind = payload.get("kind")
    validator = _VALIDATORS.get(kind)
    if validator is None:
        _fail(f"未知の kind です: {kind!r}")
    return validator(payload)
