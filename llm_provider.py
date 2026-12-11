import os
from typing import Any

from dotenv import load_dotenv


load_dotenv()

DEFAULT_PROVIDER = os.environ.get("LLM_PROVIDER", "openrouter").strip().lower()
DEFAULT_OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
SUPPORTED_PROVIDERS = ("ollama", "openrouter", "openai", "anthropic", "gemini")

_PROVIDER_CONFIG = {
    "ollama": {
        "model_variable": "OLLAMA_MODEL",
        "default_model": "qwen2.5:3b",
        "key_variable": None,
    },
    "openrouter": {
        "model_variable": "OPENROUTER_MODEL",
        "default_model": "openai/gpt-4o-mini",
        "key_variable": "OPENROUTER_API_KEY",
    },
    "openai": {
        "model_variable": "OPENAI_MODEL",
        "default_model": "gpt-4o-mini",
        "key_variable": "OPENAI_API_KEY",
    },
    "anthropic": {
        "model_variable": "ANTHROPIC_MODEL",
        "default_model": "claude-3-5-haiku-latest",
        "key_variable": "ANTHROPIC_API_KEY",
    },
    "gemini": {
        "model_variable": "GEMINI_MODEL",
        "default_model": "gemini-2.0-flash",
        "key_variable": "GOOGLE_API_KEY",
    },
}


def normalize_provider(provider: str | None = None) -> str:
    if provider is not None and not isinstance(provider, str):
        raise ValueError("Model provider must be a string.")
    selected = (provider or DEFAULT_PROVIDER).strip().lower()
    if selected not in SUPPORTED_PROVIDERS:
        raise ValueError(
            f"Unsupported model provider '{selected}'. "
            f"Choose from: {', '.join(SUPPORTED_PROVIDERS)}."
        )
    return selected


def default_model(provider: str | None = None) -> str:
    selected = normalize_provider(provider)
    config = _PROVIDER_CONFIG[selected]
    return os.environ.get(config["model_variable"], config["default_model"])


def provider_is_configured(provider: str | None = None) -> bool:
    selected = normalize_provider(provider)
    key_variable = _PROVIDER_CONFIG[selected]["key_variable"]
    return key_variable is None or bool(os.environ.get(key_variable, "").strip())


def provider_statuses() -> list[dict[str, Any]]:
    return [
        {
            "id": provider,
            "configured": provider_is_configured(provider),
        }
        for provider in SUPPORTED_PROVIDERS
    ]


def create_chat_model(
    provider: str | None = None,
    model: str | None = None,
    temperature: float = 0.1,
    ollama_url: str | None = None,
):
    selected = normalize_provider(provider)
    if not provider_is_configured(selected):
        key_variable = _PROVIDER_CONFIG[selected]["key_variable"]
        raise RuntimeError(
            f"Provider '{selected}' is not configured. Set {key_variable} "
            "in the environment or local .env file."
        )

    selected_model = model or default_model(selected)
    if selected == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=selected_model,
            base_url=ollama_url or DEFAULT_OLLAMA_URL,
            temperature=temperature,
            sync_client_kwargs={"timeout": 120},
        )
    if selected == "openrouter":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=selected_model,
            api_key=os.environ["OPENROUTER_API_KEY"],
            base_url=os.environ.get(
                "OPENROUTER_BASE_URL",
                "https://openrouter.ai/api/v1",
            ),
            temperature=temperature,
        )
    if selected == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=selected_model,
            api_key=os.environ["OPENAI_API_KEY"],
            temperature=temperature,
        )
    if selected == "anthropic":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model=selected_model,
            api_key=os.environ["ANTHROPIC_API_KEY"],
            temperature=temperature,
        )
    if selected == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=selected_model,
            google_api_key=os.environ["GOOGLE_API_KEY"],
            temperature=temperature,
        )

    raise ValueError(f"Unsupported model provider: {selected}")
