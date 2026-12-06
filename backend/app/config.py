"""Settings, read from environment variables.

The variable names are exactly the ones the TypeScript API reads (root
.env.example and CONTRACT.md section 9), so one environment configures either
API during the switch-over. Each field name is the variable name in lower case:
`database_url` is read from DATABASE_URL.

Two deliberate differences from the TypeScript code (see PORTING_NOTES.md):
- The TS code reads process.env at the moment it needs a value. Here the
  environment is read once, at startup, and a restart picks up changes. Tests
  that change variables call `get_settings.cache_clear()`.
- An empty variable (`FOO=`, as most lines in .env.example are) counts as unset,
  so the default applies. A value that is not a valid number for a numeric
  setting stops the API at startup instead of quietly becoming NaN.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(case_sensitive=False, env_ignore_empty=True, extra="ignore")

    # --- core ---
    # Required, like Prisma's DATABASE_URL: the API cannot start without it.
    database_url: str
    port: int = 4000
    # The Node-style name is kept on purpose: NODE_ENV=production is what turns
    # off dev-header auth and the registry stub in both APIs.
    node_env: str | None = None
    # New in the Python API (no TS equivalent to configure): the largest JSON
    # request body accepted, in bytes. The default copies Express's built-in
    # 100 KB limit; see PORTING_NOTES.md before raising it.
    json_body_limit_bytes: int = 100 * 1024
    # New in the Python API (prompt 12): how many API processes `python -m app`
    # runs. WEB_CONCURRENCY is the name uvicorn's own command line and most
    # hosts use. The TS API was one Node process; the Docker image sets 2.
    web_concurrency: int = Field(default=1, ge=1)

    # --- authentication (prompt 6) ---
    auth_mode: str | None = None
    clerk_secret_key: str | None = None
    clerk_jwt_key: str | None = None
    clerk_authorized_parties: str | None = None
    admin_user_ids: str | None = None

    # --- factory verification ---
    registry_lookup: str = "none"

    # --- prepress / PDF/X-4 (prompt 10) ---
    prepress_url: str | None = None
    prepress_profile: str = "generic-fogra39"
    prepress_timeout_ms: int = 120_000

    # --- AI (prompt 5) ---
    ai_provider: str = "mock"
    replicate_api_token: str | None = None
    # Left unset here when empty: the AI code has its own default model.
    replicate_model: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str | None = None

    # --- engine bridge (prompt 5) ---
    # New in the Python API (no TS equivalent): where services/engine-bridge
    # listens. The bridge runs the TypeScript engine until it is ported, and
    # binds to 127.0.0.1 only, so it must run on the same machine/container.
    engine_bridge_url: str = "http://127.0.0.1:4100"
    # New in the Python API: which engine draws the dielines (templates,
    # previews, exports, cost areas). "python" is the port in
    # app/engine/dielines; "bridge" asks the TypeScript engine as before, and
    # is only there to switch back if the port is ever found to disagree.
    # Preflight and AI use the bridge either way (not ported yet).
    dieline_engine: Literal["python", "bridge"] = "python"

    # --- payments (prompt 9) ---
    stripe_secret_key: str | None = None
    stripe_webhook_secret: str | None = None
    razorpay_key_id: str | None = None
    razorpay_key_secret: str | None = None
    razorpay_webhook_secret: str | None = None
    razorpay_plan_pro: str | None = None
    razorpay_plan_business: str | None = None
    billing_return_url: str = "http://localhost:3000/billing"

    # --- job queue (prompt 10) ---
    redis_url: str | None = None
    queue_worker: str | None = None
    queue_concurrency: int = 2
    queue_wait_ms: int = 30_000
    queue_prefix: str = "bull"

    # --- export storage (prompt 10) ---
    s3_bucket: str | None = None
    s3_region: str = "us-east-1"
    s3_endpoint: str | None = None
    # Kept as text: the TS code turns path-style on only for the exact value "true".
    s3_force_path_style: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_url_ttl_seconds: int = 900

    # --- error reporting (prompt 10) ---
    sentry_dsn: str | None = None
    sentry_environment: str | None = None
    sentry_release: str | None = None
    sentry_traces_sample_rate: float = 0.0

    @property
    def is_production(self) -> bool:
        return self.node_env == "production"

    def ai_provider_problem(self) -> str | None:
        """Why the AI settings are unusable, or None when they are fine.

        The TS API checks this when it boots (providerFromEnv in main.ts) and
        refuses to start, so a typo is found at deploy time, not on the first
        request. The messages are the TS messages.
        """
        if self.ai_provider == "mock":
            return None
        if self.ai_provider != "remote":
            return "AI_PROVIDER must be mock or remote, got " + self.ai_provider
        if not self.replicate_api_token and not self.openai_api_key:
            return "AI_PROVIDER=remote needs REPLICATE_API_TOKEN or OPENAI_API_KEY"
        return None


@lru_cache
def get_settings() -> Settings:
    """The settings for this process, read from the environment on first use."""
    return Settings()  # type: ignore[call-arg]  # database_url comes from the environment
