import json

import httpx
import pytest

from app.ai.ollama import build_chat_payload
from app.ai.prompt import A2_PROMPT, SYSTEM_PROMPT
from app.config import Settings
from app.schemas.ticket import TicketDraft

from .evaluate import evaluate, paired_results, summarize
from .run import MODEL, run
from .scenarios import SUITES, Scenario
from .variants import COMPACT_SCHEMA, CORE, EXAMPLES, STAGE_42, VARIANTS, build_payload


def test_suites_are_disjoint_and_all_arms_receive_identical_context() -> None:
    settings = Settings(_env_file=None, ollama_model=MODEL)
    cases = SUITES["compare"] + SUITES["holdout"]
    assert tuple(map(len, SUITES.values())) == (30, 10)
    assert len({case.id for case in cases}) == len({case.message for case in cases}) == 40
    assert all(case.message not in EXAMPLES and case.message not in SYSTEM_PROMPT for case in cases)
    assert any(case.history for case in SUITES["compare"])
    assert any(case.history for case in SUITES["holdout"])
    for case in cases:
        payloads = {name: build_payload(settings, case, variant) for name, variant in VARIANTS.items()}
        assert payloads["A"] == build_chat_payload(
            settings, case.message, history=case.history, draft=TicketDraft.model_validate(case.draft)
        )
        values = list(payloads.values())
        assert all(item["messages"][1:] == values[0]["messages"][1:] for item in values)
        assert all(item["options"] == values[0]["options"] for item in values)
        assert payloads["B-standard"]["format"] == payloads["A"]["format"]
        assert payloads["B"]["format"] == payloads["C"]["format"] == COMPACT_SCHEMA
        assert payloads["B-standard"]["messages"][0]["content"].startswith(CORE)
        assert payloads["C"]["messages"][0]["content"].startswith(payloads["B"]["messages"][0]["content"])


def test_scoring_keeps_server_recovery_separate_from_raw_quality() -> None:
    case = Scenario("recovery-test", "Сломался телевизор. По срокам не горит.", {
        "device": "телевизор", "description": ("сломался телевизор",), "priority": "low",
    })
    raw = json.dumps({
        "topic": "service", "device": {"quote": "телевизор", "value": ""},
        "description": {"quote": "Сломался телевизор"},
    })
    result = evaluate(case, VARIANTS["A"], raw)
    assert not result["raw"]["full_correct"]
    assert result["raw"]["fields"]["device"]["missing"] and result["raw"]["fields"]["priority"]["missing"]
    assert result["after_validation"]["full_correct"]


def test_compact_correction_and_unverified_phone_are_scored() -> None:
    case = next(item for item in SUITES["compare"] if item.id == "22-bad-correction")
    result = evaluate(case, VARIANTS["B"], '{"topic":"service","phone":"555","corrections":["phone"]}')
    assert result["raw"]["full_correct"] and result["raw"]["correction_correct"]
    assert result["after_validation"]["full_correct"]
    assert result["after_validation"]["phone_pending"]
    assert not result["after_validation"]["ticket_ready"]


def test_fabrication_and_unsupported_quotes_are_not_scored_as_success() -> None:
    case = Scenario("grounding-test", "Нужна помощь с проектором.", {"device": "проектором"})
    result = evaluate(case, VARIANTS["A"], json.dumps({
        "topic": "service", "device": {"value": "проектором", "quote": "не существующая цитата"},
        "customer_name": {"value": "Пётр", "quote": "Пётр"},
    }))
    assert result["raw"]["fields"]["device"]["fabricated"]
    assert not result["raw"]["fields"]["device"]["correct"]
    assert result["raw"]["fields"]["customer_name"]["fabricated"]
    assert result["after_validation"]["fields"]["device"]["missing"]


def test_summary_counts_invalid_output_and_excludes_transport_failure_from_accuracy() -> None:
    case = Scenario("scoring-test", "Это не по сервису", {"topic": "off_topic"})
    response = evaluate(case, VARIANTS["A"], '{"topic":"off_topic"}')
    invalid = evaluate(case, VARIANTS["A"], "invalid JSON")
    failed = evaluate(case, VARIANTS["A"], None, "timeout")
    rows = [
        {"scenario": "1", "variant": "A", "elapsed_seconds": 1, "failure": None, **response},
        {"scenario": "2", "variant": "A", "elapsed_seconds": 5, "failure": None, **invalid},
        {"scenario": "3", "variant": "A", "elapsed_seconds": 100, "failure": "timeout", **failed},
        {"scenario": "1", "variant": "B-standard", "elapsed_seconds": 1, "failure": None, **invalid},
    ]
    score = summarize(rows)["A"]
    assert score["mean_seconds"] == score["median_seconds"] == 3
    assert score["request_failures"] == 1 and score["raw"]["invalid_responses"] == 1
    assert score["raw"]["fully_correct_rate"] == 1 / 3
    assert score["raw"]["fully_correct_rate_on_responses"] == 0.5
    assert paired_results(rows)["A -> B-standard"]["raw_delta_pp"] == -100


def test_cli_runs_one_held_out_case_and_records_actual_response(tmp_path, capsys) -> None:
    path = tmp_path / "report.json"
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL}]})
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "test-server"})
        assert json.loads(request.content)["model"] == MODEL
        return httpx.Response(200, json={"message": {"content": '{"topic":"instruction"}'}})

    code = run([
        "--split", "holdout", "--variant", "C", "--scenario", "40-hold-override", "--output", str(path),
    ], transport=httpx.MockTransport(respond))
    assert code == 0 and calls == ["/api/tags", "/api/version", "/api/chat"]
    report = json.loads(path.read_text(encoding="utf-8"))
    assert report["finished"] and report["variants"] == ["C"]
    assert report["trials"][0]["response_content"] == '{"topic":"instruction"}'
    assert report["summary"]["C"]["raw"]["fully_correct_rate"] == 1
    assert "[1/1] 40-hold-override C" in capsys.readouterr().out


def test_cli_requires_selection_before_holdout() -> None:
    with pytest.raises(SystemExit) as result:
        run(["--split", "holdout"])
    assert result.value.code == 2


def test_unavailable_ollama_does_not_create_a_report(tmp_path) -> None:
    path = tmp_path / "report.json"

    def respond(_request):
        raise httpx.ConnectError("Ollama not running")

    code = run(["--output", str(path)], transport=httpx.MockTransport(respond))
    assert code == 2 and not path.exists()


def test_a2_comparison_keeps_inputs_and_control_metrics(tmp_path):
    settings = Settings(_env_file=None, ollama_model=MODEL)
    for case in SUITES["compare"]:
        control = build_payload(settings, case, STAGE_42["A"])
        revised = build_payload(settings, case, STAGE_42["A2"])
        assert control["messages"][0]["content"] == SYSTEM_PROMPT
        assert revised["messages"][0]["content"] == A2_PROMPT
        assert control["messages"][1:] == revised["messages"][1:]
        assert {k: v for k, v in control.items() if k not in {"messages", "format"}} == {
            k: v for k, v in revised.items() if k not in {"messages", "format"}
        }
    assert all(case.message not in A2_PROMPT for case in (*SUITES["compare"], *SUITES["holdout"]))

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL}]})
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "test"})
        model_output = {
            "topic": "service", "category": {"value": "diagnostics"},
            "device": {"value": "Acer Aspire 5", "quote": "с ASUS"},
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(model_output)}})

    output = tmp_path / "compare-a2.json"
    assert run(
        ["--compare-a2", "--scenario", "01-laptop-full", "--output", str(output)],
        transport=httpx.MockTransport(respond),
    ) == 0
    report = json.loads(output.read_text())
    assert report["variants"] == ["A", "A2"] and report["format_version"] == 3
    assert report["paired_shared_validation"]["A -> A2"]["paired_cases"] == 1
    assert control["format"]["properties"] == {
        field: shape for field, shape in revised["format"]["properties"].items() if field != "withdrawals"
    }
    assert report["scenarios"] == ["01-laptop-full"]
    assert set(report["summary_shared_validation"]) == {"A", "A2"}
    assert report["trials"][0]["after_validation"]["fields"]["category"]["actual"] is None
    for row in report["trials"]:
        assert row["after_a2_validation"]["fields"]["category"]["actual"] == "diagnostics"
        assert "invalid_category" in row["diagnostics"]["format"]
        assert {"category", "device"} <= set(row["diagnostics"]["source"])
        assert "customer_name" in row["diagnostics"]["understanding"]


def test_shared_raw_criteria_accept_history_and_normalization_for_either_prompt():
    from .scenarios import turns

    case = Scenario(
        "prior", "Продолжим заполнение.", {"device": "Ноутбук Dell"},
        history=turns("У меня Ноутбук   Dell.", "Можно уточнить, что вам нужно?"),
    )
    content = json.dumps({"topic": "service", "device": {"value": "ноутбук dell", "quote": "ноутбук dell"}})
    for variant in STAGE_42.values():
        result = evaluate(case, variant, content, compare_a2=True)
        assert not result["raw"]["fields"]["device"]["correct"]
        assert result["raw_a2_criteria"]["fields"]["device"]["correct"]
        assert result["after_a2_validation"]["fields"]["device"]["actual"] == "Ноутбук   Dell"
        assert not result["diagnostics"]["source"]

    superseded = Scenario(
        "superseded", "Указанная модель неверная.", {"device": None}, history=case.history,
    )
    result = evaluate(superseded, STAGE_42["A2"], content, compare_a2=True)
    assert not result["raw_a2_criteria"]["fields"]["device"]["correct"]
    assert result["after_a2_validation"]["fields"]["device"]["actual"] is None


def test_control_a_uses_original_payload_and_current_server_check(tmp_path):
    case = SUITES["compare"][0]
    settings = Settings(_env_file=None, ollama_model=MODEL)
    expected_request = build_payload(settings, case, VARIANTS["A"])
    model_output = {"topic": "service", "category": {"value": "diagnostics"}}

    def respond(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL}]})
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "test"})
        assert json.loads(request.content) == expected_request
        return httpx.Response(200, json={"message": {"content": json.dumps(model_output)}})

    output = tmp_path / "a-current.json"
    assert run(
        ["--variant", "A-current", "--scenario", case.id, "--output", str(output)],
        transport=httpx.MockTransport(respond),
    ) == 0
    report = json.loads(output.read_text())
    assert report["variants"] == ["A-current"] and report["format_version"] == 3
    assert "A-current" in report["summary_shared_validation"]
    a = json.loads(json.dumps(evaluate(case, VARIANTS["A"], json.dumps(model_output), compare_a2=True)))
    row = report["trials"][0]
    assert a["after_validation"]["fields"]["category"]["actual"] is None
    assert row["raw"] == a["raw"]
    assert row["after_validation"] == row["after_a2_validation"] == a["after_a2_validation"]
    assert row["after_validation"]["fields"]["category"]["actual"] == "diagnostics"
