"""
Hardcoded catalog of chat models ThreadLine can switch between.

Purpose
    Single place listing selectable models and their free-tier
    rate limits (display only; nothing enforces them yet).

Working
    The CLI /model picker reads MODELS; switching stores the
    chosen id and the next Gemini client is built with it.

Responsibilities
    - ModelInfo: id, label, provider, free-tier RPM/TPM/RPD.
    - Lookup by id; unknown ids return None (caller errors).

Relations
    - backend/cli/app.py: picker, footer, persistence.
    - backend/llm/gemini_langchain_client.py: built per model id.
    - docs/gemini_api_limits.md: quota design background.

Notes
    Limits are free-tier figures, last verified 2026-12-26.
    Paid keys have higher limits; labels say "free tier" so
    numbers are never presented as universal. When Gemini
    retires/renames a model, update this file only.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelInfo:
    """One selectable model and its free-tier limits."""

    id: str
    label: str
    rpm: int
    tpm: int
    rpd: int
    provider: str = "gemini"
    last_verified: str = "2026-12-26"

    def limits_text(self) -> str:
        """'10 RPM · 250k TPM · 500 RPD' for picker/footer."""
        tpm = f"{self.tpm // 1000}k" if self.tpm >= 1000 else str(self.tpm)
        return f"{self.rpm} RPM · {tpm} TPM · {self.rpd} RPD"


# Curated free-tier Gemini text-chat models, best default first.
MODELS: list[ModelInfo] = [
    ModelInfo("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite", 10, 250_000, 500),
    ModelInfo("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", 10, 250_000, 500),
    ModelInfo("gemini-2.5-flash-lite", "Gemini 2.5 Flash-Lite", 15, 250_000, 1000),
    ModelInfo("gemini-3.6-flash", "Gemini 3.6 Flash", 5, 250_000, 20),
    ModelInfo("gemini-3.8-flash", "Gemini 3.8 Flash", 5, 250_000, 20),
    ModelInfo("gemini-helium", "Gemini Helium", 5, 250_000, 20),
    ModelInfo("gemini-4-hydrogen", "Gemini 4 Hydrogen", 5, 250_000, 20),
]


def get_model(model_id: str) -> ModelInfo | None:
    """Catalog entry for an id, or None when unknown."""
    for info in MODELS:
        if info.id == model_id:
            return info
    return None
