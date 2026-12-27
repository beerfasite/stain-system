"""Recovery and geometry regressions, using only isolated temporary images."""

import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from backend import main


class PatchRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, value in {
            "UPLOAD_DIR": str(self.root), "patch_store": {}, "slide_cache": {},
            "crop_jobs": {}, "batch_task_store": {}, "_stained_img_cache": {},
            "assembled_overview_cache": {},
        }.items():
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def _info(self, patch_id="valid", **changes):
        image_path = self.root / "slide" / "patches" / "grid" / f"{patch_id}.png"
        image_path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (640, 320), (200, 20, 30)).save(image_path)
        result = {
            "patch_id": patch_id, "file_id": "slide", "x": 13, "y": 7,
            "w": 640, "h": 320, "mode": "grid", "content_box": [0, 0, 640, 320],
            "image_path": str(image_path), "thumb_path": None,
        }
        result.update(changes)
        return result

    def _metadata(self, records):
        folder = self.root / "slide" / "patches"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "meta.json").write_text(json.dumps(records), encoding="utf-8")

    def test_invalid_records_do_not_block_later_valid_patches(self):
        good = self._info()
        self._metadata([
            None, "invalid", {}, dict(good, patch_id="../escape"),
            dict(good, patch_id="wrong-slide", file_id="another-slide"),
            dict(good, patch_id="missing", image_path=None, thumb_path=None), good,
        ])
        main.load_patch_meta()
        self.assertEqual(list(main.patch_store), ["valid"])
        restored = main.patch_store["valid"]
        for field in ("x", "y", "w", "h", "content_box", "image_path"):
            self.assertEqual(restored[field], good[field])
        self.assertEqual(self.client.get("/api/patches/valid/image").status_code, 200)

    def test_missing_thumbnail_is_rebuilt_from_original_on_restart(self):
        good = self._info(thumb_path=str(self.root / "lost-thumb.jpg"))
        self._metadata([good])
        main.load_patch_meta()
        restored = main.patch_store["valid"]
        path = Path(restored["thumb_path"])
        self.assertEqual(path.parent, self.root / "slide" / "patches" / "thumbs")
        self.assertEqual(restored["thumb_url"], "/api/patches/valid/thumb")
        with Image.open(path) as thumbnail:
            self.assertEqual(thumbnail.size, (256, 128))
            np.testing.assert_allclose(thumbnail.getpixel((30, 30)), (200, 20, 30), atol=3)

    def test_thumbnail_deleted_after_startup_is_rebuilt_on_request(self):
        main.patch_store["valid"] = self._info()
        first = self.client.get("/api/patches/valid/thumb")
        self.assertEqual(first.status_code, 200)
        path = Path(main.patch_store["valid"]["thumb_path"])
        path.unlink()
        second = self.client.get("/api/patches/valid/thumb")
        self.assertEqual(second.status_code, 200)
        self.assertTrue(path.is_file())
        with Image.open(io.BytesIO(second.content)) as thumbnail:
            self.assertEqual(thumbnail.size, (256, 128))

    def test_thumbnail_write_failure_does_not_hide_original_patch(self):
        good = self._info()
        self._metadata([good])
        with patch.object(main, "_ensure_patch_thumbnail", side_effect=OSError("disk full")):
            main.load_patch_meta()
        self.assertIn("valid", main.patch_store)
        self.assertEqual(self.client.get("/api/patches/valid/image").status_code, 200)

    def _crop(self, read_region, skip_background=False):
        slide = MagicMock()
        slide.dimensions = (40, 20)
        slide.read_region.side_effect = read_region
        main.slide_cache["slide"] = slide
        main.crop_jobs["job"] = {"status": "running", "total": 2}
        main._run_grid_crop("slide", main.CropGridRequest(
            output_size=20, overlap=0, skip_background=skip_background, num_workers=1,
        ), "job")
        return main.crop_jobs["job"]

    def test_all_crop_reads_failing_marks_job_failed_with_error(self):
        job = self._crop(OSError("slide read failure"))
        self.assertEqual(job["status"], "failed")
        self.assertEqual((job["total_patches"], job["failed_count"], job["progress"]), (0, 2, 2))
        self.assertIn("slide read failure", job["message"])

    def test_partial_crop_failure_retains_success_and_reports_warning(self):
        def read(location, level, size):
            if location[0]:
                raise OSError("second patch failed")
            return Image.new("RGB", size, (200, 20, 30))

        job = self._crop(read)
        self.assertEqual(job["status"], "completed")
        self.assertEqual((job["total_patches"], job["failed_count"], job["progress"]), (1, 1, 2))
        self.assertIn("second patch failed", job["message"])
        self.assertEqual(len(main.patch_store), 1)

    def test_all_background_is_a_completed_empty_crop(self):
        job = self._crop(lambda location, level, size: Image.new("RGB", size, "white"), True)
        self.assertEqual(job["status"], "completed")
        self.assertEqual((job["total_patches"], job["failed_count"], job["skipped_count"]), (0, 0, 2))

    def test_oversized_grid_and_roi_are_rejected_before_worker_or_image_reads(self):
        slide = MagicMock()
        slide.dimensions = (100_000, 100_000)
        main.slide_cache["slide"] = slide
        with patch.object(main.threading, "Thread") as worker:
            for endpoint, data in [
                ("crop-grid", {"output_size": 1, "overlap": 0}),
                ("crop-grid", {"output_size": 512, "overlap": 511}),
                ("crop-roi", {"roi_x": 0, "roi_y": 0, "roi_w": 100_000,
                              "roi_h": 100_000, "output_w": 1, "output_h": 1}),
            ]:
                with self.subTest(endpoint=endpoint, data=data):
                    response = self.client.post(f"/api/slides/slide/{endpoint}", json=data)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn("超过单次上限", response.json()["detail"])
            worker.assert_not_called()
        slide.read_region.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual(main.crop_jobs, {})

    def test_crop_count_limit_is_inclusive_for_grid_and_roi(self):
        slide = MagicMock()
        slide.dimensions = (40, 20)
        slide.read_region.side_effect = lambda location, level, size: Image.new("RGB", size, "red")
        main.slide_cache["slide"] = slide
        # Use a small test boundary to prove acceptance without allocating 100,000 patches.
        with patch.object(main, "MAX_CROP_PATCHES", 2), patch.object(main.threading, "Thread") as worker:
            grid = self.client.post("/api/slides/slide/crop-grid", json={"output_size": 20, "overlap": 0})
            self.assertEqual(grid.status_code, 200)
            self.assertEqual(grid.json()["total"], 2)
            worker.return_value.start.assert_called_once()
            roi = self.client.post("/api/slides/slide/crop-roi", json={
                "roi_x": 0, "roi_y": 0, "roi_w": 40, "roi_h": 20, "output_w": 20, "output_h": 20,
            })
            self.assertEqual(roi.status_code, 200)
            self.assertEqual(roi.json()["total_patches"], 2)

    def test_background_crop_guard_runs_before_allocating_or_writing(self):
        slide = MagicMock()
        slide.dimensions = (100_000, 100_000)
        main.slide_cache["slide"] = slide
        main.crop_jobs["job"] = {"status": "running"}
        with patch.object(main.os, "makedirs", side_effect=AssertionError("No writes expected")) as mkdir:
            main._run_grid_crop("slide", main.CropGridRequest(output_size=1, overlap=0), "job")
        mkdir.assert_not_called()
        self.assertEqual(main.crop_jobs["job"]["status"], "failed")
        self.assertIn("超过单次上限", main.crop_jobs["job"]["message"])
        slide.read_region.assert_not_called()

    def test_grid_metadata_write_failure_is_reported_as_failed(self):
        with patch.object(main, "_write_json_atomic", side_effect=OSError("disk full")):
            job = self._crop(lambda location, level, size: Image.new("RGB", size, "red"))
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["total_patches"], 2)
        self.assertIn("元数据保存失败", job["message"])
        self.assertIn("disk full", job["message"])
        self.assertTrue(all(Path(info["image_path"]).is_file() for info in main.patch_store.values()))

    def test_both_roi_endpoints_report_metadata_write_failure(self):
        slide = MagicMock()
        slide.dimensions = (40, 20)
        slide.level_downsamples = [1]
        slide.get_best_level_for_downsample.return_value = 0
        slide.read_region.side_effect = lambda location, level, size: Image.new("RGB", size, "red")
        main.slide_cache["slide"] = slide
        data = dict(roi_x=0, roi_y=0, roi_w=20, roi_h=20, output_w=20, output_h=20)
        with patch.object(main, "_write_json_atomic", side_effect=OSError("disk full")):
            for endpoint, body in [
                ("/api/roi/crop", dict(data, file_id="slide")),
                ("/api/slides/slide/crop-roi", data),
            ]:
                with self.subTest(endpoint=endpoint):
                    response = self.client.post(endpoint, json=body)
                    self.assertEqual(response.status_code, 500)
                    self.assertIn("元数据保存失败", response.json()["detail"])

    def _assembled(self, records, **parameters):
        results = {}
        for index, (x, y, width, height, color) in enumerate(records):
            pid = f"patch_{index}"
            path = self.root / f"{pid}.png"
            Image.new("RGB", (width, height), color).save(path)
            main.patch_store[pid] = dict(
                patch_id=pid, file_id="slide", x=x, y=y, w=width, h=height,
                content_box=[0, 0, width, height],
            )
            results[pid] = {"mock_default": {"status": "done", "stained_image_path": str(path)}}
        main.batch_task_store["batch_test"] = dict(
            task_id="batch_test", status="completed", patch_ids=list(results),
            model_ids=["mock_default"], results=results,
        )

        def png(image, *args):
            buffer = io.BytesIO()
            image.save(buffer, "PNG")
            buffer.seek(0)
            return buffer

        with patch.object(main, "pil2bytes", side_effect=png):
            response = self.client.get("/api/stain/assembled-block", params=dict(
                task_id="batch_test", model_id="mock_default", **parameters,
            ))
        self.assertEqual(response.status_code, 200)
        return Image.open(io.BytesIO(response.content)).convert("RGB")

    def test_fractional_zoom_has_no_white_seams_between_adjacent_patches(self):
        red = (200, 20, 30)
        image = self._assembled(
            [(x * 1000, y * 1000, 1000, 1000, red) for y in range(3) for x in range(3)],
            view_x=0, view_y=0, zoom=0.0109, window_w=43, window_h=43,
        )
        # 3000 * .0109 rounds to 33: adjacent cells must cover the complete footprint.
        self.assertTrue(np.all(np.asarray(image)[:33, :33] == red))
        self.assertEqual(image.getpixel((35, 35)), (255, 255, 255))

    def test_fractional_view_clips_edges_without_changing_overlap_order(self):
        red, blue = (200, 20, 30), (10, 30, 210)
        image = self._assembled(
            [(0, 0, 100, 100, red), (80, 0, 100, 100, blue)],
            view_x=-10.5, view_y=-10.5, zoom=0.3, window_w=60, window_h=36,
        )
        self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        self.assertEqual(image.getpixel((20, 20)), red)
        self.assertEqual(image.getpixel((30, 20)), blue, "Later overlapping patches remain opaque")
        self.assertEqual(image.getpixel((56, 20)), blue)
        self.assertEqual(image.getpixel((59, 20)), (255, 255, 255))


if __name__ == "__main__":
    unittest.main()
