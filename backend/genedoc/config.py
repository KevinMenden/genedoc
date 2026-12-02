"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("GENEDOC_DATA_DIR", "../data")).resolve())
    model: str = os.getenv("GENEDOC_MODEL", "claude-opus-5-5")
    effort: str = os.getenv("GENEDOC_EFFORT", "high")
    max_turns: int = int(os.getenv("GENEDOC_MAX_TURNS", "60"))
    # Output token limit; 0 means the per-provider default (see agent.model_settings).
    max_tokens: int = int(os.getenv("GENEDOC_MAX_TOKENS", "0") or 0)
    # OpenRouter: "deny" routes only to providers that do not store or train on prompts.
    openrouter_data_collection: str = os.getenv("GENEDOC_OPENROUTER_DATA_COLLECTION", "deny")
    ncbi_email: str = os.getenv("NCBI_EMAIL", "")
    ncbi_api_key: str = os.getenv("NCBI_API_KEY", "")
    genome_build: str = "GRCh38"
    # SQLite file inside data_dir. Evaluation runs use their own (eval.sqlite) so their cases stay out of the UI.
    db_name: str = os.getenv("GENEDOC_DB", "genedoc.sqlite")

    @property
    def db_path(self) -> Path:
        return self.data_dir / self.db_name

    @property
    def reference_dir(self) -> Path:
        """HPO ontology and annotation files (see scripts/fetch_reference_data.sh)."""
        return self.data_dir / "reference"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"


settings = Settings()
