"""Exercise Part 2 against real Chroma, with a small test embedder."""
from unittest.mock import patch
from urllib.error import URLError
import unittest
import io
import json
from fastapi.testclient import TestClient

import test_p1
from p2.server import create_app


class APITests(unittest.TestCase):
    write = test_p1.IndexTests.write
    rows = test_p1.IndexTests.rows

    def setUp(self):
        test_p1.IndexTests.setUp(self)
        self.write("app.py", "def hello():\n    return 'hello'\n")
        self.write("users.py", "class Users:\n    def add(self, name):\n        return name\n    def remove(self, name):\n        return name\n")
        self.client = TestClient(create_app(self.target, self.base / 'db', self.indexer, watch=False))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_browsing_retrieval_and_validation(self):
        status = self.client.get('/status').json()
        self.assertEqual(status['chunks'], 4)
        self.assertEqual(len(self.client.get('/files').json()), 2)
        self.assertEqual(len(self.client.get('/file', params={'path': 'users.py'}).json()['chunks']), 3)
        self.assertEqual(self.client.get('/file', params={'path': '../missing.py'}).status_code, 404)
        page = self.client.get('/chunks?offset=1&limit=2').json()
        self.assertEqual(page['total'], 4)
        self.assertEqual(len(page['items']), 2)
        result = self.client.post('/context', json={'question': 'hello', 'k': 2}).json()['chunks']
        self.assertEqual(len(result), 2)
        self.assertGreaterEqual(result[0]['rank_score'], result[1]['rank_score'])
        for body in [{'question': '   '}, {'question': 'hello', 'k': 0}, {'question': 'x', 'k': 11}]:
            self.assertEqual(self.client.post('/ask', json=body).status_code, 422)
        self.assertIn('Patch Loop', self.client.get('/').text)

    def test_symbol_answers_never_call_llm_and_ignore_k(self):
        with patch('p2.server.generate', side_effect=AssertionError('LLM must not run')):
            for question, expected in [
                ('Is there a function called hello?', 'Yes.'),
                ('Does missing_function exist?', 'No indexed definition'),
                ('Is there a method named add in users.py?', 'Users.add'),
                ('What functions exist in users.py?', 'Users.remove')]:
                result = self.client.post('/ask', json={'question': question, 'k': 1}).json()
                self.assertEqual(result['mode'], 'index')
                self.assertIn(expected, result['answer'])
            self.write('app.py', '')
            self.indexer.sync_file(self.target / 'app.py')
            result = self.client.post('/ask', json={'question': 'Does hello exist?'}).json()
            self.assertIn('No indexed definition', result['answer'])

    def test_keyword_search_finds_identifier_missing_from_vector_candidates(self):
        self.write('specific.py', 'def uncommon_identifier_712():\n    return 712\n')
        self.indexer.sync_file(self.target / 'specific.py')
        with patch.object(self.indexer.collection, 'query', return_value={
            'ids': [['app.py::function::hello::1']], 'distances': [[0.2]]}):
            chunks = self.client.post('/context', json={
                'question': 'uncommon_identifier_712', 'k': 2}).json()['chunks']
        self.assertIn('specific.py', [chunk['file_path'] for chunk in chunks])

    def test_rag_and_unavailable_model(self):
        with patch('p2.server.generate', return_value='The function returns hello (app.py:1-2).') as generate:
            result = self.client.post('/ask', json={'question': 'How does greeting work?', 'k': 2}).json()
            self.assertEqual(result['mode'], 'llm')
            self.assertEqual(len(generate.call_args.args[1]), 2)
            self.assertTrue(result['chunks'])
            general = self.client.post('/ask', json={'question': 'Is there protection against duplicate names?'}).json()
            self.assertEqual(general['mode'], 'llm')
        with patch('p2.server.urlopen', side_effect=URLError('offline')):
            self.assertEqual(self.client.post('/ask', json={'question': 'Explain greeting'}).status_code, 503)
        response = io.BytesIO(json.dumps({'message': {'content': 'The greeting returns a string.'}}).encode())
        with patch('p2.server.urlopen', return_value=response):
            result = self.client.post('/ask', json={'question': 'Explain greeting'}).json()
            self.assertIn('Retrieved sources:', result['answer'])
            source = result['chunks'][0]
            self.assertIn(f"{source['file_path']}:{source['start_line']}-{source['end_line']}", result['answer'])

    def test_patch_endpoint_updates_only_after_validation(self):
        response = json.dumps({"summary": "Update greeting", "files": [{
            "path": "app.py", "op": "modify",
            "content": "def hello():\n    return 'patched'\n"}]})
        with patch('p2.server.generate_patch', return_value=response):
            result = self.client.post('/patch', json={"intent": "change hello", "path": "app.py"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()['status'], 'success')
        self.assertIn('patched', (self.target / 'app.py').read_text(encoding='utf-8'))
        self.assertIn('patched', self.rows('app.py')['documents'][0])
        self.assertEqual(self.client.post('/patch', json={
            'intent': 'escape', 'path': '../outside.py'}).status_code, 400)

    def test_patch_endpoint_with_commit(self):
        response = json.dumps({
            "summary": "Update greeting",
            "commit_message": "feat: update greeting",
            "files": [{
                "path": "app.py", "op": "modify",
                "content": "def hello():\n    return 'committed'\n"
            }]
        })
        with patch('p2.server.generate_patch', return_value=response):
            result = self.client.post('/patch', json={
                "intent": "change hello", "path": "app.py", "commit": True
            })
        self.assertEqual(result.status_code, 200)
        data = result.json()
        self.assertEqual(data['status'], 'success')
        self.assertIn('commit', data)
        # Target in this test is self.target which is not a git repo, so committed is False
        self.assertFalse(data['commit']['committed'])
        self.assertIn('Not a git repository', data['commit']['error'])

    def test_reindex_endpoint(self):
        # Without watcher running, modify app.py, add extra.py, and remove users.py on disk
        self.write("app.py", "def hello():\n    return 'reindexed'\n")
        self.write("extra.py", "def extra():\n    return 42\n")
        (self.target / "users.py").unlink()

        result = self.client.post("/reindex")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json(), {
            "status": "success",
            "message": "Reindexing completed successfully"
        })

        # Verify updated, added, and deleted chunks
        self.assertIn("reindexed", self.rows("app.py")["documents"][0])
        self.assertEqual(len(self.rows("extra.py")["ids"]), 1)
        self.assertEqual(len(self.rows("users.py")["ids"]), 0)

        # Test error handling when sync_tree fails
        with patch.object(self.indexer, "sync_tree", side_effect=RuntimeError("Disk error")):
            error_result = self.client.post("/reindex")
            self.assertEqual(error_result.status_code, 200)
            self.assertEqual(error_result.json()["status"], "error")
            self.assertIn("Disk error", error_result.json()["message"])
