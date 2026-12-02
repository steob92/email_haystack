import os
import httpx2
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.openai import OpenAIProvider


def get_model_provider() -> str:
    return (os.environ.get("CHAT_AGENT_PROVIDER", "").strip() or "OPENAI").upper()


def build_model(provider: str, client: httpx2.AsyncClient):
    if provider == "OPENAI":
        return "openai:gpt-6-luna"
    if provider != "LOCAL":
        raise ValueError(f"Unsupported CHAT_AGENT_PROVIDER: {provider}")

    base_url = os.environ.get("CHAT_AGENT_LOCAL_LLM_BASE_URL")
    model_name = os.environ.get("CHAT_AGENT_LOCAL_LLM_MODEL")
    if not (base_url and model_name):
        raise ValueError("Set CHAT_AGENT_LOCAL_LLM_BASE_URL and CHAT_AGENT_LOCAL_LLM_MODEL")
    return OpenAIChatModel(
        model_name,
        provider=OpenAIProvider(
            base_url=base_url,
            api_key=os.environ.get("CHAT_AGENT_LOCAL_LLM_API_KEY") or "local",
            http_client=client,
        ),
        profile=OpenAIModelProfile(supports_json_schema_output=True),
    )

