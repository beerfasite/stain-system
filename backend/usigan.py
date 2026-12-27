"""Local, inference-only adapter for the bundled USIGAN H&E → CK checkpoint."""

import importlib.util
import os
from pathlib import Path
import threading

import numpy as np
from PIL import Image


MODEL_ID = "usigan_he2ck"
DEFAULT_CHECKPOINT = (
    Path(__file__).resolve().parents[1]
    / "USIGAN-main/checkpoints/he2ck_40ep_single/latest_net_G.pth"
)


class USIGANUnavailable(RuntimeError):
    """Configuration, dependency or checkpoint prevents real inference."""


class USIGANService:
    """Cache one generator and serialize loading/inference across API workers.

    Training uses RGB, bicubic resizing to 512×512, and [-1, 1] normalization.
    Inference omits random augmentation, then restores the caller's dimensions
    so ROI coordinates and the existing patch assembly remain valid.
    """

    input_size = 512

    def __init__(self, checkpoint_path=None, device=None):
        self.checkpoint_path = Path(
            checkpoint_path or os.environ.get("USIGAN_CHECKPOINT") or DEFAULT_CHECKPOINT
        ).expanduser().resolve()
        self.requested_device = device or os.environ.get("USIGAN_DEVICE", "auto")
        self.device = None
        self._model = None
        self._torch = None
        self._lock = threading.RLock()
        self.last_error = None

    def ensure_loaded(self):
        with self._lock:
            if self._model is not None:
                return
            try:
                if not self.checkpoint_path.is_file():
                    raise USIGANUnavailable(f"USIGAN 权重不存在：{self.checkpoint_path}")
                if importlib.util.find_spec("torch") is None:
                    raise USIGANUnavailable(
                        "缺少 PyTorch，请在后端 Python 环境执行 pip install -r requirements-usigan.txt"
                    )
                import torch
                from backend.usigan_network import build_generator

                requested = self.requested_device
                if requested == "auto":
                    requested = "cuda" if torch.cuda.is_available() else (
                        "mps" if torch.backends.mps.is_available() else "cpu"
                    )
                if requested not in ("cpu", "cuda", "mps"):
                    raise USIGANUnavailable("USIGAN_DEVICE 必须是 auto、cpu、cuda 或 mps")
                if requested == "cuda" and not torch.cuda.is_available():
                    raise USIGANUnavailable("当前 PyTorch 环境无法使用 CUDA，请改用 USIGAN_DEVICE=cpu")
                if requested == "mps" and not torch.backends.mps.is_available():
                    raise USIGANUnavailable("当前 PyTorch 环境无法使用 MPS，请改用 USIGAN_DEVICE=cpu")

                # Never deserialize arbitrary Python objects from a checkpoint.
                state = torch.load(self.checkpoint_path, map_location="cpu", weights_only=True)
                if not isinstance(state, dict) or not state:
                    raise USIGANUnavailable("USIGAN 权重必须是生成器 state_dict")
                if all(key.startswith("module.") for key in state):
                    state = {key[7:]: value for key, value in state.items()}
                model = build_generator()
                model.load_state_dict(state, strict=True)
                model.requires_grad_(False)
                model.eval()
                model.to(requested)
                self._torch = torch
                self.device = requested
                self._model = model
                self.last_error = None
            except Exception as exc:
                self.last_error = f"USIGAN 加载失败：{exc}"
                raise USIGANUnavailable(self.last_error) from exc

    def describe(self):
        """Return actual load readiness, including actionable configuration errors."""
        try:
            self.ensure_loaded()
        except USIGANUnavailable:
            pass
        return {
            "status": "在线" if self._model is not None else "离线",
            "loaded": self._model is not None,
            "device": self.device,
            "availability_error": self.last_error,
        }

    def predict(self, image):
        with self._lock:
            self.ensure_loaded()
            original_size = image.size
            rgb = image.convert("RGB").resize(
                (self.input_size, self.input_size), Image.Resampling.BICUBIC
            )
            pixels = np.asarray(rgb, dtype=np.float32) / 127.5 - 1.0
            tensor = self._torch.from_numpy(pixels.transpose(2, 0, 1).copy())
            tensor = tensor.unsqueeze(0).to(self.device)
            try:
                with self._torch.inference_mode():
                    output = self._model(tensor)
                    if output.shape != tensor.shape or not self._torch.isfinite(output).all():
                        raise RuntimeError("生成器输出的尺寸或数值无效")
                    pixels = output[0].clamp(-1, 1).cpu().permute(1, 2, 0).numpy()
                result = Image.fromarray(((pixels + 1.0) * 127.5).astype(np.uint8))
                if result.size != original_size:
                    result = result.resize(original_size, Image.Resampling.BICUBIC)
                return result
            except Exception as exc:
                raise USIGANUnavailable(f"USIGAN 推理失败（{self.device}）：{exc}") from exc


usigan_service = USIGANService()
