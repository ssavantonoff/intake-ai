import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

import httpx
from pydantic import ValidationError

from app.config import Settings

from .evaluate import evaluate, paired_results, summarize
from .scenarios import SUITES, Scenario
from .variants import SELECTABLE, STAGE_42, VARIANTS, Variant, build_payload

MODEL = "qwen3.5:9b-q4_K_M"
DEFAULT_OUTPUT = Path(__file__).parent / "reports"


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Сравнение инструкций Intake AI на локальной Ollama")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--variant", choices=SELECTABLE, help="запустить один вариант")
    selection.add_argument("--compare-a2", action="store_true", help="сравнить A и A2 на основном наборе")
    parser.add_argument("--split", choices=SUITES, default="compare", help="compare или контрольный holdout")
    parser.add_argument("--scenario", help="ID одного сценария внутри выбранного набора")
    parser.add_argument("--list", action="store_true", help="показать сценарии и выйти")
    parser.add_argument("--url", default="http://127.0.0.1:11434", help="локальный адрес Ollama")
    parser.add_argument("--timeout", type=float, default=120, help="тайм-аут одного запроса в секундах")
    parser.add_argument("--output", type=Path, help="путь к новому JSON-отчёту")
    args = parser.parse_args(argv)
    if args.compare_a2 and args.split != "compare":
        parser.error("--compare-a2 использует основной набор")
    if not args.list and args.split == "holdout" and not args.variant:
        parser.error("для holdout укажите один выбранный вариант через --variant")
    return args


def _request(client: httpx.Client, scenario: Scenario, variant: Variant, payload: dict, *, compare_a2: bool = False) -> dict:
    start = perf_counter()
    body = content = failure = output_error = status = None
    try:
        response = client.post("/api/chat", json=payload)
    except httpx.TimeoutException:
        failure = "timeout"
    except httpx.RequestError:
        failure = "connection_error"
    else:
        status = response.status_code
        body = response.text
        if not response.is_success:
            failure = f"http_{status}"
        else:
            try:
                envelope = response.json()
                content = envelope["message"]["content"]
                if not isinstance(content, str):
                    raise TypeError("content must be a string")
                if envelope.get("done_reason") == "length":
                    output_error = "truncated_generation"
            except (TypeError, KeyError, ValueError):
                output_error = "invalid_ollama_response"
    elapsed = perf_counter() - start
    return {
        "scenario": scenario.id, "variant": variant.id, "elapsed_seconds": elapsed,
        "http_status": status, "failure": failure, "output_error": output_error,
        "request": payload, "response_body": body, "response_content": content,
        **evaluate(scenario, variant, content, failure or output_error, compare_a2=compare_a2),
    }


def _write(path: Path, report: dict) -> None:
    report["summary"] = summarize(report["trials"])
    report["paired_results"] = paired_results(report["trials"])
    if report["format_version"] == 3:
        shared = [
            {**row, "raw": row["raw_a2_criteria"], "after_validation": row["after_a2_validation"]}
            for row in report["trials"]
        ]
        report["summary_shared_validation"] = summarize(shared)
        report["paired_shared_validation"] = paired_results(shared)
        report["error_counts"] = {
            variant: {
                kind: sum(bool(row["diagnostics"][kind]) for row in report["trials"]
                          if row["variant"] == variant and not row["failure"])
                for kind in ("understanding", "format", "source", "server")
            }
            for variant in report["variants"]
        }
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def run(argv: list[str] | None = None, *, transport: httpx.BaseTransport | None = None) -> int:
    args = _arguments(argv)
    scenarios = [item for item in SUITES[args.split] if args.scenario is None or item.id == args.scenario]
    if not scenarios:
        print(f"Сценария {args.scenario!r} нет в наборе {args.split}.", file=sys.stderr)
        return 2
    if args.list:
        for item in scenarios:
            print(f"{item.id}\t{item.message}")
        return 0

    variants = list(STAGE_42.values()) if args.compare_a2 else list(VARIANTS.values())
    if args.variant:
        variants = [SELECTABLE[args.variant]]
    compare_a2 = args.compare_a2 or any(variant.current_validation for variant in variants)
    now = datetime.now(timezone.utc)
    path = args.output or (DEFAULT_OUTPUT / f"{args.split}-{now.strftime('%Y%m%dT%H%M%S%fZ')}.json")
    if path.exists():
        print(f"Файл {path} уже существует. Выберите новый путь для отчёта.", file=sys.stderr)
        return 2

    try:
        settings = Settings(
            _env_file=None, ollama_url=args.url, ollama_model=MODEL, ollama_think=False,
            ollama_stream=False, ollama_temperature=0, ollama_num_ctx=4096, ollama_timeout_seconds=args.timeout,
        )
        payloads = {
            (scenario.id, variant.id): build_payload(settings, scenario, variant)
            for scenario in scenarios for variant in variants
        }
    except (ValidationError, ValueError) as error:
        print(f"Параметры запуска: {error}", file=sys.stderr)
        return 2

    with httpx.Client(base_url=str(settings.ollama_url), timeout=args.timeout, trust_env=False, transport=transport) as client:
        try:
            models_response = client.get("/api/tags")
            models_response.raise_for_status()
            models = models_response.json()["models"]
            if not any(model.get("name") == MODEL or model.get("model") == MODEL for model in models):
                print(f"Ollama доступна, модель {MODEL} отсутствует в локальном списке.", file=sys.stderr)
                return 2
            version_response = client.get("/api/version")
            version = version_response.json().get("version") if version_response.is_success else None
        except (httpx.HTTPError, AttributeError, KeyError, TypeError, ValueError) as error:
            print(f"Не удалось проверить локальную Ollama ({type(error).__name__}).", file=sys.stderr)
            return 2

        report = {
            "format_version": 3 if compare_a2 else 1, "started_at": now.isoformat(), "model": MODEL, "ollama_version": version,
            "split": args.split, "variants": [variant.id for variant in variants],
            "scenarios": [scenario.id for scenario in scenarios],
            "timeout_seconds": args.timeout, "finished": False, "summary": {}, "paired_results": {}, "trials": [],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.touch(exist_ok=False)
        except FileExistsError:
            print(f"Файл {path} уже существует. Выберите новый путь для отчёта.", file=sys.stderr)
            return 2
        _write(path, report)
        try:
            for index, scenario in enumerate(scenarios):
                offset = index % len(variants)
                for variant in variants[offset:] + variants[:offset]:
                    print(f"[{index + 1}/{len(scenarios)}] {scenario.id} {variant.id} | ", end="", flush=True)
                    row = _request(client, scenario, variant, payloads[scenario.id, variant.id], compare_a2=compare_a2)
                    report["trials"].append(row)
                    _write(path, report)
                    if row["failure"]:
                        outcome = row["failure"]
                    else:
                        raw_stage = "raw_a2_criteria" if compare_a2 else "raw"
                        checked_stage = "after_a2_validation" if compare_a2 else "after_validation"
                        raw = "✓" if row[raw_stage]["full_correct"] else "✗"
                        checked = "✓" if row[checked_stage]["full_correct"] else "✗"
                        outcome = f"модель {raw}, после проверки {checked}"
                    print(f"{outcome} | {row['elapsed_seconds']:.2f} с", flush=True)
        except KeyboardInterrupt:
            print(f"\nПромежуточный отчёт: {path}", file=sys.stderr)
            return 130

    report["finished"] = True
    _write(path, report)
    print(f"Отчёт: {path}")
    return 0 if all(row["failure"] is None for row in report["trials"]) else 1


if __name__ == "__main__":
    raise SystemExit(run())
