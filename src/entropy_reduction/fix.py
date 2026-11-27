"""第3層：相反の書き換えと残存確認（SPEC §10.3 / C2 / C3）.

入力は ``resolutions`` と ``contradictions``。対象ファイルの実体
は設定 ``execute_root``／``execute_target_bases`` の2段解決
（§7.3 と同じ）でディスクから読む。

- decided な相反：負け側の文の行を勝ち側の文のテキストへ置き
  換えて統一する（行頭の箇条書き記号・インデントは負け側の行の
  ものを保つ）。``related`` の負け側関連文も同じくそろえる。
  置き換え位置は検出時の行番号と主張で特定し、行の主張が検出時
  と食い違う場合は推測で書き換えず ``failed`` とする。
- git ガード：書き換え対象ファイルのいずれかが git の追跡対象
  でなければ、その相反は ``skipped_not_in_git`` とする。
- リポジトリ境界ガード：関係ファイルが別リポジトリにまたがる
  相反は、decided でも自動修正せず ``escalated``（本人行き）と
  する。自動修正は同一リポジトリ内のみ。
- escalate の相反は書き換えず ``escalated`` とする。
- 書き換え後は対象コーパスを再検索し、負け側の主張が主張として
  抽出できる形で残っていないことを相反ごとに確認する（残存
  確認）。埋め込み設定が揃っていれば contradictions の再検出も
  併せて行う。

対象が基点の配下から外れる場合、判定の無い・重複する相反が
ある場合は、実行前に全体を ValueError で拒否する（fail-closed）。
"""

import datetime
import re
import subprocess
from pathlib import Path

from . import contracts
from . import contradictions as contradictions_unit
from .cli import run_cli

_PREFIX_RE = re.compile(r"^(\s*(?:[-*+]\s+|\d+[.、]\s+)?)(.*)$")


def _config_get(config, key, default=None):
    if config is None:
        return default
    if isinstance(config, dict):
        return config.get(key, default)
    return getattr(config, key, default)


def _resolve_under_root(root, target, context):
    """target を root 配下のパスに解決する。配下から外れれば ValueError。"""
    if not isinstance(target, str) or not target:
        raise ValueError(f"{context} に対象パスがありません")
    if root is None:
        raise ValueError(f"{context} の基点が設定されていません: {target!r}")
    base = Path(root).expanduser().resolve()
    resolved = (base / target).resolve()
    if base not in resolved.parents:
        raise ValueError(f"{context} が基点の配下から外れています: {target!r}")
    return resolved


def _resolve_target(config, target, context):
    """execute と同じ2段の基点解決（対象名→基点、無ければ execute_root）。"""
    bases = _config_get(config, "execute_target_bases") or {}
    if not isinstance(bases, dict):
        raise ValueError(
            f"execute_target_bases は dict でなければなりません: {bases!r}"
        )
    if isinstance(target, str) and target:
        first, separator, rest = target.partition("/")
        if separator and first in bases:
            return _resolve_under_root(bases[first], rest, context)
    return _resolve_under_root(_config_get(config, "execute_root"), target, context)


def _is_git_tracked(path):
    """実在する path が git の追跡対象かどうかを返す（execute と同じ意味論）。"""
    probe = path if path.is_dir() else path.parent
    try:
        result = subprocess.run(
            ["git", "-C", str(probe), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode != 0:
        return False
    toplevel = Path(result.stdout.strip()).resolve()
    relative = path.relative_to(toplevel).as_posix()
    try:
        listed = subprocess.run(
            ["git", "-C", str(toplevel), "ls-files", "-z", "--", relative],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if listed.returncode != 0:
        return False
    names = listed.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    return relative in [name for name in names if name]


def _claim_key(claim):
    return (claim["form"], claim["value"], claim["unit"])


def _repository_of(target):
    """対象パスの先頭セグメント（走査対象＝リポジトリ名）を返す。"""
    return target.split("/", 1)[0]


def _same_repository(item):
    """相反の関係ファイルが全て同一リポジトリ内にあるかを返す。

    別リポジトリ同士では、正当に異なるルール同士を相反と誤検出
    して自動修正で潰す危険があるため、自動修正は同一リポジトリ
    内に限る（SPEC §10.3）。
    """
    repositories = {_repository_of(side["target"]) for side in item["sides"]}
    repositories.update(_repository_of(entry["target"]) for entry in item["related"])
    return len(repositories) == 1


def _split_prefix(line):
    match = _PREFIX_RE.match(line)
    return match.group(1), match.group(2)


class _Corpus:
    """対象ファイルの内容を保持し、書き換えをディスクへ反映する。"""

    def __init__(self, config):
        self._config = config
        self._paths = {}
        self._lines = {}

    def path_for(self, target, context):
        if target not in self._paths:
            self._paths[target] = _resolve_target(self._config, target, context)
        return self._paths[target]

    def lines_for(self, target, context):
        if target not in self._lines:
            path = self.path_for(target, context)
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                return None
            self._lines[target] = text.split("\n")
        return self._lines[target]

    def write(self, target):
        path = self.path_for(target, target)
        path.write_text("\n".join(self._lines[target]), encoding="utf-8")

    def text_for(self, target, context):
        lines = self.lines_for(target, context)
        if lines is None:
            return None
        return "\n".join(lines)


def _line_claim_key(line):
    _, body = _split_prefix(line)
    claim = contradictions_unit.extract_claim(body)
    if claim is None:
        return None
    return _claim_key(claim)


def _fix_one(item, resolution, corpus):
    """1件の相反を書き換える。結果文字列を返す。"""
    winner_name = resolution["winner"]
    loser_name = "b" if winner_name == "a" else "a"
    winner_side = item["sides"][0 if winner_name == "a" else 1]
    loser_side = item["sides"][1 if winner_name == "a" else 0]
    loser_key = _claim_key(loser_side["claim"])

    edit_points = [(loser_side["target"], loser_side["line"], True)]
    for entry in item["related"]:
        if entry["side"] == loser_name:
            edit_points.append((entry["target"], entry["line"], False))

    # git ガード：書き換え対象の全ファイルが追跡対象であること。
    for target, _, _ in edit_points:
        path = corpus.path_for(target, target)
        if path.exists() and not _is_git_tracked(path):
            return "skipped_not_in_git"

    # 勝ち側の文のテキストを現在のファイルから取る。
    winner_lines = corpus.lines_for(winner_side["target"], winner_side["target"])
    if winner_lines is None or not (1 <= winner_side["line"] <= len(winner_lines)):
        return "failed"
    winner_line = winner_lines[winner_side["line"] - 1]
    if _line_claim_key(winner_line) != _claim_key(winner_side["claim"]):
        return "failed"
    _, winner_text = _split_prefix(winner_line)

    # 全編集点を検証してから書き換える（1件でも合わなければ failed）。
    planned = []
    for target, line_number, is_main in edit_points:
        lines = corpus.lines_for(target, target)
        if lines is None or not (1 <= line_number <= len(lines)):
            return "failed"
        line = lines[line_number - 1]
        if _line_claim_key(line) != loser_key:
            return "failed"
        if is_main and loser_side["claim"]["literal"] not in line:
            return "failed"
        prefix, _ = _split_prefix(line)
        planned.append((target, line_number, prefix + winner_text))

    touched = set()
    for target, line_number, new_line in planned:
        corpus.lines_for(target, target)[line_number - 1] = new_line
        touched.add(target)
    for target in touched:
        corpus.write(target)
    return "fixed"


def _residual_per_item(items, results, corpus, config):
    """相反ごとに、負け側の主張の残存件数を数える（SPEC §10.3）。

    残存はリテラルの部分文字列ではなく「主張として抽出できる形」
    で判定する：対象コーパスの各行から主張を抽出し、負け側の主張
    キーと一致する行を数える。勝ち側の文の中に文字列として含まれ
    るだけの出現（例：負け「3件」が勝ち「13件」の一部）は残存と
    数えない。埋め込み設定が揃っていれば contradictions の再検出
    も併せて行い、負け側の主張を含む再検出はその相反の残存に加える。
    """
    loser_keys = {}
    for item, result in zip(items, results):
        if result["result"] != "fixed":
            continue
        loser_name = "b" if result["_winner"] == "a" else "a"
        loser_side = item["sides"][1 if loser_name == "b" else 0]
        loser_keys[item["id"]] = _claim_key(loser_side["claim"])
    if not loser_keys:
        return {}

    targets = set()
    for item in items:
        for side in item["sides"]:
            targets.add(side["target"])
        for entry in item["related"]:
            targets.add(entry["target"])
    texts = {}
    for target in targets:
        text = corpus.text_for(target, target)
        if text is not None:
            texts[target] = text

    remaining = {contradiction_id: 0 for contradiction_id in loser_keys}
    for text in texts.values():
        for line in text.split("\n"):
            claim = contradictions_unit.extract_claim(line)
            if claim is None:
                continue
            key = _claim_key(claim)
            for contradiction_id, loser_key in loser_keys.items():
                if key == loser_key:
                    remaining[contradiction_id] += 1

    embedding_keys = (
        "embedding_model",
        "embedding_chunk_chars",
        "embedding_pca_components",
        "embedding_top_k",
        "embedding_relative_margin",
        "embedding_min_similarity",
    )
    if all(_config_get(config, key) is not None for key in embedding_keys):
        documents = [{"target": target, "text": text} for target, text in texts.items()]
        try:
            redetected = contradictions_unit.process({"documents": documents}, config)
        except ValueError:
            redetected = None
        if redetected is not None:
            for redetected_item in redetected["items"]:
                redetected_keys = {
                    _claim_key(side["claim"]) for side in redetected_item["sides"]
                }
                for contradiction_id, loser_key in loser_keys.items():
                    if loser_key in redetected_keys:
                        remaining[contradiction_id] += 1
    return remaining


def process(payload, config):
    """resolutions と contradictions から書き換えを行い fix_record を返す。"""
    if not isinstance(payload, dict):
        raise ValueError("入力は dict でなければなりません")
    resolutions = payload.get("resolutions")
    contradictions = payload.get("contradictions")
    if resolutions is None:
        raise ValueError("入力に resolutions がありません")
    if contradictions is None:
        raise ValueError("入力に contradictions がありません")
    contracts.validate_resolutions(resolutions)
    contracts.validate_contradictions(contradictions)

    resolution_by_id = {}
    for entry in resolutions["items"]:
        contradiction_id = entry["contradiction_id"]
        if contradiction_id in resolution_by_id:
            raise ValueError(f"判定が重複しています: {contradiction_id!r}")
        resolution_by_id[contradiction_id] = entry

    corpus = _Corpus(config)
    # 実行前の全体検証：全対象が基点配下に解決できること（fail-closed）。
    for item in contradictions["items"]:
        if item["id"] not in resolution_by_id:
            raise ValueError(f"相反 {item['id']!r} への判定がありません")
        for side in item["sides"]:
            corpus.path_for(side["target"], item["id"])
        for entry in item["related"]:
            corpus.path_for(entry["target"], item["id"])

    results = []
    for item in contradictions["items"]:
        resolution = resolution_by_id[item["id"]]
        loser_side = (
            item["sides"][1] if resolution.get("winner") == "a" else item["sides"][0]
        )
        if resolution["status"] == "escalate":
            outcome = "escalated"
        elif not _same_repository(item):
            # 別リポジトリにまたがる相反は自動修正せず本人行きにする。
            outcome = "escalated"
        else:
            outcome = _fix_one(item, resolution, corpus)
        results.append(
            {
                "contradiction_id": item["id"],
                "target": loser_side["target"],
                "result": outcome,
                "_winner": resolution.get("winner"),
            }
        )

    remaining_by_id = _residual_per_item(
        contradictions["items"], results, corpus, config
    )
    remaining = sum(remaining_by_id.values())
    for result in results:
        if (
            result["result"] == "fixed"
            and remaining_by_id.get(result["contradiction_id"], 0) > 0
        ):
            result["result"] = "failed"

    fixed_count = sum(1 for result in results if result["result"] == "fixed")
    record = {
        "kind": "fix_record",
        "version": 1,
        "fixed_at": datetime.date.today().isoformat(),
        "items": [
            {
                "contradiction_id": result["contradiction_id"],
                "target": result["target"],
                "result": result["result"],
            }
            for result in results
        ],
        "counts": {"total": len(results), "fixed": fixed_count},
        "residual_check": {"performed": True, "remaining": remaining},
        "requires_preservation_refresh": fixed_count > 0,
    }
    contracts.validate_fix_record(record)
    return record


if __name__ == "__main__":
    raise SystemExit(run_cli(process))
