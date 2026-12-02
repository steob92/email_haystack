import asyncio
import logging
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Annotated
from uuid import UUID, uuid4

import httpx2
from anyio import CancelScope
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, StringConstraints
from pydantic_ai.exceptions import RunTimedOut, UserError
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    ModelMessage,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
)
from pydantic_ai.usage import UsageLimits
from pydantic_ai_harness.sub_agents import DelegationFinishedEvent, DelegationStartedEvent

from src.agents import get_orchestrator
from src.builder import build_model, get_model_provider
from src.sources import EmailSources
from src.tools import DatabaseContext

logger = logging.getLogger(__name__)

CONVERSATION_LIMIT = 64
CONVERSATION_IDLE_SECONDS = 3600
AGENT_LABELS = {'database agent': 'Database agent', 'editor': 'Editor'}
TOOL_LABELS = {'get_index_schema': 'Reading index fields', 'search_emails': 'Searching email'}


class ChatRequest(BaseModel):
    index_name: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None
    conversation_id: UUID | None = None
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)]


@dataclass
class Conversation:
    index_name: str | None
    turns: deque[list[ModelMessage]] = field(default_factory=lambda: deque(maxlen=12))
    sources: EmailSources = field(default_factory=EmailSources)
    last_active: float = field(default_factory=monotonic)
    active_run_id: UUID | None = None


@dataclass
class ChatRun:
    id: UUID
    conversation_id: UUID
    conversation: Conversation
    message: str
    events: asyncio.Queue[ServerSentEvent] = field(default_factory=lambda: asyncio.Queue(maxsize=32))
    task: asyncio.Task | None = None

    def activity(self, label: str, phase: str, task_id: str | None = None):
        data = {'label': label, 'phase': phase}
        if task_id:
            data['task_id'] = task_id
        return self.events.put(ServerSentEvent(event='activity', data=data))

    def release(self):
        if self.conversation.active_run_id == self.id:
            self.conversation.last_active = monotonic()
            self.conversation.active_run_id = None


@dataclass(frozen=True)
class ChatDatabaseContext(DatabaseContext):
    run: ChatRun | None = None


async def emit_tool_activity(run: ChatRun, event):
    if isinstance(event, FunctionToolCallEvent) and event.args_valid:
        label = TOOL_LABELS.get(event.part.tool_name)
        if label:
            await run.activity(label, 'tool_called', event.tool_call_id)


async def child_events(ctx, events):
    async for event in events:
        if isinstance(ctx.deps, ChatDatabaseContext) and ctx.deps.run is not None:
            await emit_tool_activity(ctx.deps.run, event)


async def execute_turn(agent, run: ChatRun):
    conversation = run.conversation
    sources = conversation.sources.copy()
    responding = False

    async def on_events(_ctx, events):
        nonlocal responding
        async for event in events:
            await emit_tool_activity(run, event)
            if isinstance(event, DelegationStartedEvent) and event.agent_name in AGENT_LABELS:
                await run.activity(
                    f'{AGENT_LABELS[event.agent_name]} started', 'task_started',
                    event.task_id or event.tool_call_id,
                )
            elif isinstance(event, DelegationFinishedEvent) and event.agent_name in AGENT_LABELS:
                label = AGENT_LABELS[event.agent_name]
                if event.outcome == 'ok':
                    await run.activity(f'{label} finished', 'task_finished', event.task_id or event.tool_call_id)
                else:
                    await run.activity(f'{label} could not finish', 'task_failed', event.task_id or event.tool_call_id)

            text = None
            if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                text = event.part.content
            elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                text = event.delta.content_delta
            if text:
                if not responding:
                    await run.activity('Writing the answer', 'responding')
                    responding = True
                await run.events.put(ServerSentEvent(event='delta', data={'text': text}))

    try:
        result = await agent.run(
            run.message,
            deps=ChatDatabaseContext(index_name=conversation.index_name, sources=sources, run=run),
            message_history=[message for turn in conversation.turns for message in turn],
            conversation_id=str(run.conversation_id),
            run_id=str(run.id),
            event_stream_handler=on_events,
            usage_limits=UsageLimits(request_limit=20),
            timeout=240,
        )
        text = result.output.strip()
        conversation.turns.append(result.new_messages())
        conversation.sources = sources
        terminal = ServerSentEvent(event='done', data={'text': text, 'sources': sources.cited_in(text)})
    except RunTimedOut:
        terminal = ServerSentEvent(event='error', data={'message': 'The answer took too long. Try again.'})
    except Exception as exc:
        logger.warning('Chat run %s failed (%s)', run.id, type(exc).__name__)
        terminal = ServerSentEvent(event='error', data={
            'message': 'The chat agent could not complete this answer. Check the model and index services, then try again.',
        })
    run.release()
    await run.events.put(terminal)


def create_app(model=None):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        load_dotenv(Path(__file__).resolve().parents[1] / '.env')
        app.state.conversations = {}
        async with httpx2.AsyncClient(timeout=90, follow_redirects=True) as client:
            try:
                provider = get_model_provider()
                configured_model = model if model is not None else build_model(provider, client)
                app.state.agent = get_orchestrator(configured_model, browser_chat=True, child_events=child_events)
            except (ValueError, UserError) as exc:
                logger.warning('Chat model configuration is unavailable (%s)', type(exc).__name__)
                app.state.agent = None
            yield

    app = FastAPI(title='Email Haystack Chat Agent', lifespan=lifespan)

    async def prepare(turn: ChatRequest) -> AsyncIterator[ChatRun]:
        if app.state.agent is None:
            raise HTTPException(503, 'Configure the chat model before sending a message.')

        conversations: dict[UUID, Conversation] = app.state.conversations
        cutoff = monotonic() - CONVERSATION_IDLE_SECONDS
        for key in list(conversations):
            item = conversations[key]
            if item.active_run_id is None and item.last_active < cutoff:
                del conversations[key]

        conversation_id = turn.conversation_id
        if conversation_id is None:
            if len(conversations) >= CONVERSATION_LIMIT:
                oldest = min(
                    (key for key, item in conversations.items() if item.active_run_id is None),
                    default=None, key=lambda key: conversations[key].last_active,
                )
                if oldest is None:
                    raise HTTPException(503, 'All chat slots are busy. Try again shortly.')
                del conversations[oldest]
            conversation_id = uuid4()
            conversation = conversations[conversation_id] = Conversation(turn.index_name)
        else:
            conversation = conversations.get(conversation_id)
            if conversation is None:
                raise HTTPException(404, 'This conversation has expired. Start a new chat.')
            if conversation.index_name != turn.index_name:
                raise HTTPException(409, 'Start a new chat to use another index.')
            if conversation.active_run_id is not None:
                raise HTTPException(409, 'A response is already running for this conversation.')

        run = ChatRun(uuid4(), conversation_id, conversation, turn.message)
        conversation.active_run_id = run.id
        try:
            yield run
        finally:
            if run.task is not None and not run.task.done():
                run.task.cancel()
                with CancelScope(shield=True):
                    await asyncio.gather(run.task, return_exceptions=True)
            run.release()

    @app.post('/chat/stream', response_class=EventSourceResponse)
    async def stream(run: Annotated[ChatRun, Depends(prepare)]) -> AsyncIterator[ServerSentEvent]:
        yield ServerSentEvent(event='start', data={
            'run_id': str(run.id), 'conversation_id': str(run.conversation_id),
        })
        yield ServerSentEvent(event='activity', data={'label': 'Thinking', 'phase': 'thinking'})
        run.task = asyncio.create_task(execute_turn(app.state.agent, run))
        while True:
            event = await run.events.get()
            yield event
            if event.event in {'done', 'error'}:
                return

    @app.get('/health')
    async def health():
        return {'status': 'ready' if app.state.agent is not None else 'configuration_required'}

    return app


app = create_app()
