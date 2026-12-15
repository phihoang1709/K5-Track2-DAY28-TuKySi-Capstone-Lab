"""Langfuse tracing, OTel traceparent propagation, and secret redaction."""

from contextlib import contextmanager
import logging
import os
import re
import secrets
from typing import Any, Iterator

from app.config import Settings

logger = logging.getLogger(__name__)

_SECRET_PATTERN = re.compile(
    r"(sk-[A-Za-z0-9\-_]{10,}|Bearer\s+[A-Za-z0-9\-_\.]{16,})",
    flags=re.IGNORECASE,
)


def redact_secrets(value: Any, settings: Settings) -> Any:
    """Recursively mask configured secrets and bearer/API key tokens."""
    if isinstance(value, str):
        sanitized = _SECRET_PATTERN.sub("[REDACTED]", value)
        for secret in settings.secret_values():
            if secret in sanitized:
                sanitized = sanitized.replace(secret, "[REDACTED]")
        return sanitized
    if isinstance(value, dict):
        masked: dict[Any, Any] = {}
        for k, v in value.items():
            lower_k = str(k).lower()
            if any(token_key in lower_k for token_key in ("password", "secret", "token", "api_key", "authorization")):
                masked[k] = "[REDACTED]"
            else:
                masked[k] = redact_secrets(v, settings)
        return masked
    if isinstance(value, list):
        return [redact_secrets(item, settings) for item in value]
    return value


def generate_traceparent() -> tuple[str, str, str]:
    """Generate (trace_id, span_id, W3C traceparent header)."""
    trace_id = secrets.token_hex(16)
    span_id = secrets.token_hex(8)
    return trace_id, span_id, f"00-{trace_id}-{span_id}-01"


def create_langfuse_client(settings: Settings) -> Any | None:
    """Create Langfuse client if host and keys are configured; return None otherwise."""
    host = settings.resolved_langfuse_host()
    if not (host and settings.langfuse_public_key and settings.langfuse_secret_key):
        return None
    try:
        from langfuse import Langfuse

        return Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=host,
        )
    except Exception as exc:
        logger.warning("Langfuse unavailable, continuing without remote trace: %s", exc)
        return None


class TraceSession:
    """Manages one Langfuse 'agent-chat' trace and child spans for CHAT and TOOL calls."""

    def __init__(
        self,
        client: Any | None,
        settings: Settings,
        user_sub: str,
        role: str,
        thread_id: str,
        action_name: str = "agent-chat",
    ) -> None:
        self.client = client
        self.settings = settings
        self.user_sub = user_sub
        self.role = role
        self.thread_id = thread_id
        self.session_id = f"{user_sub}:{thread_id}"
        self.trace_id, self.span_id, self.traceparent = generate_traceparent()
        self._trace: Any | None = None
        self._root_cm: Any | None = None

        if self.client is not None:
            try:
                if hasattr(self.client, "trace"):
                    # Langfuse SDK v2 API
                    self._trace = self.client.trace(
                        id=self.trace_id,
                        name=action_name,
                        session_id=self.session_id,
                        user_id=user_sub,
                        metadata={"role": role, "thread_id": thread_id, "traceparent": self.traceparent},
                    )
                elif hasattr(self.client, "start_span"):
                    # Langfuse SDK v3 fallback
                    self._trace = self.client.start_span(
                        name=action_name,
                        metadata={"session_id": self.session_id, "role": role, "thread_id": thread_id},
                    )
            except Exception as exc:
                logger.debug("Failed to initialize Langfuse trace: %s", exc)
                self._trace = None

    @contextmanager
    def span(self, name: str, input_data: Any = None, metadata: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
        """Open a child span for CHAT or TOOL and record redacted output."""
        span_state: dict[str, Any] = {"output": None, "level": "DEFAULT"}
        safe_input = redact_secrets(input_data, self.settings)
        safe_meta = redact_secrets(metadata or {}, self.settings)
        span_obj = None

        if self._trace is not None:
            try:
                if hasattr(self._trace, "span"):
                    span_obj = self._trace.span(
                        name=name,
                        input=safe_input,
                        metadata=safe_meta,
                    )
                elif hasattr(self.client, "start_span"):
                    span_obj = self.client.start_span(
                        name=name,
                        input=safe_input,
                        metadata=safe_meta,
                    )
            except Exception as exc:
                logger.debug("Failed to start span %s: %s", name, exc)
                span_obj = None

        try:
            yield span_state
        except Exception as exc:
            span_state["level"] = "ERROR"
            span_state["output"] = redact_secrets(str(exc), self.settings)
            raise
        finally:
            if span_obj is not None:
                try:
                    safe_out = redact_secrets(span_state.get("output"), self.settings)
                    if hasattr(span_obj, "end"):
                        try:
                            span_obj.end(output=safe_out, level=span_state.get("level", "DEFAULT"))
                        except TypeError:
                            span_obj.update(output=safe_out)
                            span_obj.end()
                except Exception as exc:
                    logger.debug("Failed to close span %s: %s", name, exc)

    def finish(self, output_data: Any = None, status: str = "done") -> None:
        """Finalize root trace and flush pending Langfuse events."""
        safe_out = redact_secrets(output_data, self.settings)
        if self._trace is not None:
            try:
                if hasattr(self._trace, "update"):
                    self._trace.update(output={"status": status, "result": safe_out})
                if hasattr(self._trace, "end"):
                    self._trace.end()
            except Exception as exc:
                logger.debug("Failed updating Langfuse trace: %s", exc)
        if self.client is not None and hasattr(self.client, "flush"):
            try:
                self.client.flush()
            except Exception as exc:
                logger.debug("Failed flushing Langfuse trace: %s", exc)


def redact_env_secrets_from_text(text: str, settings: Settings) -> str:
    """Mask configured secrets and common runtime env secrets from output text."""
    sanitized = redact_secrets(text, settings)
    for env_key in ("LLM_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        val = os.environ.get(env_key, "")
        if val and len(val) >= 4 and val in sanitized:
            sanitized = sanitized.replace(val, "[REDACTED]")
    return sanitized
