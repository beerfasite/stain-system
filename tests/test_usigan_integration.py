"""USIGAN service and API regression tests.

Run: python -m unittest discover -s tests -v
Include the bundled checkpoint: USIGAN_RUN_REAL_MODEL=1 python -m unittest discover -s tests -v
"""

import copy
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from backend import main
from backend.usigan import MODEL_ID, USIGANService, USIGANUnavailable


class USIGANAPITests(unittest.TestCase):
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
        self._patch("save_batch_task", MagicMock())
        self._patch("prewarm_assembled_overviews", MagicMock())
        self.service = MagicMock(spec=USIGANService)
        self.service.predict.side_effect = lambda img: Image.new("RGB", img.size, (12, 150, 232))
        self.service.describe.return_value = {
            "status": "在线", "loaded": True, "device": "cpu", "availability_error": None,
        }
        self._patch("usigan_service", self.service)
        # Any accidental mock-stain fallback should fail rather than look successful.
        self._patch("apply_mock_stain", MagicMock(side_effect=AssertionError("unexpected mock stain")))
        self.source = Image.new("RGB", (73, 39), (200, 50, 100))
        roi_dir = self.root / "rois"
        roi_dir.mkdir()
        self.patch_path = roi_dir / "roi.png"
        self.source.save(self.patch_path)
        main.patch_store["patch"] = {"image_path": str(self.patch_path)}
        self.slide = MagicMock()
        self.slide.dimensions = (96, 64)
        self.slide.level_downsamples = [1.0]
        self.slide.get_best_level_for_downsample.return_value = 0
        self.slide.read_region.return_value = self.source
        main.slide_cache["slide"] = self.slide
        self._patch("get_cached_tile", MagicMock(return_value=self.source))
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def _patch(self, name, value):
        context = patch.object(main, name, value)
        context.start()
        self.addCleanup(context.stop)

    def _assert_result(self, image, size):
        self.assertEqual(image.size, size)
        self.assertEqual(image.mode, "RGB")
        np.testing.assert_allclose(np.asarray(image)[0, 0], (12, 150, 232), atol=3)

    def _block_params(self, **changes):
        params = dict(file_id="slide", model_id=MODEL_ID, stain_direction="CK",
                      view_x=0, view_y=0, zoom=1, window_w=61, window_h=37)
        params.update(changes)
        return params

    def _new_single_task(self):
        # Calling the endpoint function directly avoids starting a real background thread.
        with patch.object(main.threading, "Thread"):
            response = main.create_stain_task(main.StainTaskRequest(
                file_id="slide", model_id=MODEL_ID, output_size=[61, 37],
            ))
        return response["task_id"]

    def _new_batch_task(self):
        with patch.object(main.threading, "Thread"):
            response = main.create_batch_stain_task(main.BatchStainTaskRequest(
                patch_ids=["patch"], model_ids=[MODEL_ID], stain_direction="CK",
            ))
        return response["task_id"]

    def test_registry_exposes_ck_checkpoint_and_removes_placeholder(self):
        response = self.client.get("/api/models")
        self.assertEqual(response.status_code, 200)
        models = {model["id"]: model for model in response.json()["models"]}
        self.assertNotIn("real_model_placeholder", models)
        self.assertEqual(models[MODEL_ID]["supported_stains"], ["CK"])
        self.assertFalse(models[MODEL_ID]["is_mock"])
        self.assertTrue(models[MODEL_ID]["loaded"])

    def test_realtime_block_runs_generator_and_preserves_requested_size(self):
        response = self.client.get("/api/stain/block", params=self._block_params())
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
        with Image.open(io.BytesIO(response.content)) as result:
            self._assert_result(result, (61, 37))
        self.service.predict.assert_called_once()

    def test_roi_runs_generator_and_keeps_rectangular_coordinates(self):
        response = self.client.get("/api/patch/stain", params={
            "file_id": "slide", "roi_id": "roi", "model_id": MODEL_ID, "stain_direction": "CK",
        })
        self.assertEqual(response.status_code, 200)
        with Image.open(io.BytesIO(response.content)) as result:
            self._assert_result(result, self.source.size)
        self.service.predict.assert_called_once()

    def test_single_task_defaults_to_ck_and_saves_generator_result(self):
        task_id = self._new_single_task()
        self.assertEqual(main.task_queue[task_id]["stain_direction"], "CK")
        main._execute_stain_task(task_id)
        self.assertEqual(main.task_queue[task_id]["status"], "completed")
        with Image.open(main.task_results[task_id]) as result:
            self._assert_result(result, (61, 37))
        self.service.predict.assert_called_once()

    def test_batch_task_saves_generator_result(self):
        task_id = self._new_batch_task()
        main._execute_batch_stain_task(task_id)
        task = main.batch_task_store[task_id]
        self.assertEqual((task["done_count"], task["failed_count"]), (1, 0))
        result = task["results"]["patch"][MODEL_ID]
        self.assertEqual(result["status"], "done")
        with Image.open(result["stained_image_path"]) as image:
            self._assert_result(image, self.source.size)
        self.service.predict.assert_called_once()

    def test_failed_batch_can_retry_through_the_real_generator(self):
        task_id = self._new_batch_task()
        self.service.predict.side_effect = USIGANUnavailable("inference unavailable")
        main._execute_batch_stain_task(task_id)
        task = main.batch_task_store[task_id]
        self.assertEqual((task["done_count"], task["failed_count"]), (0, 1))
        self.assertIn("inference unavailable", task["results"]["patch"][MODEL_ID]["error"])
        self.assertFalse(list((self.root / "stained" / task_id).glob("*.jpg")))
        self.service.predict.side_effect = lambda img: Image.new("RGB", img.size, (12, 150, 232))
        main._execute_retry(task_id, [("patch", MODEL_ID)])
        self.assertEqual((task["done_count"], task["failed_count"]), (1, 0))
        with Image.open(task["results"]["patch"][MODEL_ID]["stained_image_path"]) as result:
            self._assert_result(result, self.source.size)
        self.assertEqual(self.service.predict.call_count, 2)

    def test_invalid_model_or_stain_never_reaches_inference(self):
        for overrides, status in (
            ({"model_id": "missing"}, 404),
            ({"stain_direction": "HE"}, 400),
            ({"model_id": "mock_default"}, 400),
        ):
            with self.subTest(overrides=overrides):
                response = self.client.get("/api/stain/block", params=self._block_params(**overrides))
                self.assertEqual(response.status_code, status)
        self.service.predict.assert_not_called()

    def test_unavailable_weights_return_503_and_do_not_enqueue_tasks(self):
        self.service.ensure_loaded.side_effect = USIGANUnavailable("checkpoint missing")
        requests = (
            ("get", "/api/stain/block", {"params": self._block_params()}),
            ("get", "/api/patch/stain", {"params": {
                "file_id": "slide", "roi_id": "roi", "model_id": MODEL_ID, "stain_direction": "CK",
            }}),
            ("post", "/api/stain/task", {"json": {"file_id": "slide", "model_id": MODEL_ID}}),
            ("post", "/api/stain/batch-task", {"json": {
                "patch_ids": ["patch"], "model_ids": [MODEL_ID], "stain_direction": "CK",
            }}),
        )
        for method, path, kwargs in requests:
            with self.subTest(path=path):
                response = getattr(self.client, method)(path, **kwargs)
                self.assertEqual(response.status_code, 503)
                self.assertIn("checkpoint missing", response.json()["detail"])
        self.assertFalse(main.task_queue)
        self.assertFalse(main.batch_task_store)
        self.service.predict.assert_not_called()

    def test_incompatible_stains_are_rejected_before_tasks_are_created(self):
        for path, payload in (
            ("/api/stain/task", {"file_id": "slide", "model_id": MODEL_ID, "stain_direction": "HE"}),
            ("/api/stain/batch-task", {
                "patch_ids": ["patch"], "model_ids": [MODEL_ID], "stain_direction": "HE",
            }),
            ("/api/stain/batch-task", {
                "patch_ids": ["patch"], "model_ids": [MODEL_ID, "mock_default"], "stain_direction": "CK",
            }),
        ):
            with self.subTest(path=path, payload=payload):
                response = self.client.post(path, json=payload)
                self.assertEqual(response.status_code, 400)
        self.assertFalse(main.task_queue)
        self.assertFalse(main.batch_task_store)
        self.service.predict.assert_not_called()

    def test_inference_failure_is_503_instead_of_original_image(self):
        self.service.predict.side_effect = USIGANUnavailable("generator failed")
        response = self.client.get("/api/stain/block", params=self._block_params())
        self.assertEqual(response.status_code, 503)
        self.assertIn("generator failed", response.json()["detail"])

    def test_failed_single_task_has_no_success_image(self):
        task_id = self._new_single_task()
        self.service.predict.side_effect = USIGANUnavailable("generator failed")
        main._execute_stain_task(task_id)
        self.assertEqual(main.task_queue[task_id]["status"], "failed")
        self.assertIn("generator failed", main.task_queue[task_id]["error"])
        self.assertNotIn(task_id, main.task_results)

    def test_mock_engine_remains_available_without_loading_usigan(self):
        main.apply_mock_stain.side_effect = None
        main.apply_mock_stain.return_value = self.source
        result = main.apply_stain(self.source, "mock_default", "HE", {})
        self.assertIs(result, self.source)
        main.apply_mock_stain.assert_called_once_with(self.source, "HE", {})
        self.service.ensure_loaded.assert_not_called()
        self.service.predict.assert_not_called()


class USIGANConfigurationTests(unittest.TestCase):
    def test_missing_checkpoint_is_actionable(self):
        with tempfile.TemporaryDirectory() as directory:
            service = USIGANService(Path(directory) / "missing.pth", device="cpu")
            with self.assertRaisesRegex(USIGANUnavailable, "权重不存在"):
                service.ensure_loaded()
            self.assertFalse(service.describe()["loaded"])

    def test_missing_torch_reports_install_instruction(self):
        with tempfile.NamedTemporaryFile(suffix=".pth") as checkpoint:
            service = USIGANService(checkpoint.name, device="cpu")
            with patch("backend.usigan.importlib.util.find_spec", return_value=None):
                with self.assertRaisesRegex(USIGANUnavailable, "requirements-usigan.txt"):
                    service.ensure_loaded()


@unittest.skipUnless(importlib.util.find_spec("torch"), "PyTorch is not installed")
class USIGANInferenceTests(unittest.TestCase):
    def test_preprocessing_normalization_inference_mode_and_original_size(self):
        import torch

        captured = {}

        def generator(tensor):
            captured["shape"] = tuple(tensor.shape)
            captured["pixel"] = tensor[0, :, 0, 0].tolist()
            captured["grad_enabled"] = torch.is_grad_enabled()
            return -tensor

        service = USIGANService(device="cpu")
        service._model, service._torch, service.device = generator, torch, "cpu"
        result = service.predict(Image.new("RGBA", (91, 47), (255, 128, 0, 128)))
        self.assertEqual(captured["shape"], (1, 3, 512, 512))
        np.testing.assert_allclose(captured["pixel"], (1.0, 128 / 127.5 - 1, -1.0), atol=1e-6)
        self.assertFalse(captured["grad_enabled"])
        self.assertEqual(result.size, (91, 47))
        self.assertEqual(result.mode, "RGB")
        np.testing.assert_allclose(np.asarray(result)[0, 0], (0, 127, 255), atol=1)

    def test_invalid_generator_outputs_fail_explicitly(self):
        import torch

        for output in (torch.zeros((1, 3, 5, 5)), torch.full((1, 3, 512, 512), float("nan"))):
            with self.subTest(shape=tuple(output.shape)):
                service = USIGANService(device="cpu")
                service._torch, service.device = torch, "cpu"
                service._model = lambda tensor: output
                with self.assertRaisesRegex(USIGANUnavailable, "输出的尺寸或数值无效"):
                    service.predict(Image.new("RGB", (64, 32)))

    def test_checkpoint_loads_once_strictly_and_strips_dataparallel_prefix(self):
        import torch

        with tempfile.NamedTemporaryFile(suffix=".pth") as checkpoint:
            state = {"module.weight": torch.zeros(1)}
            generator = MagicMock()
            with patch("torch.load", return_value=state) as load, patch(
                "backend.usigan_network.build_generator", return_value=generator
            ):
                service = USIGANService(checkpoint.name, device="cpu")
                service.ensure_loaded()
                service.ensure_loaded()
            load.assert_called_once_with(Path(checkpoint.name).resolve(), map_location="cpu", weights_only=True)
            generator.load_state_dict.assert_called_once_with({"weight": state["module.weight"]}, strict=True)
            generator.requires_grad_.assert_called_once_with(False)
            generator.eval.assert_called_once()
            generator.to.assert_called_once_with("cpu")

    @unittest.skipUnless(os.environ.get("USIGAN_RUN_REAL_MODEL") == "1", "opt-in real checkpoint smoke test")
    def test_bundled_checkpoint_produces_finite_nonidentity_rgb_image(self):
        service = USIGANService(device="cpu")
        reference = Path(__file__).resolve().parents[1] / "USIGAN-main" / "checkpoints" / "he2ck_40ep_single" / "web" / "images" / "epoch040_real_A.png"
        with Image.open(reference) as image:
            source = image.convert("RGB").resize((137, 89))
        result = service.predict(source)
        self.assertEqual(result.size, source.size)
        self.assertEqual(result.mode, "RGB")
        self.assertGreater(float(np.asarray(result).std()), 1.0)
        self.assertGreater(float(np.abs(np.asarray(result, dtype=float) - np.asarray(source, dtype=float)).mean()), 1.0)


if __name__ == "__main__":
    unittest.main()
