"""Failure injection for patient records; only temporary files are used."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from backend import main


class CasePersistenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'cases.json'
        for name, value in [('CASE_STORE_PATH', str(self.path)), ('case_store', {}),
                            ('slide_cache', {'slide': object()})]:
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def test_failed_create_does_not_leave_a_phantom_patient(self):
        with patch.object(main, '_write_json_atomic', side_effect=OSError('disk full')):
            response = self.client.post('/api/cases', json={'patient_name': '未保存患者'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(main.case_store, {})
        self.assertFalse(self.path.exists())

    def test_failed_update_preserves_record_in_memory_and_on_disk(self):
        case = self.client.post('/api/cases', json={'patient_name': '原名', 'age': 35}).json()
        before = copy.deepcopy(main.case_store)
        with patch.object(main, '_write_json_atomic', side_effect=OSError('disk full')):
            response = self.client.put(f"/api/cases/{case['case_id']}", json={'patient_name': '新名'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(main.case_store, before)
        self.assertEqual(json.loads(self.path.read_text()), before)

    def test_failed_association_can_be_retried_without_claiming_a_false_success(self):
        case = self.client.post('/api/cases', json={'patient_name': '演示'}).json()
        url = f"/api/cases/{case['case_id']}/slides"
        before = copy.deepcopy(main.case_store)
        with patch.object(main, '_write_json_atomic', side_effect=OSError('disk full')):
            response = self.client.post(url, json={'file_id': 'slide'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(main.case_store, before)
        self.assertEqual(json.loads(self.path.read_text()), before)
        self.assertEqual(self.client.post(url, json={'file_id': 'slide'}).status_code, 200)
        self.assertEqual(main.case_store[case['case_id']]['slides'], ['slide'])
        self.assertEqual(json.loads(self.path.read_text()), main.case_store)
