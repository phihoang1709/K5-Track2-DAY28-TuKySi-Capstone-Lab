"""Prometheus metrics for agent-api."""

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

AGENT_CHATS_TOTAL = Counter(
    "day28_agent_chats_total",
    "Total number of /chat and /chat/resume turns by outcome",
    labelnames=("outcome",),
)

AGENT_CHAT_SECONDS = Histogram(
    "day28_agent_chat_seconds",
    "Latency of agent chat turns in seconds",
    buckets=(0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 45.0, 90.0),
)

AGENT_TOOL_DENIED_TOTAL = Counter(
    "day28_agent_tool_denied_total",
    "Total denied tool invocations by tool name and caller role",
    labelnames=("tool", "role"),
)

AGENT_TOOL_CALLS_TOTAL = Counter(
    "day28_agent_tool_calls_total",
    "Total executed tool invocations by tool name and outcome",
    labelnames=("tool", "outcome"),
)


def record_chat_outcome(outcome: str, duration_seconds: float) -> None:
    """Increment chat counter and observe duration histogram."""
    AGENT_CHATS_TOTAL.labels(outcome=outcome).inc()
    AGENT_CHAT_SECONDS.observe(max(0.0, duration_seconds))


def record_tool_denied(tool_name: str, role: str) -> None:
    """Increment tool denial counter."""
    AGENT_TOOL_DENIED_TOTAL.labels(tool=tool_name, role=role).inc()


def record_tool_call(tool_name: str, outcome: str) -> None:
    """Increment tool execution counter."""
    AGENT_TOOL_CALLS_TOTAL.labels(tool=tool_name, outcome=outcome).inc()


def render_metrics() -> tuple[bytes, str]:
    """Return Prometheus exposition payload and content-type."""
    return generate_latest(), CONTENT_TYPE_LATEST
