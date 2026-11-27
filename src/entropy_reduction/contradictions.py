"""第1層：相反する記述の機械検出（SPEC §10.1 / C1 / C4）.

入力は ``documents``（``target``／``text`` の列。detect の入力と
同じ形）。各 document は任意で ``modified_days_ago``（最終更新から
の日数）と ``removed_literals``（そのファイルの履歴で削除された
主張リテラルの列）を持てる。

処理：文書を見出しで節に分け、コードフェンス内を除く各行を「文」
として主張（claim）を機械抽出する。主張は2種：数値主張（数値＋
単位）と無制限主張（「絞らない」等）。主張を持つ文だけを埋め込み
経路（detect と同じ設定キー・順位と相対評価の方式）でベクトル化
し、類似ペアを選ぶ。ペアの主張が食い違う場合に相反とし、3種
（within_section／cross_section／leftover）に分類する。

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


def extract_claim(text):
    """文から主張を1つ抽出する。無ければ None。

    数値主張を優先し、無ければ無制限主張を探す。主張リテラルは
    主張を示す最小の句（例：``最大3件``／``絞らない``）。
    """
    match = _VALUE_RE.search(text)
    if match is not None:
        number = float(match.group(1))
        value = int(number) if number.is_integer() else number
        unit = _UNIT_NORMALIZE.get(match.group(2), match.group(2))
        return {
            "form": "value",
            "value": value,
            "unit": unit,
            "literal": match.group(0).strip(),
        }
    for phrase in _NO_LIMIT_PHRASES:
        if phrase in text:
            return {
                "form": "no_limit",
                "value": None,
                "unit": None,
                "literal": phrase,
            }
    return None


def _claim_key(claim):
    return (claim["form"], claim["value"], claim["unit"])


def _claims_conflict(claim_a, claim_b):
    if claim_a["form"] == "value" and claim_b["form"] == "value":
        return (
            claim_a["unit"] == claim_b["unit"] and claim_a["value"] != claim_b["value"]
        )
    return claim_a["form"] != claim_b["form"]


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
            winner_key, loser = _claim_key(side_a["claim"]), side_b
        else:
            winner_key, loser = _claim_key(side_b["claim"]), side_a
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

    if not documents:
        return {"kind": "contradictions", "version": 1, "items": []}

    statements = _collect_statements(documents)
    if len(statements) < 2:
        return {"kind": "contradictions", "version": 1, "items": []}

    vectors = embeddings.embed_texts([s["text"] for s in statements], model)
    reduced = embeddings.pca_reduce(vectors, pca_components)
    pairs = embeddings.select_pairs(reduced, top_k, relative_margin, min_similarity)
    similarity_matrix = embeddings.cosine_matrix(reduced)

    support_by_claim = {}
    newest_age_by_claim = {}
    for statement in statements:
        key = _claim_key(statement["claim"])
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
        key_a, key_b = _claim_key(claim_a), _claim_key(claim_b)
        group_key = (key_a, key_b) if key_a <= key_b else (key_b, key_a)
        if group_key not in groups:
            groups[group_key] = []
            group_order.append(group_key)
        groups[group_key].append((i, j, similarity))

    items = []
    for group_key in group_order:
        candidates = groups[group_key]
        # 代表ペア：類似度が最大、同点は (i, j) の小さい方。
        rep_i, rep_j, rep_similarity = min(
            candidates, key=lambda entry: (-entry[2], entry[0], entry[1])
        )
        side_a = statements[rep_i]
        side_b = statements[rep_j]
        key_a = _claim_key(side_a["claim"])
        key_b = _claim_key(side_b["claim"])
        support = {
            "a": support_by_claim.get(key_a, 0),
            "b": support_by_claim.get(key_b, 0),
        }
        related = []
        for index, statement in enumerate(statements):
            if index in (rep_i, rep_j):
                continue
            key = _claim_key(statement["claim"])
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

    result = {"kind": "contradictions", "version": 1, "items": items}
    contracts.validate_contradictions(result)
    return result


if __name__ == "__main__":
    raise SystemExit(run_cli(process))
