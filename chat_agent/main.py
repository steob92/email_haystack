import argparse
import asyncio
import logging
import os
from pathlib import Path

import httpx2
from dotenv import load_dotenv
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from pydantic_ai import Agent
from pydantic_ai.models.instrumented import InstrumentationSettings

from src.agents import get_orchestrator
from src.builder import build_model, get_model_provider
from src.telemetry import configure_instrumentor, get_handler
from src.tools import DatabaseContext

logger = logging.getLogger(__name__)


async def run_chat(prompt: str, index_name: str | None, tracer_provider: TracerProvider) -> str:
    provider = get_model_provider()
    tracer = tracer_provider.get_tracer(__name__)
    with tracer.start_as_current_span(
        "chat_agent.orchestrator",
        attributes={"chat_agent.model.provider": provider},
    ) as span:
        async with httpx2.AsyncClient(timeout=600, follow_redirects=True) as client:
            if provider == "LOCAL":
                configure_instrumentor(client, tracer_provider)

            model = build_model(provider, client)
            model_name = model if isinstance(model, str) else model.model_name
            span.set_attribute("chat_agent.model.name", model_name)
            logger.info("Chat orchestrator started with provider=%s model=%s", provider, model_name)

            agent = get_orchestrator(model)
            result = await agent.run(prompt, deps=DatabaseContext(index_name=index_name))
            return result.output


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a prompt through the email chat orchestrator.")
    parser.add_argument("prompt", help="Question to send to the orchestrator")
    parser.add_argument("--index-name", help="Email index to search (uses the default index if omitted)")
    args = parser.parse_args()

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s trace_id=%(trace_id)s %(message)s",
        handlers=[get_handler()],
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)

    tracer_provider = TracerProvider(
        resource=Resource.create({"service.name": os.environ.get("OTEL_SERVICE_NAME", "chat-agent")}),
        shutdown_on_exit=False,
    )
    try:
        if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
            tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        Agent.instrument_all(InstrumentationSettings(
            tracer_provider=tracer_provider,
            include_content=False,
            include_model_request_parameters=False,
        ))
        print(asyncio.run(run_chat(args.prompt, args.index_name, tracer_provider)))
    finally:
        tracer_provider.shutdown()


if __name__ == "__main__":
    main()
