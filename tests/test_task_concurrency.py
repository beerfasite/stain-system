"""Synchronize actual worker/deletion races using events, never user data."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from PIL import Image

from backend import main


class TaskConcurrencyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        values = {name: {} for name in (
            'patch_store', 'batch_task_store', 'evaluation_store', 'case_store',
            'slide_cache', 'task_queue', 'task_results', 'crop_jobs',
            '_stained_img_cache', 'assembled_overview_cache')}
        values.update(UPLOAD_DIR=str(self.root), EVAL_STORE_PATH=str(self.root / 'evaluations.json'),
                      CASE_STORE_PATH=str(self.root / 'cases.json'),
                      prewarm_assembled_overviews=MagicMock(),
                      apply_stain=MagicMock(side_effect=lambda image, *args: image.copy()))
        for name, value in values.items():
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)
        source = self.root / 'slide' / 'patches' / 'patch.png'
        source.parent.mkdir(parents=True)
        Image.new('RGB', (16, 16), 'pink').save(source)
        main.patch_store['patch'] = dict(patch_id='patch', file_id='slide', image_path=str(source))
        self.task = dict(task_id='batch_race', patch_ids=['patch'], model_ids=['mock_default'],
                         stain_direction='HE', stain_params={}, results={}, status='running',
                         total=1, done_count=0, failed_count=0, progress=0, created_at=0)

    def _assert_delete_waits_for_terminal_write(self, terminal):
        main.batch_task_store['batch_race'] = self.task
        main.save_batch_task(self.task)
        reached, release, deletion_started = threading.Event(), threading.Event(), threading.Event()
        save = main.save_batch_task

        def pause_final_write(task):
            if task['status'] == terminal:
                reached.set()
                if not release.wait(5):
                    raise RuntimeError('test timed out releasing final write')
            save(task)

        def delete():
            deletion_started.set()
            return asyncio.run(main.delete_batch_task('batch_race'))

        with patch.object(main, 'save_batch_task', side_effect=pause_final_write):
            with ThreadPoolExecutor(max_workers=2) as pool:
                if terminal == 'completed':
                    worker = pool.submit(main._process_batch_combinations, 'batch_race', [('patch', 'mock_default')])
                else:
                    worker = pool.submit(main._fail_batch_persistence, self.task, [('patch', 'mock_default')], OSError('disk full'))
                try:
                    self.assertTrue(reached.wait(5))
                    self.assertEqual(self.task['status'], 'running', 'Do not expose a terminal state before the last write')
                    deletion = pool.submit(delete)
                    self.assertTrue(deletion_started.wait(5))
                finally:
                    release.set()
                worker.result(timeout=5)
                self.assertEqual(deletion.result(timeout=5)['status'], 'success')
        self.assertNotIn('batch_race', main.batch_task_store)
        self.assertFalse((self.root / 'stained' / 'batch_race').exists())
        main.load_batch_tasks()
        self.assertNotIn('batch_race', main.batch_task_store, 'A deleted task must not reappear after restart')

    def test_completed_task_cannot_be_resaved_after_deletion(self):
        self._assert_delete_waits_for_terminal_write('completed')

    def test_failed_task_cannot_be_resaved_after_deletion(self):
        self._assert_delete_waits_for_terminal_write('failed')

    def test_pending_registration_and_patch_deletion_are_serialized(self):
        reached, release, deletion_started = threading.Event(), threading.Event(), threading.Event()
        save = main.save_batch_task

        def pause_registration(task):
            reached.set()
            if not release.wait(5):
                raise RuntimeError('test timed out releasing registration')
            save(task)

        def delete():
            deletion_started.set()
            return asyncio.run(main.delete_patch('patch'))

        request = main.BatchStainTaskRequest(patch_ids=['patch'], model_ids=['mock_default'], stain_direction='HE')
        with patch.object(main, 'save_batch_task', side_effect=pause_registration), \
                patch.object(main, '_execute_batch_stain_task'):
            with ThreadPoolExecutor(max_workers=2) as pool:
                creation = pool.submit(main.create_batch_stain_task, request)
                try:
                    self.assertTrue(reached.wait(5))
                    deletion = pool.submit(delete)
                    self.assertTrue(deletion_started.wait(5))
                finally:
                    release.set()
                created = creation.result(timeout=5)
                with self.assertRaises(HTTPException) as caught:
                    deletion.result(timeout=5)
        self.assertEqual(caught.exception.status_code, 409)
        self.assertIn(created['task_id'], main.batch_task_store)
        self.assertTrue(Path(main.patch_store['patch']['image_path']).is_file())


if __name__ == '__main__':
    unittest.main()
