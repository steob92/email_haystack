import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic_ai.exceptions import ModelHTTPError, ModelNotFoundError, ModelServerError

from api import create_app
from src.models import Questionaire


class IndexTest(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.catalog = directory / 'questionnaire.json'
        chroma = self.enterContext(patch('api.chromadb.PersistentClient')).return_value
        chroma.get_max_batch_size.return_value = 100
        self.collection = chroma.get_or_create_collection.return_value
        self.agent = self.enterContext(patch('api.initialize_agent')).return_value
        self.agent.run_sync.return_value = SimpleNamespace(
            output=SimpleNamespace(model_dump=lambda: {'invoice': True}),
            response=SimpleNamespace(provider_details=None),
        )
        self.questionnaire = {
            'class_name': 'EmailQuestions',
            'questions': [{'id': 'invoice', 'kind': 'noul', 'text': 'Is this an invoice?'}],
        }
        self.email = {'subject': 'Invoice', 'body': 'Please see attached.'}

    def client(self):
        return TestClient(create_app(questionnaire_path=self.catalog, db_path=self.catalog.parent / 'db'))

    def test_legacy_collection_and_generated_id(self):
        legacy = Questionaire.model_validate(self.questionnaire).model_dump(exclude={'id_field'})
        spec = json.dumps(legacy, separators=(',', ':'))
        self.catalog.write_text(json.dumps({'indexes': {'legacy': legacy}}))
        with self.client() as client:
            schema = client.get('/schema', params={'index_name': 'legacy'}).json()
            version = hashlib.sha256(json.dumps(['legacy', spec]).encode()).hexdigest()
            self.assertEqual(schema['collection'], f'emails-{version}')
            self.assertIsNone(schema['id']['field'])
            result = client.post('/emails', params={'index_name': 'legacy'}, json=[self.email])
            expected_id = hashlib.sha256(json.dumps([None, None, 'Invoice']).encode()).hexdigest()
            self.assertEqual(result.json(), {'indexed': 1, 'ids': [expected_id]})

    def test_custom_id_deduplicates_and_blank_message_id_uses_generated_id(self):
        with self.client() as client:
            for field, expected in (('message_id', '<invoice@example.test>'), ('subject', 'Invoice')):
                with self.subTest(field=field):
                    params = {'index_name': field}
                    self.agent.run_sync.reset_mock()
                    result = client.post('/questionnaire', params=params, json={**self.questionnaire, 'id_field': field})
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(client.get('/schema', params=params).json()['id']['field'], field)
                    email = {**self.email, 'message_id': ' <invoice@example.test> '}
                    email_without_id = {'subject': 'Different email', 'body': 'Body'}
                    result = client.post('/emails', params=params, json=[email, email, email_without_id])
                    second_id = (
                        hashlib.sha256(json.dumps([None, None, 'Different email']).encode()).hexdigest()
                        if field == 'message_id' else 'Different email'
                    )
                    self.assertEqual(result.json(), {'indexed': 2, 'ids': [expected, second_id]})
                    self.assertEqual(self.agent.run_sync.call_count, 2)
                    self.assertEqual(self.collection.add.call_args.kwargs['ids'], [expected, second_id])

    def test_missing_model_reports_model_id_without_provider_payload(self):
        self.agent.run_sync.side_effect = ModelNotFoundError('local-model', 'Provider response', body={'private': 'data'})
        with self.client() as client:
            self.assertEqual(client.post('/questionnaire', json=self.questionnaire).status_code, 200)
            result = client.post('/emails', json=[self.email])
            self.assertEqual(result.status_code, 502)
            self.assertIn('local-model', result.json()['detail'])
            self.assertNotIn('Provider response', result.text)
            self.assertNotIn('private', result.text)
            self.collection.add.assert_not_called()

    @staticmethod
    def physical_batch_error(input_tokens):
        return ModelHTTPError.for_category(
            ModelServerError,
            status_code=500,
            model_name='local-model',
            body={'error': {'message': (
                f'input ({input_tokens} tokens) is too large to process. '
                'increase the physical batch size (current batch size: 512)'
            )}},
        )

    def test_oversized_email_retries_with_shorter_body_and_stores_full_email(self):
        body = 'Please consider this invoice. ' * 100
        self.agent.run_sync.side_effect = [
            self.physical_batch_error(1200),
            self.physical_batch_error(540),
            self.agent.run_sync.return_value,
        ]
        with self.client() as client:
            self.assertEqual(client.post('/questionnaire', json=self.questionnaire).status_code, 200)
            result = client.post('/emails', json=[{**self.email, 'body': body}])
            self.assertEqual(result.status_code, 200)

        prompts = [call.args[0] for call in self.agent.run_sync.call_args_list]
        self.assertTrue(prompts[0].endswith(body.rstrip()))
        self.assertTrue(prompts[0].startswith(prompts[1]))
        self.assertTrue(prompts[1].startswith(prompts[2]))
        self.assertGreater(len(prompts[0]), len(prompts[1]))
        self.assertGreater(len(prompts[1]), len(prompts[2]))
        self.assertTrue(prompts[2].split('Email Body: ', 1)[1])
        self.assertEqual(self.collection.add.call_args.kwargs['documents'], [f'Invoice: {body}'])
        self.assertEqual(self.collection.add.call_args.kwargs['metadatas'][0]['body'], body)
        self.assertIs(self.collection.add.call_args.kwargs['metadatas'][0]['invoice'], True)

    def test_first_classification_attempt_compacts_markup_spacing_and_long_links(self):
        tracking_link = 'https://click.example.test/review?qs=' + 'a' * 150
        short_link = 'https://docs.example.test/invoice?id=42'
        body = (
            '<style>.invoice { display: none }</style><p>Review&nbsp; the\t invoice.</p>'
            f'\n\n============\n<table><tr><td>Amount</td><td>$42</td></tr></table>'
            f'\n<{tracking_link}>\n{short_link}\nQuestions? <billing@example.test>'
        )
        with self.client() as client:
            self.assertEqual(client.post('/questionnaire', json=self.questionnaire).status_code, 200)
            result = client.post('/emails', json=[{**self.email, 'body': body}])
            self.assertEqual(result.status_code, 200)

        self.agent.run_sync.assert_called_once_with(
            'Sender: \nSubject: Invoice\nEmail Body: Review the invoice.\nAmount $42\n'
            f'[link to click.example.test/review]\n{short_link}\nQuestions? <billing@example.test>'
        )
        self.assertEqual(self.collection.add.call_args.kwargs['metadatas'][0]['body'], body)

    def test_batch_limit_with_empty_body_explains_configuration_failure(self):
        self.agent.run_sync.side_effect = self.physical_batch_error(540)
        with self.client() as client:
            self.assertEqual(client.post('/questionnaire', json=self.questionnaire).status_code, 200)
            result = client.post('/emails', json=[{**self.email, 'body': ''}])
            self.assertEqual(result.status_code, 502)
            self.assertIn('physical batch size', result.json()['detail'])
            self.agent.run_sync.assert_called_once()
            self.collection.add.assert_not_called()
