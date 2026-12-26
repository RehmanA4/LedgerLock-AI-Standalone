"""Provider transport, adaptive execution and case-owned progress checks."""

import asyncio
import json
import socket
from datetime import timedelta

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from ledgerlock import api
from ledgerlock.investigator import Investigator
from ledgerlock.models import now
from ledgerlock.provider import ConfigurationError, LiveProvider, LiveSettings, ProviderFailure
from ledgerlock.provider_smoke import basic_text, smoke
from ledgerlock.scenarios import SCENARIOS
from ledgerlock.store import Conflict, InvestigationStore

BASE = "https://generativelanguage.googleapis.com/v1beta/openai/"
NVIDIA = "https://integrate.api.nvidia.com/v1/"
SECRET = "mock-secret-never-serialized"
MODEL = "test/structured-tool-model"


def settings(**overrides):
    args = dict(url=BASE, model=MODEL, api_key=SECRET, timeout=2, seconds=12, retries=0)
    return LiveSettings(**(args | overrides))


def response(*calls, text=None):
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = [{"id": f"tool-{index}", "type": "function",
                                  "function": {"name": name, "arguments": json.dumps(args)}}
                                 for index, (name, args) in enumerate(calls)]
    return httpx.Response(200, json={"id": "mock-response", "object": "chat.completion", "created": 0, "model": MODEL,
                                     "choices": [{"index": 0, "message": message,
                                                  "finish_reason": "tool_calls" if calls else "stop"}]})


def payload(message):
    return json.loads(message["content"].removeprefix("ERROR: "))


def adaptive(request):
    """A mock provider chooses from the actual context and tool results, through the SDK."""
    body = json.loads(request.content)
    assert request.headers["Authorization"] == f"Bearer {SECRET}"
    assert body["max_tokens"] == 4096
    assert "schedule_payment" not in {item["function"]["name"] for item in body["tools"]}
    messages = body["messages"]
    anchor = json.loads(messages[1]["content"])["anchor_invoice_id"]
    last = messages[-1]
    if last["role"] == "user":
        return response(("get_invoice", {"invoice_id": anchor}))
    state = payload(last)
    plan = state["plan"]
    actions = plan["next_actions"]
    if plan["phase"] == "collecting":
        # An arrangement-oriented lead checks the registry first. Other leads expand invoices first.
        invoice = next((e["source"] for e in state.get("evidence", []) if e["source"]["kind"] == "invoice"), None)
        prefer = "check_shared_arrangement" if invoice and "FACTORING" in invoice["claimed_account"] else "find_shared_accounts"
        choice = next((item for item in actions if item["tool"] == prefer), actions[0])
        return response((choice["tool"], choice["arguments"]))
    if actions:
        return response(*[(item["tool"], item["arguments"]) for item in actions])
    return response(text="Finished.")


async def investigate(handler, scenario="coordinated", **kwargs):
    provider = LiveProvider(settings(**kwargs), transport=httpx.MockTransport(handler))
    try:
        investigator = Investigator(SCENARIOS[scenario], provider=provider)
        case = investigator.new_case()
        await investigator.run(case)
        return case
    finally:
        await provider.client.close()


def test_adaptive_sdk_tool_selection_differs_across_all_three_scenarios():
    async def run():
        return [await investigate(adaptive, scenario) for scenario in SCENARIOS]

    cases = asyncio.run(run())
    assert [case.disposition for case in cases] == ["potential_coordination", "documented_arrangement", "inconclusive"]
    assert [len(case.tasks) for case in cases] == [1, 0, 1]
    sequences = [[event.tool for event in case.run.events] for case in cases]
    assert sequences[0][:2] == ["get_invoice", "find_shared_accounts"]
    assert sequences[1][:2] == ["get_invoice", "check_shared_arrangement"]
    assert len({tuple(sequence) for sequence in sequences}) == 3
    for case in cases:
        assert case.run.mode == "live_ai"
        assert case.run.provider == "gemini" and case.run.model == MODEL
        assert case.run.stop_reason == "workflow_complete"
        assert case.run.model_requests == case.run.model_responses > 2
        assert case.run.duration_ms is not None
        event_kinds = {event.kind for event in case.run.timeline}
        assert {"investigation_started", "model_request_started", "tool_selected", "tool_execution_started",
                "tool_execution_completed", "evidence_discovered", "relationship_discovered",
                "finding_validated", "investigation_completed"} <= event_kinds
        assert SECRET not in case.model_dump_json()


def test_nvidia_uses_the_same_live_tool_contract_and_exact_configured_endpoint():
    def mock(request):
        assert str(request.url) == NVIDIA + "chat/completions"
        return adaptive(request)

    case = asyncio.run(investigate(mock, "legitimate", url=NVIDIA))
    assert case.run.provider == "nvidia_nim" and case.status == "completed"


def test_provider_diagnostic_preserves_sdk_dns_failure_without_raw_error_text():
    def mock(request):
        raise httpx.ConnectError(f"[Errno 11001] getaddrinfo failed {SECRET}", request=request)

    async def check():
        provider = LiveProvider(settings(), transport=httpx.MockTransport(mock))
        try:
            with pytest.raises(ProviderFailure) as error:
                await basic_text(provider)
            assert str(error.value) == (
                "provider_unavailable (APIConnectionError -> ConnectError; DNS resolution failed; OS error 11001)"
            )
            assert provider.requests == 1 and provider.responses == 0
        finally:
            await provider.client.close()

    asyncio.run(check())


def test_compatibility_stages_preserve_gemini_tool_metadata_and_bound_output():
    calls = []

    def mock(request):
        assert str(request.url) == BASE + "chat/completions"
        body = json.loads(request.content)
        calls.append(body)
        assert body["max_tokens"] == 4096
        step = len(calls)
        if step == 1:
            assert set(body) == {"model", "messages", "max_tokens"}
            return response(text="Connection successful")
        if step == 2:
            assert body["response_format"] == {"type": "json_object"}
            return response(text='{"invoice_id":"SYN-READ-1","amount_minor":12500}')
        if step == 3:
            assert body["tool_choice"] == "auto"
            result = response(("get_invoice", {"invoice_id": "B-I1"})).json()
            result["choices"][0]["message"]["tool_calls"][0]["extra_content"] = {
                "google": {"thought_signature": "opaque-fixture"}
            }
            return httpx.Response(200, json=result)
        preceding_tool = body["messages"][2]["tool_calls"][0]
        assert preceding_tool["extra_content"] == {"google": {"thought_signature": "opaque-fixture"}}
        if step == 4:
            observed = json.loads(body["messages"][-1]["content"])
            return response(("check_shared_arrangement", {"account": observed["claimed_account"]}))
        result = json.loads(body["messages"][-1]["content"])
        return response(text=json.dumps({"arrangement": result["status"], "registry_reference": result["registry_reference"]}))

    async def check():
        provider = LiveProvider(settings(), transport=httpx.MockTransport(mock))
        try:
            stages = {}
            await basic_text(provider)
            assert all((await smoke(provider, stages)).values())
            assert list(stages) == ["structured_json", "single_tool", "follow_up_tool", "tool_result"]
            assert len(calls) == provider.responses == 5
        finally:
            await provider.client.close()

    asyncio.run(check())


def test_google_http_400_key_error_is_classified_without_leaking_body():
    def mock(_):
        return httpx.Response(400, json={"error": {"status": "INVALID_ARGUMENT", "message": SECRET, "details": [{
            "@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID", "metadata": {"key": SECRET},
        }]}})

    case = asyncio.run(investigate(mock))
    assert case.run.stop_reason == "provider_auth"
    event = next(event for event in case.run.timeline if event.kind == "model_request_completed")
    assert event.summary == "HTTP 400, BadRequestError, INVALID_ARGUMENT, API_KEY_INVALID"
    assert SECRET not in case.model_dump_json()


def test_suppresses_duplicate_calls_and_enforces_attempt_budget_without_retrying_tools():
    def mock(_request):
        tool = ("get_invoice", {"invoice_id": "A-I1"})
        return response(tool, tool, tool, tool)

    case = asyncio.run(investigate(mock, tool_calls=3))
    assert case.status == "incomplete"
    assert case.run.stop_reason == "tool_call_limit"
    assert case.run.tool_attempts == 3 and case.run.steps == 1
    assert len(case.evidence) == 1
    assert sum(event.status == "duplicate" for event in case.run.timeline) == 2


def test_invalid_model_tools_and_false_evidence_stay_out_of_events_and_findings():
    def mock(request):
        body = json.loads(request.content)
        if body["messages"][-1]["role"] == "user":
            return response(("get_invoice", {"invoice_id": "A-I1"}))
        if len(body["messages"]) == 4:
            return response((SECRET, {"payload": SECRET}),
                            ("record_finding", {"code": "shared_beneficiary", "evidence_ids": ["0" * 32]}),
                            ("get_invoice", {"invoice_id": "A-I1", "override": SECRET}))
        return response(text=f"Claimed approval and included {SECRET}")

    case = asyncio.run(investigate(mock))
    assert case.status == "incomplete" and len(case.evidence) == 1
    assert [event.outcome for event in case.run.events] == ["ok", "rejected", "rejected", "rejected"]
    assert not case.findings and not case.tasks
    assert SECRET not in case.model_dump_json()
    assert all(not event.arguments for event in case.run.timeline if event.status == "rejected")


def test_structured_feedback_corrects_rejected_findings_and_verification_without_weakening_validation():
    turns = 0

    def mock(request):
        nonlocal turns
        body = json.loads(request.content)
        messages = body["messages"]
        if messages[-1]["role"] == "user":
            definitions = {item["function"]["name"]: item["function"]["parameters"] for item in body["tools"]}
            finding = definitions["record_finding"]
            assert set(finding["required"]) == {"code", "evidence_ids"}
            assert finding["additionalProperties"] is False
            assert "potential_coordination" in finding["properties"]["code"]["enum"]
            assert finding["properties"]["evidence_ids"]["items"]["pattern"] == "^([0-9a-f]{32}|E[0-9]{2,3})$"
            assert set(definitions["create_verification_task"]["required"]) == {"supplier_id", "evidence_ids"}
            return adaptive(request)
        plan = payload(messages[-1])["plan"]
        if plan["phase"] == "collecting":
            return adaptive(request)

        turns += 1
        actions = plan["next_actions"]
        if turns == 1:
            assert all(action["tool"] == "record_finding" for action in actions)
            prerequisite = plan["verification_requires"]
            args = next(action["arguments"] for action in actions if action["arguments"]["code"] == prerequisite)
            assert args["evidence_ids"] and all(ref.startswith("E") for ref in args["evidence_ids"])
            malformed = ("record_finding", {"classification": SECRET, "code": "confirmed_fraud", "evidence_ids": ["A-I1"]})
            return response(malformed, malformed,
                            ("record_finding", {**args, "evidence_ids": ["0" * 32]}),
                            ("record_finding", {**args, "evidence_ids": args["evidence_ids"][:1]}),
                            ("create_verification_task", {"supplier_id": "A-S1", "evidence_ids": args["evidence_ids"]}))
        if turns == 2:
            bad, duplicate, foreign, subset, premature = [payload(message)["validation"] for message in messages[-5:]]
            assert bad["code"] == "invalid_arguments"
            assert {(issue["field"], issue["issue"]) for issue in bad["issues"]} == {
                ("code", "unsupported_classification"), ("evidence_ids", "invalid_evidence_id_format"),
                ("arguments", "unexpected_field")}
            assert [error["code"] for error in (duplicate, foreign, subset, premature)] == [
                "duplicate_invalid_call", "unknown_evidence_ids", "evidence_set_mismatch", "verification_finding_required"]
            assert SECRET not in json.dumps([payload(message) for message in messages[-5:]])
            assert all(action["tool"] == "record_finding" for action in actions)
            return adaptive(request)
        action, = actions
        args = action["arguments"]
        assert action["tool"] == "create_verification_task" and "verification_requires" not in plan
        if turns == 3:
            return response(("create_verification_task", {**args, "evidence_ids": args["evidence_ids"][:1]}))
        assert payload(messages[-1])["validation"]["code"] == "verification_evidence_mismatch"
        return adaptive(request)

    case = asyncio.run(investigate(mock, url=NVIDIA))
    assert case.run.stop_reason == "workflow_complete" and case.status == "needs_review"
    assert case.disposition == "potential_coordination" and len(case.tasks) == 1
    assert len(case.evidence) == 12 and len(case.findings) == 6 and turns == 4
    known = {item.id for item in case.evidence}
    assert all(set(item.evidence_ids) <= known for item in [*case.findings, *case.tasks])
    assert sum(event.status == "duplicate" for event in case.run.timeline) == 1
    validation = [event for event in case.run.timeline if event.validation]
    assert all(not event.arguments and not event.evidence_ids for event in validation)
    assert SECRET not in case.model_dump_json()


def test_finalization_stops_after_three_stalled_decisions():
    final_turns = 0

    def mock(request):
        nonlocal final_turns
        messages = json.loads(request.content)["messages"]
        if messages[-1]["role"] == "tool" and payload(messages[-1])["plan"]["phase"] == "finalizing":
            final_turns += 1
            return response(("record_finding", {"evidence_ids": ["0" * 32]}))
        return adaptive(request)

    case = asyncio.run(investigate(mock, url=NVIDIA))
    assert case.status == "incomplete" and case.run.stop_reason == "validation_correction_limit"
    assert final_turns == 3 and len(case.evidence) == 12 and not case.findings and not case.tasks
    assert sum(event.status == "duplicate" for event in case.run.timeline) == 2


def test_collection_does_not_consume_reserved_model_requests():
    case = asyncio.run(investigate(lambda _: response(("get_invoice", {"invoice_id": "A-I1"})), model_calls=8))
    assert case.status == "incomplete" and case.run.stop_reason == "collection_budget"
    assert case.run.model_requests == 6 and len(case.evidence) == 1


def test_sixty_second_requests_and_five_minute_case_keep_finalization_time(monkeypatch):
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", NVIDIA)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", MODEL)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", SECRET)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_TIMEOUT_S", "60")
    monkeypatch.setenv("LEDGERLOCK_RUN_TIMEOUT_S", "300")
    configured = LiveSettings.from_env()
    assert configured.timeout == 60 and configured.seconds == 300
    original = asyncio.timeout
    deadlines = []

    def track_timeout(seconds):
        deadlines.append(seconds)
        return original(seconds)

    monkeypatch.setattr(asyncio, "timeout", track_timeout)
    case = asyncio.run(investigate(adaptive, url=NVIDIA, timeout=configured.timeout, seconds=configured.seconds))
    assert case.run.stop_reason == "workflow_complete" and len(case.tasks) == 1
    assert 299 < deadlines[0] <= 300
    assert 179 < deadlines[1] <= 180
    assert deadlines.count(60) == case.run.model_requests
    assert deadlines[-2:] == [60, 60]
    monkeypatch.setenv("LEDGERLOCK_RUN_TIMEOUT_S", "301")
    with pytest.raises(ConfigurationError):
        LiveSettings.from_env()


@pytest.mark.parametrize(("status", "reason"), [(429, "rate_limited"), (404, "model_unavailable"),
                                               (401, "provider_auth"), (503, "provider_unavailable")])
def test_provider_errors_never_fall_back_or_expose_response_bodies(status, reason):
    def mock(_):
        return httpx.Response(status, json={"error": {"message": SECRET}})

    case = asyncio.run(investigate(mock))
    assert case.run.mode == "live_ai" and case.status == "incomplete"
    assert case.run.stop_reason == reason and case.run.model_requests == 1 and case.run.model_responses == 0
    assert SECRET not in case.model_dump_json()
    assert not case.run.events


def test_retry_consumes_a_model_request_and_budget_stops_further_sends():
    requests = []

    def mock(request):
        requests.append(request)
        return (httpx.Response(429, headers={"retry-after": "0"}, json={"error": SECRET})
                if len(requests) == 1 else response(("get_invoice", {"invoice_id": "A-I1"})))

    case = asyncio.run(investigate(mock, retries=1, model_calls=2))
    assert len(requests) == case.run.model_requests == 2
    assert case.run.model_responses == 1
    assert case.run.stop_reason == "model_call_limit"
    assert case.status == "incomplete" and len(case.evidence) == 1
    assert [event.status for event in case.run.timeline if event.kind == "model_request_completed"] == ["failed", "ok"]


@pytest.mark.parametrize("reason", ["invalid_response", "output_limit"])
def test_invalid_or_excessive_model_output_cannot_execute_tools(reason):
    def mock(_request):
        tool = response(("get_invoice", {"invoice_id": "A-I1"})).json()
        if reason == "invalid_response":
            tool["choices"] = []
        else:
            tool["usage"] = {"prompt_tokens": 20, "completion_tokens": 4097, "total_tokens": 4117}
        return httpx.Response(200, json=tool)

    case = asyncio.run(investigate(mock))
    assert case.run.stop_reason == reason and case.status == "incomplete"
    assert case.run.model_requests == 1
    assert not case.evidence and not case.run.events


def truncated_response():
    result = response(("get_invoice", {"invoice_id": "A-I1"}), ("get_supplier", {})).json()
    choice = result["choices"][0]
    choice["finish_reason"] = "length"
    choice["message"]["tool_calls"][1]["function"]["arguments"] = '{"supplier_id": "' + SECRET
    choice["message"]["reasoning_content"] = SECRET
    result["usage"] = {"prompt_tokens": 20, "completion_tokens": 4096, "total_tokens": 4116,
                       "completion_tokens_details": {"reasoning_tokens": 3900}}
    return httpx.Response(200, json=result)


def test_truncated_nvidia_turn_replays_clean_transcript_and_finishes_coordinated_case():
    attempts = []
    repeated_refs = set()

    def mock(request):
        body = json.loads(request.content)
        attempts.append(body)
        assert body["max_tokens"] == 4096 and "enable_thinking" not in body
        assert SECRET not in json.dumps(body)
        evidence_ids = set()
        for message in body["messages"][:-1]:
            if message["role"] == "tool":
                prior = payload(message)
                assert "plan" not in prior
        for message in body["messages"]:
            if message["role"] == "tool":
                current = payload(message)
                refs = set(current.get("evidence_refs", []))
                assert refs <= evidence_ids
                repeated_refs.update(refs)
                for entry in current.get("evidence", []):
                    assert entry["id"] not in evidence_ids
                    evidence_ids.add(entry["id"])
        if len(attempts) == 11:
            assert body["reasoning_budget"] == 1024
            return truncated_response()
        if len(attempts) == 12:
            assert body["reasoning_budget"] == 512
            assert body["messages"][1:] == attempts[10]["messages"][1:]
            assert "Keep this turn short" in body["messages"][0]["content"]
        else:
            assert body["reasoning_budget"] == 1024
        return adaptive(request)

    case = asyncio.run(investigate(mock, url=NVIDIA, retries=1, nvidia_reasoning_budget=1024))
    assert case.run.mode == "live_ai" and case.run.stop_reason == "workflow_complete"
    assert case.status == "needs_review" and case.disposition == "potential_coordination"
    assert len(case.tasks) == 1 and repeated_refs
    assert [event.tool for event in case.run.events].count("get_invoice") == 1
    assert all(event.outcome == "ok" for event in case.run.events)
    assert case.run.model_requests == case.run.model_responses + 1 == len(attempts)
    assert all(set(item.evidence_ids) <= {evidence.id for evidence in case.evidence} for item in [*case.findings, *case.tasks])
    event, = [event for event in case.run.timeline if event.reason == "output_limit"]
    assert event.attempt == 11 and event.summary == (
        "max_tokens=4096, finish_reason=length, completion_tokens=4096, reasoning_tokens=3900"
    )
    assert SECRET not in case.model_dump_json()


@pytest.mark.parametrize(("retries", "model_calls", "attempts"), [(3, 24, 3), (1, 2, 2), (0, 24, 2)])
def test_persistent_truncation_remains_incomplete_and_respects_request_budgets(retries, model_calls, attempts):
    def mock(request):
        messages = json.loads(request.content)["messages"]
        if messages[-1]["role"] == "user":
            return response(("get_invoice", {"invoice_id": "A-I1"}))
        return truncated_response()

    case = asyncio.run(investigate(mock, retries=retries, model_calls=model_calls))
    assert case.run.mode == "live_ai" and case.status == "incomplete"
    assert case.run.stop_reason == "output_limit" and case.run.model_requests == attempts
    assert case.run.model_responses == 1
    assert [event.tool for event in case.run.events] == ["get_invoice"]
    assert [entry.source.id for entry in case.evidence] == ["A-I1"]
    assert not case.findings and not case.tasks


def test_output_and_optional_nvidia_reasoning_budgets_from_env(monkeypatch):
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", NVIDIA)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", MODEL)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", SECRET)
    monkeypatch.setenv("LEDGERLOCK_MAX_OUTPUT_TOKENS", "4096")
    monkeypatch.setenv("LEDGERLOCK_NVIDIA_REASONING_BUDGET", "1024")
    configured = LiveSettings.from_env()
    assert configured.output_tokens == 4096 and configured.nvidia_reasoning_budget == 1024
    monkeypatch.setenv("LEDGERLOCK_NVIDIA_REASONING_BUDGET", "4096")
    with pytest.raises(ConfigurationError):
        LiveSettings.from_env()
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", BASE)
    assert LiveSettings.from_env().nvidia_reasoning_budget is None
    monkeypatch.setenv("LEDGERLOCK_MAX_OUTPUT_TOKENS", "8193")
    with pytest.raises(ConfigurationError):
        LiveSettings.from_env()


@pytest.mark.parametrize(("timeout", "seconds", "reason"), [(0.03, 1, "provider_timeout"), (1, 0.03, "timeout")])
def test_model_and_run_timeouts_are_distinct(timeout, seconds, reason):
    async def mock(_):
        await asyncio.sleep(2)
        return response(text="late")

    case = asyncio.run(investigate(mock, timeout=timeout, seconds=seconds))
    assert case.run.stop_reason == reason and case.status == "incomplete"
    assert case.run.model_requests == 1 and case.run.model_responses == 0


def test_sixty_second_configuration_survives_the_smoke_suite_deadline(monkeypatch):
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", BASE)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", MODEL)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", SECRET)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_TIMEOUT_S", "60")
    configured = LiveSettings.from_env()
    assert configured.timeout == 60
    original_timeout = asyncio.timeout
    deadlines = []

    def track_timeout(seconds):
        deadlines.append(seconds)
        return original_timeout(seconds)

    def mock(_request):
        return response(text='{"invoice_id":"SYN-READ-1","amount_minor":12500}')

    async def check():
        provider = LiveProvider(configured, transport=httpx.MockTransport(mock))
        try:
            with pytest.raises(ValueError, match="single_tool"):
                await smoke(provider)
        finally:
            await provider.client.close()

    monkeypatch.setattr(asyncio, "timeout", track_timeout)
    asyncio.run(check())
    assert deadlines == [241, 60, 60]


def test_expired_run_recovery_keeps_committed_evidence_and_fences_late_writes(tmp_path):
    store = InvestigationStore(tmp_path / "ledgerlock.sqlite")
    owner = store.authenticate(store.open_session().session_token)
    snapshots = []

    async def run():
        provider = LiveProvider(settings(), transport=httpx.MockTransport(adaptive))
        try:
            investigator = Investigator(SCENARIOS["legitimate"], provider=provider)
            case = investigator.new_case()
            await investigator.run(case, lambda c: snapshots.append(c.model_copy(deep=True)) if c.evidence else None)
        finally:
            await provider.client.close()

    asyncio.run(run())
    partial = snapshots[0]
    partial.run.deadline_at = now() - timedelta(seconds=20)
    store.insert(owner, partial)
    reopened = InvestigationStore(store.path)
    case = reopened.get(owner, partial.id)
    assert case.status == "incomplete" and case.run.stop_reason == "interrupted"
    assert case.evidence == partial.evidence
    assert case.run.timeline[-1].reason == "interrupted"
    assert reopened.get(owner, partial.id).run.timeline == case.run.timeline
    with pytest.raises(Conflict):
        store.checkpoint(owner, partial)


def test_missing_credentials_and_explicitly_disabled_live_mode_fail_closed(monkeypatch, tmp_path):
    monkeypatch.delenv("LEDGERLOCK_ENABLE_LIVE", raising=False)
    for key in ("LEDGERLOCK_PROVIDER_URL", "OPENAI_COMPAT_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    with TestClient(api.create_app(tmp_path / "ledgerlock.sqlite"), client=("127.0.0.1", 50000)) as client:
        headers = {"Authorization": f"Bearer {client.post('/api/sessions').json()['session_token']}"}
        start = {"mode": "live_ai", "scenario": "legitimate"}
        assert client.post("/api/investigations", headers=headers, json=start).status_code == 403
        monkeypatch.setenv("LEDGERLOCK_ENABLE_LIVE", "1")
        assert client.post("/api/investigations", headers=headers, json=start).status_code == 503
        demo = client.post("/api/investigations", headers=headers, json={"scenario": "legitimate"})
        assert demo.status_code == 201 and demo.json()["run"]["mode"] == "deterministic"


def test_provider_failure_persists_partial_evidence_through_the_api(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLOCK_ENABLE_LIVE", "1")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", BASE)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", MODEL)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", SECRET)

    def mock(request):
        if len(json.loads(request.content)["messages"]) == 2:
            return response(("get_invoice", {"invoice_id": "C-I1"}))
        return httpx.Response(404, json={"error": {"message": SECRET}})

    monkeypatch.setattr(api, "LiveProvider", lambda config: LiveProvider(config, transport=httpx.MockTransport(mock)))
    with TestClient(api.create_app(tmp_path / "ledgerlock.sqlite"), client=("127.0.0.1", 50000)) as client:
        headers = {"Authorization": f"Bearer {client.post('/api/sessions').json()['session_token']}"}
        start = client.post("/api/investigations", headers=headers, json={"mode": "live_ai", "scenario": "inconclusive"})
        assert start.status_code == 202
        route = start.headers["Location"]
        result = client.get(route, headers=headers)
        assert result.json()["run"]["stop_reason"] == "model_unavailable"
        assert result.json()["run"]["mode"] == "live_ai" and result.json()["status"] == "incomplete"
        assert SECRET not in result.text
        assert [e["source"]["id"] for e in client.get(route + "/evidence", headers=headers).json()["evidence"]] == ["C-I1"]


def test_live_http_progress_is_visible_before_completion_and_scoped_to_owner(monkeypatch, tmp_path):
    monkeypatch.setenv("LEDGERLOCK_ENABLE_LIVE", "1")
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_URL", BASE)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_API_KEY", SECRET)
    monkeypatch.setenv("LEDGERLOCK_PROVIDER_MODEL", MODEL)

    async def run():
        pause, can_continue = asyncio.Event(), asyncio.Event()

        async def mock(request):
            body = json.loads(request.content)
            if len(body["messages"]) == 4:
                pause.set()
                await can_continue.wait()
            return adaptive(request)

        monkeypatch.setattr(api, "LiveProvider",
                            lambda config: LiveProvider(config, transport=httpx.MockTransport(mock)))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{listener.getsockname()[1]}"
            app = api.create_app(tmp_path / "ledgerlock.sqlite")
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        await asyncio.sleep(0.01)
                    async with httpx.AsyncClient(base_url=url, trust_env=False) as client:
                        async def new_session():
                            result = await client.post("/api/sessions")
                            return {"Authorization": f"Bearer {result.json()['session_token']}"}

                        owner, stranger = await new_session(), await new_session()
                        start = await client.post("/api/investigations", headers=owner,
                                                  json={"mode": "live_ai", "scenario": "legitimate"})
                        assert start.status_code == 202
                        assert start.json()["run"]["mode"] == "live_ai" and start.json()["status"] == "running"
                        route = start.headers["Location"]
                        await pause.wait()
                        partial = await client.get(route + "/evidence", headers=owner)
                        assert len(partial.json()["evidence"]) == 1
                        assert (await client.get(f"{route}/events", headers=stranger)).status_code == 404
                        assert (await client.get(f"{route}/events")).status_code == 401
                        running = await client.get(f"{route}/events", headers=owner, params={"limit": 2})
                        page = running.json()
                        assert page["status"] == "running" and page["next_after"] == 2 and page["has_more"]
                        assert running.headers["Cache-Control"] == "no-store"
                        assert SECRET not in running.text
                        assert (await client.post("/api/investigations", headers=stranger,
                                                  json={"mode": "live_ai", "scenario": "inconclusive"})).status_code == 429
                        can_continue.set()
                        while True:
                            final = (await client.get(route, headers=owner)).json()
                            if final["status"] != "running":
                                break
                            await asyncio.sleep(0.01)
                        assert final["status"] == "completed" and final["run"]["provider"] == "gemini"
                        assert (await client.get(route + "/events", headers=owner, params={"after": 2})
                                ).json()["events"][0]["sequence"] == 3
            finally:
                can_continue.set()
                server.should_exit = True
                await task

    asyncio.run(run())
