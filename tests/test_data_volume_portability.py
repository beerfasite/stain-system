"""A copied data directory must retain usable patches and stain results."""

import copy
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

from backend import main


class DataVolumePortabilityTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "original-data"
        self.root.mkdir()
        self.moved_root = Path(directory.name) / "container-data"
        self.patch_path = self.root / "slide" / "patches" / "grid" / "patch.png"
        self.patch_path.parent.mkdir(parents=True)
        Image.new("RGB", (20, 10), "pink").save(self.patch_path)
        self.result_path = self.root / "stained" / "batch_move" / "patch_mock_default.jpg"
        self.result_path.parent.mkdir(parents=True)
        Image.new("RGB", (20, 10), "brown").save(self.result_path)
        for name, value in {
            "UPLOAD_DIR": str(self.root), "patch_store": {}, "batch_task_store": {},
            "slide_cache": {}, "pyramid_cache": {}, "crop_jobs": {}, "task_queue": {},
            "_stained_img_cache": {}, "assembled_overview_cache": {},
        }.items():
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)
        self.info = {
            "patch_id": "patch", "file_id": "slide", "x": 0, "y": 0,
            "w": 20, "h": 10, "mode": "grid", "image_path": str(self.patch_path),
            "thumb_path": None,
        }
        self.task = {
            "task_id": "batch_move", "patch_ids": ["patch"], "model_ids": ["mock_default"],
            "status": "completed", "stain_direction": "HE", "created_at": 0,
            "results": {"patch": {"mock_default": {
                "status": "done", "stained_image_path": str(self.result_path),
            }}},
        }
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def _assert_recovered_images(self):
        main.patch_store.clear()
        main.batch_task_store.clear()
        main.load_patch_meta()
        main.load_batch_tasks()
        self.assertEqual(self.client.get("/api/patches/patch/image").status_code, 200)
        result = self.client.get("/api/stain/batch-result", params={
            "task_id": "batch_move", "patch_id": "patch", "model_id": "mock_default",
        })
        self.assertEqual(result.status_code, 200)
        restored = main.batch_task_store["batch_move"]
        self.assertEqual((restored["done_count"], restored["failed_count"]), (1, 0))

    def test_new_metadata_survives_copy_to_a_different_absolute_data_root(self):
        main.patch_store["patch"] = self.info
        before = copy.deepcopy(self.task)
        main.save_patch_meta("slide", required=True)
        main.save_batch_task(self.task)
        self.assertEqual(self.info["image_path"], str(self.patch_path))
        self.assertEqual(self.task, before)
        meta = json.loads((self.patch_path.parent.parent / "meta.json").read_text())
        self.assertEqual(meta[0]["image_path"], "slide/patches/grid/patch.png")
        snapshot = json.loads((self.result_path.parent / "task.json").read_text())
        self.assertEqual(snapshot["results"]["patch"]["mock_default"]["stained_image_path"],
                         "stained/batch_move/patch_mock_default.jpg")
        shutil.copytree(self.root, self.moved_root)
        with patch.object(main, "UPLOAD_DIR", str(self.moved_root)):
            self._assert_recovered_images()
        self.assertTrue(main.patch_store["patch"]["image_path"].startswith(str(self.moved_root)))

    def test_legacy_macos_and_windows_absolute_paths_recover_in_container(self):
        for old_root in ("/Users/previous/project/backend/uploaded_wsi", r"C:\old\backend\uploaded_wsi"):
            with self.subTest(old_root=old_root):
                info = {**self.info, "image_path": old_root + "/slide/patches/grid/patch.png"}
                task = copy.deepcopy(self.task)
                task["results"]["patch"]["mock_default"]["stained_image_path"] = (
                    old_root + "/stained/batch_move/patch_mock_default.jpg"
                )
                (self.patch_path.parent.parent / "meta.json").write_text(json.dumps([info]))
                (self.result_path.parent / "task.json").write_text(json.dumps(task))
                self._assert_recovered_images()

    def test_slide_delete_snapshot_failure_keeps_slide_open_and_registered(self):
        slide = MagicMock()
        main.slide_cache["slide"] = slide
        main.pyramid_cache["slide"] = "source.svs"
        main.patch_store["patch"] = self.info
        from fastapi import HTTPException
        with patch.object(main, "_remove_patch_records", side_effect=HTTPException(500, "disk full")):
            response = self.client.delete("/api/slide/slide")
        self.assertEqual(response.status_code, 500)
        self.assertIs(main.slide_cache["slide"], slide)
        self.assertEqual(main.pyramid_cache["slide"], "source.svs")
        slide.close.assert_not_called()

    def test_task_delete_permission_failure_keeps_task_available_for_retry(self):
        main.batch_task_store["batch_move"] = self.task
        replace = main.os.replace

        def fail_result_directory(source, destination):
            if Path(source) == self.result_path.parent:
                raise PermissionError("read only")
            return replace(source, destination)

        with patch.object(main.os, "replace", side_effect=fail_result_directory):
            response = self.client.delete("/api/stain/batch-tasks/batch_move")
        self.assertEqual(response.status_code, 500)
        self.assertIn("batch_move", main.batch_task_store)
        self.assertTrue(self.result_path.is_file())


if __name__ == "__main__":
    unittest.main()
