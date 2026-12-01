"""Shared OpenRouter gateway addresses for every model inference client."""

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_DECISIONS_URL = "https://openrouter.ai/api/alpha/decisions"


def require_openrouter_base_url(value: str) -> str:
    if value.rstrip("/") != OPENROUTER_BASE_URL:
        raise ValueError("All inference must use https://openrouter.ai/api/v1")
    return OPENROUTER_BASE_URL
