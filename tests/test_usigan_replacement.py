"""Opt-in checks against the user's bundled source and weights, not mock inference.

USIGAN_RUN_REAL_MODEL=1 python -m unittest discover -s tests -v
All generated images and task records are confined to a temporary directory.
"""

from contextlib import ExitStack
import importlib.util
import io
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from backend import main
from backend.usigan import DEFAULT_CHECKPOINT, MODEL_ID, USIGANService


@unittest.skipUnless(os.environ.get("USIGAN_RUN_REAL_MODEL") == "1"
                     and importlib.util.find_spec("torch"), "opt-in real bundled model checks")
class BundledUSIGANTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.service = USIGANService(DEFAULT_CHECKPOINT, device="cpu")
        cls.service.ensure_loaded()
        cls.source_path = DEFAULT_CHECKPOINT.parent / "web/images/epoch040_real_A.png"

    def test_bundled_network_and_adapter_have_identical_outputs(self):
        import torch

        options = {}
        for line in (DEFAULT_CHECKPOINT.parent / "train_opt.txt").read_text().splitlines():
            if ":" in line:
                key, value = line.strip().split(":", 1)
                options[key] = value.split("[default:")[0].strip()
        expected = dict(netG="resnet_6blocks", ngf="64", normG="instance",
                        weight_norm="spectral", input_nc="3", output_nc="3",
                        no_antialias="False", no_antialias_up="False", no_dropout="True",
                        load_size="512", crop_size="512", direction="AtoB")
        self.assertEqual({key: options.get(key) for key in expected}, expected)
        source = DEFAULT_CHECKPOINT.parents[2] / "models/networks.py"
        spec = importlib.util.spec_from_file_location("bundled_usigan_networks", source)
        networks = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(networks)
        original = networks.ResnetGenerator(
            3, 3, 64, norm_layer=networks.get_norm_layer("instance"),
            use_dropout=False, n_blocks=6, no_antialias=False, no_antialias_up=False,
            opt=SimpleNamespace(weight_norm="spectral"),
        )
        original.load_state_dict(torch.load(DEFAULT_CHECKPOINT, map_location="cpu",
                                             weights_only=True), strict=True)
        original.requires_grad_(False)
        original.eval()
        generator = torch.Generator().manual_seed(7)
        value = torch.randn(1, 3, 512, 512, generator=generator).clamp(-1, 1)
        with torch.inference_mode():
            expected_output = original(value)
            actual_output = self.service._model(value)
        self.assertTrue(torch.isfinite(actual_output).all())
        torch.testing.assert_close(actual_output, expected_output, rtol=0, atol=0)

    def test_default_device_runs_a_real_image(self):
        # This exercises MPS/CUDA when auto selects one on the current machine.
        service = USIGANService(DEFAULT_CHECKPOINT, device="auto")
        with Image.open(self.source_path) as image:
            source = image.convert("RGB").resize((137, 89))
        result = service.predict(source)
        self.assertEqual(result.size, source.size)
        self.assertEqual(result.mode, "RGB")
        self.assertGreater(float(np.asarray(result).std()), 1)
        self.assertGreater(float(np.abs(np.asarray(result, dtype=float)
                                        - np.asarray(source, dtype=float)).mean()), 1)

    def test_real_crop_batch_pairing_assembly_and_disk_recovery(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            for name in ("slide_cache", "pyramid_cache", "patch_store", "crop_jobs",
                         "batch_task_store", "assembled_overview_cache", "assembled_images",
                         "_stained_img_cache", "overview_cache", "case_store", "evaluation_store",
                         "task_queue", "task_results"):
                stack.enter_context(patch.object(main, name, {}))
            stack.enter_context(patch.object(main, "UPLOAD_DIR", directory))
            stack.enter_context(patch.object(main, "CASE_STORE_PATH", str(Path(directory) / "cases.json")))
            stack.enter_context(patch.object(main, "EVAL_STORE_PATH", str(Path(directory) / "evaluations.json")))
            stack.enter_context(patch.object(main, "usigan_service", self.service))
            stack.enter_context(patch.object(main, "prewarm_assembled_overviews"))
            stack.enter_context(patch.object(main, "apply_mock_stain",
                                            side_effect=AssertionError("mock fallback")))
            with Image.open(self.source_path) as image:
                source = image.convert("RGB").resize((96, 48))
            slide = MagicMock()
            slide.dimensions = source.size
            slide.read_region.side_effect = lambda pos, level, size: source.crop(
                (pos[0], pos[1], pos[0] + size[0], pos[1] + size[1]))
            main.slide_cache["slide"] = slide
            main.crop_jobs["grid"] = {"status": "running"}
            main._run_grid_crop("slide", main.CropGridRequest(
                output_size=64, overlap=0, skip_background=False, save_format="png"), "grid")
            self.assertEqual(main.crop_jobs["grid"]["total_patches"], 2)
            with TestClient(main.app) as client:
                with patch.object(main.threading, "Thread"):
                    response = client.post("/api/stain/batch-task", json={
                        "patch_ids": list(main.patch_store), "model_ids": [MODEL_ID],
                        "stain_direction": "CK",
                    })
                self.assertEqual(response.status_code, 200, response.text)
                task_id = response.json()["task_id"]
                main._execute_batch_stain_task(task_id)
                task = main.batch_task_store[task_id]
                self.assertEqual((task["status"], task["done_count"], task["failed_count"]),
                                 ("completed", 2, 0))
                # Reconstruct from the saved records as a restarted backend would.
                main.patch_store.clear()
                main.batch_task_store.clear()
                main.load_patch_meta()
                main.load_batch_tasks()
                paired = client.get(f"/api/stain/tasks/{task_id}/patch-comparisons",
                                    params={"model_id": MODEL_ID})
                self.assertEqual(paired.status_code, 200, paired.text)
                rows = paired.json()["patches"]
                self.assertEqual(len(rows), 2)
                for row in rows:
                    self.assertEqual(row["status"], "done")
                    result_response = client.get(row["stained_url"])
                    self.assertEqual(result_response.status_code, 200)
                    info = main.patch_store[row["patch_id"]]
                    with Image.open(io.BytesIO(result_response.content)) as result:
                        self.assertEqual(result.size, (info["w"], info["h"]))
                    self.assertEqual(client.get(row["original_url"]).status_code, 200)
                assembled = main.build_assembled_overview(task_id, MODEL_ID)
                self.assertEqual(assembled.size, source.size)
                # Check that the two genuine outputs were pasted at their saved coordinates.
                for pid, models in main.batch_task_store[task_id]["results"].items():
                    info = main.patch_store[pid]
                    with Image.open(models[MODEL_ID]["stained_image_path"]) as result:
                        footprint = assembled.crop((info["x"], info["y"],
                                                    info["x"] + info["w"], info["y"] + info["h"]))
                        np.testing.assert_array_equal(np.asarray(result), np.asarray(footprint))
