"""A failed delete must preserve images, associations and restart snapshots."""

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

from backend import main


class DeleteFailureTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.case_path = self.root / "cases.json"
        self.evaluation_path = self.root / "evaluations.json"
        for name, value in {
            "UPLOAD_DIR": str(self.root),
            "CASE_STORE_PATH": str(self.case_path),
            "EVAL_STORE_PATH": str(self.evaluation_path),
            "patch_store": {}, "batch_task_store": {}, "case_store": {},
            "evaluation_store": {}, "slide_cache": {}, "pyramid_cache": {},
            "overview_cache": {}, "crop_jobs": {}, "task_queue": {},
            "task_results": {}, "_stained_img_cache": {},
            "assembled_overview_cache": {}, "assembled_images": {},
        }.items():
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)

        self.slide_path = self.root / "slide_source.tif"
        Image.new("RGB", (40, 20), "pink").save(self.slide_path)
        self.slide = MagicMock()
        self.slide.dimensions = (40, 20)
        main.slide_cache["slide"] = self.slide
        main.pyramid_cache["slide"] = str(self.slide_path)

        for index, pid in enumerate(("first", "second")):
            image_path = self.root / "slide" / "patches" / "grid" / f"{pid}.png"
            thumb_path = self.root / "slide" / "patches" / "thumbs" / f"{pid}.jpg"
            for path in (image_path, thumb_path):
                path.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (20, 20), (200, 80 + index, 120)).save(path)
            main.patch_store[pid] = {
                "patch_id": pid, "file_id": "slide", "x": index * 20, "y": 0,
                "w": 20, "h": 20, "mode": "grid", "image_path": str(image_path),
                "thumb_path": str(thumb_path),
            }

        for task_id, patch_ids in (("batch_shared", ["first", "second"]),
                                   ("batch_first", ["first"])):
            results = {}
            for pid in patch_ids:
                path = self.root / "stained" / task_id / f"{pid}_mock_default.jpg"
                path.parent.mkdir(parents=True, exist_ok=True)
                Image.new("RGB", (20, 20), "brown").save(path)
                results[pid] = {"mock_default": {
                    "status": "done", "stained_image_path": str(path),
                }}
            task = {
                "task_id": task_id, "patch_ids": patch_ids, "model_ids": ["mock_default"],
                "status": "completed", "stain_direction": "HE", "created_at": 0,
                "results": results,
            }
            main._recount_batch_task(task)
            main.batch_task_store[task_id] = task
            main.save_batch_task(task)

        main.case_store["case"] = {
            "case_id": "case", "name": "delete regression", "slides": ["slide"],
            "created_at": 0, "updated_at": 0,
        }
        for pid in ("first", "second"):
            main.evaluation_store[f"eval_{pid}"] = {
                "evaluation_id": f"eval_{pid}", "task_id": "batch_shared",
                "patch_id": pid, "model_id": "mock_default", "diagnosis": "saved note",
            }
        main.save_patch_meta("slide", required=True)
        main.save_case_store()
        main.save_evaluation_store()

        self.stores_before = {
            name: copy.deepcopy(getattr(main, name)) for name in (
                "patch_store", "batch_task_store", "case_store", "evaluation_store",
                "pyramid_cache", "task_queue", "task_results",
            )
        }
        self.files_before = self._files()
        self.client = TestClient(main.app, raise_server_exceptions=False)
        self.addCleanup(self.client.close)

    def _files(self):
        return {str(path.relative_to(self.root)): path.read_bytes()
                for path in self.root.rglob("*") if path.is_file()}

    def _assert_unchanged(self):
        for name, before in self.stores_before.items():
            self.assertEqual(getattr(main, name), before, name)
        self.assertEqual(self._files(), self.files_before,
                         "Rollback must preserve every original byte without leaving hidden copies")
        self.assertIs(main.slide_cache.get("slide"), self.slide)
        self.slide.close.assert_not_called()
        for pid in ("first", "second"):
            self.assertEqual(self.client.get(f"/api/patches/{pid}/image").status_code, 200)
        for task_id, task in main.batch_task_store.items():
            for pid in task["patch_ids"]:
                response = self.client.get("/api/stain/batch-result", params={
                    "task_id": task_id, "patch_id": pid, "model_id": "mock_default",
                })
                self.assertEqual(response.status_code, 200)

    def _delete_with_failed_snapshot(self, route, failing_path):
        write_json = main._write_json_atomic
        failed = []

        def fail_target(path, value):
            if Path(path) == failing_path:
                failed.append(path)
                raise PermissionError("snapshot directory is read-only")
            return write_json(path, value)

        with patch.object(main, "_write_json_atomic", side_effect=fail_target):
            response = self.client.delete(route)
        self.assertTrue(failed, "The relevant durable snapshot must participate in deletion")
        self.assertEqual(response.status_code, 500)
        self._assert_unchanged()

    def test_patch_metadata_failure_preserves_images_tasks_annotations_and_json(self):
        self._delete_with_failed_snapshot(
            "/api/patches/first", self.root / "slide" / "patches" / "meta.json",
        )

    def test_patch_annotation_failure_preserves_images_tasks_annotations_and_json(self):
        self._delete_with_failed_snapshot("/api/patches/first", self.evaluation_path)

    def test_slide_case_snapshot_failure_preserves_slide_and_every_association(self):
        self._delete_with_failed_snapshot("/api/slide/slide", self.case_path)

    def test_task_annotation_failure_preserves_result_files_and_task(self):
        self._delete_with_failed_snapshot(
            "/api/stain/batch-tasks/batch_shared", self.evaluation_path,
        )

    def test_patch_file_move_failure_preserves_all_existing_records(self):
        image_path = Path(main.patch_store["first"]["image_path"])
        replace = main.os.replace
        failed = []

        def fail_source(source, destination):
            if Path(source) == image_path:
                failed.append(source)
                raise PermissionError("patch image is read-only")
            return replace(source, destination)

        with patch.object(main.os, "replace", side_effect=fail_source):
            response = self.client.delete("/api/patches/first")
        self.assertTrue(failed)
        self.assertEqual(response.status_code, 500)
        self._assert_unchanged()

    def test_slide_file_move_failure_rolls_back_earlier_staged_contents(self):
        replace = main.os.replace
        staged_before_failure = []
        failed = []

        def fail_source(source, destination):
            if Path(source) == self.slide_path:
                failed.append(source)
                raise PermissionError("slide source is read-only")
            result = replace(source, destination)
            if (not failed and ".deletions" in Path(destination).parts
                    and Path(destination).name.startswith("file-")):
                staged_before_failure.append((source, destination))
            return result

        with patch.object(main.os, "replace", side_effect=fail_source):
            response = self.client.delete("/api/slide/slide")
        self.assertTrue(failed)
        self.assertTrue(staged_before_failure,
                        "Exercise an actual rollback after at least one successful staging move")
        self.assertEqual(response.status_code, 500)
        self._assert_unchanged()


if __name__ == "__main__":
    unittest.main()
