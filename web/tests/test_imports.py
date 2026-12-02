import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from api import create_app


class Upstream:
    def __init__(self):
        self.indexes = {}
        self.documents = {}
        self.requests = []
        self.parses = 0
        self.second_batch = None
        self.chat = None

    async def __call__(self, request):
        name = request.url.params.get('index_name')
        path = request.url.path
        if path == '/indexes':
            return httpx.Response(200, json=[
                {'index_name': index, 'collection': index} for index in self.indexes
            ])
        if path == '/questionnaire':
            self.indexes[name] = json.loads(request.content)
            return httpx.Response(200, json={'index_name': name})
        if path == '/schema':
            return httpx.Response(200 if name in self.indexes else 404, json={'collection': name})
        if str(request.url.host) == 'parser.test':
            self.parses += 1
            self.archive_received = b'From alice@example.test' in request.content
            return httpx.Response(200, json=[{'subject': str(i), 'body': 'Émail'} for i in range(5)])
        if path == '/emails':
            subjects = [record['subject'] for record in json.loads(request.content)]
            self.requests.append((name, subjects))
            self.documents.setdefault(name, set()).update(subjects)
            if subjects == ['2', '3']:
                interruption, self.second_batch = self.second_batch, None
                if interruption == 'missing_model':
                    return httpx.Response(502, json={'detail': 'Classification model local-model was not found.'})
                if interruption == 'timeout':
                    raise httpx.ReadTimeout('response lost after the write', request=request)
                if interruption == 'shutdown':
                    await asyncio.Event().wait()
            return httpx.Response(200, json={'indexed': len(subjects)})
        if path == '/chat/stream':
            self.chat = json.loads(request.content)
            return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, content=(
                b'event: start\ndata: {"run_id":"run","conversation_id":"conversation"}\n\n'
                b'event: done\ndata: {"text":"Answer","sources":[]}\n\n'
            ))
        raise AssertionError(f'Unexpected upstream request: {request.method} {request.url}')


class GatewayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.upstream = Upstream()
        environment = patch.dict(os.environ, {
            'WEB_IMPORT_BATCH_SIZE': '2', 'WEB_UPLOAD_MAX_BYTES': '1024',
            'INDEX_BUILDER_URL': 'http://index.test',
            'MAILBOX_PARSER_URL': 'http://parser.test',
            'CHAT_AGENT_URL': 'http://chat.test',
        })
        environment.start()
        self.addCleanup(environment.stop)

    def client(self):
        app = create_app(directory=self.directory, transport=httpx.MockTransport(self.upstream))
        return TestClient(app)

    def register(self, client):
        for name in ('Archive & Mail', 'Other'):
            response = client.post('/api/questionnaire', params={'index_name': name}, json={
                'class_name': 'EmailQuestions',
                'questions': [{'id': 'invoice', 'kind': 'noul', 'text': 'Is this an invoice?'}],
            })
            self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([entry['index_name'] for entry in client.get('/api/indexes').json()], ['Archive & Mail', 'Other'])

    def upload(self, client):
        response = client.post('/api/imports', params={'index_name': 'Archive & Mail'}, files={
            'file': ('mail.MBOX', b'From alice@example.test\nSubject: Mail\n\nBody\n'),
        })
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()['id']

    def wait_for(self, client, job_id, status, processed=None):
        until = time.monotonic() + 8
        while time.monotonic() < until:
            response = client.get(f'/api/imports/{job_id}')
            self.assertEqual(response.status_code, 200, response.text)
            job = response.json()
            if job['status'] == status and (processed is None or processed == job['processed']):
                return job
            time.sleep(0.02)
        self.fail(f'Job did not reach {status}: {job}')

    def assert_complete(self, client, job_id):
        job = self.wait_for(client, job_id, 'completed')
        self.assertEqual((job['total'], job['processed']), (5, 5))
        self.assertEqual(client.get('/api/imports').json(), [job])
        self.assertEqual(self.upstream.parses, 1)
        self.assertTrue(self.upstream.archive_received)
        self.assertEqual(self.upstream.documents, {'Archive & Mail': {'0', '1', '2', '3', '4'}})
        self.assertEqual([subjects for _, subjects in self.upstream.requests], [
            ['0', '1'], ['2', '3'], ['2', '3'], ['4'],
        ])
        self.assertEqual([path.name for path in self.directory.iterdir()], ['imports.sqlite3'])

    def test_retry_after_an_unacknowledged_write(self):
        self.upstream.second_batch = 'timeout'
        with self.client() as client:
            self.register(client)
            job_id = self.upload(client)
            job = self.wait_for(client, job_id, 'failed', processed=2)
            self.assertEqual(job['total'], 5)
            self.assertIn('resume', job['error'])
            self.assertEqual(client.post(f'/api/imports/{job_id}/retry').status_code, 202)
            self.assert_complete(client, job_id)
            self.assertEqual(client.post(f'/api/imports/{job_id}/retry').status_code, 409)

    def test_checkpoint_survives_gateway_restart(self):
        self.upstream.second_batch = 'shutdown'
        with self.client() as client:
            self.register(client)
            job_id = self.upload(client)
            self.wait_for(client, job_id, 'indexing', processed=2)
        with self.client() as restarted:
            self.assert_complete(restarted, job_id)

    def test_model_error_reaches_import_job_and_retry_checks_destination(self):
        self.upstream.second_batch = 'missing_model'
        with self.client() as client:
            self.register(client)
            job_id = self.upload(client)
            job = self.wait_for(client, job_id, 'failed', processed=2)
            self.assertEqual(job['error'], 'Classification model local-model was not found.')
            del self.upstream.indexes['Archive & Mail']
            self.assertEqual(client.post(f'/api/imports/{job_id}/retry').status_code, 404)
            self.assertEqual(client.get(f'/api/imports/{job_id}').json(), job)

    def test_upload_and_chat_validation(self):
        with self.client() as client:
            self.register(client)
            result = client.post('/api/imports', params={'index_name': 'undefined'}, files={'file': ('mail.mbox', b'mail')})
            self.assertEqual(result.status_code, 404)
            result = client.post('/api/imports', params={'index_name': 'Other'}, files={'file': ('large.mbox', b'x' * 1025)})
            self.assertEqual(result.status_code, 413)
            result = client.post('/api/imports', params={'index_name': 'Other'}, files={'file': ('wrong.txt', b'x')})
            self.assertEqual(result.status_code, 422)
            result = client.post('/api/chat/stream', json={'index_name': 'Missing', 'message': 'A question'})
            self.assertEqual(result.status_code, 404)
            self.assertIsNone(self.upstream.chat)
            turn = {'index_name': 'Other', 'conversation_id': 'conversation', 'message': 'A follow-up'}
            result = client.post('/api/chat/stream', json=turn)
            self.assertTrue(result.headers['content-type'].startswith('text/event-stream'))
            self.assertIn('event: start', result.text)
            self.assertIn('event: done', result.text)
            self.assertEqual(self.upstream.chat, turn)
