"""Regression coverage for crop geometry, task recovery and cancellation.

All images and metadata are isolated in temporary directories; no existing
uploaded slides or saved user tasks are read or changed.
"""

import asyncio
import copy
import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from backend import main


class PipelineRegressionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name in (
            "slide_cache", "pyramid_cache", "overview_cache", "patch_store", "crop_jobs",
            "task_queue", "task_results", "batch_task_store", "assembled_overview_cache",
            "assembled_images", "_stained_img_cache", "case_store", "evaluation_store",
        ):
            self._patch(name, {})
        self._patch("UPLOAD_DIR", str(self.root))
        self._patch("CASE_STORE_PATH", str(self.root / "cases.json"))
        self._patch("EVAL_STORE_PATH", str(self.root / "evaluations.json"))
        self._patch("model_registry", copy.deepcopy(main.model_registry))
        self._patch("prewarm_assembled_overviews", MagicMock())
        self._patch("prewarm_overview", MagicMock())
        self._patch("apply_stain", MagicMock(side_effect=lambda image, *args: image.copy()))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)
        main.get_cached_tile.cache_clear()
        self.addCleanup(main.get_cached_tile.cache_clear)

    def _patch(self, name, value):
        context = patch.object(main, name, value)
        context.start()
        self.addCleanup(context.stop)

    def _slide(self, dimensions=(100, 70)):
        slide = MagicMock()
        slide.dimensions = dimensions
        slide.level_downsamples = [1]
        slide.get_best_level_for_downsample.return_value = 0
        slide.read_region.side_effect = lambda location, level, size: Image.new("RGB", size, (210, 30, 40))
        main.slide_cache["slide"] = slide
        return slide

    def _patch_info(self, patch_id="patch", image=None, **changes):
        image = image or Image.new("RGB", (30, 20), (210, 30, 40))
        path = self.root / "slide" / "patches" / "grid" / f"{patch_id}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path)
        info = dict(patch_id=patch_id, file_id="slide", x=0, y=0, w=image.width,
                    h=image.height, mode="grid", image_path=str(path), thumb_path=str(path))
        info.update(changes)
        main.patch_store[patch_id] = info
        return info

    def _batch(self, patch_ids=None, **changes):
        task = dict(task_id="batch_test", patch_ids=patch_ids or ["patch"],
                    model_ids=["mock_default"], stain_direction="HE", stain_params={},
                    status="pending", total=len(patch_ids or ["patch"]), done_count=0,
                    failed_count=0, progress=0, created_at=time.time(), started_at=None,
                    completed_at=None, results={})
        task.update(changes)
        main.batch_task_store[task["task_id"]] = task
        return task

    def _completed_result(self, info, image):
        path = self.root / "result.png"
        image.save(path)
        return self._batch([info["patch_id"]], status="completed", done_count=1, progress=100,
                           results={info["patch_id"]: {"mock_default": {
                               "status": "done", "stained_image_path": str(path),
                           }}})

    def _assembled_image(self, **changes):
        params = dict(task_id="batch_test", model_id="mock_default", view_x=0, view_y=0,
                      zoom=1, window_w=30, window_h=20)
        params.update(changes)
        response = self.client.get("/api/stain/assembled-block", params=params)
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
        return Image.open(io.BytesIO(response.content)).convert("RGB")

    def test_grid_preserves_edge_dimensions_and_serializes_slide_reads(self):
        slide = self._slide()
        main.pyramid_cache["slide"] = str(self.root / "source.svs")
        state = {"active": 0, "peak": 0}
        lock = threading.Lock()

        def read_region(location, level, size):
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            try:
                time.sleep(0.01)
                return Image.new("RGB", size, (210, 30, 40))
            finally:
                with lock:
                    state["active"] -= 1

        slide.read_region.side_effect = read_region
        main.crop_jobs["grid"] = {"status": "running"}
        request = main.CropGridRequest(output_size=64, overlap=0, skip_background=False,
                                       save_format="png", num_workers=4)
        with patch.object(main.openslide, "OpenSlide", return_value=slide):
            main._run_grid_crop("slide", request, "grid")
        self.assertEqual(main.crop_jobs["grid"]["status"], "completed")
        self.assertEqual(len(main.patch_store), 4)
        self.assertEqual(state["peak"], 1, "OpenSlide reads across workers must be serialized")
        for info in main.patch_store.values():
            with Image.open(info["image_path"]) as image:
                self.assertEqual(image.size, (info["w"], info["h"]))
                self.assertEqual(image.getpixel((0, 0)), (210, 30, 40))
            self.assertEqual(info["content_box"], [0, 0, info["w"], info["h"]])

    def test_tall_rectangular_roi_is_not_center_cropped_to_output_width(self):
        self._slide((100, 200))
        request = main.CropROIRequest(roi_x=10, roi_y=20, roi_w=30, roi_h=120,
                                      output_w=64, output_h=128)
        response = asyncio.run(main.crop_roi_normalized("slide", request))
        self.assertEqual(response["total_patches"], 1)
        info = response["patches"][0]
        with Image.open(info["image_path"]) as image:
            self.assertEqual(image.size, (30, 120))
        self.assertEqual(info["content_box"], [0, 0, 30, 120])

    def test_legacy_centered_edge_patch_assembles_without_black_border(self):
        padded = Image.new("RGB", (64, 64), "black")
        padded.paste(Image.new("RGB", (30, 20), (210, 30, 40)), (17, 22))
        info = self._patch_info(image=padded, w=30, h=20)
        self._completed_result(info, padded)
        result = self._assembled_image()
        np.testing.assert_allclose(np.asarray(result).mean(axis=(0, 1)), (210, 30, 40), atol=3)

    def test_legacy_resized_roi_overview_covers_full_source_extent(self):
        source = Image.new("RGB", (30, 20), (210, 30, 40))
        source.paste(Image.new("RGB", (15, 20), (30, 40, 210)), (15, 0))
        info = self._patch_info(image=source, w=300, h=200, mode="roi",
                                image_path=str(self.root / "rois" / "roi.png"))
        self._completed_result(info, source)
        self._patch("ASSEMBLED_OVERVIEW_WIDTH", 120)
        overview = main.build_assembled_overview("batch_test", "mock_default")
        self.assertEqual(overview.size, (120, 80))
        np.testing.assert_allclose(overview.getpixel((20, 40)), (210, 30, 40), atol=3)
        np.testing.assert_allclose(overview.getpixel((100, 40)), (30, 40, 210), atol=3)

    def test_low_zoom_assembly_preserves_whitespace_outside_task_bounds(self):
        source = Image.new("RGB", (20, 20), (30, 180, 50))
        info = self._patch_info(image=source, x=100, y=100, w=100, h=100,
                                content_box=[0, 0, 20, 20])
        self._completed_result(info, source)
        self._patch("ASSEMBLED_OVERVIEW_WIDTH", 128)
        result = self._assembled_image(view_x=0, view_y=0, zoom=0.5, window_w=200, window_h=150)
        np.testing.assert_allclose(result.getpixel((10, 10)), (255, 255, 255), atol=3)
        np.testing.assert_allclose(result.getpixel((75, 75)), (30, 180, 50), atol=4)
        np.testing.assert_allclose(result.getpixel((180, 130)), (255, 255, 255), atol=3)

    def test_missing_and_corrupt_patches_record_failures_and_continue(self):
        self._patch_info("valid")
        missing = self._patch_info("missing")
        Path(missing["image_path"]).unlink()
        corrupt = self._patch_info("corrupt")
        Path(corrupt["image_path"]).write_bytes(b"not an image")
        task = self._batch(["absent", "missing", "corrupt", "valid"])
        main._execute_batch_stain_task(task["task_id"])
        self.assertNotEqual(task["status"], "running")
        self.assertEqual((task["done_count"], task["failed_count"], task["progress"]), (1, 3, 100))
        for patch_id in ("absent", "missing", "corrupt"):
            self.assertEqual(task["results"][patch_id]["mock_default"]["status"], "failed")
            self.assertTrue(task["results"][patch_id]["mock_default"]["error"])
        self.assertEqual(task["results"]["valid"]["mock_default"]["status"], "done")

    def test_batch_is_persisted_before_thread_starts_and_duplicate_ids_run_once(self):
        self._patch_info()
        request = main.BatchStainTaskRequest(patch_ids=["patch", "patch"],
                                             model_ids=["mock_default", "mock_default"], stain_direction="HE")
        snapshots = []

        def inspect_before_start():
            metadata = list((self.root / "stained").glob("*/task.json"))
            self.assertEqual(len(metadata), 1)
            snapshots.append(json.loads(metadata[0].read_text()))

        with patch.object(main.threading, "Thread") as thread:
            thread.return_value.start.side_effect = inspect_before_start
            response = main.create_batch_stain_task(request)
        self.assertEqual(snapshots[0]["status"], "pending")
        self.assertEqual(snapshots[0]["total"], 1)
        task = main.batch_task_store[response["task_id"]]
        self.assertEqual(task["patch_ids"], ["patch"])
        self.assertEqual(task["model_ids"], ["mock_default"])
        main._execute_batch_stain_task(response["task_id"])
        main.apply_stain.assert_called_once()

    def test_batch_rejects_patches_from_different_slides(self):
        self._patch_info("first")
        self._patch_info("second", file_id="other_slide")
        request = main.BatchStainTaskRequest(patch_ids=["first", "second"],
                                             model_ids=["mock_default"], stain_direction="HE")
        with patch.object(main.threading, "Thread"), self.assertRaises(HTTPException) as error:
            main.create_batch_stain_task(request)
        self.assertEqual(error.exception.status_code, 400)
        self.assertFalse(main.batch_task_store)

    def test_restart_preserves_completed_results_and_marks_missing_work_retryable(self):
        image_path = self.root / "stained" / "batch_recovery" / "done_mock_default.jpg"
        image_path.parent.mkdir(parents=True)
        Image.new("RGB", (5, 5), "red").save(image_path)
        task = self._batch(["done", "unfinished"], task_id="batch_recovery", status="running",
                           done_count=1, progress=50, results={"done": {"mock_default": {
                               "status": "done", "stained_image_path": "./uploaded_wsi/stained/batch_recovery/done_mock_default.jpg",
                           }}})
        (image_path.parent / "task.json").write_text(json.dumps(task))
        main.batch_task_store.clear()
        main.load_batch_tasks()
        restored = main.batch_task_store["batch_recovery"]
        self.assertEqual((restored["done_count"], restored["failed_count"], restored["progress"]), (1, 1, 100))
        self.assertEqual(restored["results"]["unfinished"]["mock_default"]["status"], "failed")
        result_path = restored["results"]["done"]["mock_default"]["stained_image_path"]
        self.assertEqual(Path(result_path), image_path)

    def test_running_batch_persists_each_completed_patch_before_interruption(self):
        class SimulatedProcessExit(BaseException):
            pass

        self._patch_info("first")
        self._patch_info("second")
        task = self._batch(["first", "second"])
        calls = []

        def interrupted_inference(image, *args):
            calls.append(1)
            if len(calls) == 2:
                raise SimulatedProcessExit()
            return image

        main.apply_stain.side_effect = interrupted_inference
        with self.assertRaises(SimulatedProcessExit):
            main._execute_batch_stain_task(task["task_id"])
        metadata = self.root / "stained" / task["task_id"] / "task.json"
        saved = json.loads(metadata.read_text())
        self.assertEqual(saved["status"], "running")
        self.assertEqual(saved["results"]["first"]["mock_default"]["status"], "done")
        self.assertEqual(saved["done_count"], 1)
        main.batch_task_store.clear()
        main.load_batch_tasks()
        restored = main.batch_task_store[task["task_id"]]
        self.assertEqual((restored["done_count"], restored["failed_count"]), (1, 1))
        self.assertEqual(restored["results"]["second"]["mock_default"]["status"], "failed")

    def test_legacy_patch_paths_rebase_to_configured_upload_directory(self):
        info = self._patch_info()
        legacy = dict(info, image_path="./uploaded_wsi/slide/patches/grid/patch.png",
                      thumb_path="./uploaded_wsi/slide/patches/grid/patch.png")
        metadata = self.root / "slide" / "patches" / "meta.json"
        metadata.write_text(json.dumps([legacy]))
        main.patch_store.clear()
        main.load_patch_meta()
        self.assertEqual(main.patch_store["patch"]["image_path"], info["image_path"])

    def test_cancel_during_inference_does_not_resurrect_success_or_save_result(self):
        self._slide()
        with patch.object(main.threading, "Thread"):
            response = main.create_stain_task(main.StainTaskRequest(
                file_id="slide", model_id="mock_default", output_size=[20, 10],
            ))
        task_id = response["task_id"]

        def cancel_while_predicting(image, *args):
            asyncio.run(main.cancel_stain_task(task_id))
            return image

        main.apply_stain.side_effect = cancel_while_predicting
        main._execute_stain_task(task_id)
        self.assertEqual(main.task_queue[task_id]["status"], "cancelled")
        self.assertNotIn(task_id, main.task_results)
        self.assertFalse((self.root / "stain_results" / f"{task_id}.png").exists())

    def test_full_slide_inference_reads_entire_extent_from_pyramid_level(self):
        slide = self._slide((10000, 8000))
        slide.level_downsamples = [1, 4, 16]
        slide.get_best_level_for_downsample.return_value = 2
        with patch.object(main.threading, "Thread"):
            response = main.create_stain_task(main.StainTaskRequest(
                file_id="slide", model_id="mock_default", output_size=[320, 256],
            ))
        # Exercise the pyramid fallback independently of the overview cache.
        with patch.object(main, "get_virtual_overview", return_value=None):
            main._execute_stain_task(response["task_id"])
        slide.get_best_level_for_downsample.assert_called_once_with(31.25)
        slide.read_region.assert_called_once_with((0, 0), 2, (625, 500))
        self.assertEqual(main.task_queue[response["task_id"]]["status"], "completed")

    def test_invalid_crop_dimensions_and_overlap_are_rejected_before_work(self):
        self._slide()
        cases = (
            ("/api/slides/slide/crop-grid", {"output_size": 64, "overlap": -1}),
            ("/api/slides/slide/crop-grid", {"output_size": 0, "overlap": 0}),
            ("/api/slides/slide/crop-roi", {"roi_x": 0, "roi_y": 0, "roi_w": 0, "roi_h": 10}),
            ("/api/roi/crop", {"file_id": "slide", "roi_x": 0, "roi_y": 0,
                                "roi_w": 10, "roi_h": 10, "output_w": 0, "output_h": 32}),
        )
        for url, payload in cases:
            with self.subTest(url=url, payload=payload):
                response = self.client.post(url, json=payload)
                self.assertIn(response.status_code, (400, 422))
        self.assertFalse(main.crop_jobs)
        self.assertFalse(main.patch_store)

    def test_delete_empty_case_persists_and_missing_case_returns_404(self):
        case_id = self.client.post('/api/cases', json={'patient_name': '待删除病例'}).json()['case_id']
        self.assertEqual(self.client.delete(f'/api/cases/{case_id}').status_code, 200)
        main.load_case_store()
        self.assertEqual(self.client.get('/api/cases').json()['total'], 0)
        self.assertEqual(self.client.get(f'/api/cases/{case_id}').status_code, 404)
        self.assertEqual(self.client.delete(f'/api/cases/{case_id}').status_code, 404)

    def test_delete_case_preserves_slide_results_and_allows_reassociation(self):
        slide = self._slide()
        info = self._patch_info()
        task = self._batch()
        main._execute_batch_stain_task(task['task_id'])
        main.evaluation_store['evaluation'] = {'task_id': task['task_id'], 'patch_id': 'patch'}
        first, second = [self.client.post('/api/cases', json={'patient_name': name}).json()['case_id']
                         for name in ('待删除病例', '保留病例')]
        self.client.post(f'/api/cases/{first}/slides', json={'file_id': 'slide'})
        expected = copy.deepcopy((main.patch_store, main.batch_task_store, main.evaluation_store))
        result_path = Path(task['results']['patch']['mock_default']['stained_image_path'])
        self.assertEqual(self.client.delete(f'/api/cases/{first}').status_code, 200)
        self.assertEqual((main.patch_store, main.batch_task_store, main.evaluation_store), expected)
        self.assertTrue(Path(info['image_path']).is_file())
        self.assertTrue(result_path.is_file())
        self.assertIs(main.slide_cache['slide'], slide)
        slide.close.assert_not_called()
        main.load_case_store()
        self.assertEqual(set(main.case_store), {second})
        response = self.client.post(f'/api/cases/{second}/slides', json={'file_id': 'slide'})
        self.assertEqual(response.status_code, 200)

    def test_delete_case_disk_failure_keeps_case_in_memory_and_on_disk(self):
        case_id = self.client.post('/api/cases', json={'patient_name': '保留病例'}).json()['case_id']
        before = Path(main.CASE_STORE_PATH).read_bytes()
        with patch.object(main, '_write_json_atomic', side_effect=OSError('disk full')):
            response = self.client.delete(f'/api/cases/{case_id}')
        self.assertEqual(response.status_code, 500)
        self.assertIn(case_id, main.case_store)
        self.assertEqual(Path(main.CASE_STORE_PATH).read_bytes(), before)

    def test_patch_comparisons_sort_by_coordinates_and_paginate_matching_pairs(self):
        from urllib.parse import parse_qs, urlparse
        for pid, x, y in [('lower', 0, 100), ('right', 80, 0), ('left', 0, 0)]:
            self._patch_info(pid, x=x, y=y)
        task = self._batch(['lower', 'right', 'left'])
        main._execute_batch_stain_task(task['task_id'])
        url = f"/api/stain/tasks/{task['task_id']}/patch-comparisons"
        response = self.client.get(url, params={'model_id': 'mock_default', 'page_size': 2})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['total'], 3)
        self.assertEqual([row['patch_id'] for row in data['patches']], ['left', 'right'])
        for row in data['patches']:
            self.assertEqual(row['status'], 'done')
            params = parse_qs(urlparse(row['stained_url']).query)
            self.assertEqual(params['patch_id'], [row['patch_id']])
            self.assertEqual(params['task_id'], [task['task_id']])
            self.assertEqual(self.client.get(row['original_url']).status_code, 200)
            self.assertEqual(self.client.get(row['stained_url']).status_code, 200)
        data = self.client.get(url, params={'model_id': 'mock_default', 'page': 2, 'page_size': 2}).json()
        self.assertEqual([(row['patch_id'], row['index']) for row in data['patches']], [('lower', 3)])
        data = self.client.get(url, params={'model_id': 'mock_default', 'query': ' RIGHT '}).json()
        self.assertEqual([row['patch_id'] for row in data['patches']], ['right'])

    def test_patch_comparisons_keep_failed_missing_and_deleted_original_rows(self):
        for pid in ['success', 'failed', 'missing_result', 'missing_original']:
            self._patch_info(pid)
        task = self._batch(['success', 'failed', 'missing_result', 'missing_original'])
        main._execute_batch_stain_task(task['task_id'])
        task['results']['failed']['mock_default'] = {'status': 'failed', 'error': '模型推理失败'}
        Path(task['results']['missing_result']['mock_default']['stained_image_path']).unlink()
        Path(main.patch_store['missing_original']['image_path']).unlink()
        url = f"/api/stain/tasks/{task['task_id']}/patch-comparisons"
        data = self.client.get(url, params={'model_id': 'mock_default'}).json()
        rows = {row['patch_id']: row for row in data['patches']}
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows['success']['status'], 'done')
        self.assertEqual(rows['failed']['error'], '模型推理失败')
        self.assertIsNone(rows['failed']['stained_url'])
        self.assertEqual(rows['missing_result']['status'], 'missing')
        self.assertIsNone(rows['missing_original']['original_url'])
        self.assertIsNotNone(rows['missing_original']['stained_url'])

    def test_patch_comparisons_never_borrow_results_from_another_model_or_task(self):
        self._patch_info()
        task = self._batch()
        main._execute_batch_stain_task(task['task_id'])
        task['model_ids'].append('second_model')
        task['results']['patch']['second_model'] = {'status': 'failed', 'error': '第二模型失败'}
        main.batch_task_store['other_task'] = {**task, 'task_id': 'other_task', 'results': {}}
        url = f"/api/stain/tasks/{task['task_id']}/patch-comparisons"
        row = self.client.get(url, params={'model_id': 'second_model'}).json()['patches'][0]
        self.assertEqual(row['error'], '第二模型失败')
        self.assertIsNone(row['stained_url'])
        other = self.client.get('/api/stain/tasks/other_task/patch-comparisons', params={'model_id': 'mock_default'}).json()
        self.assertEqual(other['patches'][0]['status'], 'missing')
        self.assertIsNone(other['patches'][0]['stained_url'])
        self.assertEqual(self.client.get(url, params={'model_id': 'outside_model'}).status_code, 404)
        self.assertEqual(self.client.get('/api/stain/tasks/absent/patch-comparisons', params={'model_id': 'mock_default'}).status_code, 404)
        for params in [{'page': 0}, {'page_size': 49}, {'page_size': 0}]:
            self.assertEqual(self.client.get(url, params={'model_id': 'mock_default', **params}).status_code, 422)

    def test_patch_detail_keeps_missing_model_rows_and_matches_gallery_status(self):
        self._patch_info()
        task = self._batch()
        main._execute_batch_stain_task(task['task_id'])
        Path(task['results']['patch']['mock_default']['stained_image_path']).unlink()
        task['model_ids'].append('missing_model')
        url = f"/api/stain/tasks/{task['task_id']}"
        response = self.client.get(f'{url}/patch/patch')
        self.assertEqual(response.status_code, 200)
        rows = {r['model_id']: r for r in response.json()['results']}
        self.assertEqual(set(rows), {'mock_default', 'missing_model'})
        for mid, row in rows.items():
            gallery = self.client.get(f'{url}/patch-comparisons', params={'model_id': mid}).json()['patches'][0]
            self.assertEqual(row['status'], 'missing')
            self.assertEqual(row['status'], gallery['status'])
            self.assertEqual(row['error'], gallery['error'])
            self.assertIsNone(row['stained_image_url'])
        self.assertEqual(self.client.get(f'{url}/patch/unrelated').status_code, 404)

    def test_patch_detail_distinguishes_unprocessed_from_missing_results(self):
        self._patch_info()
        task = self._batch()
        url = f"/api/stain/tasks/{task['task_id']}/patch/patch"
        for task_status, expected in [('running', 'pending'), ('failed', 'missing')]:
            task['status'] = task_status
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['results'][0]['status'], expected)

    def test_retry_includes_deleted_and_unrecorded_results_but_keeps_success(self):
        for pid in ['ok', 'deleted', 'unrecorded']:
            self._patch_info(pid)
        task = self._batch(['ok', 'deleted', 'unrecorded'])
        main._execute_batch_stain_task(task['task_id'])
        Path(task['results']['deleted']['mock_default']['stained_image_path']).unlink()
        del task['results']['unrecorded']
        with patch.object(main.threading, 'Thread') as thread:
            response = self.client.post(f"/api/stain/tasks/{task['task_id']}/retry")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['retried'], 2)
        self.assertEqual(thread.call_args.kwargs['args'][1], [('deleted', 'mock_default'), ('unrecorded', 'mock_default')])
        self.assertEqual(task['results']['ok']['mock_default']['status'], 'done')

    def test_evaluation_disk_failure_preserves_previous_saved_best(self):
        self._patch_info()
        task = self._batch()
        main._execute_batch_stain_task(task['task_id'])
        payload = dict(task_id=task['task_id'], patch_id='patch', model_id='mock_default',
                       is_best=True, diagnosis='原批注')
        self.assertEqual(self.client.post('/api/stain/evaluation', json=payload).status_code, 200)
        before = copy.deepcopy(main.evaluation_store)
        disk_before = Path(main.EVAL_STORE_PATH).read_bytes()
        with patch.object(main, '_write_json_atomic', side_effect=OSError('disk full')):
            response = self.client.post('/api/stain/evaluation', json={**payload, 'diagnosis': '未保存批注'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(main.evaluation_store, before)
        self.assertEqual(Path(main.EVAL_STORE_PATH).read_bytes(), disk_before)

    def test_evaluation_rejects_a_done_record_whose_image_has_disappeared(self):
        self._patch_info()
        task = self._batch()
        main._execute_batch_stain_task(task['task_id'])
        Path(task['results']['patch']['mock_default']['stained_image_path']).unlink()
        response = self.client.post('/api/stain/evaluation', json=dict(
            task_id=task['task_id'], patch_id='patch', model_id='mock_default', diagnosis='不可评价'))
        self.assertEqual(response.status_code, 400)
        self.assertFalse(main.evaluation_store)

    def test_case_update_preserves_identity_slides_and_unspecified_patient_fields(self):
        self._slide()
        case = self.client.post("/api/cases", json={
            "patient_name": "演示病例", "case_number": "DEMO-001", "age": 40,
        }).json()
        case_id = case["case_id"]
        self.assertEqual(self.client.post(f"/api/cases/{case_id}/slides", json={
            "file_id": "slide",
        }).status_code, 200)
        response = self.client.put(f"/api/cases/{case_id}", json={
            "patient_name": "修订病例", "age": 41,
            "case_id": "wrong", "slides": [], "created_at": 0,
        })
        self.assertEqual(response.status_code, 200)
        updated = response.json()
        self.assertEqual(updated["case_id"], case_id)
        self.assertEqual(updated["slides"], ["slide"])
        self.assertEqual(updated["created_at"], case["created_at"])
        self.assertEqual(updated["case_number"], "DEMO-001")
        self.assertEqual((updated["patient_name"], updated["age"]), ("修订病例", 41))
        self.assertEqual(json.loads(Path(main.CASE_STORE_PATH).read_text())[case_id], updated)

    def test_one_slide_cannot_be_silently_associated_with_two_cases(self):
        self._slide()
        cases = [self.client.post("/api/cases", json={"patient_name": name}).json()["case_id"]
                 for name in ("病例甲", "病例乙")]
        for case_id, expected_status in ((cases[0], 200), (cases[0], 200), (cases[1], 409)):
            response = self.client.post(f"/api/cases/{case_id}/slides", json={"file_id": "slide"})
            self.assertEqual(response.status_code, expected_status)
        self.assertEqual(main.case_store[cases[0]]["slides"], ["slide"])
        self.assertEqual(main.case_store[cases[1]]["slides"], [])

    def test_deleting_slide_or_patch_is_blocked_while_any_slide_work_is_active(self):
        slide = self._slide()
        info = self._patch_info()
        for kind in ("crop", "single", "batch"):
            for status in ("pending", "running"):
                with self.subTest(kind=kind, status=status):
                    main.crop_jobs.clear()
                    main.task_queue.clear()
                    main.batch_task_store.clear()
                    if kind == "crop":
                        main.crop_jobs["crop"] = {"file_id": "slide", "status": status}
                    elif kind == "single":
                        main.task_queue["single"] = {"file_id": "slide", "status": status}
                    else:
                        self._batch(status=status)
                    for url in ("/api/patches/patch", "/api/slide/slide"):
                        self.assertEqual(self.client.delete(url).status_code, 409)
                    self.assertTrue(Path(info["image_path"]).is_file())
                    self.assertIn("patch", main.patch_store)
                    self.assertIn("slide", main.slide_cache)
                    slide.close.assert_not_called()

    def test_delete_completed_patch_cleans_results_evaluations_and_cached_assembly(self):
        self._patch_info("first")
        second = self._patch_info("second")
        task = self._batch(["first", "second"])
        main._execute_batch_stain_task(task["task_id"])
        deleted_result = Path(task["results"]["first"]["mock_default"]["stained_image_path"])
        kept_result = Path(task["results"]["second"]["mock_default"]["stained_image_path"])
        main.evaluation_store.update({
            "removed": {"task_id": task["task_id"], "patch_id": "first"},
            "kept": {"task_id": task["task_id"], "patch_id": "second"},
        })
        cache_key = (task["task_id"], "mock_default")
        main.assembled_overview_cache[cache_key] = Image.new("RGB", (5, 5))
        main._stained_img_cache[cache_key + ("first",)] = Image.new("RGB", (5, 5))
        self.assertEqual(self.client.delete("/api/patches/first").status_code, 200)
        self.assertEqual(task["patch_ids"], ["second"])
        self.assertEqual((task["total"], task["done_count"], task["failed_count"], task["progress"]),
                         (1, 1, 0, 100))
        self.assertNotIn("first", task["results"])
        self.assertNotIn(cache_key, main.assembled_overview_cache)
        self.assertNotIn(cache_key + ("first",), main._stained_img_cache)
        self.assertFalse(deleted_result.exists())
        self.assertTrue(kept_result.is_file())
        self.assertTrue(Path(second["image_path"]).is_file())
        self.assertEqual(set(main.evaluation_store), {"kept"})
        saved = json.loads((self.root / "stained" / task["task_id"] / "task.json").read_text())
        self.assertEqual((saved["patch_ids"], saved["total"]), (["second"], 1))
        self.assertEqual(set(json.loads(Path(main.EVAL_STORE_PATH).read_text())), {"kept"})
        self.assertEqual(self.client.delete("/api/patches/second").status_code, 200)
        self.assertNotIn(task["task_id"], main.batch_task_store)
        self.assertFalse((self.root / "stained" / task["task_id"]).exists())
        self.assertFalse(main.evaluation_store)

    def test_reload_closes_old_slide_handles_and_clears_stale_tiles_before_loading(self):
        slide = self._slide()
        main.pyramid_cache["slide"] = str(self.root / "old.svs")
        main.overview_cache["slide"] = Image.new("RGB", (10, 7))
        main.get_cached_tile("slide", 0, 0, 1, 20, 10)
        self.assertEqual(main.get_cached_tile.cache_info().currsize, 1)

        def load_again():
            slide.close.assert_called_once()
            self.assertFalse(main.slide_cache)
            self.assertFalse(main.pyramid_cache)
            self.assertFalse(main.overview_cache)
            self.assertEqual(main.get_cached_tile.cache_info().currsize, 0)
            main.slide_cache["new"] = MagicMock()

        with patch.object(main, "load_existing_files", side_effect=load_again):
            response = self.client.post("/api/reload")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["loaded"], 1)

    def test_delete_completed_slide_removes_related_files_tasks_and_case_link_only(self):
        slide = self._slide()
        self._patch_info()
        batch = self._batch()
        main._execute_batch_stain_task(batch["task_id"])
        source = self.root / "slide_source.svs"
        source.write_bytes(b"synthetic source")
        unrelated = self.root / "other_source.svs"
        unrelated.write_bytes(b"unrelated source")
        single_result = self.root / "single.png"
        Image.new("RGB", (2, 2)).save(single_result)
        main.pyramid_cache["slide"] = str(source)
        main.task_queue["single"] = {"file_id": "slide", "status": "completed"}
        main.task_results["single"] = str(single_result)
        main.case_store["case"] = {"slides": ["slide", "other"], "created_at": 1}
        main.evaluation_store["evaluation"] = {"task_id": batch["task_id"], "patch_id": "patch"}
        main.overview_cache["slide"] = Image.new("RGB", (10, 7))
        response = self.client.delete("/api/slide/slide")
        self.assertEqual(response.status_code, 200)
        slide.close.assert_called_once()
        for store in (main.slide_cache, main.pyramid_cache, main.overview_cache,
                      main.patch_store, main.batch_task_store, main.task_queue,
                      main.task_results, main.evaluation_store):
            self.assertFalse(store)
        self.assertEqual(main.case_store["case"]["slides"], ["other"])
        self.assertEqual(json.loads(Path(main.CASE_STORE_PATH).read_text())["case"]["slides"], ["other"])
        self.assertFalse(source.exists())
        self.assertFalse(single_result.exists())
        self.assertFalse((self.root / "slide").exists())
        self.assertFalse((self.root / "stained" / batch["task_id"]).exists())
        self.assertTrue(unrelated.exists())

    def test_uploading_more_than_ten_slides_keeps_earlier_slides_registered(self):
        created = []
        slides = []
        for _ in range(12):
            slide = MagicMock()
            slide.dimensions = (120, 80)
            slide.level_count = 1
            slides.append(slide)
        with patch.object(main.openslide, "OpenSlide", side_effect=slides):
            for number in range(12):
                response = self.client.post("/api/upload", files={
                    "file": (f"sample-{number}.svs", b"synthetic slide", "application/octet-stream"),
                })
                self.assertEqual(response.status_code, 200, response.text)
                created.append(response.json()["file_id"])
        response = self.client.get("/api/slides")
        self.assertEqual(response.status_code, 200)
        self.assertEqual({value["file_id"] for value in response.json()["slides"]}, set(created))
        self.assertEqual(set(main.pyramid_cache), set(created))
        for slide in slides:
            slide.close.assert_not_called()

    def test_download_uses_registered_slide_and_prefers_original_to_converted_pyramid(self):
        original = self.root / "slide_demo.svs"
        original.write_bytes(b"original svs content")
        main.pyramid_cache["slide"] = str(original)
        response = self.client.get("/api/slides/slide/download")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, original.read_bytes())
        self.assertIn("demo.svs", response.headers["content-disposition"])
        pyramid = self.root / "slide_pyramid.tif"
        pyramid.write_bytes(b"converted pyramid content")
        main.pyramid_cache["slide"] = str(pyramid)
        response = self.client.get("/api/slides/slide/download")
        self.assertEqual(response.content, original.read_bytes())
        original.unlink()
        self.assertEqual(self.client.get("/api/slides/slide/download").content, pyramid.read_bytes())
        self.assertEqual(self.client.get("/api/slides/absent/download").status_code, 404)

    def test_original_low_zoom_overview_preserves_position_aspect_and_white_margins(self):
        slide = self._slide((4000, 2000))
        overview = Image.new("RGB", (400, 200), (210, 30, 40))
        overview.paste(Image.new("RGB", (200, 200), (30, 40, 210)), (200, 0))
        main.overview_cache["slide"] = overview
        response = self.client.get("/api/slide-block", params={
            "file_id": "slide", "view_x": -1000, "view_y": -1000,
            "zoom": 0.05, "window_w": 300, "window_h": 200,
        })
        self.assertEqual(response.status_code, 200)
        with Image.open(io.BytesIO(response.content)) as result:
            self.assertEqual(result.size, (300, 200))
            for point in ((25, 100), (275, 100), (100, 25), (100, 175)):
                np.testing.assert_allclose(result.getpixel(point), (255, 255, 255), atol=3)
            np.testing.assert_allclose(result.getpixel((100, 100)), (210, 30, 40), atol=3)
            np.testing.assert_allclose(result.getpixel((200, 100)), (30, 40, 210), atol=3)
        slide.read_region.assert_not_called()

    def test_roi_endpoints_intersect_off_slide_rectangle_without_shifting_it(self):
        self._slide((100, 70))
        payload = dict(roi_x=-20, roi_y=-10, roi_w=50, roi_h=35, output_w=60, output_h=50)
        for url, body in (("/api/roi/crop", {"file_id": "slide", **payload}),
                          ("/api/slides/slide/crop-roi", payload)):
            with self.subTest(url=url):
                response = self.client.post(url, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                info = list(main.patch_store.values())[-1]
                self.assertEqual({key: info[key] for key in ("x", "y", "w", "h")},
                                 dict(x=0, y=0, w=30, h=25))

    def test_fully_outside_roi_is_rejected_before_crop_or_task_creation(self):
        slide = self._slide()
        roi = dict(roi_x=-100, roi_y=0, roi_w=10, roi_h=10)
        requests = (
            ("/api/roi/crop", {"file_id": "slide", **roi}),
            ("/api/slides/slide/crop-roi", roi),
            ("/api/slides/slide/crop-grid", {"region": {"x": -100, "y": 0, "w": 10, "h": 10}}),
            ("/api/stain/task", {"file_id": "slide", "model_id": "mock_default",
                                  "roi_coords": {"x": -100, "y": 0, "w": 10, "h": 10}}),
        )
        for url, payload in requests:
            with self.subTest(url=url):
                response = self.client.post(url, json=payload)
                self.assertEqual(response.status_code, 400, response.text)
        self.assertFalse(main.patch_store)
        self.assertFalse(main.crop_jobs)
        self.assertFalse(main.task_queue)
        slide.read_region.assert_not_called()

    def test_full_patch_endpoint_returns_original_resolution_not_thumbnail(self):
        info = self._patch_info(image=Image.new("RGB", (640, 360), "red"))
        thumb = self.root / "thumb.jpg"
        Image.new("RGB", (64, 36), "blue").save(thumb)
        info["thumb_path"] = str(thumb)
        response = self.client.get("/api/patches/patch/image")
        self.assertEqual(response.status_code, 200)
        with Image.open(io.BytesIO(response.content)) as image:
            self.assertEqual(image.size, (640, 360))
        self.assertEqual(self.client.get("/api/patches/absent/image").status_code, 404)

    def test_evaluation_rejects_missing_results_and_keeps_one_best_per_evaluator(self):
        self._patch_info()
        task = self._batch()
        payload = {"task_id": task["task_id"], "patch_id": "patch",
                   "model_id": "mock_default", "is_best": True, "evaluator": "演示医生"}
        self.assertEqual(self.client.post("/api/stain/evaluation", json=payload).status_code, 400)
        self.assertFalse(main.evaluation_store)
        main._execute_batch_stain_task(task["task_id"])
        first = self.client.post("/api/stain/evaluation", json=payload)
        second = self.client.post("/api/stain/evaluation", json={**payload, "diagnosis": "修订批注"})
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertFalse(main.evaluation_store[first.json()["evaluation_id"]]["is_best"])
        self.assertTrue(main.evaluation_store[second.json()["evaluation_id"]]["is_best"])
        self.assertEqual(json.loads(Path(main.EVAL_STORE_PATH).read_text()), main.evaluation_store)


if __name__ == "__main__":
    unittest.main()
