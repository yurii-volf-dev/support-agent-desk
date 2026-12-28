"""Application settings loaded from environment variables."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

ProviderMode = Literal["replay", "gemini", "anthropic", "openai_compatible"]
RagBackend = Literal["embedded", "remote"]
PipelineProfile = Literal["v1_baseline", "v2_tuned"]


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration with safe offline defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./support_desk.db"
    provider_mode: ProviderMode = "replay"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-20250514"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"

    rag_backend: RagBackend = "embedded"
    rag_service_url: str = ""
    rag_api_key: str = ""

    approval_service_url: str = ""
    approval_agent_token: str = ""

    operator_api_key: str = "demo-operator-key-change-me"

    pipeline_profile: PipelineProfile = "v2_tuned"
    retrieval_top_k: int = 4
    retrieval_min_score: float = 0.015

    kb_dir: str = str(_default_repo_root() / "docs" / "kb")
    eval_results_dir: str = str(_default_repo_root() / "evals" / "results")
    golden_set_path: str = str(_default_repo_root() / "evals" / "golden_set.jsonl")
    human_audit_path: str = str(_default_repo_root() / "evals" / "human_audit_20.jsonl")
