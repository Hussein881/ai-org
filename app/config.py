"""Runtime settings (env-driven; secrets never default to real values)."""

from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AIORG_")

    database_url: str = "postgresql+psycopg://aiorg:aiorg@localhost:5432/aiorg"
    session_secret: str = ""
    founder_email: str = "founder@localhost"
    founder_password_hash: str = ""
    cookie_secure: bool = True
    roles_dir: str = "roles"
    static_dir: str = "web/dist"
    session_max_age: int = 60 * 60 * 12
    worker_enabled: bool = True
    echo_seconds: float = 4.0
    gateway_mode: Literal["fake", "live", "off"] = "fake"
    ceo_live_reply: bool = False
    model_policy_path: str = "config/model_policy.yaml"
    constitution_path: str = "constitution/founder.md"
    governance_path: str = "config/governance.yaml"
    skills_registry_path: str = "skills/registry.yaml"  # S12: pinned skills with provenance
    report_path: str = "docs/FINAL_REPORT.md"  # S14: shown on the dashboard's Final report page
    skills_dir: str = ".claude/skills"  # where a pinned skill's files are copied (project scope)
    briefing_enabled: bool = True  # crash tests turn it off: they count model calls
    public_base_url: str = ""  # dashboard URL for links in Notion/ntfy (Tailscale name)
    # durable worker (S04)
    # agent queue size; the slots in use are Settings > Budgets "parallel coders" (1-4) within it
    agent_concurrency: int = 4
    min_free_ram_mb: int = 1536
    stop_grace_s: float = 30.0
    orphan_after_s: float = 60.0
    crash_retry_cap: int = 3  # the Nth crashed run dead-letters the task
    transient_retries: int = 2
    fake_delay_s: float = 0.0  # tests only; honoured only when gateway_mode is fake
    fake_ignore_term: bool = False  # tests only: the fake child ignores SIGTERM
    test_crash_point: str = ""  # tests only; honoured only when gateway_mode is fake
    # fake mode only: canned plan and review replies (dev, e2e, CI). Off, a fake planner produces
    # an invalid plan, so a real request can never be auto-approved from a canned one.
    fake_planning: bool = False
    # S09 engineering pipeline: one toy repo, one coding worker at a time (D-047)
    workspaces_dir: str = "/srv/aiorg/workspaces"
    toy_repo_seed: str = "fixtures/toy_repo"
    # superseded by Settings > Budgets (S17, read at call time); kept so an env file naming them
    # still loads
    coder_timeout_s: float = 900.0
    coder_max_turns: int = 30
    qa_test_timeout_s: float = 120.0
    # S21: the dependency install step (package indexes only, through app/engineering/egress.py)
    install_timeout_s: float = 600.0
    # fake mode only: a canned coder (a defective first change, then a repair) and canned QA and
    # director replies, so the pipeline can be seen and tested end to end without a model
    fake_coding: bool = False
    # S13 operations: nightly backup + weekly restore test, health snapshot, log rotation
    ops_enabled: bool = False  # only the live worker (run-worker.sh): it runs docker on the host
    backup_dir: str = "/srv/aiorg/backups"  # G7: same disk as the data (no off-machine copy yet)
    backup_keep_days: int = 14
    git_push_enabled: bool = True  # S23: nightly push of main and tags (the worker only)
    backup_time: str = "03:30"  # UTC, once a day
    artifacts_dir: str = "/srv/aiorg/artifacts"
    log_dir: str = "/srv/aiorg/artifacts/logs"
    log_rotate_bytes: int = 20 * 1024 * 1024
    log_keep: int = 5
    pg_container: str = "ai-org-postgres-1"  # the compose service's container (pg_dump runs inside)
    pg_image: str = "postgres:17-alpine"  # restore tests start a throwaway container from it
    api_image: str = "ai-org-api"  # the compose API image; S21 auto-deploy re-tags it (D-055)


def get_settings() -> Settings:
    return Settings()
