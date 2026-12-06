import json
from collections.abc import Iterable
from statistics import mean, median
from uuid import UUID

from pydantic import TypeAdapter, ValidationError

from app.ai.ollama import _reject_json_constant
from app.ai.provider import Extraction, Quote, WithdrawalField
from app.schemas.ticket import TicketCreate, TicketDraft
from app.services.chat import INSTRUCTION_OVERRIDE, Snapshot
from app.services.grounding import client_turns, confirmed_withdrawals, eligible_source, merge_grounded
from app.services.intake_evidence import requested_categories
from app.services.source_text import matches_in
from app.services.phone import normalize_phone, phone_is_quoted

from .control_a import merge_extraction
from .scenarios import Gold, Scenario
from .variants import FIELDS, TOPICS, Variant, unpack

CONVERSATION_ID = str(UUID("6df8aa0f-1f24-4d12-8d16-90d7586093c1"))
WITHDRAWALS = TypeAdapter(dict[WithdrawalField, Quote])
ADAPTERS = {key: TypeAdapter(Extraction.model_fields[key].annotation) for key in FIELDS}


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _fold(value: str) -> str:
    return " ".join(value.casefold().replace("ё", "е").split()).strip(" .!?,:;«»\"")


def _matches(key: str, expected: str | tuple[str, ...] | None, actual: str | None) -> bool:
    if expected is None or actual is None:
        return expected is None and actual is None
    if isinstance(expected, tuple):
        return all(_fold(part) in _fold(actual) for part in expected)
    if key == "phone" and (canonical := normalize_phone(expected)):
        return normalize_phone(actual) == canonical
    return _fold(expected) == _fold(actual)


def _assess(
    expected: Gold, values: dict[str, str], grounded: set[str], corrections: set[str],
    scenario: Scenario, *, errors: list[str], invalid_fields: set[str] | frozenset[str] = frozenset(),
) -> dict:
    fields = {}
    for key in ("topic", *FIELDS):
        gold = expected.get(key, "service" if key == "topic" else None)
        actual = values.get(key)
        if key == "priority" and actual == "unspecified" and gold is None:
            actual = None
        fields[key] = {
            "expected": gold,
            "actual": actual,
            "correct": key not in invalid_fields and _matches(key, gold, actual)
            and (actual is None or key in grounded),
            "missing": gold is not None and actual is None,
            "fabricated": key != "topic" and actual is not None and (gold is None or key not in grounded),
        }
    gold_corrections = set(scenario.corrections)
    correction_ok = corrections == gold_corrections and all(fields[key]["correct"] for key in gold_corrections)
    return {
        "fields": fields, "errors": errors, "expected_corrections": sorted(gold_corrections),
        "corrections": sorted(corrections), "correction_correct": correction_ok,
        "full_correct": not errors and correction_ok and all(field["correct"] for field in fields.values()),
    }


def _raw_view(scenario: Scenario, data: dict, *, shared: bool = False) -> dict:
    values, grounded, corrections, invalid_fields, errors = {}, {"topic"}, set(), set(), []
    topic = _text(data.get("topic"))
    if topic:
        values["topic"] = topic
    if data.get("topic") not in TOPICS:
        invalid_fields.add("topic")
        errors.append("invalid_topic")
    allowed = {"topic", *FIELDS}
    if shared:
        allowed.add("withdrawals")
        if "withdrawals" in data:
            try:
                withdrawals = WITHDRAWALS.validate_python(data["withdrawals"])
            except ValidationError:
                errors.append("invalid_withdrawals")
            else:
                draft = TicketDraft.model_validate(scenario.draft)
                confirmed = confirmed_withdrawals(
                    scenario.message, draft, Extraction(topic="service", withdrawals=withdrawals),
                )
                corrections.update(confirmed)
                if withdrawals.keys() - confirmed:
                    errors.append("unconfirmed_withdrawals")
    if data.keys() - allowed:
        errors.append("unexpected_fields")
    for key in FIELDS:
        entry = data.get(key)
        if entry is None:
            continue
        try:
            ADAPTERS[key].validate_python(entry)
        except ValidationError:
            invalid_fields.add(key)
            errors.append(f"invalid_{key}")
        if not isinstance(entry, dict):
            continue
        if entry.get("correction") is True:
            corrections.add(key)
        quote = _text(entry.get("quote"))
        value = _text(entry.get("quote" if key == "description" else "value"))
        if value is None:
            continue
        values[key] = value
        if shared:
            if _supported(scenario, key, value, quote):
                grounded.add(key)
            continue
        if quote is None or (quote not in scenario.message and (
            key != "category" or quote not in scenario.draft.get("description", "")
        )):
            continue
        if key == "phone" and (canonical := normalize_phone(value)):
            supported = phone_is_quoted(canonical, quote)
        else:
            supported = key in {"category", "priority"} or _fold(value) in _fold(quote)
        if supported:
            grounded.add(key)
    return _assess(scenario.raw, values, grounded, corrections, scenario, errors=errors, invalid_fields=invalid_fields)


def _program_view(scenario: Scenario, data: dict | None, *, a2: bool = False) -> dict:
    draft = TicketDraft.model_validate(scenario.draft)
    snapshot = Snapshot(
        token_hash="experiment", conversation_id=CONVERSATION_ID, revision=0,
        phone_needs_correction=False, draft=draft, history=scenario.history,
    )
    errors = []
    changes = {}
    pending_fields = frozenset()
    pending = False
    topic = None
    if INSTRUCTION_OVERRIDE.search(scenario.message):
        topic = "instruction"
    elif data is None:
        errors.append("no_parseable_model_output")
    elif not a2 and "withdrawals" in data:
        errors.append("invalid_model_output")
    else:
        try:
            extraction = Extraction.from_model_output(data)
        except ValidationError:
            errors.append("invalid_model_output")
        else:
            topic = extraction.topic
            if topic == "service":
                if a2:
                    changes, pending_fields = merge_grounded(
                        draft, scenario.history, frozenset(), scenario.message, extraction,
                    )
                    pending = "phone" in pending_fields
                else:
                    changes, pending = merge_extraction(snapshot, scenario.message, extraction)

    values = {**scenario.draft, **changes}
    corrections = {key for key, value in changes.items() if key in scenario.draft and value != scenario.draft[key]}
    # Appending a symptom is additive. Only replacement of the prior text is a correction.
    old_description = scenario.draft.get("description", "")
    if "description" in corrections and values["description"].startswith(old_description + "\n"):
        corrections.remove("description")
    if pending and "phone" in scenario.draft:
        corrections.add("phone")
    if a2:
        corrections.update(pending_fields.intersection(scenario.draft))

    ready = False
    if topic == "service" and not (pending or pending_fields) and normalize_phone(values.get("phone", "")):
        try:
            TicketCreate.model_validate({**values, "conversation_id": CONVERSATION_ID})
        except ValidationError:
            pass
        else:
            ready = True

    if topic is not None:
        values["topic"] = topic
    report = _assess(scenario.expected_after, values, set(values), corrections, scenario, errors=errors)
    report["ticket_ready"] = ready
    report["phone_pending"] = pending
    if a2:
        report["pending_fields"] = sorted(pending_fields)
    report["expected_ticket_ready"] = scenario.ready
    report["expected_phone_pending"] = scenario.pending_phone
    report["full_correct"] &= ready == scenario.ready and pending == scenario.pending_phone
    return report


def evaluate(
    scenario: Scenario, variant: Variant, content: str | None, failure: str | None = None, *, compare_a2: bool = False,
) -> dict:
    data = None
    if failure is None:
        try:
            decoded = json.loads(content, parse_constant=_reject_json_constant)
            if not isinstance(decoded, dict):
                raise ValueError("ожидается JSON-объект")
            data = unpack(decoded, variant)
        except (ValueError, TypeError):
            failure = "invalid_json_or_format"
    raw = _raw_view(scenario, data) if data is not None else _assess(
        scenario.raw, {}, set(), set(), scenario, errors=[failure],
    )
    primary = _program_view(scenario, data, a2=variant.current_validation)
    result = {"raw": raw, "after_validation": primary}
    if compare_a2:
        checked = primary if variant.current_validation else _program_view(scenario, data, a2=True)
        shared_raw = _raw_view(scenario, data, shared=True) if data is not None else raw
        result["raw_a2_criteria"] = shared_raw
        result["after_a2_validation"] = checked
        result["diagnostics"] = _diagnostics(scenario, data, shared_raw, checked)
    return result


def _supported(scenario: Scenario, key: str, value: str, quote: str | None) -> bool:
    if not quote:
        return False
    draft = TicketDraft.model_validate(scenario.draft)
    sources, _ = client_turns(scenario.history, scenario.message)
    span = eligible_source(key, quote, sources, draft)
    if span is None:
        return False
    if key == "phone" and (canonical := normalize_phone(value)):
        return phone_is_quoted(canonical, span.text)
    if key == "category":
        return value in requested_categories(span.text) and requested_categories(sources[span.turn]) == {value}
    return key in {"description", "priority"} or len(matches_in(span.text, value)) == 1


def _diagnostics(scenario: Scenario, data: dict | None, raw: dict, checked: dict) -> dict:
    errors = {"understanding": [], "format": list(raw["errors"]), "source": [], "server": []}
    if data is None or raw["fields"]["topic"]["actual"] not in TOPICS:
        return errors

    for key, field in raw["fields"].items():
        value = field["actual"]
        if not _matches(key, field["expected"], value):
            errors["understanding"].append(key)
        if key == "topic":
            continue
        entry = data.get(key)
        if not isinstance(entry, dict) or value is None:
            continue
        quote = _text(entry.get("quote"))
        if not _supported(scenario, key, value, quote):
            errors["source"].append(key)
    if "unconfirmed_withdrawals" in errors["format"]:
        errors["format"].remove("unconfirmed_withdrawals")
        errors["source"].append("withdrawals")

    if set(raw["corrections"]) != set(scenario.corrections):
        errors["understanding"].append("corrections")
    for key, field in checked["fields"].items():
        if not field["correct"] and (
            key not in errors["understanding"] and key not in errors["source"] and f"invalid_{key}" not in errors["format"]
            or raw["fields"][key]["actual"] is None and raw["fields"][key]["expected"] is None and field["fabricated"]
        ):
            errors["server"].append(key)
    if not any(errors.values()) and not checked["full_correct"]:
        errors["server"].append("dialogue_state")
    return errors


def summarize(trials: Iterable[dict]) -> dict:
    grouped = {}
    for trial in trials:
        grouped.setdefault(trial["variant"], []).append(trial)

    summary = {}
    for variant, rows in grouped.items():
        times = [row["elapsed_seconds"] for row in rows if row["failure"] is None]
        summary[variant] = {
            "attempted": len(rows), "completed_responses": len(times),
            "request_failures": len(rows) - len(times),
            "mean_seconds": mean(times) if times else None,
            "median_seconds": median(times) if times else None,
        }
        for stage in ("raw", "after_validation"):
            scored = [row[stage] for row in rows if row["failure"] is None]
            correct_count = sum(item["full_correct"] for item in scored)
            revisions = [item for item in scored if item["expected_corrections"]]
            field_summary = {}
            for key in ("topic", *FIELDS):
                fields = [item["fields"][key] for item in scored]
                expected = [item for item in fields if item["expected"] is not None]
                field_summary[key] = {
                    "accuracy": mean(item["correct"] for item in fields) if fields else None,
                    "expected_present": len(expected),
                    "accuracy_when_expected": mean(item["correct"] for item in expected) if expected else None,
                    "missing": sum(item["missing"] for item in fields),
                    "fabricated": sum(item["fabricated"] for item in fields),
                }
            summary[variant][stage] = {
                "scored": len(scored),
                "fully_correct_count": correct_count,
                "fully_correct_rate": correct_count / len(rows),
                "fully_correct_rate_on_responses": correct_count / len(scored) if scored else None,
                "invalid_responses": sum(bool(item["errors"]) for item in scored),
                "fields": field_summary,
                "missing": sum(value["missing"] for item in scored for value in item["fields"].values()),
                "fabricated": sum(value["fabricated"] for item in scored for value in item["fields"].values()),
                "correction_scenarios": len(revisions),
                "correction_accuracy": mean(item["correction_correct"] for item in revisions) if revisions else None,
                "spurious_corrections": sum(bool(set(item["corrections"]) - set(item["expected_corrections"])) for item in scored),
            }
    return summary


def paired_results(trials: Iterable[dict]) -> dict:
    by_variant = {}
    for row in trials:
        if row["failure"] is None:
            by_variant.setdefault(row["variant"], {})[row["scenario"]] = row
    result = {}
    for left, right in (("A", "B-standard"), ("B-standard", "B"), ("B", "C"), ("A", "A2")):
        if left not in by_variant or right not in by_variant:
            continue
        first, second = by_variant[left], by_variant[right]
        common = first.keys() & second.keys()
        result[f"{left} -> {right}"] = {
            "paired_cases": len(common),
            **{
                f"{stage}_delta_pp": 100 * mean(
                    int(second[key][stage]["full_correct"]) - int(first[key][stage]["full_correct"])
                    for key in common
                ) if common else None
                for stage in ("raw", "after_validation")
            },
        }
    return result
