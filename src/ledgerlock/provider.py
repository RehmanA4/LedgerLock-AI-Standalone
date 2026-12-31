"""Explicit LedgerLock provider configuration and bounded network attempts."""

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Annotated

import httpx
import openai
from pydantic import Field, SecretStr, StringConstraints, ValidationError, model_validator

from .llm.openai_compat import OpenAICompatProvider
from .models import StopReason, StrictModel

PROVIDERS = {
    "https://generativelanguage.googleapis.com/v1beta/openai/": "gemini",
    "https://integrate.api.nvidia.com/v1/": "nvidia_nim",
}
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}")
GOOGLE_AUTH_REASONS = (
    "API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED",
    "API_KEY_HTTP_REFERRER_BLOCKED", "API_KEY_IP_ADDRESS_BLOCKED",
)


class ConfigurationError(ValueError):
    pass


class ProviderFailure(Exception):
    def __init__(self, reason: StopReason, diagnostic: str | None = None):
        super().__init__(f"{reason} ({diagnostic})" if diagnostic else reason)
        self.reason = reason
        self.diagnostic = diagnostic


class LiveSettings(StrictModel):
    url: str
    model: Annotated[str, StringConstraints(pattern=MODEL_ID.pattern)]
    api_key: SecretStr
    timeout: float = Field(default=12, gt=0, le=60)
    output_tokens: int = Field(default=4096, ge=128, le=8192)
    nvidia_reasoning_budget: int | None = Field(default=None, ge=128, le=4096)
    retries: int = Field(default=1, ge=0, le=3)
    model_calls: int = Field(default=24, ge=1, le=50)
    steps: int = Field(default=28, ge=1, le=60)
    tool_calls: int = Field(default=36, ge=1, le=80)
    seconds: float = Field(default=90, gt=0, le=300)

    @property
    def provider(self) -> str:
        return PROVIDERS[self.url]

    @model_validator(mode="after")
    def leave_room_for_output(self) -> "LiveSettings":
        if self.nvidia_reasoning_budget is not None and self.nvidia_reasoning_budget >= self.output_tokens:
            raise ValueError("NVIDIA reasoning budget must be smaller than the output budget")
        return self

    @classmethod
    def from_env(cls) -> "LiveSettings":
        url = os.environ.get("LEDGERLOCK_PROVIDER_URL") or os.environ.get("OPENAI_COMPAT_BASE_URL", "")
        url = url.rstrip("/") + "/"
        if url not in PROVIDERS:
            raise ConfigurationError("Set LEDGERLOCK_PROVIDER_URL to the supported Gemini or NVIDIA NIM endpoint.")
        model = os.environ.get("LEDGERLOCK_PROVIDER_MODEL") or os.environ.get("OPENAI_COMPAT_MODEL", "")
        key = os.environ.get("LEDGERLOCK_PROVIDER_API_KEY") or os.environ.get("OPENAI_COMPAT_API_KEY", "")
        if not key.strip() or not MODEL_ID.fullmatch(model) or key in model:
            raise ConfigurationError("Set LEDGERLOCK_PROVIDER_MODEL and LEDGERLOCK_PROVIDER_API_KEY in the server process.")
        names = {
            "timeout": "LEDGERLOCK_PROVIDER_TIMEOUT_S", "output_tokens": "LEDGERLOCK_MAX_OUTPUT_TOKENS",
            "retries": "LEDGERLOCK_MAX_RETRIES", "model_calls": "LEDGERLOCK_MAX_MODEL_CALLS",
            "steps": "LEDGERLOCK_MAX_STEPS", "tool_calls": "LEDGERLOCK_MAX_TOOL_CALLS", "seconds": "LEDGERLOCK_RUN_TIMEOUT_S",
        }
        if PROVIDERS[url] == "nvidia_nim":
            names["nvidia_reasoning_budget"] = "LEDGERLOCK_NVIDIA_REASONING_BUDGET"
        overrides = {field: os.environ[var] for field, var in names.items() if var in os.environ}
        try:
            return cls(url=url, model=model, api_key=key, **overrides)
        except ValidationError:
            raise ConfigurationError("One or more LedgerLock provider or budget settings are invalid.") from None


def _status_fields(exc: openai.APIStatusError) -> dict:
    body = exc.body if isinstance(exc.body, dict) else {}
    nested = body.get("error")
    return nested if isinstance(nested, dict) else body


def _google_auth_reason(fields: dict) -> str | None:
    details = fields.get("details")
    if isinstance(details, list):
        return next((entry["reason"] for entry in details if isinstance(entry, dict)
                     and entry.get("@type") == "type.googleapis.com/google.rpc.ErrorInfo"
                     and entry.get("reason") in GOOGLE_AUTH_REASONS), None)
    return None


def _error_reason(exc: Exception) -> tuple[StopReason, bool]:
    if isinstance(exc, ProviderFailure):
        return exc.reason, False
    if isinstance(exc, (TimeoutError, openai.APITimeoutError)):
        return "provider_timeout", True
    if isinstance(exc, openai.APIConnectionError):
        return "provider_unavailable", True
    if isinstance(exc, openai.APIStatusError):
        status = exc.status_code
        if status == 429:
            return "rate_limited", True
        if status in (401, 403) or (status == 400 and _google_auth_reason(_status_fields(exc))):
            return "provider_auth", False
        if status == 404:
            return "model_unavailable", False
        if status >= 500:
            return "provider_unavailable", True
        return "provider_rejected", False
    return "invalid_response", False


def provider_diagnostic(exc: Exception) -> str:
    """Retain error types and vetted codes without logging URLs, messages or HTTP bodies."""
    if isinstance(exc, ProviderFailure):
        return exc.diagnostic or exc.reason
    if isinstance(exc, openai.APIStatusError):
        fields = _status_fields(exc)
        status = fields.get("status")
        param = fields.get("param")
        parts = [f"HTTP {exc.status_code}", type(exc).__name__]
        if status in ("INVALID_ARGUMENT", "UNAUTHENTICATED", "PERMISSION_DENIED", "NOT_FOUND",
                      "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED", "UNAVAILABLE", "INTERNAL"):
            parts.append(status)
        if param in ("model", "messages", "tools", "tool_choice", "response_format", "max_tokens"):
            parts.append(f"parameter={param}")
        if reason := _google_auth_reason(fields):
            parts.append(reason)
        return ", ".join(parts)

    causes = []
    category = None
    code = None
    current: BaseException | None = exc
    while current is not None and len(causes) < 8:
        cls = type(current)
        module = cls.__module__.split(".")[0]
        causes.append(cls.__name__ if module in {"openai", "httpx", "httpcore", "builtins", "socket", "ssl"}
                      else "Error")
        if module in {"httpx", "httpcore", "socket", "ssl"}:
            message = str(current).lower()
            number = re.search(r"\[(?:errno|winerror) (-?\d{1,6})\]", message)
            if number:
                code = int(number.group(1))
            elif isinstance(getattr(current, "errno", None), int):
                code = current.errno
            if any(phrase in message for phrase in ("getaddrinfo failed", "name resolution", "nodename nor servname",
                                                     "no such host is known", "name or service not known")):
                category = "DNS resolution failed"
            elif "certificate_verify_failed" in message or "certificate verify failed" in message:
                category = "TLS certificate verification failed"
            elif cls.__name__ == "ProxyError":
                category = "proxy connection failed"
        current = current.__cause__
    detail = " -> ".join(causes)
    if category:
        detail += f"; {category}"
    if code is not None:
        detail += f"; OS error {code}"
    return detail


def _compact_tool_history(messages: list[dict]) -> list[dict]:
    """Retain tool results, with the current checklist in the latest result only."""
    compact = messages.copy()
    for index, message in enumerate(messages[:-1]):
        if message["role"] != "tool" or '"plan":' not in message["content"]:
            continue
        prefix = "ERROR: " if message["content"].startswith("ERROR: ") else ""
        try:
            payload = json.loads(message["content"].removeprefix(prefix))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and "plan" in payload:
            del payload["plan"]
            compact[index] = {**message, "content": prefix + json.dumps(payload, separators=(",", ":"))}
    return compact


class LiveProvider(OpenAICompatProvider):
    """One instance per investigation. Count each dispatched attempt before making it."""

    def __init__(self, settings: LiveSettings, *, transport: httpx.AsyncBaseTransport | None = None,
                 charge_request: Callable[[], Awaitable[bool]] | None = None):
        self.settings = settings
        self.charge_request = charge_request
        self.report: Callable[..., None] | None = None
        self.requests = 0
        self.responses = 0
        self.request_ceiling = settings.model_calls
        self.reported_model: str | None = None
        key = settings.api_key.get_secret_value()
        if settings.url not in PROVIDERS or not MODEL_ID.fullmatch(settings.model) or not key.strip() or key in settings.model:
            raise ConfigurationError("Invalid LedgerLock provider endpoint or credentials configuration.")
        client = httpx.AsyncClient(transport=transport, timeout=settings.timeout, trust_env=False, follow_redirects=False)
        super().__init__(sdk_retries=0, rate_limit_waits=0, timeout=settings.timeout,
                         max_output_tokens=settings.output_tokens, base_url=settings.url, api_key=key,
                         model=settings.model, http_client=client)
        self.reasoning = ""

    def extra(self, model: str) -> dict:
        options = super().extra(model)
        budget = self.settings.nvidia_reasoning_budget
        if self.settings.provider == "nvidia_nim" and budget is not None:
            options["extra_body"] = {"reasoning_budget": budget}
        return options

    def assistant_message(self, message) -> dict:
        # Keep tool-call metadata required by the provider, including opaque Gemini replay signatures.
        return {key: value for key, value in super().assistant_message(message).items()
                if key in {"role", "content", "tool_calls", "extra_content"}}

    def _report(self, kind: str, status: str, **fields) -> None:
        if self.report:
            self.report(kind, status, **fields)

    async def complete(self, **kwargs):
        if kwargs.get("tools"):
            kwargs["messages"] = _compact_tool_history(kwargs["messages"])
        recovered_truncation = False
        for retry in range(self.settings.retries + 1):
            if self.requests >= self.request_ceiling:
                raise ProviderFailure("model_call_limit")
            if self.charge_request is not None and not await self.charge_request():
                raise ProviderFailure("public_demo_budget")
            self.requests += 1
            attempt = self.requests
            self._report("model_request_started", "started", attempt=attempt)
            start = perf_counter()
            truncated = False
            try:
                async with asyncio.timeout(self.settings.timeout):
                    result = await self.client.chat.completions.create(**kwargs)
                if not getattr(result, "choices", None):
                    raise ValueError("missing choices")
                choice = result.choices[0]
                if choice.finish_reason == "content_filter" or getattr(choice.message, "refusal", None):
                    raise ProviderFailure("provider_refusal")
                usage = getattr(result, "usage", None)
                completion_tokens = getattr(usage, "completion_tokens", None)
                over_budget = completion_tokens is not None and completion_tokens > self.settings.output_tokens
                truncated = choice.finish_reason in ("length", "max_tokens")
                if truncated or over_budget:
                    fields = [f"max_tokens={self.settings.output_tokens}"]
                    if truncated:
                        fields.append(f"finish_reason={choice.finish_reason}")
                    if isinstance(completion_tokens, int):
                        fields.append(f"completion_tokens={completion_tokens}")
                    details = getattr(usage, "completion_tokens_details", None)
                    reasoning_tokens = getattr(details, "reasoning_tokens", None)
                    if isinstance(reasoning_tokens, int):
                        fields.append(f"reasoning_tokens={reasoning_tokens}")
                    truncated = truncated and not over_budget
                    raise ProviderFailure("output_limit", ", ".join(fields))
            except asyncio.CancelledError:
                self._report("model_request_completed", "stopped", attempt=attempt,
                             duration_ms=round((perf_counter() - start) * 1000))
                raise
            except Exception as exc:
                reason, retryable = _error_reason(exc)
                diagnostic = provider_diagnostic(exc)
                self._report("model_request_completed", "failed", reason=reason, attempt=attempt,
                             duration_ms=round((perf_counter() - start) * 1000), summary=diagnostic)
                if (truncated and kwargs.get("tools") and not recovered_truncation
                        and retry < self.settings.retries and self.requests < self.request_ceiling):
                    # Replay only the last accepted transcript, with no fragments from the truncated response.
                    recovered_truncation = True
                    first, *rest = kwargs["messages"]
                    if first["role"] == "system":
                        kwargs["messages"] = [{**first, "content": first["content"] +
                                               "\nKeep this turn short: call just the next needed tool with exact arguments."}, *rest]
                    if (extra := kwargs.get("extra_body", {})) and "reasoning_budget" in extra:
                        kwargs["extra_body"] = {**extra, "reasoning_budget": min(512, extra["reasoning_budget"])}
                    continue
                if not retryable or retry == self.settings.retries:
                    raise ProviderFailure(reason, diagnostic) from None
                if self.requests >= self.request_ceiling:
                    raise ProviderFailure("model_call_limit", diagnostic) from None
                # Let the provider's bounded Retry-After control delay without letting it extend the run deadline.
                headers = exc.response.headers if isinstance(exc, openai.APIStatusError) else {}
                default_delay = 0.25 * (2 ** retry)
                try:
                    delay = min(8.0, max(default_delay, float(headers.get("retry-after", default_delay))))
                except (TypeError, ValueError):
                    delay = default_delay
                await asyncio.sleep(delay)
                continue
            self.responses += 1
            model = getattr(result, "model", None)
            if (isinstance(model, str) and MODEL_ID.fullmatch(model)
                    and self.settings.api_key.get_secret_value() not in model):
                self.reported_model = model
            self._report("model_request_completed", "ok", attempt=attempt,
                         duration_ms=round((perf_counter() - start) * 1000))
            return result
        raise ProviderFailure("provider_unavailable")
