"""Batch metadata must survive failed writes without reporting false success."""

import asyncio
import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from PIL import Image

from backend import main


class BatchPersistenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, value in {
            "UPLOAD_DIR": str(self.root), "patch_store": {}, "batch_task_store": {},
            "_stained_img_cache": {}, "assembled_overview_cache": {},
            "prewarm_assembled_overviews": MagicMock(),
            "apply_stain": MagicMock(side_effect=lambda image, *args: image.copy()),
        }.items():
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)
        for pid in ("first", "second", "third"):
            path = self.root / f"{pid}.png"
            Image.new("RGB", (16, 16), "red").save(path)
            main.patch_store[pid] = {"file_id": "slide", "image_path": str(path)}

    def _task(self, status="pending", results=None):
        task = {
            "task_id": "batch_persistence", "patch_ids": ["first", "second", "third"],
            "model_ids": ["mock_default"], "stain_direction": "HE", "stain_params": {},
            "status": status, "total": 3, "done_count": 0, "failed_count": 0,
            "progress": 0, "created_at": time.time(), "started_at": None,
            "completed_at": None, "results": results or {},
        }
        main._recount_batch_task(task)
        main.save_batch_task(task)
        main.batch_task_store[task["task_id"]] = task
        return task

    def test_initial_write_failure_does_not_publish_or_start_task(self):
        req = main.BatchStainTaskRequest(patch_ids=["first"], model_ids=["mock_default"], stain_direction="HE")
        with patch.object(main, "_write_json_atomic", side_effect=OSError("disk full")), \
                patch.object(main.threading, "Thread") as thread:
            with self.assertRaises(HTTPException) as caught:
                main.create_batch_stain_task(req)
        self.assertEqual(caught.exception.status_code, 500)
        self.assertEqual(main.batch_task_store, {})
        thread.assert_not_called()

    def test_retry_write_failure_keeps_existing_state_and_snapshot(self):
        task = self._task(status="failed", results={
            pid: {"mock_default": {"status": "failed", "error": "interrupted"}}
            for pid in ("first", "second", "third")
        })
        before = copy.deepcopy(task)
        path = self.root / "stained" / task["task_id"] / "task.json"
        persisted = path.read_bytes()
        with patch.object(main, "_write_json_atomic", side_effect=OSError("disk full")), \
                patch.object(main.threading, "Thread") as thread:
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(main.retry_batch_task(task["task_id"]))
        self.assertEqual(caught.exception.status_code, 500)
        self.assertEqual(task, before)
        self.assertEqual(path.read_bytes(), persisted)
        thread.assert_not_called()

    def test_worker_start_write_failure_stops_before_inference(self):
        task = self._task()
        with patch.object(main, "_write_json_atomic", side_effect=OSError("disk full")):
            main._execute_batch_stain_task(task["task_id"])
        self.assertEqual(task["status"], "failed")
        self.assertEqual((task["done_count"], task["failed_count"], task["progress"]), (0, 3, 100))
        main.apply_stain.assert_not_called()

    def test_mid_batch_failure_preserves_committed_results_and_can_retry(self):
        task = self._task()
        write = main._write_json_atomic
        calls = 0

        def fail_after_first_commit(path, value):
            nonlocal calls
            calls += 1
            if calls >= 3:
                raise OSError("disk full")
            return write(path, value)

        with patch.object(main, "_write_json_atomic", side_effect=fail_after_first_commit):
            main._execute_batch_stain_task(task["task_id"])
        self.assertEqual(task["status"], "failed")
        self.assertEqual((task["done_count"], task["failed_count"]), (1, 2))
        self.assertEqual(main.apply_stain.call_count, 2, "Remaining work must stop on a snapshot failure")
        persisted = json.loads((self.root / "stained" / task["task_id"] / "task.json").read_text())
        self.assertEqual(persisted["results"]["first"]["mock_default"]["status"], "done")
        self.assertNotIn("second", persisted["results"])
        with patch.object(main.threading, "Thread") as thread:
            response = asyncio.run(main.retry_batch_task(task["task_id"]))
        self.assertEqual(response["retried"], 2)
        main._execute_retry(*thread.call_args.kwargs["args"])
        self.assertEqual((task["status"], task["done_count"], task["failed_count"]), ("completed", 3, 0))
        self.assertNotIn("error", task)

    def test_final_snapshot_failure_does_not_claim_success(self):
        task = self._task()
        write = main._write_json_atomic

        def fail_terminal_snapshot(path, value):
            if value["status"] == "completed":
                raise OSError("disk full")
            return write(path, value)

        with patch.object(main, "_write_json_atomic", side_effect=fail_terminal_snapshot):
            main._execute_batch_stain_task(task["task_id"])
        self.assertEqual((task["status"], task["done_count"], task["failed_count"]), ("failed", 2, 1))
        self.assertEqual(task["results"]["third"]["mock_default"]["status"], "failed")
        main.prewarm_assembled_overviews.assert_not_called()

    def test_restart_marks_existing_pending_and_running_results_retryable(self):
        self._task(status="running", results={
            "first": {"mock_default": {"status": "pending"}},
            "second": {"mock_default": {"status": "running"}},
        })
        main.batch_task_store.clear()
        main.load_batch_tasks()
        restored = main.batch_task_store["batch_persistence"]
        self.assertEqual((restored["status"], restored["failed_count"], restored["progress"]), ("failed", 3, 100))
        with patch.object(main.threading, "Thread"):
            response = asyncio.run(main.retry_batch_task(restored["task_id"]))
        self.assertEqual(response["retried"], 3)

    def test_patch_delete_save_failure_preserves_images_and_task(self):
        task = self._task()
        main._execute_batch_stain_task(task["task_id"])
        before = copy.deepcopy(task)
        result_path = Path(task["results"]["first"]["mock_default"]["stained_image_path"])
        metadata = self.root / "stained" / task["task_id"] / "task.json"
        saved = metadata.read_bytes()
        with patch.object(main, "_write_json_atomic", side_effect=OSError("disk full")):
            with self.assertRaises(HTTPException) as caught:
                main._remove_patch_records(["first"])
        self.assertEqual(caught.exception.status_code, 500)
        self.assertEqual(task, before)
        self.assertIn("first", main.patch_store)
        self.assertTrue((self.root / "first.png").is_file())
        self.assertTrue(result_path.is_file())
        self.assertEqual(metadata.read_bytes(), saved)

    def test_patch_delete_rolls_back_all_task_snapshots_when_later_save_fails(self):
        task = self._task()
        other = copy.deepcopy(task)
        other["task_id"] = "batch_other"
        main.batch_task_store[other["task_id"]] = other
        main.save_batch_task(other)
        tasks_before = copy.deepcopy(main.batch_task_store)
        paths = [self.root / "stained" / tid / "task.json" for tid in main.batch_task_store]
        snapshots = [path.read_bytes() for path in paths]
        write = main._write_json_atomic
        calls = 0

        def fail_second_save(path, value):
            nonlocal calls
            calls += 1
            if calls >= 2:
                raise OSError("disk full")
            return write(path, value)

        with patch.object(main, "_write_json_atomic", side_effect=fail_second_save):
            with self.assertRaises(HTTPException) as caught:
                main._remove_patch_records(["first"])
        self.assertEqual(caught.exception.status_code, 500)
        self.assertEqual(main.batch_task_store, tasks_before)
        self.assertEqual([path.read_bytes() for path in paths], snapshots)
        self.assertTrue((self.root / "first.png").is_file())
        self.assertFalse(list((self.root / "stained").glob("*/*.bak")))

    def test_patch_delete_reports_rollback_failure_and_keeps_backup(self):
        task = self._task()
        with patch.object(main, "_write_json_atomic", side_effect=OSError("disk full")), \
                patch.object(main.os, "replace", side_effect=PermissionError("read only")):
            with self.assertRaises(HTTPException) as caught:
                main._remove_patch_records(["first"])
        self.assertIn("未能回滚", caught.exception.detail)
        backups = list((self.root / "stained" / task["task_id"]).glob("*.bak"))
        self.assertEqual(len(backups), 1)
        saved = json.loads(backups[0].read_text())
        self.assertEqual(saved["patch_ids"], ["first", "second", "third"])
        self.assertTrue((self.root / "first.png").is_file())


if __name__ == "__main__":
    unittest.main()
