"""Issue #2 acceptance tests -- SPEC §10.1-§10.3 / §10.6 (C5-C9).

Written from docs/SPEC.md §10 only (test-first).  The clarifications
applied here:

* Guard 4 (C7) is only "not a table row / not a numbered-list item".
  A loser sentence that is the only sentence of its section (or of
  its document) is NOT a guard failure on that account.
* Partial replacement (C7) is only available when BOTH the winner
  and the loser claims are numeric (``value`` form).  When the
  winner is a ``no_limit`` claim and the delete guards fail, the
  outcome is ``escalated``, never a partial replacement.

contradictions tests reuse the deterministic fake-embeddings swap
from test_contradictions.py; fix tests run against real files in a
temporary git repository, as in test_fix.py.
"""

import copy
import re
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

# ---------------------------------------------------------------------------
# Fake embeddings (same swap pattern as test_contradictions.py)
# ---------------------------------------------------------------------------

_TOPIC_GROUPS = (
    ("絞", "審査", "企画"),
    ("会議", "開催"),
    ("確認", "待"),
    ("予算", "円"),
    ("報告", "週"),
)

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
    monkeypatch.setattr(embeddings, "pca_reduce", lambda vectors, n: vectors)
    return embeddings


def _doc(target, text, **extra):
    document = {"target": target, "text": text}
    document.update(extra)
    return document


def _statement_doc(target, statement, filler=FILLER_REPORT, heading="企画", **extra):
    text = f"# {heading}\n\n{statement}\n\n## 補足\n\n{filler}\n"
    return _doc(target, text, **extra)


def _detect(unit, documents, **extra):
    contradictions = unit("contradictions")
    payload = {"documents": documents}
    payload.update(extra)
    return contradictions.process(payload, dict(EMBEDDING_CONFIG))


def _claims_by_literal(result):
    assert len(result["items"]) == 1
    sides = result["items"][0]["sides"]
    return {side["claim"]["literal"]: side["claim"] for side in sides}


# ===========================================================================
# C5 -- per (denominator) and time-unit normalisation (§10.1)
# ===========================================================================

MEETING_DAY = "会議は1日あたり3回開催する。"
MEETING_HOUR = "会議は1時間あたり3回開催する。"
MEETING_DAY_24H = "会議は24時間あたり3回開催する。"


def test_c5_per_is_extracted_with_literal(unit, fake_embeddings):
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", MEETING_DAY, heading="会議"),
            _statement_doc(
                "docs/b.md", MEETING_HOUR, filler=FILLER_BUDGET, heading="会議"
            ),
        ],
    )
    claims = _claims_by_literal(result)
    assert set(claims) == {"1日あたり3回", "1時間あたり3回"}
    day = claims["1日あたり3回"]
    assert day["form"] == "value"
    assert day["value"] == 3
    assert day["unit"] == "回"
    assert day["per"] == {"value": 1, "unit": "日"}
    hour = claims["1時間あたり3回"]
    assert hour["value"] == 3
    assert hour["unit"] == "回"
    assert hour["per"] == {"value": 1, "unit": "時間"}


def test_c5_same_value_with_different_per_is_a_contradiction(
    unit, fake_embeddings
):
    # Same numeric value (3回), different denominator -> contradiction.
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", MEETING_DAY, heading="会議"),
            _statement_doc(
                "docs/b.md", MEETING_HOUR, filler=FILLER_BUDGET, heading="会議"
            ),
        ],
    )
    assert len(result["items"]) == 1


def test_c5_equivalent_per_after_normalisation_is_not_a_contradiction(
    unit, fake_embeddings
):
    # 1日 == 24時間 after conversion to seconds, so the per values
    # agree and there is nothing contradictory.
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", MEETING_DAY, heading="会議"),
            _statement_doc(
                "docs/b.md", MEETING_DAY_24H, filler=FILLER_BUDGET, heading="会議"
            ),
        ],
    )
    assert result["items"] == []


def test_c5_per_literal_includes_max_prefix(unit, fake_embeddings):
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", "企画は1日あたり最大3件に絞って上長審査へ進める。"),
            _statement_doc(
                "docs/b.md",
                "企画は1日あたり最大5件に絞って上長審査へ進める。",
                filler=FILLER_BUDGET,
            ),
        ],
    )
    claims = _claims_by_literal(result)
    assert set(claims) == {"1日あたり最大3件", "1日あたり最大5件"}
    assert claims["1日あたり最大3件"]["per"] == {"value": 1, "unit": "日"}
    assert claims["1日あたり最大3件"]["value"] == 3
    assert claims["1日あたり最大3件"]["unit"] == "件"


def test_c5_claim_without_per_has_per_none(unit, fake_embeddings):
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", "企画は最大3件に絞って上長審査へ進める。"),
            _statement_doc(
                "docs/b.md",
                "企画は最大5件に絞って上長審査へ進める。",
                filler=FILLER_BUDGET,
            ),
        ],
    )
    claims = _claims_by_literal(result)
    assert set(claims) == {"最大3件", "最大5件"}
    for claim in claims.values():
        assert claim["per"] is None


def test_c5_60_seconds_and_1_minute_are_not_a_contradiction(
    unit, fake_embeddings
):
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", "確認は60秒待つ。", heading="確認"),
            _statement_doc(
                "docs/b.md", "確認は1分待つ。", filler=FILLER_BUDGET, heading="確認"
            ),
        ],
    )
    assert result["items"] == []


def test_c5_3_minutes_and_60_seconds_are_a_contradiction(
    unit, fake_embeddings
):
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", "確認は3分待つ。", heading="確認"),
            _statement_doc(
                "docs/b.md", "確認は60秒待つ。", filler=FILLER_BUDGET, heading="確認"
            ),
        ],
    )
    assert len(result["items"]) == 1


def test_c5_output_keeps_original_value_and_unit_notation(
    unit, fake_embeddings
):
    # Normalisation to seconds happens only inside the claim key;
    # the exchanged value/unit stay exactly as written in the text.
    result = _detect(
        unit,
        [
            _statement_doc("docs/a.md", "確認は3分待つ。", heading="確認"),
            _statement_doc(
                "docs/b.md", "確認は60秒待つ。", filler=FILLER_BUDGET, heading="確認"
            ),
        ],
    )
    claims = _claims_by_literal(result)
    assert claims["3分"]["value"] == 3
    assert claims["3分"]["unit"] == "分"
    assert claims["60秒"]["value"] == 60
    assert claims["60秒"]["unit"] == "秒"


# ===========================================================================
# C6 -- resolve direction: no majority vote, dated runtime priority (§10.2)
# ===========================================================================


def _rclaim(form, value, unit_, per=None):
    return {"form": form, "value": value, "unit": unit_, "literal": "x", "per": per}


def _rcontradictions(support_a=1, support_b=1, modified_a=None, modified_b=None,
                     claim_a=None, claim_b=None):
    return {
        "kind": "contradictions",
        "version": 1,
        "suppressed_count": 0,
        "items": [
            {
                "id": "contra-1",
                "type": "cross_section",
                "sides": [
                    {
                        "target": "docs/a.md",
                        "section": "企画",
                        "line": 3,
                        "claim": claim_a or _rclaim("value", 3, "件"),
                    },
                    {
                        "target": "docs/b.md",
                        "section": "企画",
                        "line": 3,
                        "claim": claim_b or _rclaim("value", 5, "件"),
                    },
                ],
                "similarity": 0.9,
                "support": {"a": support_a, "b": support_b},
                "related": [],
                "modified_days_ago": {"a": modified_a, "b": modified_b},
            }
        ],
    }


def _resolve(unit, contradictions, **extra):
    resolve = unit("resolve")
    payload = {"contradictions": contradictions}
    payload.update(extra)
    result = resolve.process(payload, {})
    assert result["kind"] == "resolutions"
    assert result["version"] == 1
    assert len(result["items"]) == 1
    return result["items"][0]


def _evidence_claim(value, unit_="件", per=None, form="value"):
    claim = {"form": form, "value": value, "unit": unit_}
    if per is not None:
        claim["per"] = per
    return claim


def test_c6_skewed_support_without_evidence_escalates(unit):
    item = _resolve(unit, _rcontradictions(support_a=1, support_b=5))
    assert item["status"] == "escalate"
    assert item["winner"] is None
    assert item["basis"] is None


def test_c6_recency_alone_does_not_decide(unit):
    # Newer on one side only (modified 2 days ago vs 30) is not
    # decisive evidence either -- escalate.
    item = _resolve(
        unit, _rcontradictions(support_a=1, support_b=1, modified_a=30, modified_b=2)
    )
    assert item["status"] == "escalate"
    assert item["winner"] is None
    assert item["basis"] is None


def test_c6_skewed_support_and_recency_together_still_escalate(unit):
    item = _resolve(
        unit, _rcontradictions(support_a=4, support_b=1, modified_a=1, modified_b=40)
    )
    assert item["status"] == "escalate"
    assert item["winner"] is None
    assert item["basis"] is None


def test_c6_conversation_decides_in_the_usual_case(unit):
    item = _resolve(
        unit,
        _rcontradictions(support_a=1, support_b=3),
        conversation_records=[
            {"date": "2026-11-20", "claim": _evidence_claim(3)}
        ],
    )
    assert item["status"] == "decided"
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_c6_conversation_beats_undated_runtime(unit):
    item = _resolve(
        unit,
        _rcontradictions(),
        conversation_records=[
            {"date": "2026-11-20", "claim": _evidence_claim(3)}
        ],
        runtime_facts=[{"claim": _evidence_claim(5)}],
    )
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_c6_newer_dated_runtime_beats_conversation(unit):
    item = _resolve(
        unit,
        _rcontradictions(),
        conversation_records=[
            {"date": "2026-11-20", "claim": _evidence_claim(3)}
        ],
        runtime_facts=[
            {"date": "2026-11-25", "claim": _evidence_claim(5)}
        ],
    )
    assert item["status"] == "decided"
    assert item["winner"] == "b"
    assert item["basis"] == "runtime"


def test_c6_older_dated_runtime_does_not_beat_conversation(unit):
    item = _resolve(
        unit,
        _rcontradictions(),
        conversation_records=[
            {"date": "2026-11-20", "claim": _evidence_claim(3)}
        ],
        runtime_facts=[
            {"date": "2026-11-10", "claim": _evidence_claim(5)}
        ],
    )
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_c6_newer_runtime_split_on_latest_date_falls_back_to_conversation(unit):
    # The newest runtime date supports both sides, so it does not
    # decide uniquely; the conversation record then decides.
    item = _resolve(
        unit,
        _rcontradictions(),
        conversation_records=[
            {"date": "2026-11-20", "claim": _evidence_claim(3)}
        ],
        runtime_facts=[
            {"date": "2026-11-25", "claim": _evidence_claim(5)},
            {"date": "2026-11-25", "claim": _evidence_claim(3)},
        ],
    )
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_c6_dated_runtime_decides_without_conversation(unit):
    item = _resolve(
        unit,
        _rcontradictions(support_a=3, support_b=1),
        runtime_facts=[
            {"date": "2026-11-25", "claim": _evidence_claim(5)}
        ],
    )
    assert item["winner"] == "b"
    assert item["basis"] == "runtime"


def test_c6_same_day_conversation_on_both_sides_escalates_despite_support(unit):
    item = _resolve(
        unit,
        _rcontradictions(support_a=1, support_b=4),
        conversation_records=[
            {"date": "2026-11-20", "claim": _evidence_claim(3)},
            {"date": "2026-11-20", "claim": _evidence_claim(5)},
        ],
    )
    assert item["status"] == "escalate"
    assert item["winner"] is None
    assert item["basis"] is None


def test_c6_evidence_matching_uses_normalised_time_key(unit):
    # Sides are 60秒 (a) vs 3分 (b); a conversation record saying
    # 1分 supports side a through the seconds-normalised key.
    contra = _rcontradictions(
        claim_a=_rclaim("value", 60, "秒"),
        claim_b=_rclaim("value", 3, "分"),
    )
    item = _resolve(
        unit,
        contra,
        conversation_records=[
            {"date": "2026-11-20", "claim": _evidence_claim(1, "分")}
        ],
    )
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_c6_evidence_matching_uses_normalised_per_key(unit):
    # Sides are 1日あたり3回 (a) vs 1時間あたり3回 (b); a record
    # with per 24時間 (= 1日) and value 3回 supports side a.
    contra = _rcontradictions(
        claim_a=_rclaim("value", 3, "回", per={"value": 1, "unit": "日"}),
        claim_b=_rclaim("value", 3, "回", per={"value": 1, "unit": "時間"}),
    )
    item = _resolve(
        unit,
        contra,
        conversation_records=[
            {
                "date": "2026-11-20",
                "claim": _evidence_claim(
                    3, "回", per={"value": 24, "unit": "時間"}
                ),
            }
        ],
    )
    assert item["winner"] == "a"
    assert item["basis"] == "conversation"


def test_c6_basis_is_only_conversation_or_runtime(unit):
    scenarios = [
        {},
        {"conversation_records": [{"date": "2026-11-20", "claim": _evidence_claim(3)}]},
        {"runtime_facts": [{"claim": _evidence_claim(5)}]},
        {
            "conversation_records": [
                {"date": "2026-11-20", "claim": _evidence_claim(3)}
            ],
            "runtime_facts": [
                {"date": "2026-11-25", "claim": _evidence_claim(5)}
            ],
        },
    ]
    for extra in scenarios:
        item = _resolve(
            unit, _rcontradictions(support_a=1, support_b=9), **extra
        )
        assert item["basis"] in ("conversation", "runtime", None)
        assert item["basis"] not in ("consistency", "recency", "support")


# ===========================================================================
# C7 / C8 -- fix: delete first, partial replacement fallback (§10.3)
# ===========================================================================


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "test")
    return repo


def _commit_file(repo, relative, text):
    path = repo / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(repo, "add", relative)
    _git(repo, "commit", "-q", "-m", "fixture")
    return path


WINNER_TEXT = "企画は最大5件に絞って上長審査へ進める。"
LOSER_TEXT = "企画は最大3件に絞って上長審査へ進める。"
NO_LIMIT_TEXT = "企画考案と上長審査では、案を絞らない。"


def _fclaim(form, value, unit_, literal, per=None):
    return {
        "form": form,
        "value": value,
        "unit": unit_,
        "literal": literal,
        "per": per,
    }


WINNER_CLAIM = _fclaim("value", 5, "件", "最大5件")
LOSER_CLAIM = _fclaim("value", 3, "件", "最大3件")
NO_LIMIT_CLAIM = _fclaim("no_limit", None, None, "絞らない")


def _fcontradictions(winner_claim=WINNER_CLAIM, loser_claim=LOSER_CLAIM,
                     winner_line=3, loser_line=3, related=None):
    return {
        "kind": "contradictions",
        "version": 1,
        "suppressed_count": 0,
        "items": [
            {
                "id": "contra-1",
                "type": "cross_section",
                "sides": [
                    {
                        "target": "docs/b.md",
                        "section": "企画",
                        "line": winner_line,
                        "claim": copy.deepcopy(winner_claim),
                    },
                    {
                        "target": "docs/a.md",
                        "section": "企画",
                        "line": loser_line,
                        "claim": copy.deepcopy(loser_claim),
                    },
                ],
                "similarity": 0.9,
                "support": {"a": 1, "b": 1},
                "modified_days_ago": {"a": 1, "b": 30},
                "related": related or [],
            }
        ],
    }


def _fresolutions(status="decided", winner="a", basis="conversation"):
    return {
        "kind": "resolutions",
        "version": 1,
        "items": [
            {
                "contradiction_id": "contra-1",
                "status": status,
                "winner": winner,
                "basis": basis,
                "reason": "テスト用の判定",
            }
        ],
    }


def _run_fix(unit, git_repo, contradictions=None, resolutions=None):
    fix = unit("fix")
    result = fix.process(
        {
            "resolutions": resolutions or _fresolutions(),
            "contradictions": contradictions or _fcontradictions(),
        },
        {"execute_root": str(git_repo)},
    )
    assert result["kind"] == "fix_record"
    assert len(result["items"]) == 1
    return result


def _setup_delete_ready(git_repo):
    """Loser as a bullet line; winner as a paragraph in another file.

    Satisfies all four delete guards: the winner claim stays in the
    corpus, the loser line holds exactly one (loser) claim, it has
    no link and is a bullet item, and it is neither a table row nor
    a numbered-list item.
    """
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n- {LOSER_TEXT}\n")
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")


# --- C7: delete as the basic form -----------------------------------------


def test_c7_delete_when_all_guards_pass(unit, git_repo):
    _setup_delete_ready(git_repo)
    result = _run_fix(unit, git_repo)
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "delete"
    assert result["counts"] == {"total": 1, "fixed": 1}
    assert result["residual_check"]["remaining"] == 0
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    # The whole loser line is gone -- it is NOT rewritten to the
    # winner sentence (duplicating the rule would raise entropy).
    assert LOSER_TEXT not in updated
    assert WINNER_TEXT not in updated
    assert "最大3件" not in updated
    winner = (git_repo / "docs/b.md").read_text(encoding="utf-8")
    assert WINNER_TEXT in winner


def test_c7_delete_also_removes_related_loser_lines(unit, git_repo):
    _setup_delete_ready(git_repo)
    _commit_file(git_repo, "docs/c.md", f"# 企画\n\n- {LOSER_TEXT}\n")
    related = [{"target": "docs/c.md", "line": 3, "side": "b"}]
    result = _run_fix(
        unit, git_repo, contradictions=_fcontradictions(related=related)
    )
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "delete"
    updated = (git_repo / "docs/c.md").read_text(encoding="utf-8")
    assert LOSER_TEXT not in updated
    assert "最大3件" not in updated


def test_c7_delete_allowed_when_loser_is_only_sentence_in_section(
    unit, git_repo
):
    # Clarification: emptying a section is not structural damage;
    # guard 4 only covers table rows and numbered-list items.
    _commit_file(
        git_repo,
        "docs/a.md",
        f"# 企画\n\n- {LOSER_TEXT}\n\n## 補足\n\n{FILLER_REPORT}\n",
    )
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    result = _run_fix(unit, git_repo)
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "delete"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert LOSER_TEXT not in updated
    assert FILLER_REPORT in updated


def test_c7_delete_allowed_when_loser_is_only_sentence_in_document(
    unit, git_repo
):
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n- {LOSER_TEXT}\n")
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    result = _run_fix(unit, git_repo)
    assert result["items"][0]["result"] == "fixed"
    assert result["items"][0]["method"] == "delete"


def test_c7_no_limit_winner_deletes_loser_when_guards_pass(unit, git_repo):
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n- {LOSER_TEXT}\n")
    _commit_file(git_repo, "docs/b.md", f"# 進め方\n\n{NO_LIMIT_TEXT}\n")
    result = _run_fix(
        unit,
        git_repo,
        contradictions=_fcontradictions(winner_claim=NO_LIMIT_CLAIM),
    )
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "delete"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert LOSER_TEXT not in updated


# --- C7: partial replacement fallback --------------------------------------


def test_c7_partial_replace_when_loser_line_has_a_link(unit, git_repo):
    loser_with_link = f"- {LOSER_TEXT} [詳細](https://example.invalid/detail)"
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n{loser_with_link}\n")
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    result = _run_fix(unit, git_repo)
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "partial_replace"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    # Only the claim literal is swapped; the rest of the line,
    # including the link, is untouched.
    assert "最大5件" in updated
    assert "最大3件" not in updated
    assert "[詳細](https://example.invalid/detail)" in updated
    assert "上長審査へ進める" in updated


def test_c7_partial_replace_when_line_has_two_claims(unit, git_repo):
    two_claims = "- 企画は最大3件に絞って上長審査へ進め、予算は最大300円とする。"
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n{two_claims}\n")
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    result = _run_fix(unit, git_repo)
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "partial_replace"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert "最大5件" in updated
    assert "最大3件" not in updated
    # The other claim on the same line is not touched.
    assert "最大300円" in updated


def test_c7_partial_replace_when_loser_line_is_a_table_row(unit, git_repo):
    _commit_file(
        git_repo,
        "docs/a.md",
        "# 企画\n\n| 項目 | 上限 |\n| 企画 | 最大3件 |\n",
    )
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    result = _run_fix(
        unit, git_repo, contradictions=_fcontradictions(loser_line=4)
    )
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "partial_replace"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert "| 企画 | 最大5件 |" in updated


def test_c7_partial_replace_when_loser_line_is_a_numbered_item(
    unit, git_repo
):
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n1. {LOSER_TEXT}\n")
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    result = _run_fix(unit, git_repo)
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "partial_replace"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert f"1. {WINNER_TEXT}" in updated


def test_c7_partial_replace_when_line_is_not_an_independent_paragraph(
    unit, git_repo
):
    # The loser line sits inside a paragraph block (no blank lines
    # around it) and is not a bullet item -> guard 3 fails.
    text = (
        "# 企画\n\n"
        "企画会議の進め方は次のとおりとする。\n"
        f"{LOSER_TEXT}\n"
        "この進め方は全員に適用する。\n"
    )
    _commit_file(git_repo, "docs/a.md", text)
    _commit_file(git_repo, "docs/b.md", f"# 企画\n\n{WINNER_TEXT}\n")
    result = _run_fix(
        unit, git_repo, contradictions=_fcontradictions(loser_line=4)
    )
    item = result["items"][0]
    assert item["result"] == "fixed"
    assert item["method"] == "partial_replace"
    updated = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert WINNER_TEXT in updated
    assert "この進め方は全員に適用する" in updated


# --- C7: escalate when neither delete nor partial replacement works --------


def test_c7_no_limit_winner_with_link_loser_escalates(unit, git_repo):
    # Clarification: partial replacement needs BOTH sides numeric.
    # With a no_limit winner and a delete guard failure (link on
    # the loser line) there is no partial fallback -> escalated.
    loser_with_link = f"- {LOSER_TEXT} [詳細](https://example.invalid/detail)"
    _commit_file(git_repo, "docs/a.md", f"# 企画\n\n{loser_with_link}\n")
    _commit_file(git_repo, "docs/b.md", f"# 進め方\n\n{NO_LIMIT_TEXT}\n")
    result = _run_fix(
        unit,
        git_repo,
        contradictions=_fcontradictions(winner_claim=NO_LIMIT_CLAIM),
    )
    item = result["items"][0]
    assert item["result"] == "escalated"
    assert item["method"] is None
    assert result["counts"]["fixed"] == 0
    unchanged = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert loser_with_link in unchanged


def test_c7_method_is_null_for_non_fixed_results(unit, git_repo):
    _setup_delete_ready(git_repo)
    result = _run_fix(
        unit,
        git_repo,
        resolutions=_fresolutions(status="escalate", winner=None, basis=None),
    )
    item = result["items"][0]
    assert item["result"] == "escalated"
    assert item["method"] is None
    unchanged = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert LOSER_TEXT in unchanged


# --- C8: only conversation / runtime decided items are auto-fixed ----------


def test_c8_runtime_basis_is_auto_fixed(unit, git_repo):
    _setup_delete_ready(git_repo)
    result = _run_fix(
        unit, git_repo, resolutions=_fresolutions(basis="runtime")
    )
    assert result["items"][0]["result"] == "fixed"
    assert result["items"][0]["method"] == "delete"


@pytest.mark.parametrize("basis", ["consistency", "recency"])
def test_c8_other_basis_decided_is_escalated_by_fix(unit, git_repo, basis):
    _setup_delete_ready(git_repo)
    result = _run_fix(
        unit, git_repo, resolutions=_fresolutions(basis=basis)
    )
    item = result["items"][0]
    assert item["result"] == "escalated"
    assert item["method"] is None
    assert result["counts"]["fixed"] == 0
    assert result["requires_preservation_refresh"] is False
    unchanged = (git_repo / "docs/a.md").read_text(encoding="utf-8")
    assert LOSER_TEXT in unchanged


# ===========================================================================
# C9 -- suppressed_pairs whitelist (§10.1)
# ===========================================================================

RULE_3 = "企画は最大3件に絞って上長審査へ進める。"
RULE_5 = "企画は最大5件に絞って上長審査へ進める。"


def _suppressed_claim(value, unit_, literal, per=None, form="value"):
    return {
        "form": form,
        "value": value,
        "unit": unit_,
        "literal": literal,
        "per": per,
    }


CLAIM_3 = _suppressed_claim(3, "件", "最大3件")
CLAIM_5 = _suppressed_claim(5, "件", "最大5件")


def _pair_documents():
    return [
        _statement_doc("docs/a.md", RULE_3),
        _statement_doc("docs/b.md", RULE_5, filler=FILLER_BUDGET),
    ]


def test_c9_suppressed_pair_is_not_detected_and_is_counted(
    unit, fake_embeddings
):
    result = _detect(
        unit,
        _pair_documents(),
        suppressed_pairs=[{"a": copy.deepcopy(CLAIM_3), "b": copy.deepcopy(CLAIM_5)}],
    )
    assert result["items"] == []
    assert result["suppressed_count"] == 1


def test_c9_suppressed_pair_order_does_not_matter(unit, fake_embeddings):
    result = _detect(
        unit,
        _pair_documents(),
        suppressed_pairs=[{"a": copy.deepcopy(CLAIM_5), "b": copy.deepcopy(CLAIM_3)}],
    )
    assert result["items"] == []
    assert result["suppressed_count"] == 1


def test_c9_suppressed_count_is_always_present(unit, fake_embeddings):
    without = _detect(unit, _pair_documents())
    assert without["suppressed_count"] == 0
    assert len(without["items"]) == 1
    empty = _detect(unit, [])
    assert empty["items"] == []
    assert empty["suppressed_count"] == 0


def test_c9_non_matching_suppressed_pair_does_not_suppress(
    unit, fake_embeddings
):
    other = _suppressed_claim(7, "件", "最大7件")
    result = _detect(
        unit,
        _pair_documents(),
        suppressed_pairs=[{"a": copy.deepcopy(CLAIM_3), "b": other}],
    )
    assert len(result["items"]) == 1
    assert result["suppressed_count"] == 0


def test_c9_suppression_matches_by_normalised_claim_key(unit, fake_embeddings):
    # The detected loser is written 60秒; the suppression entry
    # writes the same claim as 1分.  Keys match after conversion.
    documents = [
        _statement_doc("docs/a.md", "確認は3分待つ。", heading="確認"),
        _statement_doc(
            "docs/b.md", "確認は60秒待つ。", filler=FILLER_BUDGET, heading="確認"
        ),
    ]
    suppressed = [
        {
            "a": _suppressed_claim(3, "分", "3分"),
            "b": _suppressed_claim(1, "分", "1分"),
        }
    ]
    result = _detect(unit, documents, suppressed_pairs=suppressed)
    assert result["items"] == []
    assert result["suppressed_count"] == 1


@pytest.mark.parametrize(
    "bad_suppressed",
    [
        "not-a-list",
        {"a": CLAIM_3, "b": CLAIM_5},
        [{"a": CLAIM_3}],
        [{"b": CLAIM_5}],
        [{"a": "最大3件", "b": CLAIM_5}],
        [{"a": CLAIM_3, "b": None}],
        [42],
    ],
)
def test_c9_invalid_suppressed_pairs_raise_value_error(
    unit, fake_embeddings, bad_suppressed
):
    with pytest.raises(ValueError):
        _detect(unit, _pair_documents(), suppressed_pairs=bad_suppressed)
