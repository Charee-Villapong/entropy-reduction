"""第1層：相反する記述の機械検出（SPEC §10.1 / C1 / C4）.

入力は ``documents``（``target``／``text`` の列。detect の入力と
同じ形）。各 document は任意で ``modified_days_ago``（最終更新から
の日数）と ``removed_literals``（そのファイルの履歴で削除された
主張リテラルの列）を持てる。

処理：文書を見出しで節に分け、コードフェンス内を除く各行を「文」
として主張（claim）を機械抽出する。主張は2種：数値主張（数値＋
単位）と無制限主張（「絞らない」等）。数値主張は「1日あたり3回」
のような分母（per）を持ちうる。時間単位は秒へ換算して主張の
同一性（主張キー）と相反を判定する（Issue #2／§10.1）。主張を
持つ文だけを埋め込み経路（detect と同じ設定キー・順位と相対評価
の方式）でベクトル化し、類似ペアを選ぶ。ペアの主張が食い違う
場合に相反とし、3種（within_section／cross_section／leftover）
に分類する。入力の ``suppressed_pairs``（却下済みペア）に一致
する相反は検出せず ``suppressed_count`` に数える。

第1層は判断を入れない。出力に判定の欄（winner 等）は含めず、
本文の実値も載せない（載せるのは主張を示す最小の句＝主張
リテラルまで。D4）。候補 ID は決定的に contra-1, contra-2, ... と
振る（D10）。
"""

import re

from . import contracts, embeddings
from .cli import run_cli

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_FENCE_RE = re.compile(r"^\s*```")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.、]\s+)")
_VALUE_RE = re.compile(
    r"(?:最大|上限|最多|少なくとも|最低)?\s*(\d+(?:\.\d+)?)\s*"
    r"(件|回|人|名|週間|時間|分|秒|日|％|%|円|行|文字)"
)
_PER_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(週間|日|時間|分|秒)\s*(?:あたり|当たり)\s*")
# 時間単位の秒への換算係数（§10.1。集約はここ一箇所だけ）。
_TIME_UNIT_SECONDS = {"秒": 1, "分": 60, "時間": 3600, "日": 86400, "週間": 604800}
# 他ユニット（resolve の証拠検証など）が期間単位の判定に使う公開名。
TIME_UNIT_SECONDS = _TIME_UNIT_SECONDS
_NO_LIMIT_PHRASES = (
    "絞らない",
    "絞りません",
    "制限しない",
    "制限しません",
    "制限なし",
    "上限なし",
    "上限を設けない",
    "無制限",
)
_UNIT_NORMALIZE = {"％": "%"}


def _config_get(config, key, default=None):
    """config が dict でもオブジェクトでも値を読めるようにする。"""
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _required_embedding_value(config, key):
    value = _config_get(config, key)
    if value is None:
        raise ValueError(f"埋め込み経路には設定 {key} が必要です")
    return value


def _as_number(text):
    number = float(text)
    return int(number) if number.is_integer() else number


def _normalized(number):
    """換算結果を、整数に丸められる場合は整数にして返す。"""
    if isinstance(number, float) and number.is_integer():
        return int(number)
    return number


def extract_claim(text):
    """文から主張を1つ抽出する。無ければ None。

    数値主張を優先し、無ければ無制限主張を探す。主張リテラルは
    主張を示す最小の句（例：``最大3件``／``絞らない``）。「数値＋
    期間単位＋あたり／当たり」の句の後に数値主張が続く場合は、
    その句を分母（per）として主張に含め、リテラルも分母の句から
    始める（例：``1日あたり最大3件``）。
    """
    per = None
    literal_start = None
    match = None
    per_match = _PER_RE.search(text)
    if per_match is not None:
        candidate = _VALUE_RE.search(text, per_match.end())
        if candidate is not None:
            per = {
                "value": _as_number(per_match.group(1)),
                "unit": per_match.group(2),
            }
            match = candidate
            literal_start = per_match.start()
    if match is None:
        match = _VALUE_RE.search(text)
    if match is not None:
        unit = _UNIT_NORMALIZE.get(match.group(2), match.group(2))
        if literal_start is None:
            literal = match.group(0).strip()
        else:
            literal = text[literal_start : match.end()].strip()
        return {
            "form": "value",
            "value": _as_number(match.group(1)),
            "unit": unit,
            "literal": literal,
            "per": per,
        }
    for phrase in _NO_LIMIT_PHRASES:
        if phrase in text:
            return {
                "form": "no_limit",
                "value": None,
                "unit": None,
                "literal": phrase,
                "per": None,
            }
    return None


def claim_key(claim):
    """主張の同一性を表すキー（§10.1）を返す。

    時間単位の値と分母は秒へ換算して正規化する（「60秒」と「1分」
    は同一の主張）。``per`` が欠落した主張は null とみなす。返り値
    は (form, 次元, 正規化した値, 正規化した分母) で、次元は時間
    単位なら ``time``、それ以外は単位そのもの。
    """
    if claim.get("form") != "value":
        return ("no_limit", None, None, None)
    unit = claim.get("unit")
    value = claim.get("value")
    if unit in _TIME_UNIT_SECONDS:
        dimension = "time"
        normalized_value = _normalized(value * _TIME_UNIT_SECONDS[unit])
    else:
        dimension = unit
        normalized_value = value
    per = claim.get("per")
    if per:
        if per["unit"] not in _TIME_UNIT_SECONDS:
            raise ValueError(
                f"per.unit は期間の単位でなければなりません: {per['unit']!r}"
            )
        normalized_per = _normalized(per["value"] * _TIME_UNIT_SECONDS[per["unit"]])
    else:
        normalized_per = None
    return ("value", dimension, normalized_value, normalized_per)


def _claims_conflict(claim_a, claim_b):
    if claim_a["form"] == "value" and claim_b["form"] == "value":
        key_a = claim_key(claim_a)
        key_b = claim_key(claim_b)
        return key_a[1] == key_b[1] and key_a != key_b
    return claim_a["form"] != claim_b["form"]


def _validate_suppressed_claim(claim, context):
    """suppressed_pairs の主張1件を検証する。不正は ValueError。"""
    if not isinstance(claim, dict):
        raise ValueError(f"{context} は dict でなければなりません: {claim!r}")
    form = claim.get("form")
    if form not in contracts.CLAIM_FORMS:
        raise ValueError(f"{context}.form が不正です: {form!r}")
    if form == "value":
        value = claim.get("value")
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError(f"{context}.value が不正です: {value!r}")
        unit = claim.get("unit")
        if not isinstance(unit, str) or unit == "":
            raise ValueError(f"{context}.unit が不正です: {unit!r}")
    else:
        if claim.get("value") is not None or claim.get("unit") is not None:
            raise ValueError(f"{context} は no_limit の形が不正です: {claim!r}")
    per = claim.get("per")
    if per is not None:
        if not isinstance(per, dict):
            raise ValueError(f"{context}.per が不正です: {per!r}")
        per_value = per.get("value")
        if not isinstance(per_value, (int, float)) or isinstance(per_value, bool):
            raise ValueError(f"{context}.per.value が不正です: {per_value!r}")
        per_unit = per.get("unit")
        if per_unit not in _TIME_UNIT_SECONDS:
            raise ValueError(f"{context}.per.unit が不正です: {per_unit!r}")
        if form != "value":
            raise ValueError(f"{context}.per は数値主張だけが持てます: {claim!r}")


def _suppressed_key_set(payload):
    """入力の suppressed_pairs を主張キーの組の集合にして返す。"""
    suppressed = payload.get("suppressed_pairs")
    if suppressed is None:
        return set()
    if not isinstance(suppressed, list):
        raise ValueError("suppressed_pairs はリストでなければなりません")
    key_set = set()
    for index, entry in enumerate(suppressed):
        context = f"suppressed_pairs[{index}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{context} は dict でなければなりません: {entry!r}")
        if "a" not in entry or "b" not in entry:
            raise ValueError(f"{context} には a と b が必要です: {entry!r}")
        _validate_suppressed_claim(entry["a"], f"{context}.a")
        _validate_suppressed_claim(entry["b"], f"{context}.b")
        key_set.add(frozenset((claim_key(entry["a"]), claim_key(entry["b"]))))
    return key_set


def split_statements(text):
    """文書を節つきの文（行）列に分解する。

    返り値は ``{"section", "line", "text"}`` の列。見出し行・空行・
    コードフェンス内は含めない。``text`` は箇条書き記号を除いた
    文の本文。
    """
    statements = []
    headings = []  # (level, text) のスタック
    in_fence = False
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        if _FENCE_RE.match(raw_line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        heading = _HEADING_RE.match(raw_line)
        if heading is not None:
            level = len(heading.group(1))
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, heading.group(2).strip()))
            continue
        stripped = raw_line.strip()
        if stripped == "" or stripped == "---":
            continue
        body = _BULLET_RE.sub("", raw_line).strip()
        if body == "":
            continue
        section = " > ".join(title for _, title in headings)
        statements.append({"section": section, "line": line_number, "text": body})
    return statements


def _collect_statements(documents):
    """全 document から主張つき文を集める。"""
    collected = []
    for doc_index, document in enumerate(documents):
        if not isinstance(document, dict):
            raise ValueError(f"document は dict でなければなりません: {document!r}")
        target = document.get("target")
        if not isinstance(target, str) or target == "":
            raise ValueError(f"document に target がありません: {document!r}")
        text = document.get("text")
        if not isinstance(text, str):
            raise ValueError(f"document に text がありません: {document!r}")
        modified = document.get("modified_days_ago")
        if modified is not None and (
            not isinstance(modified, int) or isinstance(modified, bool) or modified < 0
        ):
            raise ValueError(f"document の modified_days_ago が不正です: {document!r}")
        removed = document.get("removed_literals") or []
        if not isinstance(removed, list) or not all(
            isinstance(entry, str) for entry in removed
        ):
            raise ValueError(f"document の removed_literals が不正です: {document!r}")
        for statement in split_statements(text):
            claim = extract_claim(statement["text"])
            if claim is None:
                continue
            collected.append(
                {
                    "doc_index": doc_index,
                    "target": target,
                    "section": statement["section"],
                    "line": statement["line"],
                    "text": statement["text"],
                    "claim": claim,
                    "modified_days_ago": modified,
                    "removed_literals": removed,
                }
            )
    return collected


def _classify(side_a, side_b, support, newest_age_by_claim):
    """相反の種別を決める（SPEC §10.1）。"""
    if side_a["target"] == side_b["target"] and side_a["section"] == side_b["section"]:
        return "within_section"
    if (
        side_a["claim"]["literal"] in side_b["removed_literals"]
        or side_b["claim"]["literal"] in side_a["removed_literals"]
    ):
        return "leftover"
    if support["a"] != support["b"]:
        if support["a"] > support["b"]:
            winner_key, loser = claim_key(side_a["claim"]), side_b
        else:
            winner_key, loser = claim_key(side_b["claim"]), side_a
        winner_support = max(support["a"], support["b"])
        winner_newest = newest_age_by_claim.get(winner_key)
        loser_age = loser["modified_days_ago"]
        if (
            winner_support >= 2
            and winner_newest is not None
            and loser_age is not None
            and loser_age > winner_newest
        ):
            return "leftover"
    return "cross_section"


def process(payload, config):
    """documents から contradictions を組み立てる。"""
    if not isinstance(payload, dict):
        raise ValueError("入力は dict でなければなりません")
    documents = payload.get("documents")
    if documents is None:
        raise ValueError("入力に documents がありません")
    if not isinstance(documents, list):
        raise ValueError("documents はリストでなければなりません")

    # 埋め込み設定は入力が空でも検証する（§10.1：欠ければ ValueError）。
    model = _config_get(config, "embedding_model")
    if not model:
        raise ValueError("埋め込み経路には設定 embedding_model が必要です")
    pca_components = _required_embedding_value(config, "embedding_pca_components")
    top_k = _required_embedding_value(config, "embedding_top_k")
    relative_margin = _required_embedding_value(config, "embedding_relative_margin")
    min_similarity = _required_embedding_value(config, "embedding_min_similarity")
    # embedding_chunk_chars は detect と設定キーを共通化するための
    # 必須キー（本ユニットは文単位で埋め込むため分割には使わない）。
    _required_embedding_value(config, "embedding_chunk_chars")

    suppressed_keys = _suppressed_key_set(payload)

    def _empty_result():
        return {
            "kind": "contradictions",
            "version": 1,
            "items": [],
            "suppressed_count": 0,
        }

    if not documents:
        return _empty_result()

    statements = _collect_statements(documents)
    if len(statements) < 2:
        return _empty_result()

    vectors = embeddings.embed_texts([s["text"] for s in statements], model)
    reduced = embeddings.pca_reduce(vectors, pca_components)
    pairs = embeddings.select_pairs(reduced, top_k, relative_margin, min_similarity)
    similarity_matrix = embeddings.cosine_matrix(reduced)

    support_by_claim = {}
    newest_age_by_claim = {}
    for statement in statements:
        key = claim_key(statement["claim"])
        support_by_claim[key] = support_by_claim.get(key, 0) + 1
        age = statement["modified_days_ago"]
        if age is not None:
            current = newest_age_by_claim.get(key)
            if current is None or age < current:
                newest_age_by_claim[key] = age

    # 食い違うペアを主張キーの組で束ねる（同じルールの相反は1件）。
    groups = {}
    group_order = []
    for i, j, similarity in pairs:
        claim_a = statements[i]["claim"]
        claim_b = statements[j]["claim"]
        if not _claims_conflict(claim_a, claim_b):
            continue
        group_key = frozenset((claim_key(claim_a), claim_key(claim_b)))
        if group_key not in groups:
            groups[group_key] = []
            group_order.append(group_key)
        groups[group_key].append((i, j, similarity))

    items = []
    suppressed_count = 0
    for group_key in group_order:
        if group_key in suppressed_keys:
            # 却下済みペア（本人が相反でないと判断済み）は混ぜない。
            suppressed_count += 1
            continue
        candidates = groups[group_key]
        # 代表ペア：類似度が最大、同点は (i, j) の小さい方。
        rep_i, rep_j, rep_similarity = min(
            candidates, key=lambda entry: (-entry[2], entry[0], entry[1])
        )
        side_a = statements[rep_i]
        side_b = statements[rep_j]
        key_a = claim_key(side_a["claim"])
        key_b = claim_key(side_b["claim"])
        support = {
            "a": support_by_claim.get(key_a, 0),
            "b": support_by_claim.get(key_b, 0),
        }
        related = []
        for index, statement in enumerate(statements):
            if index in (rep_i, rep_j):
                continue
            key = claim_key(statement["claim"])
            if key == key_a:
                rep_index, side_name = rep_i, "a"
            elif key == key_b:
                rep_index, side_name = rep_j, "b"
            else:
                continue
            if similarity_matrix[index][rep_index] < min_similarity:
                continue
            related.append(
                {
                    "target": statement["target"],
                    "line": statement["line"],
                    "side": side_name,
                }
            )
        items.append(
            {
                "id": f"contra-{len(items) + 1}",
                "type": _classify(side_a, side_b, support, newest_age_by_claim),
                "sides": [
                    {
                        "target": side_a["target"],
                        "section": side_a["section"],
                        "line": side_a["line"],
                        "claim": side_a["claim"],
                    },
                    {
                        "target": side_b["target"],
                        "section": side_b["section"],
                        "line": side_b["line"],
                        "claim": side_b["claim"],
                    },
                ],
                "similarity": rep_similarity,
                "support": support,
                "modified_days_ago": {
                    "a": side_a["modified_days_ago"],
                    "b": side_b["modified_days_ago"],
                },
                "related": related,
            }
        )

    result = {
        "kind": "contradictions",
        "version": 1,
        "items": items,
        "suppressed_count": suppressed_count,
    }
    contracts.validate_contradictions(result)
    return result


if __name__ == "__main__":
    raise SystemExit(run_cli(process))
