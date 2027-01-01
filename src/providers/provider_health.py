"""Provider availability checks without making paid or generation calls."""

import os

from agents.config import ROOT_DIR, get_gemini_model, load_dotenv


def _load_environment() -> None:
    """Load local configuration when this health module is used standalone."""
    load_dotenv(ROOT_DIR / ".env", override=False)


def configured_providers() -> dict[str, bool]:
    _load_environment()
    return {
        "gemini": bool(os.getenv("GEMINI_API_KEY", "").strip()),
        "groq": bool(os.getenv("GROQ_API_KEY", "").strip()),
        "openrouter": bool(os.getenv("OPENROUTER_API_KEY", "").strip()),
    }


def provider_configuration() -> dict[str, object]:
    """Return safe provider readiness metadata; never return credential values."""
    configured = configured_providers()
    return {
        "order": ["gemini", "groq", "openrouter"],
        "configured": configured,
        "models": {
            "gemini": get_gemini_model(),
            "groq": os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip() or "llama-3.3-70b-versatile",
            "openrouter": os.getenv("OPENROUTER_MODEL", "openrouter/free").strip() or "openrouter/free",
        },
        "missing": [name for name, ready in configured.items() if not ready],
    }

