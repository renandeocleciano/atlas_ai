"""Workaround for MLX neural-accelerator (NAX) kernels failing to compile on some macOS builds.

Observed on Apple M5 / macOS 26.0 (25A8353) with mlx 0.32.5: quantized matmul selects
``affine_qmm_t_nax_*`` kernels and the OS Metal compiler rejects them ("unsupported
deferred-static-alloca-size"). Forcing the previous GPU family (``MLX_METAL_GPU_ARCH=applegpu_g16s``)
selects the non-NAX kernels, which work, at the cost of the NAX speed-up.

The override is applied only when needed: a tiny quantized matmul is probed in a subprocess (so
MLX is not initialised in this process with the wrong settings), and only if it fails is the
variable set. A user-provided ``MLX_METAL_GPU_ARCH`` is always respected.
"""

from __future__ import annotations

import os
import subprocess
import sys
from functools import lru_cache

FALLBACK_ARCH = "applegpu_g16s"
# Kernel choice depends on matrix shape (e.g. split-K for long K), so the probe covers the shapes
# of small transformer layers: single-token decode (M=1), prompt prefill (M=64/300), and
# hidden/MLP widths of a ~0.5B model, in float16 and bfloat16.
_PROBE = """
import mlx.core as mx
for dtype in (mx.float16, mx.bfloat16):
    for k, n in ((896, 896), (896, 4864), (4864, 896)):
        w = mx.random.normal((n, k)).astype(dtype)
        q, s, b = mx.quantize(w, group_size=64, bits=4)
        for m in (1, 64, 300):
            x = mx.random.normal((m, k)).astype(dtype)
            mx.eval(mx.quantized_matmul(x, q, s, b, transpose=True, group_size=64, bits=4))
        mx.eval(mx.random.normal((64, k)).astype(dtype) @ w.T)
"""


def _probe(env: dict[str, str]) -> bool:
    result = subprocess.run(  # noqa: S603 - fixed interpreter and inline probe
        [sys.executable, "-c", _PROBE], env=env, capture_output=True, timeout=120, check=False
    )
    return result.returncode == 0


@lru_cache(maxsize=1)
def mlx_environment() -> dict[str, str]:
    """Environment variables to apply before MLX initialises (empty when none are needed)."""
    if "MLX_METAL_GPU_ARCH" in os.environ:
        return {}
    if _probe(dict(os.environ)):
        return {}
    override = {"MLX_METAL_GPU_ARCH": FALLBACK_ARCH}
    if _probe({**os.environ, **override}):
        return override
    return {}  # Neither works; let the real error surface.


def apply_mlx_environment() -> dict[str, str]:
    env = mlx_environment()
    os.environ.update(env)
    return env
