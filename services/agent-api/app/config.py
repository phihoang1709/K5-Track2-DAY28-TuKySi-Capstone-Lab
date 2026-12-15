"""Configuration settings for agent-api."""

from functools import lru_cache
from urllib.parse import quote_plus

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded strictly from environment variables."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    service_name: str = "agent-api"
    port: int = 28101

    # Postgres checkpointer (db `agent`, role `agent_state`)
    agent_database_url: str = ""
    pg_host: str = "postgres"
    pg_port: int = 5432
    agent_db_name: str = "agent"
    agent_db_user: str = "agent_state"
    agent_db_password: str = ""

    # JWT & user login
    jwt_secret: str = ""
    jwt_issuer: str = "vin-day28"
    jwt_ttl_seconds: int = 3600
    analyst_password: str = ""
    viewer_password: str = ""
    admin_password: str = ""

    # LiteLLM & LLM model
    litellm_base_url: str = "http://litellm:4000/v1"
    litellm_mcp_url: str = "http://litellm:4000/mcp"
    litellm_api_key: str = ""
    litellm_master_key: str = ""
    llm_model_alias: str = "llm"
    llm_max_tokens: int = 4096
    llm_temperature: float = 0.0
    llm_timeout_seconds: float = 90.0

    # MCP discovery & forwarding
    mcp_tools_cache_ttl_seconds: int = 300
    mcp_server_names: str = (
        "mcp_data,mcp_knowledge,mcp_actions,mcp-data,mcp-knowledge,mcp-actions,data,knowledge,actions"
    )
    mcp_timeout_seconds: float = 30.0

    # Downstream services
    sandbox_runner_url: str = "http://sandbox-runner:28110"
    sandbox_token: str = ""
    sandbox_timeout_seconds: float = 20.0

    research_agent_url: str = "http://research-agent:28111"
    a2a_token: str = ""
    a2a_timeout_seconds: float = 45.0

    pipeline_token: str = ""
    qdrant_api_key: str = ""

    # Langfuse observability
    langfuse_host: str = ""
    langfuse_base_url: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""

    # Agent behavior
    max_credit_request_vnd: int = 5_000_000_000
    max_history_preview: int = 10

    def resolved_database_url(self) -> str:
        """Return explicit AGENT_DATABASE_URL or assemble from Postgres parts."""
        if self.agent_database_url:
            return self.agent_database_url
        user = quote_plus(self.agent_db_user)
        password = quote_plus(self.agent_db_password)
        return (
            f"postgresql://{user}:{password}@{self.pg_host}:{self.pg_port}/{self.agent_db_name}"
        )

    def resolved_langfuse_host(self) -> str:
        """Return configured Langfuse host URL if set."""
        return (self.langfuse_host or self.langfuse_base_url or "").strip()

    def configured_mcp_servers(self) -> list[str]:
        """Parse comma-separated MCP server names for JWT header forwarding."""
        return [item.strip() for item in self.mcp_server_names.split(",") if item.strip()]

    def secret_values(self) -> list[str]:
        """Return non-empty secret strings that must never appear in logs or answers."""
        candidates = [
            self.jwt_secret,
            self.agent_db_password,
            self.analyst_password,
            self.viewer_password,
            self.admin_password,
            self.litellm_api_key,
            self.litellm_master_key,
            self.sandbox_token,
            self.a2a_token,
            self.pipeline_token,
            self.qdrant_api_key,
            self.langfuse_secret_key,
        ]
        return [val for val in candidates if val and len(val) >= 4]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime Settings instance."""
    return Settings()
