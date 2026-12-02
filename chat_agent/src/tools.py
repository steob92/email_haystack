import os
from dataclasses import dataclass
from typing import Annotated, Any

import httpx2
from pydantic import Field
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.permissions import (
    PermissionDecision,
    PermissionRequest,
)

from src.sources import EmailSources


async def approve(request: PermissionRequest) -> PermissionDecision:
    answer = input(f'{request.reason}\n  {request.subject}\nRun it? [y/N/always] ')
    return PermissionDecision(approved=answer in ('y', 'always'), remember=answer == 'always')

@dataclass(frozen=True)
class DatabaseContext:
    index_name: str | None
    sources: EmailSources | None = None


db_toolset = FunctionToolset[DatabaseContext]()


async def _index_request(
    ctx: RunContext[DatabaseContext],
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    params = {"index_name": ctx.deps.index_name} if ctx.deps.index_name is not None else {}
    port = os.environ.get("INDEX_BUILDER_PORT") or "8000"
    base_url = os.environ.get("INDEX_BUILDER_URL") or f"http://127.0.0.1:{port}"
    async with httpx2.AsyncClient(base_url=base_url, timeout=60) as client:
        try:
            response = await client.request(method, path, params=params, json=payload)
            response.raise_for_status()
        except httpx2.HTTPStatusError as exc:
            if exc.response.status_code == 422:
                raise ModelRetry(
                    "The index rejected the query. Read get_index_schema and check the filters."
                ) from exc
            if exc.response.status_code in (404, 409):
                raise ModelRetry("The selected email index is unavailable.") from exc
            raise ModelRetry(f"The email index API returned HTTP {exc.response.status_code}.") from exc
        except httpx2.RequestError as exc:
            raise ModelRetry("Could not reach the email index API.") from exc
    return response.json()


@db_toolset.tool
async def get_index_schema(ctx: RunContext[DatabaseContext]) -> dict[str, Any]:
    """Read the selected email index's fields, types, and questionnaire answer values."""
    return await _index_request(ctx, "GET", "/schema")


@db_toolset.tool
async def search_emails(
    ctx: RunContext[DatabaseContext],
    query_text: str | None = None,
    where: dict[str, Any] | None = None,
    where_document: dict[str, Any] | None = None,
    n_results: Annotated[int, Field(ge=1, le=25)] = 10,
) -> dict[str, Any]:
    """Search the selected index and return email text and metadata for citations.

    Args:
        query_text: Text for similarity ranking. Omit for a filter-only lookup.
        where: Chroma metadata filter. Use $and or $or to combine conditions.
        where_document: Chroma document text filter, for example {"$contains": "invoice"}.
        n_results: Maximum number of emails to return.
    """
    if not (query_text or where or where_document):
        raise ModelRetry("Supply query_text or a filter.")
    payload: dict[str, Any] = {"n_results": n_results}
    if query_text:
        payload["query_texts"] = [query_text]
    if where:
        payload["where"] = where
    if where_document:
        payload["where_document"] = where_document
    results = await _index_request(ctx, "POST", "/query", payload)
    if ctx.deps.sources is not None:
        return ctx.deps.sources.add_references(results)
    return results
