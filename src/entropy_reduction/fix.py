"""第3層：相反の解消と残存確認（SPEC §10.3 / C2 / C3 / C7 / C8）.

入力は ``resolutions`` と ``contradictions``。対象ファイルの実体
は設定 ``execute_root``／``execute_target_bases`` の2段解決
（§7.3 と同じ）でディスクから読む。

- 自動修正の対象は、decided かつ basis が ``conversation``／
  ``runtime``（機械検証できる確定的な根拠）の相反だけとする。
  それ以外の decided は ``escalated`` とする（C8）。
- 解消の基本形は削除：負け側の文の行（主対象と ``related`` の
  負け側関連文）を削除する。削除は4層ガード（①存在保証
  ②単一主張 ③文脈・参照の独立性 ④Markdown 構造の整合性）を
  全て満たす場合に限る。満たさなければ、双方が数値主張の場合
  に限り主張リテラルだけの部分置換へフォールバックし、それも
  できない場合は ``escalated`` とする（C7）。
  編集位置は検出時の行番号と主張キーで特定し（同一ラン内の
  削除による行ずれは補正する）、行の主張が検出時と食い違う
  場合は推測で書き換えず ``failed`` とする。
- git ガード：書き換え対象ファイルのいずれかが git の追跡対象
  でなければ、その相反は ``skipped_not_in_git`` とする。
- リポジトリ境界ガード：関係ファイルが別リポジトリにまたがる
  相反は、decided でも自動修正せず ``escalated``（本人行き）と
  する。自動修正は同一リポジトリ内のみ。
- escalate の相反は書き換えず ``escalated`` とする。
- 解消後は対象コーパスを再検索し、負け側の主張が主張として
  抽出できる形で残っていないことを相反ごとに確認する（残存
  確認）。埋め込み設定が揃っていれば contradictions の再検出も
  併せて行う。

対象が基点の配下から外れる場合、判定の無い・重複する相反が
ある場合は、実行前に全体を ValueError で拒否する（fail-closed）。
"""

import bisect
import datetime
import re
import subprocess
from pathlib import Path

from . import contracts
from . import contradictions as contradictions_unit
from .cli import run_cli
from .execute import has_unstaged_changes

_PREFIX_RE = re.compile(r"^(\s*(?:[-*+]\s+|\d+[.、]\s+)?)(.*)$")
_NUMBERED_PREFIX_RE = re.compile(r"^\s*\d+[.、]\s+")
_BULLET_PREFIX_RE = re.compile(r"^\s*[-*+]\s+")
_HEADING_LINE_RE = re.compile(r"^#{1,6}\s")

# 自動修正してよい方向判定の根拠（機械検証できる確定的な根拠）。
_AUTO_FIX_BASES = frozenset({"conversation", "runtime"})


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
        # target -> このランで削除した元の行番号の列（行ずれ補正用）。
        self._deleted = {}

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

    def adjusted_line(self, target, line_number):
        """検出時の行番号を、同一ラン内の削除を補正した現在行番号にする。"""
        deleted = self._deleted.get(target, [])
        return line_number - sum(1 for entry in deleted if entry < line_number)

    def register_deletions(self, target, line_numbers):
        """削除した元の行番号を記録する（後続の相反の補正に使う）。"""
        entries = self._deleted.setdefault(target, [])
        for line_number in line_numbers:
            bisect.insort(entries, line_number)


def _line_claim(line):
    """行（箇条書き記号を除いた本文）から主張を抽出する。"""
    _, body = _split_prefix(line)
    return contradictions_unit.extract_claim(body)


def _line_claim_key(line):
    claim = _line_claim(line)
    if claim is None:
        return None
    return contradictions_unit.claim_key(claim)


def _is_boundary_line(line):
    """削除で段落が結合しない境界行（空行・見出し・フェンス）か。"""
    stripped = line.strip()
    return (
        stripped == ""
        or stripped.startswith("```")
        or _HEADING_LINE_RE.match(line) is not None
    )


def _delete_guards_pass(point, winner_point):
    """削除の4層ガード（§10.3）を1編集点について判定する。

    ①存在保証は呼び出し側で勝ち側の行の存続を確認する形で担保し、
    ここでは勝ち側の行自体が削除対象に含まれないこと（①の一部）
    と、②単一主張 ③文脈・参照の独立性 ④Markdown 構造を見る。
    """
    target, line_number, _, raw, claim, lines, index = point
    if (target, line_number) == winner_point:
        return False
    # ② 単一主張：主張リテラルを取り除いた残りから主張が出ない。
    _, body = _split_prefix(raw)
    rest = body.replace(claim["literal"], "", 1)
    if contradictions_unit.extract_claim(rest) is not None:
        return False
    # ③ 文脈・参照の独立性：リンクを含まず、箇条書きの項目か、
    # 前後が境界行である独立した段落行であること。
    if "](" in raw or "][" in raw:
        return False
    if _BULLET_PREFIX_RE.match(raw) is None:
        previous_ok = index == 0 or _is_boundary_line(lines[index - 1])
        next_ok = index + 1 >= len(lines) or _is_boundary_line(lines[index + 1])
        if not (previous_ok and next_ok):
            return False
    # ④ Markdown 構造：表の行でも番号つきリストの項目でもない。
    if "|" in raw:
        return False
    if _NUMBERED_PREFIX_RE.match(raw) is not None:
        return False
    return True


def _fix_one(item, resolution, corpus, unstaged):
    """1件の相反を解消する。(結果, method) を返す。"""
    winner_name = resolution["winner"]
    loser_name = "b" if winner_name == "a" else "a"
    winner_side = item["sides"][0 if winner_name == "a" else 1]
    loser_side = item["sides"][1 if winner_name == "a" else 0]
    winner_key = contradictions_unit.claim_key(winner_side["claim"])
    loser_key = contradictions_unit.claim_key(loser_side["claim"])

    edit_points = [(loser_side["target"], loser_side["line"])]
    for entry in item["related"]:
        if entry["side"] == loser_name:
            edit_points.append((entry["target"], entry["line"]))

    # git ガード：書き換え対象の全ファイルが追跡対象であること。
    for target, _ in edit_points:
        path = corpus.path_for(target, target)
        if path.exists() and not _is_git_tracked(path):
            return "skipped_not_in_git", None
        if path in unstaged:
            return "skipped_uncommitted", None

    # 勝ち側の行を現在のファイルで確認する（①存在保証の土台）。
    winner_lines = corpus.lines_for(winner_side["target"], winner_side["target"])
    if winner_lines is None:
        return "failed", None
    winner_index = corpus.adjusted_line(winner_side["target"], winner_side["line"]) - 1
    if not (0 <= winner_index < len(winner_lines)):
        return "failed", None
    winner_claim = _line_claim(winner_lines[winner_index])
    if (
        winner_claim is None
        or contradictions_unit.claim_key(winner_claim) != winner_key
    ):
        return "failed", None
    winner_literal = winner_claim["literal"]
    winner_point = (winner_side["target"], winner_side["line"])

    # 全編集点を検証する（1件でも主張キーが合わなければ failed）。
    points = []
    for target, line_number in edit_points:
        lines = corpus.lines_for(target, target)
        if lines is None:
            return "failed", None
        index = corpus.adjusted_line(target, line_number) - 1
        if not (0 <= index < len(lines)):
            return "failed", None
        raw = lines[index]
        claim = _line_claim(raw)
        if claim is None or contradictions_unit.claim_key(claim) != loser_key:
            return "failed", None
        points.append((target, line_number, index, raw, claim, lines, index))

    touched = set()
    if all(_delete_guards_pass(point, winner_point) for point in points):
        # 基本形：負け側の行を削除する（同じファイルは後ろから）。
        by_target = {}
        for target, line_number, index, _, _, _, _ in points:
            by_target.setdefault(target, []).append((line_number, index))
        for target, entries in by_target.items():
            lines = corpus.lines_for(target, target)
            for _, index in sorted(entries, key=lambda entry: -entry[1]):
                del lines[index]
            corpus.register_deletions(
                target, [line_number for line_number, _ in entries]
            )
            touched.add(target)
        for target in touched:
            corpus.write(target)
        return "fixed", "delete"

    # フォールバック：双方が数値主張の場合だけ主張リテラルを置換。
    if winner_claim["form"] == "value" and loser_side["claim"]["form"] == "value":
        for target, _, index, raw, claim, _, _ in points:
            corpus.lines_for(target, target)[index] = raw.replace(
                claim["literal"], winner_literal, 1
            )
            touched.add(target)
        for target in touched:
            corpus.write(target)
        return "fixed", "partial_replace"

    # 無制限主張が絡み削除ガードも満たさない場合は本人行き。
    return "escalated", None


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
        loser_keys[item["id"]] = contradictions_unit.claim_key(loser_side["claim"])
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
            key = contradictions_unit.claim_key(claim)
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
                    contradictions_unit.claim_key(side["claim"])
                    for side in redetected_item["sides"]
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
    paths = set()
    # 実行前の全体検証：全対象が基点配下に解決できること（fail-closed）。
    for item in contradictions["items"]:
        if item["id"] not in resolution_by_id:
            raise ValueError(f"相反 {item['id']!r} への判定がありません")
        for side in item["sides"]:
            paths.add(corpus.path_for(side["target"], item["id"]))
        for entry in item["related"]:
            paths.add(corpus.path_for(entry["target"], item["id"]))
    # 自分の書き込みを数えないよう、変更の有無は書き換え前に調べる。
    unstaged = {path for path in paths if path.exists() and has_unstaged_changes(path)}

    results = []
    for item in contradictions["items"]:
        resolution = resolution_by_id[item["id"]]
        loser_side = (
            item["sides"][1] if resolution.get("winner") == "a" else item["sides"][0]
        )
        if resolution["status"] == "escalate":
            outcome, method = "escalated", None
        elif resolution.get("basis") not in _AUTO_FIX_BASES:
            # 機械検証できる確定的な根拠が無い decided は自動修正
            # せず本人行きにする（C8）。
            outcome, method = "escalated", None
        elif not _same_repository(item):
            # 別リポジトリにまたがる相反は自動修正せず本人行きにする。
            outcome, method = "escalated", None
        else:
            outcome, method = _fix_one(item, resolution, corpus, unstaged)
        results.append(
            {
                "contradiction_id": item["id"],
                "target": loser_side["target"],
                "result": outcome,
                "method": method,
                "_winner": resolution.get("winner"),
            }
        )

    # 残存確認で failed に変わっても、書き換えた事実は残す（SPEC §10.3）。
    rewritten = any(result["result"] == "fixed" for result in results)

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
            result["method"] = None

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
                "method": result["method"],
            }
            for result in results
        ],
        "counts": {"total": len(results), "fixed": fixed_count},
        "residual_check": {"performed": True, "remaining": remaining},
        "requires_preservation_refresh": rewritten,
    }
    contracts.validate_fix_record(record)
    return record


if __name__ == "__main__":
    raise SystemExit(run_cli(process))
