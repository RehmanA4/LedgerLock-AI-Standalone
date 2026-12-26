"""Opt-in compatibility and end-to-end probes using only synthetic records."""

import argparse
import asyncio
import json
from time import perf_counter
from typing import Literal

from pydantic import ValidationError

from .llm.base import Provider, ToolResult
from .llm.openai_compat import OpenAICompatProvider
from .investigator import Investigator
from .models import Arrangement, Invoice, StrictModel
from .provider import ConfigurationError, LiveProvider, LiveSettings, ProviderFailure
from .scenarios import SCENARIOS
from .tools import TOOL_SPECS, tool_schemas

PROBE_TOOLS = ("get_invoice", "check_shared_arrangement")


class ReadProbe(StrictModel):
    invoice_id: Literal["SYN-READ-1"]
    amount_minor: Literal[12500]


class ToolProbe(StrictModel):
    arrangement: Literal["approved"]
    registry_reference: str


class SmokeFailed(ValueError):
    pass


async def basic_text(provider: OpenAICompatProvider) -> None:
    model = provider.reader_model
    result = await provider.complete(
        model=model,
        messages=[{"role": "user", "content": "Reply with exactly: Connection successful"}],
        **provider.extra(model),
    )
    message = result.choices[0].message
    if not isinstance(message.content, str) or not message.content.strip() or message.tool_calls:
        raise SmokeFailed("expected a nonempty text reply")


def configured_provider() -> OpenAICompatProvider:
    settings = LiveSettings.from_env()
    return OpenAICompatProvider(sdk_retries=0, rate_limit_waits=0, timeout=settings.timeout,
                                max_output_tokens=settings.output_tokens, base_url=settings.url, model=settings.model,
                                api_key=settings.api_key.get_secret_value())


def _single_call(turn, name: str):
    if len(turn.tool_calls) != 1 or turn.tool_calls[0].name != name:
        raise SmokeFailed(f"provider did not make the expected {name} call")
    call = turn.tool_calls[0]
    schema, _ = TOOL_SPECS[name]
    return call, schema.model_validate(call.input)


async def smoke(provider: Provider, stages: dict[str, int] | None = None) -> dict[str, bool]:
    scenario = SCENARIOS["legitimate"]
    anchor = next(r for r in scenario.records if isinstance(r, Invoice) and r.id == scenario.anchor_invoice_id)
    arrangement = next(r for r in scenario.records if isinstance(r, Arrangement))
    schema = ReadProbe.model_json_schema()
    tools = [spec for spec in tool_schemas() if spec["name"] in PROBE_TOOLS]
    stage = "structured_json"
    started = perf_counter()
    timeout = 4 * provider.settings.timeout + 1 if isinstance(provider, LiveProvider) else 25

    def completed(next_stage: str) -> None:
        nonlocal stage, started
        if stages is not None:
            stages[stage] = round((perf_counter() - started) * 1000)
        stage, started = next_stage, perf_counter()

    try:
        async with asyncio.timeout(timeout):
            reader = await provider.read(
                "Copy only the provided synthetic fields into JSON.", "Invoice SYN-READ-1, amount_minor 12500.",
                schema, case_key="ledgerlock-structured-smoke",
            )
            ReadProbe.model_validate(reader.data)
            completed("single_tool")
            session = provider.clerk(
                "Follow this synthetic compatibility test. First call get_invoice by ID. After its result, call "
                "check_shared_arrangement with the exact claimed_account from the result. Once the registry record "
                "arrives, respond with only a JSON object with keys arrangement and registry_reference, copied from "
                "the registry result's status and registry_reference.",
                tools, case_key="ledgerlock-tools-smoke",
            )
            first, invoice_args = _single_call(await session.send(f"Test the synthetic invoice {anchor.id}."), "get_invoice")
            if invoice_args.invoice_id != anchor.id:
                raise SmokeFailed("provider requested an unexpected synthetic invoice")
            completed("follow_up_tool")
            follows = await session.send_results([ToolResult(first.id, anchor.model_dump_json())])
            second, registry_args = _single_call(follows, "check_shared_arrangement")
            if registry_args.account != anchor.claimed_account:
                raise SmokeFailed("follow-up did not use the first tool result")
            completed("tool_result")
            final = await session.send_results([ToolResult(second.id, arrangement.model_dump_json())])
            if final.tool_calls:
                raise SmokeFailed("provider did not finish after the second tool result")
            result = ToolProbe.model_validate_json(final.text)
            if result.registry_reference != arrangement.registry_reference:
                raise SmokeFailed("final response did not use the registry result")
            completed("done")
    except (ProviderFailure, SmokeFailed) as exc:
        raise SmokeFailed(f"{stage}: {exc}") from None
    except ValidationError:
        raise SmokeFailed(f"{stage}: provider output failed the probe schema") from None
    except TimeoutError:
        raise SmokeFailed(f"{stage}: synthetic provider probe timed out") from None
    except (AttributeError, IndexError, TypeError):
        raise SmokeFailed(f"{stage}: invalid provider response shape") from None
    return {"structured_json": True, "tool_call": True, "tool_result": True, "adaptive_follow_up": True}


async def _run(scenarios: list[str], *, text_only: bool = False, investigation_only: bool = False) -> dict:
    settings = LiveSettings.from_env()
    report = {"provider": settings.provider, "configured_model": settings.model,
              "max_output_tokens": settings.output_tokens, "max_retries": settings.retries,
              "nvidia_reasoning_budget": settings.nvidia_reasoning_budget, "provider_timeout_s": settings.timeout,
              "run_timeout_s": settings.seconds, "max_model_calls": settings.model_calls}
    if not investigation_only:
        report.update(await _check_compatibility(settings, text_only))
    results = []
    for scenario in scenarios:
        provider = LiveProvider(settings)
        try:
            investigator = Investigator(SCENARIOS[scenario], provider=provider)
            case = investigator.new_case()
            await investigator.run(case)
            run = case.run
            results.append({
                "scenario": scenario, "mode": run.mode, "provider": run.provider, "model": run.model,
                "duration_ms": run.duration_ms, "model_requests": run.model_requests, "model_responses": run.model_responses,
                "tools": [{"tool": event.tool, "outcome": event.outcome} for event in run.events],
                "status": case.status, "disposition": case.disposition, "stop_reason": run.stop_reason,
                "evidence_count": len(case.evidence), "findings": [item.code for item in case.findings],
                "verification_task_count": len(case.tasks),
                "tool_validation": [
                    {"tool": event.tool, "status": event.status, "sequence": event.sequence,
                     "validation": event.validation.model_dump(mode="json")}
                    for event in run.timeline if event.kind == "tool_execution_completed" and event.validation
                ],
                "errors": [{"reason": event.reason, "diagnostic": event.summary, "attempt": event.attempt}
                           for event in run.timeline if event.kind == "model_request_completed" and event.reason],
            })
        finally:
            await provider.client.close()
    return {**report, "investigations": results}


async def _check_compatibility(settings: LiveSettings, text_only: bool) -> dict:
    provider = LiveProvider(settings.model_copy(update={"retries": 0, "model_calls": 1 if text_only else 5}))
    stage_ms: dict[str, int] = {}
    try:
        start = perf_counter()
        try:
            await basic_text(provider)
        except (ProviderFailure, SmokeFailed) as exc:
            raise SmokeFailed(f"basic_text: {exc}") from None
        stage_ms["basic_text"] = round((perf_counter() - start) * 1000)
        compatibility = {"basic_text": True}
        if not text_only:
            compatibility.update(await smoke(provider, stage_ms))
        reported_model = provider.reported_model
        compatibility_requests = provider.requests
    except SmokeFailed as exc:
        raise SmokeFailed(f"{exc}; endpoint={settings.url}chat/completions; model={settings.model}; "
                          f"requests={provider.requests}; successful_responses={provider.responses}; "
                          f"completed={','.join(stage_ms) or 'none'}") from None
    finally:
        await provider.client.close()
    return {"compatibility_model": reported_model or settings.model,
            "compatibility": compatibility, "compatibility_requests": compatibility_requests,
            "compatibility_stage_ms": stage_ms}


def main() -> int:
    parser = argparse.ArgumentParser(description="Run live synthetic LedgerLock provider checks.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--scenario", choices=SCENARIOS, default="coordinated")
    group.add_argument("--all", action="store_true")
    group.add_argument("--compat-only", action="store_true")
    group.add_argument("--text-only", action="store_true")
    parser.add_argument("--investigation-only", action="store_true", help="Skip the five compatibility requests.")
    args = parser.parse_args()
    if args.investigation_only and (args.compat_only or args.text_only):
        parser.error("--investigation-only requires an investigation scenario")
    scenarios = [] if args.compat_only or args.text_only else (list(SCENARIOS) if args.all else [args.scenario])
    try:
        result = asyncio.run(_run(scenarios, text_only=args.text_only, investigation_only=args.investigation_only))
        print(json.dumps(result))
    except (SmokeFailed, ConfigurationError, ProviderFailure) as exc:
        print(f"Provider probe failed. {exc}")
        return 1
    except Exception:
        print("Provider probe failed unexpectedly. Check credentials, model compatibility, and network access.")
        return 1
    return int(any(case["status"] == "incomplete" for case in result["investigations"]))


if __name__ == "__main__":
    raise SystemExit(main())
