"""Local 0-credit neural depth estimation (Depth Anything V2 Small ONNX) in an isolated `uv` venv.

Runs completely offline after initial model download (~99 MB ONNX weights), without adding heavy
ML dependencies to the main MCP Python environment.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from hi3d_studio_mcp.protocol import ToolError

DEFAULT_DEPTH_VENV = Path.home() / ".local" / "share" / "hi3d-studio-mcp" / "depth-venv"
DEFAULT_HF_REPO = "onnx-community/depth-anything-v2-small"
DEFAULT_ONNX_FILE = "onnx/model.onnx"

_WORKER_SCRIPT = r'''
import json
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image
from huggingface_hub import hf_hub_download

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32).reshape(1, 3, 1, 1)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32).reshape(1, 3, 1, 1)


def get_model_path(repo_id: str, filename: str) -> str:
    return hf_hub_download(repo_id=repo_id, filename=filename)


def run_depth(image_path: str, out_png: str, repo_id: str, filename: str) -> dict:
    model_path = get_model_path(repo_id, filename)
    avail = ort.get_available_providers()
    providers = [p for p in ("CoreMLExecutionProvider", "CPUExecutionProvider") if p in avail] or ["CPUExecutionProvider"]
    try:
        sess = ort.InferenceSession(model_path, providers=providers)
    except Exception:
        sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])

    active_provider = sess.get_providers()[0]
    with Image.open(image_path) as src_im:
        orig_w, orig_h = src_im.size
        rgb = src_im.convert("RGB").resize((518, 518), Image.Resampling.BICUBIC)
        arr = np.asarray(rgb, dtype=np.float32) / 255.0

    # NCHW normalized
    x = np.transpose(arr, (2, 0, 1))[None, :, :, :]
    x = (x - IMAGENET_MEAN) / IMAGENET_STD

    inp_name = sess.get_inputs()[0].name
    out = sess.run(None, {inp_name: x})[0]
    depth = np.squeeze(out).astype(np.float32)
    d_min, d_max = float(depth.min()), float(depth.max())
    norm = (depth - d_min) / max(d_max - d_min, 1e-6)
    norm_u8 = np.clip(norm * 255.0, 0, 255).astype(np.uint8)

    out_im = Image.fromarray(norm_u8, mode="L").resize((orig_w, orig_h), Image.Resampling.BICUBIC)
    Path(out_png).parent.mkdir(parents=True, exist_ok=True)
    out_im.save(out_png, format="PNG")
    return {
        "depth_map": str(Path(out_png).resolve()),
        "size": [orig_w, orig_h],
        "provider": active_provider,
        "model": f"{repo_id}/{filename}",
    }


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "warmup":
        mp = get_model_path(sys.argv[2], sys.argv[3])
        avail = ort.get_available_providers()
        print(json.dumps({"ok": True, "model_path": mp, "providers": avail}))
    elif mode == "infer":
        res = run_depth(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
        print(json.dumps({"ok": True, **res}))
    else:
        raise SystemExit(f"unknown mode {mode}")
'''


def _find_uv() -> str:
    for cand in (
        shutil.which("uv") or "",
        str(Path.home() / ".local/bin/uv"),
        "/opt/homebrew/bin/uv",
    ):
        if cand and Path(cand).is_file():
            return cand
    raise ToolError("`uv` not found; required to manage the isolated Depth Anything V2 environment.")


def _find_depth_python() -> str | None:
    """Pick an installed Python (3.13/3.12/current/3.14) with prebuilt onnxruntime wheel support."""
    candidates = [
        shutil.which("python3.13") or "",
        shutil.which("python3.12") or "",
        sys.executable or "",
        "/opt/homebrew/bin/python3.14",
        "/Applications/Blender.app/Contents/Resources/5.3/python/bin/python3.13",
        shutil.which("python3.14") or "",
    ]
    for cand in candidates:
        if cand and Path(cand).is_file():
            return cand
    return None


class NeuralDepthEngine:
    """Manages an isolated `uv` virtualenv running Depth Anything V2 Small ONNX locally."""

    def __init__(
        self,
        *,
        venv_dir: Path | None = None,
        repo_id: str = DEFAULT_HF_REPO,
        onnx_file: str = DEFAULT_ONNX_FILE,
    ) -> None:
        raw = os.environ.get("HI3D_DEPTH_VENV")
        self.venv_dir = Path(raw).expanduser().resolve() if raw else (venv_dir or DEFAULT_DEPTH_VENV)
        self.repo_id = repo_id
        self.onnx_file = onnx_file

    @property
    def python_bin(self) -> Path:
        if sys.platform == "win32":
            return self.venv_dir / "Scripts" / "python.exe"
        return self.venv_dir / "bin" / "python"

    def status(self) -> dict[str, Any]:
        py = self.python_bin
        if not py.is_file():
            return {
                "ready": False,
                "venv": str(self.venv_dir),
                "model": f"{self.repo_id}/{self.onnx_file}",
                "hint": "Call `depth_setup` once (or `image_to_relief(depth_mode='neural')`) to install the isolated Depth Anything V2 ONNX env.",
            }
        proc = subprocess.run(
            [str(py), "-c", "import onnxruntime, huggingface_hub, numpy, PIL; print(onnxruntime.__version__)"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        ok = proc.returncode == 0
        return {
            "ready": ok,
            "venv": str(self.venv_dir),
            "python": str(py),
            "onnxruntime": proc.stdout.strip() if ok else None,
            "model": f"{self.repo_id}/{self.onnx_file}",
        }

    def setup(self, *, download_model: bool = True, timeout_s: int = 300) -> dict[str, Any]:
        uv = _find_uv()
        self.venv_dir.parent.mkdir(parents=True, exist_ok=True)
        if not self.python_bin.is_file():
            py_spec = _find_depth_python()
            venv_cmd = (
                [uv, "venv", "--python", py_spec, str(self.venv_dir)]
                if py_spec
                else [uv, "venv", "--python-downloads", "automatic", "--python", "3.12", str(self.venv_dir)]
            )
            proc = subprocess.run(
                venv_cmd,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if proc.returncode != 0:
                raise ToolError(f"Failed to create depth venv: {proc.stderr.strip()[:500]}")

        inst = subprocess.run(
            [
                uv,
                "pip",
                "install",
                "--python",
                str(self.python_bin),
                "onnxruntime",
                "huggingface_hub",
                "numpy",
                "pillow",
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if inst.returncode != 0:
            raise ToolError(f"Failed to install Depth Anything V2 dependencies: {inst.stderr.strip()[:500]}")

        model_info: dict[str, Any] = {}
        if download_model:
            warm = subprocess.run(
                [str(self.python_bin), "-c", _WORKER_SCRIPT, "warmup", self.repo_id, self.onnx_file],
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            if warm.returncode != 0:
                raise ToolError(f"Failed to download Depth Anything V2 ONNX weights: {warm.stderr.strip()[:500]}")
            model_info = json.loads(warm.stdout.strip().splitlines()[-1])

        return {
            "ready": True,
            "venv": str(self.venv_dir),
            "model": f"{self.repo_id}/{self.onnx_file}",
            **model_info,
        }

    def estimate_depth(
        self,
        image_path: str | Path,
        out_png_path: str | Path,
        *,
        auto_setup: bool = True,
        timeout_s: int = 180,
    ) -> dict[str, Any]:
        st = self.status()
        if not st["ready"]:
            if not auto_setup:
                raise ToolError("Neural depth environment is not installed. Run `depth_setup` first.")
            self.setup(download_model=True, timeout_s=300)

        proc = subprocess.run(
            [
                str(self.python_bin),
                "-c",
                _WORKER_SCRIPT,
                "infer",
                str(Path(image_path).resolve()),
                str(Path(out_png_path).resolve()),
                self.repo_id,
                self.onnx_file,
            ],
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if proc.returncode != 0:
            raise ToolError(f"Depth Anything V2 inference failed: {proc.stderr.strip()[:600]}")
        lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
        if not lines:
            raise ToolError("Depth Anything V2 worker returned empty output.")
        return json.loads(lines[-1])
