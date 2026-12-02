import logging
import os
import re

from pydantic_ai import Agent, NativeOutput
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.openai_decisions import OpenAIDecisionsModel
from pydantic_ai.models.system_one import SystemOneModel
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.system_one import SystemOneProvider

from src.builders import build_output_type
from src.models import Questionaire
from src.prompt_text import compact_email_body

logger = logging.getLogger(__name__)

PHYSICAL_BATCH_LIMIT = re.compile(
    r"input \((\d+) tokens\) is too large to process\. "
    r"increase the physical batch size \(current batch size: (\d+)\)"
)


class DecisionInputTooLarge(Exception):
    pass


def email_prompt(sender_email: str | None, subject: str, body: str) -> str:
    return f"Sender: {sender_email or ''}\nSubject: {subject}\nEmail Body: {body}"


def classify_email(agent: Agent, sender_email: str | None, subject: str, body: str):
    subject = " ".join(subject.split())
    body = compact_email_body(body)
    while True:
        try:
            return agent.run_sync(email_prompt(sender_email, subject, body))
        except ModelHTTPError as exc:
            error = exc.body.get("error") if isinstance(exc.body, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            limit = PHYSICAL_BATCH_LIMIT.fullmatch(message) if isinstance(message, str) else None
            if limit is None:
                raise
            input_tokens, batch_tokens = map(int, limit.groups())
            if not 0 < batch_tokens < input_tokens:
                raise
            if not body:
                raise DecisionInputTooLarge from exc
            # Leave room for the questionnaire and the rest of the prompt. The index stores the original body.
            retry_length = len(body) * batch_tokens * 9 // (input_tokens * 10)
            body = body[:retry_length]


def initialize_agent(output_type: Questionaire) -> Agent:
    logger.debug("Initializing agent components.")
    provider = (os.environ.get("INDEX_BUILDER_PROVIDER") or "OPENAI").upper()
    logger.debug(f"Provider determined: {provider}")
    
    if provider == "OPENAI":
        decision_model = OpenAIDecisionsModel('gpt-6-luna', provider=OpenAIProvider())
        logger.debug("Initialized OpenAI decision model.")
    elif provider == "LOCAL":
        if base_url := os.environ.get("INDEX_BUILDER_LOCAL_LLM_BASE_URL"):
            model_name = os.environ.get("INDEX_BUILDER_LOCAL_LLM_MODEL")
            if not model_name:
                raise EnvironmentError("Set INDEX_BUILDER_LOCAL_LLM_MODEL for the local chat server")
            model = OpenAIChatModel(
                model_name,
                provider=OpenAIProvider(
                    base_url=base_url,
                    api_key=os.environ.get("INDEX_BUILDER_LOCAL_LLM_API_KEY") or "local",
                ),
                profile=OpenAIModelProfile(supports_json_schema_output=True),
            )
            return Agent(model, output_type=NativeOutput(build_output_type(output_type)))
        decision_model_name = os.environ.get("INDEX_BUILDER_SYSTEM_ONE_MODEL")
        decision_base_url = os.environ.get("INDEX_BUILDER_SYSTEM_ONE_BASE_URL")
        if not (decision_model_name and decision_base_url):
            raise EnvironmentError("Set INDEX_BUILDER_SYSTEM_ONE_MODEL and INDEX_BUILDER_SYSTEM_ONE_BASE_URL")
        decision_model = SystemOneModel(
            decision_model_name,
            provider=SystemOneProvider(
                base_url=decision_base_url,
                api_key=os.environ.get("INDEX_BUILDER_SYSTEM_ONE_API_KEY"),
            ),
        )
    else:
        logger.error(f"Provider: {provider}, is not supported")
        raise EnvironmentError(f"Provider: {provider}, is not supported")

    agent = Agent(decision_model, output_type=build_output_type(output_type))
    logger.debug("Agent constructed successfully.")
    return agent
