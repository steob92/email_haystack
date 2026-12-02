import asyncio
import json
import unittest
from unittest.mock import patch

import httpx2
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from api import create_app


def events(text):
    for frame in text.strip().split('\n\n'):
        fields = dict(line.split(': ', 1) for line in frame.splitlines() if ': ' in line)
        if 'event' in fields:
            yield fields['event'], json.loads(fields['data'])


def fixture_client(app):
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url='http://fixture')


class ChatApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_delegation_streams_activity_and_retains_index_and_sources(self):
        indexes = []

        async def index_request(ctx, method, path, payload):
            indexes.append(ctx.deps.index_name)
            self.assertEqual((method, path), ('POST', '/query'))
            email = {'subject': 'Receipt', 'sender_email': 'vendor@example.test', 'body': '  Paid\n\u00a0in full. '}
            return {'ids': [['receipt-id']], 'metadatas': [[email]]}

        async def model(messages, info):
            tools = {tool.name for tool in info.function_tools}
            last_parts = messages[-1].parts
            returned = any(isinstance(part, ToolReturnPart) for part in last_parts)
            if 'search_emails' in tools:
                if returned:
                    yield 'Paid in full [1].'
                else:
                    yield {0: DeltaToolCall('search_emails', '{"query_text":"receipt"}')}
            elif returned:
                yield 'The receipt was '
                yield 'paid in full [1].'
            elif any(isinstance(part, UserPromptPart) and part.content == 'Who sent it?' for part in last_parts):
                prior_prompt = any(
                    isinstance(part, UserPromptPart) and part.content == 'Find the receipt.'
                    for message in messages[:-1] for part in message.parts
                )
                self.assertTrue(prior_prompt)
                yield 'The vendor sent it [1].'
            else:
                yield {0: DeltaToolCall('delegate_task', '{"agent_name":"database agent","task":"Find the receipt."}')}

        app = create_app(FunctionModel(stream_function=model))
        async with app.router.lifespan_context(app), fixture_client(app) as client:
            body = {'index_name': 'work', 'message': 'Find the receipt.'}
            with patch('src.tools._index_request', index_request):
                response = await client.post('/chat/stream', json=body)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.headers['content-type'].startswith('text/event-stream'))
            output = list(events(response.text))
            self.assertEqual(output[0][0], 'start')
            tasks = [value for kind, value in output if kind == 'activity' and value['phase'].startswith('task_')]
            self.assertEqual([task['phase'] for task in tasks], ['task_started', 'task_finished'])
            self.assertEqual(tasks[0]['task_id'], tasks[1]['task_id'])
            self.assertIn('Searching email', [value['label'] for kind, value in output if kind == 'activity'])
            chunks = [value['text'] for kind, value in output if kind == 'delta']
            self.assertEqual(chunks, ['The receipt was ', 'paid in full [1].'])
            self.assertEqual(output[-1], ('done', {
                'text': 'The receipt was paid in full [1].',
                'sources': [{
                    'id': 'receipt-id', 'number': 1, 'subject': 'Receipt',
                    'sender': 'vendor@example.test', 'date': None, 'excerpt': 'Paid in full.',
                }],
            }))
            self.assertEqual(indexes, ['work'])

            follow_up = {**body, 'conversation_id': output[0][1]['conversation_id'], 'message': 'Who sent it?'}
            wrong_index = await client.post('/chat/stream', json={**follow_up, 'index_name': 'personal'})
            self.assertEqual(wrong_index.status_code, 409)
            continued = await client.post('/chat/stream', json=follow_up)
            final_kind, final = list(events(continued.text))[-1]
            self.assertEqual(final_kind, 'done')
            self.assertEqual(final['text'], 'The vendor sent it [1].')
            self.assertEqual(final['sources'], output[-1][1]['sources'])

    async def test_disconnect_cancels_model_and_allows_retry(self):
        stopped = asyncio.Event()

        async def model(messages, info):
            if stopped.is_set():
                yield 'Retry succeeded.'
            else:
                try:
                    yield 'Partial text'
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

        app = create_app(FunctionModel(stream_function=model))
        body = {'index_name': 'work', 'message': 'Test cancellation.'}
        disconnected = asyncio.Event()
        sent = []
        received_body = False

        async def receive():
            nonlocal received_body
            if received_body:
                await disconnected.wait()
                return {'type': 'http.disconnect'}
            received_body = True
            return {'type': 'http.request', 'body': json.dumps(body).encode(), 'more_body': False}

        async def send(message):
            if message['type'] == 'http.response.body':
                sent.append(message['body'])
                if b'event: delta' in message['body']:
                    disconnected.set()

        scope = {
            'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.3'},
            'http_version': '1.1', 'method': 'POST', 'scheme': 'http',
            'path': '/chat/stream', 'query_string': b'', 'headers': [(b'content-type', b'application/json')],
        }
        async with app.router.lifespan_context(app), fixture_client(app) as client:
            await asyncio.wait_for(app(scope, receive, send), 5)
            self.assertTrue(stopped.is_set())
            start = next(events(b''.join(sent).decode()))[1]
            retried = await client.post('/chat/stream', json={**body, 'conversation_id': start['conversation_id']})
            self.assertEqual(list(events(retried.text))[-1], ('done', {'text': 'Retry succeeded.', 'sources': []}))

    async def test_provider_errors_have_a_terminal_event(self):
        async def model(messages, info):
            yield 'Partial text'
            raise RuntimeError('Private provider details')

        app = create_app(FunctionModel(stream_function=model))
        async with app.router.lifespan_context(app), fixture_client(app) as client:
            with self.assertLogs('api', level='WARNING'):
                response = await client.post('/chat/stream', json={'index_name': None, 'message': 'Test provider failure.'})
        self.assertEqual(list(events(response.text))[-1][0], 'error')
        self.assertNotIn('Private provider details', response.text)
