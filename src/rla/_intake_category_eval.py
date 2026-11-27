"""Pure offline evaluation for a frozen P2 category rule table.

This module consumes bounded JSON bytes and returns a deterministic report.
It does not open files, inspect an intake workspace, use SQLite, or perform
any write operation. The scorer created by :func:`make_scorer` accepts only
the four permitted bibliographic fields; sample identity and gold labels are
kept outside that function.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable
from typing import Any

from . import _audit, _strict_json

RULES_KIND = "rla_intake_category_rules"
BENCHMARK_KIND = "rla_intake_category_benchmark"
REPORT_KIND = "rla_intake_category_eval_report"
VERIFICATION_KIND = "rla_intake_category_eval_verification"
SCHEMA_VERSION = 1
MAX_INPUT_BYTES = 1_048_576
MAX_REPORT_BYTES = 1_048_576
MAX_TOKEN_COUNT = 65_536
MAX_HITS = 2_048

_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_RULES_KEYS = frozenset({"kind", "schema_version", "categories"})
_CATEGORY_KEYS = frozenset({"key", "p2_name", "terms"})
_TERM_KEYS = frozenset({"key", "phrase"})
_BENCHMARK_KEYS = frozenset(
    {"kind", "schema_version", "evidence_kind", "split", "rules_sha256", "samples"}
)
_SAMPLE_KEYS = frozenset(
    {"id", "title", "abstract", "keywords", "journal", "gold"}
)
_WEIGHTS = (("title", 4), ("keywords", 3), ("abstract", 2), ("journal", 1))
GATES = {
    "min_samples": 4,
    "min_gold_per_category": 1,
    "min_precision_bp": 8000,
    "min_recall_bp": 8000,
    "min_exact_bp": 7500,
    "max_abstain_bp": 2500,
    "max_overlap_bp": 5000,
}


class CategoryEvalError(ValueError):
    """An input or derived evaluation violates the fixed v1 contract."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _exact_keys(value: Any, keys: frozenset[str]) -> bool:
    return isinstance(value, dict) and frozenset(value) == keys


def _text_is_valid(value: str, *, allow_separators: bool) -> bool:
    for character in value:
        if allow_separators and character in "\t\r\n":
            continue
        if unicodedata.category(character) in {"Cc", "Cf", "Cs", "Zl", "Zp"}:
            return False
    return True


def _valid_text(
    value: Any,
    minimum: int,
    maximum: int,
    *,
    allow_separators: bool,
) -> bool:
    return (
        isinstance(value, str)
        and minimum <= len(value) <= maximum
        and _text_is_valid(value, allow_separators=allow_separators)
    )


def _tokens(value: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    result: list[str] = []
    current: list[str] = []
    for character in normalized:
        category = unicodedata.category(character)
        if category[0] in {"L", "N"}:
            current.append(character)
        elif category[0] == "M" and current:
            current.append(character)
        elif current:
            result.append("".join(current))
            current = []
    if current:
        result.append("".join(current))
    return tuple(result)


def _category_name_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(normalized.split())


def _decode(data: bytes) -> Any:
    try:
        return _audit.decode_json(data)
    except _audit._InvalidJson as exc:
        raise CategoryEvalError("invalid_json") from exc


def _unsupported_version(value: Any, kind: str) -> bool:
    return (
        isinstance(value, dict)
        and value.get("kind") == kind
        and type(value.get("schema_version")) is int
        and value["schema_version"] != SCHEMA_VERSION
    )


def parse_rules(data: bytes) -> tuple[dict[str, Any], str]:
    """Validate one rules document and return its normalized model and digest."""

    if len(data) > MAX_INPUT_BYTES:
        raise CategoryEvalError("rules_unreadable")
    value = _decode(data)
    if _unsupported_version(value, RULES_KIND):
        raise CategoryEvalError("unsupported_version")
    if not _exact_keys(value, _RULES_KEYS):
        raise CategoryEvalError("rules_invalid")
    if value["kind"] != RULES_KIND or type(value["schema_version"]) is not int or value["schema_version"] != SCHEMA_VERSION:
        raise CategoryEvalError("rules_invalid")
    categories_value = value["categories"]
    if not isinstance(categories_value, list) or not 1 <= len(categories_value) <= 16:
        raise CategoryEvalError("rules_invalid")

    categories: list[dict[str, Any]] = []
    category_keys: set[str] = set()
    category_names: set[str] = set()
    term_keys: set[str] = set()
    term_count = 0
    for category_value in categories_value:
        if not _exact_keys(category_value, _CATEGORY_KEYS):
            raise CategoryEvalError("rules_invalid")
        key = category_value["key"]
        name = category_value["p2_name"]
        terms_value = category_value["terms"]
        if not isinstance(key, str) or _KEY_RE.fullmatch(key) is None:
            raise CategoryEvalError("rules_invalid")
        if key in category_keys:
            raise CategoryEvalError("rules_invalid")
        category_keys.add(key)
        if not _valid_text(name, 1, 256, allow_separators=False):
            raise CategoryEvalError("rules_invalid")
        name_key = _category_name_key(name)
        if not name_key or name_key in category_names:
            raise CategoryEvalError("rules_invalid")
        category_names.add(name_key)
        if not isinstance(terms_value, list) or not 1 <= len(terms_value) <= 8:
            raise CategoryEvalError("rules_invalid")

        terms: list[dict[str, Any]] = []
        normalized_phrases: set[tuple[str, ...]] = set()
        for term_value in terms_value:
            if not _exact_keys(term_value, _TERM_KEYS):
                raise CategoryEvalError("rules_invalid")
            term_key = term_value["key"]
            phrase = term_value["phrase"]
            if not isinstance(term_key, str) or _KEY_RE.fullmatch(term_key) is None:
                raise CategoryEvalError("rules_invalid")
            if term_key in term_keys:
                raise CategoryEvalError("rules_invalid")
            term_keys.add(term_key)
            if not _valid_text(phrase, 1, 64, allow_separators=False):
                raise CategoryEvalError("rules_invalid")
            phrase_tokens = _tokens(phrase)
            if not 1 <= len(phrase_tokens) <= 4 or phrase_tokens in normalized_phrases:
                raise CategoryEvalError("rules_invalid")
            normalized_phrases.add(phrase_tokens)
            terms.append({"key": term_key, "tokens": phrase_tokens})
            term_count += 1
        categories.append({"key": key, "p2_name": name, "terms": terms})

    if term_count > 64:
        raise CategoryEvalError("rules_invalid")
    return {"categories": categories, "category_keys": category_keys}, hashlib.sha256(data).hexdigest()


def parse_benchmark(
    data: bytes, category_keys: set[str]
) -> tuple[dict[str, Any], str, int]:
    """Validate the annotation set; return samples, raw digest, and token count."""

    if len(data) > MAX_INPUT_BYTES:
        raise CategoryEvalError("benchmark_unreadable")
    value = _decode(data)
    if _unsupported_version(value, BENCHMARK_KIND):
        raise CategoryEvalError("unsupported_version")
    if not _exact_keys(value, _BENCHMARK_KEYS):
        raise CategoryEvalError("benchmark_invalid")
    if (
        value["kind"] != BENCHMARK_KIND
        or type(value["schema_version"]) is not int
        or value["schema_version"] != SCHEMA_VERSION
        or value["evidence_kind"] != "synthetic"
        or value["split"] != "held_out"
        or not isinstance(value["rules_sha256"], str)
        or _SHA256_RE.fullmatch(value["rules_sha256"]) is None
    ):
        raise CategoryEvalError("benchmark_invalid")
    samples_value = value["samples"]
    if not isinstance(samples_value, list) or len(samples_value) > 128:
        raise CategoryEvalError("benchmark_invalid")

    samples: list[dict[str, Any]] = []
    sample_ids: set[str] = set()
    token_count = 0
    for sample_value in samples_value:
        if not _exact_keys(sample_value, _SAMPLE_KEYS):
            raise CategoryEvalError("benchmark_invalid")
        sample_id = sample_value["id"]
        if not isinstance(sample_id, str) or _KEY_RE.fullmatch(sample_id) is None or sample_id in sample_ids:
            raise CategoryEvalError("benchmark_invalid")
        sample_ids.add(sample_id)

        text_fields: dict[str, str] = {}
        for field, maximum in (("title", 256), ("abstract", 2048), ("journal", 128)):
            field_value = sample_value[field]
            if not _valid_text(field_value, 0, maximum, allow_separators=True):
                raise CategoryEvalError("benchmark_invalid")
            text_fields[field] = field_value
            token_count += len(_tokens(field_value))

        keywords_value = sample_value["keywords"]
        if not isinstance(keywords_value, list) or len(keywords_value) > 16:
            raise CategoryEvalError("benchmark_invalid")
        keywords: list[str] = []
        for keyword in keywords_value:
            if not _valid_text(keyword, 1, 64, allow_separators=True) or not _tokens(keyword):
                raise CategoryEvalError("benchmark_invalid")
            keywords.append(keyword)
            token_count += len(_tokens(keyword))

        gold_value = sample_value["gold"]
        if not isinstance(gold_value, list):
            raise CategoryEvalError("benchmark_invalid")
        gold: list[str] = []
        gold_seen: set[str] = set()
        for category in gold_value:
            if (
                not isinstance(category, str)
                or _KEY_RE.fullmatch(category) is None
                or category not in category_keys
                or category in gold_seen
            ):
                raise CategoryEvalError("benchmark_invalid")
            gold_seen.add(category)
            gold.append(category)
        samples.append(
            {
                "id": sample_id,
                "title": text_fields["title"],
                "abstract": text_fields["abstract"],
                "keywords": keywords,
                "journal": text_fields["journal"],
                "gold": gold,
            }
        )

    return {
        "evidence_kind": value["evidence_kind"],
        "split": value["split"],
        "rules_sha256": value["rules_sha256"],
        "samples": samples,
    }, hashlib.sha256(data).hexdigest(), token_count


def _check_gold_categories(benchmark: dict[str, Any], category_keys: set[str]) -> None:
    for sample in benchmark["samples"]:
        if any(category not in category_keys for category in sample["gold"]):
            raise CategoryEvalError("benchmark_invalid")


def _contains(tokens: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    width = len(phrase)
    return any(tokens[index : index + width] == phrase for index in range(len(tokens) - width + 1))


def make_scorer(
    categories: list[dict[str, Any]],
) -> Callable[[str, str, list[str], str], list[dict[str, Any]]]:
    """Compile rules into a pure four-field scorer with no id/gold input."""

    compiled = tuple(
        (
            category["key"],
            tuple((term["key"], tuple(term["tokens"])) for term in category["terms"]),
        )
        for category in categories
    )

    def score_fields(
        title: str, abstract: str, keywords: list[str], journal: str
    ) -> list[dict[str, Any]]:
        field_tokens = {
            "title": (_tokens(title),),
            "keywords": tuple(_tokens(keyword) for keyword in keywords),
            "abstract": (_tokens(abstract),),
            "journal": (_tokens(journal),),
        }
        candidates: list[dict[str, Any]] = []
        for category_key, terms in compiled:
            score = 0
            hits: list[dict[str, str]] = []
            for term_key, phrase_tokens in terms:
                for field, weight in _WEIGHTS:
                    if any(
                        _contains(tokens, phrase_tokens)
                        for tokens in field_tokens[field]
                    ):
                        score += weight
                        hits.append({"field": field, "term": term_key})
            if score:
                hits.sort(key=lambda hit: (hit["field"], hit["term"]))
                candidates.append(
                    {"category": category_key, "score": score, "hits": hits}
                )
        candidates.sort(key=lambda row: (-row["score"], row["category"]))
        return candidates

    return score_fields


def _bp(numerator: int, denominator: int) -> int | None:
    if denominator == 0:
        return None
    return 10_000 * numerator // denominator


def evaluate(
    rules: dict[str, Any],
    benchmark: dict[str, Any],
    rules_sha256: str,
    benchmark_sha256: str,
    *,
    token_count: int,
) -> tuple[dict[str, Any], bytes]:
    """Build the fixed report and canonical bytes, enforcing derived budgets."""

    if token_count > MAX_TOKEN_COUNT:
        raise CategoryEvalError("evaluation_limit")
    category_keys: set[str] = rules["category_keys"]
    _check_gold_categories(benchmark, category_keys)
    score_fields = make_scorer(rules["categories"])
    sample_rows: list[dict[str, Any]] = []
    sample_gold: dict[str, set[str]] = {}
    hit_count = 0
    for sample in benchmark["samples"]:
        candidates = score_fields(
            sample["title"],
            sample["abstract"],
            sample["keywords"],
            sample["journal"],
        )
        hit_count += sum(len(candidate["hits"]) for candidate in candidates)
        if hit_count > MAX_HITS:
            raise CategoryEvalError("evaluation_limit")
        qualifying = [candidate["category"] for candidate in candidates if candidate["score"] >= 4]
        if not qualifying:
            state = "abstain"
            predicted: list[str] = []
        elif len(qualifying) == 1:
            state = "suggested"
            predicted = qualifying
        else:
            state = "overlap_review"
            predicted = sorted(qualifying)
        sample_rows.append(
            {
                "id": sample["id"],
                "state": state,
                "predicted": predicted,
                "candidates": candidates,
            }
        )
        sample_gold[sample["id"]] = set(sample["gold"])
    sample_rows.sort(key=lambda row: row["id"])

    count = len(sample_rows)
    exact = 0
    abstain = 0
    overlap = 0
    true_positive: dict[str, int] = {key: 0 for key in category_keys}
    false_positive: dict[str, int] = {key: 0 for key in category_keys}
    false_negative: dict[str, int] = {key: 0 for key in category_keys}
    true_negative: dict[str, int] = {key: 0 for key in category_keys}
    errors: list[dict[str, Any]] = []
    for row in sample_rows:
        predicted_set = set(row["predicted"])
        gold_set = sample_gold[row["id"]]
        if predicted_set == gold_set:
            exact += 1
        else:
            errors.append(
                {
                    "id": row["id"],
                    "missing": sorted(gold_set - predicted_set),
                    "extra": sorted(predicted_set - gold_set),
                }
            )
        abstain += row["state"] == "abstain"
        overlap += row["state"] == "overlap_review"
        for category in category_keys:
            predicted = category in predicted_set
            gold = category in gold_set
            if predicted and gold:
                true_positive[category] += 1
            elif predicted:
                false_positive[category] += 1
            elif gold:
                false_negative[category] += 1
            else:
                true_negative[category] += 1

    tp = sum(true_positive.values())
    fp = sum(false_positive.values())
    fn = sum(false_negative.values())
    precision_denominator = tp + fp
    recall_denominator = tp + fn
    f1_denominator = 2 * tp + fp + fn
    metrics = {
        "samples": count,
        "exact": exact,
        "abstain": abstain,
        "overlap_review": overlap,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision_bp": _bp(tp, precision_denominator),
        "recall_bp": _bp(tp, recall_denominator),
        "f1_bp": _bp(2 * tp, f1_denominator),
        "exact_bp": _bp(exact, count),
        "abstain_bp": _bp(abstain, count),
        "overlap_bp": _bp(overlap, count),
    }

    gold_counts = {
        category: sum(category in sample_gold[row["id"]] for row in sample_rows)
        for category in category_keys
    }
    blockers: set[str] = set()
    if count < GATES["min_samples"]:
        blockers.add("sample_too_small")
    if any(gold_counts[category] < GATES["min_gold_per_category"] for category in category_keys):
        blockers.add("category_without_gold")
    for denominator in (
        precision_denominator,
        recall_denominator,
        count,
        count,
        count,
    ):
        if denominator == 0:
            blockers.add("undefined_metric")
            break
    if precision_denominator and 10_000 * tp < GATES["min_precision_bp"] * precision_denominator:
        blockers.add("precision_low")
    if recall_denominator and 10_000 * tp < GATES["min_recall_bp"] * recall_denominator:
        blockers.add("recall_low")
    if count and 10_000 * exact < GATES["min_exact_bp"] * count:
        blockers.add("exact_low")
    if count and 10_000 * abstain > GATES["max_abstain_bp"] * count:
        blockers.add("abstain_high")
    if count and 10_000 * overlap > GATES["max_overlap_bp"] * count:
        blockers.add("overlap_high")

    per_category = [
        {
            "category": category,
            "tp": true_positive[category],
            "fp": false_positive[category],
            "fn": false_negative[category],
            "tn": true_negative[category],
        }
        for category in sorted(category_keys)
    ]
    report = {
        "kind": REPORT_KIND,
        "schema_version": SCHEMA_VERSION,
        "evidence_kind": benchmark["evidence_kind"],
        "split": benchmark["split"],
        "rules_sha256": rules_sha256,
        "benchmark_sha256": benchmark_sha256,
        "decision_boundary": "human_review_required",
        "auto_write_authorized": False,
        "status": "attention_required" if blockers else "ready",
        "blockers": sorted(blockers),
        "gates": dict(GATES),
        "metrics": metrics,
        "per_category": per_category,
        "samples": sample_rows,
        "errors": errors,
    }
    try:
        payload = _strict_json.json_bytes(report)
    except (TypeError, ValueError, RecursionError) as exc:
        raise CategoryEvalError("evaluation_limit") from exc
    if len(payload) > MAX_REPORT_BYTES:
        raise CategoryEvalError("evaluation_limit")
    return report, payload


def parse_and_evaluate(
    rules_bytes: bytes, benchmark_bytes: bytes
) -> tuple[dict[str, Any], bytes]:
    """Parse inputs in contract order and rebuild the deterministic report."""

    rules, rules_sha256 = parse_rules(rules_bytes)
    benchmark, benchmark_sha256, token_count = parse_benchmark(
        benchmark_bytes, rules["category_keys"]
    )
    if benchmark["rules_sha256"] != rules_sha256:
        raise CategoryEvalError("rules_digest_mismatch")
    _check_gold_categories(benchmark, rules["category_keys"])
    return evaluate(
        rules,
        benchmark,
        rules_sha256,
        benchmark_sha256,
        token_count=token_count,
    )


def verification_receipt(report: dict[str, Any], payload: bytes, candidate_bytes: int) -> bytes:
    """Return the fixed receipt for an exact raw-byte match."""

    return _strict_json.json_bytes(
        {
            "kind": VERIFICATION_KIND,
            "schema_version": SCHEMA_VERSION,
            "status": "matched",
            "report_status": report["status"],
            "report_sha256": hashlib.sha256(payload).hexdigest(),
            "candidate_bytes": candidate_bytes,
            "decision_boundary": "human_review_required",
            "auto_write_authorized": False,
        }
    )
