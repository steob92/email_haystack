import asyncio
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated

import httpx
from anyio import CancelScope
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from imports import Imports


ROOT = Path(__file__).resolve().parent


class ChatTurn(BaseModel):
    index_name: str | None
    message: str = Field(min_length=1, max_length=10000)
    conversation_id: str | None = None


def create_app(*, directory=None, dist=None, transport=None):
    load_dotenv(ROOT.parent / '.env')
    index_port = os.environ.get('INDEX_BUILDER_PORT') or '8000'
    parser_port = os.environ.get('MAILBOX_PARSER_PORT') or '8001'
    chat_port = os.environ.get('CHAT_AGENT_PORT') or '8002'
    index_url = os.environ.get('INDEX_BUILDER_URL') or f'http://127.0.0.1:{index_port}'
    parser_url = os.environ.get('MAILBOX_PARSER_URL') or f'http://127.0.0.1:{parser_port}'
    chat_url = os.environ.get('CHAT_AGENT_URL') or f'http://127.0.0.1:{chat_port}'
    max_bytes = int(os.environ.get('WEB_UPLOAD_MAX_BYTES') or 25 * 1024 * 1024)
    batch_size = int(os.environ.get('WEB_IMPORT_BATCH_SIZE') or 10)
    if min(max_bytes, batch_size) < 1:
        raise ValueError('WEB_UPLOAD_MAX_BYTES and WEB_IMPORT_BATCH_SIZE must be positive.')
    imports = Imports(
        directory or Path(os.environ.get('WEB_IMPORT_STATE_DIR') or ROOT / 'state'),
        parser_url, index_url, max_bytes, batch_size,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        imports.initialize()
        imports.ready = asyncio.Event()
        async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(30, connect=5)) as client:
            async with httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(300, connect=5)) as worker:
                app.state.client = client
                worker_task = asyncio.create_task(imports.work(worker))
                try:
                    yield
                finally:
                    worker_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await worker_task

    app = FastAPI(title='Email Haystack', lifespan=lifespan)

    async def index_request(method: str, path: str, **kwargs):
        try:
            return await app.state.client.request(method, f'{index_url}{path}', **kwargs)
        except httpx.RequestError as exc:
            raise HTTPException(503, 'The index builder is unavailable.') from exc

    def json_result(response: httpx.Response):
        try:
            data = response.json()
        except ValueError:
            return JSONResponse({'detail': 'The upstream service returned an unexpected response.'}, 502)
        return JSONResponse(data, status_code=response.status_code)

    @app.get('/api/indexes')
    async def list_indexes():
        return json_result(await index_request('GET', '/indexes'))

    @app.post('/api/questionnaire')
    async def create_index(questionnaire: dict, index_name: str):
        return json_result(await index_request('POST', '/questionnaire', params={'index_name': index_name}, json=questionnaire))

    async def verify_index(index_name: str | None):
        params = {'index_name': index_name} if index_name is not None else {}
        response = await index_request('GET', '/schema', params=params)
        if response.status_code == 404:
            raise HTTPException(404, 'The selected index no longer exists.')
        if not response.is_success:
            raise HTTPException(502, 'The selected index could not be checked.')
        try:
            schema = response.json()
        except ValueError as exc:
            raise HTTPException(502, 'The index builder returned an unexpected schema.') from exc
        if not isinstance(schema, dict) or 'collection' not in schema:
            raise HTTPException(502, 'The index builder returned an unexpected schema.')
        if schema['collection'] is None:
            raise HTTPException(409, 'Create an index first.')

    @app.get('/api/imports')
    def list_imports():
        return imports.list_jobs()

    @app.post('/api/imports', status_code=202)
    async def start_import(file: Annotated[UploadFile, File()], index_name: str | None = None):
        await verify_index(index_name)
        return await imports.submit(file, index_name)

    @app.get('/api/imports/{job_id}')
    def get_import(job_id: str):
        return imports.get_job(job_id)

    @app.post('/api/imports/{job_id}/retry', status_code=202)
    async def retry_import(job_id: str):
        job = imports.get_job(job_id)
        if job['status'] == 'failed':
            await verify_index(job['index_name'])
        return imports.retry(job_id)

    @app.post('/api/chat/stream', response_model=None)
    async def chat(request: Request, turn: ChatTurn):
        await verify_index(turn.index_name)
        client = request.app.state.client
        upstream = client.build_request('POST', f'{chat_url}/chat/stream', json=turn.model_dump(), timeout=300)
        try:
            response = await client.send(upstream, stream=True)
        except httpx.RequestError as exc:
            raise HTTPException(503, 'The chat agent is unavailable.') from exc
        if not response.is_success:
            try:
                await response.aread()
                return json_result(response)
            finally:
                await response.aclose()
        if not response.headers.get('content-type', '').startswith('text/event-stream'):
            await response.aclose()
            raise HTTPException(502, 'The chat agent did not open a stream.')

        async def forward():
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            except httpx.RequestError:
                yield b'\nevent: error\ndata: {"message":"The chat connection was interrupted."}\n\n'
            finally:
                with CancelScope(shield=True):
                    await response.aclose()

        return StreamingResponse(forward(), media_type='text/event-stream', headers={
            'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no',
        })

    @app.get('/api/health')
    def health():
        return Response(status_code=204)

    static = dist or ROOT / 'frontend' / 'dist'
    if static.is_dir():
        app.mount('/', StaticFiles(directory=static, html=True), name='frontend')
    return app


app = create_app()
