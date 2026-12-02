import logging

from opentelemetry import trace
from opentelemetry.instrumentation.httpx import HTTPX2ClientInstrumentor


logger = logging.getLogger(__name__)



class TraceLogFilter(logging.Filter):
    def filter(self, record):
        context = trace.get_current_span().get_span_context()
        record.trace_id = f"{context.trace_id:032x}" if context.is_valid else "-"
        return True


async def log_model_request(_span, request):
    logger.info(
        "Local model request: %s %s:%s%s",
        request.method.decode() if isinstance(request.method, bytes) else request.method,
        request.url.host,
        request.url.port or (443 if request.url.scheme == "https" else 80),
        request.url.path,
    )


async def log_model_response(_span, _request, response):
    logger.info("Local model response: HTTP %s", response.status_code)


def configure_instrumentor(client, tracer_provider):
    HTTPX2ClientInstrumentor.instrument_client(
        client,
        tracer_provider=tracer_provider,
        request_hook=log_model_request,
        response_hook=log_model_response,
    )

def get_handler():
    handler = logging.StreamHandler()
    handler.addFilter(TraceLogFilter())
    return handler