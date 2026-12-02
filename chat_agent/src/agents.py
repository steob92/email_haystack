
import os

from pydantic_ai import Agent
from pydantic_ai.capabilities import WebSearch, HandleDeferredToolCalls, LocalWorkspace
from pydantic_ai_harness import SubAgent, SubAgents
from pydantic_ai.capabilities.instrumentation import Instrumentation
from pydantic_ai_harness import CodeMode
from pydantic_ai_harness.permissions import (
    PermissionDecision,
    PermissionRequest,
    Permissions,
    approval_ask,
)


from src.tools import DatabaseContext, db_toolset, approve
from src.prompts import (
    CHAT_CITATION_PROMPT,
    DB_AGENT_PROMPT,
    EDITOR_AGENT_PROMPT,
    ORCHESTRATOR_PROMPT,
    WEB_AGENT_PROMPT,
)



async def approve(request: PermissionRequest) -> PermissionDecision:
    answer = input(f'{request.reason}\n  {request.subject}\nRun it? [y/N/always] ')
    return PermissionDecision(approved=answer in ('y', 'always'), remember=answer == 'always')



def build_db_agent(model, *, browser_chat=False):
    return Agent(
        model,
        instructions=(DB_AGENT_PROMPT + CHAT_CITATION_PROMPT if browser_chat else DB_AGENT_PROMPT),
        name = "database agent",
        deps_type=DatabaseContext,
        description='Searches the email database for relevant answers',
        capabilities=[] if browser_chat else [CodeMode()],
        toolsets=[db_toolset],
    )


def build_editor_agent(model, *, browser_chat=False):
    return Agent(
        model,
        instructions=(EDITOR_AGENT_PROMPT + CHAT_CITATION_PROMPT if browser_chat else EDITOR_AGENT_PROMPT),
        name = "editor",
        description="Takes the final relevant information and edits a human friendly answer",
    )


def build_web_researcher(model):
    return Agent(
        model,
        instructions=WEB_AGENT_PROMPT,
        name="web researcher",
        description="Allows for web searches for relevant information",
        capabilities=[
            WebSearch(local='duckduckgo'),
            Permissions('auto'),
            HandleDeferredToolCalls(approval_ask(approve)),
        ]
    )

def build_subagents(model, *, browser_chat=False):
    subagents =  [
        SubAgent(build_db_agent(model, browser_chat=browser_chat)),
        SubAgent(build_editor_agent(model, browser_chat=browser_chat)),
    ]
    if not browser_chat and os.environ.get("CHAT_AGENT_ALLOW_WEB_SEARCH", "false").lower() == "true":
        subagents.append(SubAgent(build_web_researcher(model)))
    return subagents

def get_orchestrator(model, *, browser_chat=False, child_events=None):

    return  Agent(
        model,
        deps_type=DatabaseContext,
        description="Main orchestrator agent for answering user questions",
        instructions=(ORCHESTRATOR_PROMPT + CHAT_CITATION_PROMPT if browser_chat else ORCHESTRATOR_PROMPT),
        capabilities=[SubAgents(
            agents=build_subagents(model, browser_chat=browser_chat),
            event_stream_handler=child_events,
        )],
    )
