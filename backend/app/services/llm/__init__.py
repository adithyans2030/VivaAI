"""LLM Gateway Package and Provider Factory."""

from typing import Literal, Optional

from app.core.config import settings
from app.services.llm.base import BaseLLMProvider
from app.services.llm.gemini import GeminiProvider
from app.services.llm.grok import GrokProvider
from app.services.llm.mock import MockLLMProvider
from app.services.llm.ollama import OllamaProvider

LLMRole = Literal["examiner", "grader"]


def get_llm_provider(
    force_provider: Optional[str] = None,
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    gemini_api_key: Optional[str] = None,
) -> BaseLLMProvider:
    """Build an LLM provider: the configured LLM_PROVIDER unless one is named, with its default model.

    gemini_api_key replaces GEMINI_API_KEY, for a role with its own key.
    """
    provider_name = force_provider or settings.LLM_PROVIDER

    if provider_name == "ollama":
        return OllamaProvider(
            base_url=settings.OLLAMA_BASE_URL, model=model or settings.OLLAMA_MODEL, temperature=temperature
        )
    elif provider_name == "gemini":
        return GeminiProvider(
            api_key=gemini_api_key or settings.GEMINI_API_KEY,
            model=model or settings.GEMINI_MODEL,
            temperature=temperature,
        )
    elif provider_name == "grok":
        return GrokProvider(api_key=settings.GROK_API_KEY, model=model or settings.GROK_MODEL, temperature=temperature)
    else:
        if not settings.DEMO_MODE and settings.ENVIRONMENT != "testing":
            raise RuntimeError(
                "LLM_PROVIDER='mock' is only permitted when ENVIRONMENT='testing' or DEMO_MODE=True. "
                "Configure 'ollama', 'gemini', or 'grok', or set DEMO_MODE=True."
            )
        return MockLLMProvider(temperature=temperature)


def get_role_llm_provider(role: LLMRole) -> BaseLLMProvider:
    """The provider for the examiner (asks questions) or the grader (scores answers).

    Each role has its own provider, model, temperature and Gemini key (EXAMINER_* / GRADER_* settings),
    falling back to LLM_PROVIDER and that provider's model.
    """
    temperature = settings.EXAMINER_TEMPERATURE if role == "examiner" else settings.GRADER_TEMPERATURE
    return get_llm_provider(
        force_provider=settings.llm_provider_for(role),
        model=settings.llm_model_for(role),
        temperature=temperature,
        gemini_api_key=settings.gemini_key_for(role),
    )
