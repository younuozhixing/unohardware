#!/usr/bin/env python3
"""Run two neural networks at the same time: one on the GPU with tinygrad, one on the NPU.

    pip install -r examples/requirements.txt
    python examples/dual_infer.py                 # on any machine: validates the code path
    UNO_GPU_DEVICE=QCOM python examples/dual_infer.py     # on the UNO box

On the UNO box (Qualcomm QCS8550):
- GPU: tinygrad's QCOM backend drives the Adreno 740 through OpenCL.
- NPU: tinygrad has no backend for the Hexagon NPU, so that network goes through ONNX Runtime's QNN
  execution provider (libQnnHtp.so from Qualcomm's AI Engine Direct SDK). The Axelera accelerator card
  would take the same place with its own runtime.

On a machine without those, tinygrad uses its default device and ONNX Runtime falls back to the CPU, so
the example still checks what matters in the code: both engines run concurrently on the same frames
and both agree with a plain numpy reference.
"""
import os
import sys
import threading
import time

import numpy as np
import onnx
import onnxruntime as ort
from onnx import TensorProto, helper, numpy_helper
from tinygrad import Device, Tensor, TinyJit

from frame_ring import FrameRing

FRAMES, SHAPE = 60, (1, 3, 64, 64)


def weights(seed):
    r = np.random.default_rng(seed)
    f = np.float32
    return dict(w1=(r.standard_normal((8, 3, 3, 3)) * 0.2).astype(f), b1=(r.standard_normal(8) * 0.1).astype(f),
                w2=(r.standard_normal((16, 8, 3, 3)) * 0.1).astype(f), b2=(r.standard_normal(16) * 0.1).astype(f),
                w3=(r.standard_normal((10, 16)) * 0.3).astype(f), b3=(r.standard_normal(10) * 0.1).astype(f))


def conv_np(x, w, b, stride):
    """3x3 convolution with padding 1, in plain numpy: the reference both engines are checked against."""
    x = np.pad(x, ((0, 0), (0, 0), (1, 1), (1, 1)))
    n, _, hp, wp = x.shape
    ho, wo = (hp - 3) // stride + 1, (wp - 3) // stride + 1
    out = np.zeros((n, w.shape[0], ho, wo), np.float32)
    for i in range(3):
        for j in range(3):
            patch = x[:, :, i:i + stride * ho:stride, j:j + stride * wo:stride]
            out += np.einsum("nchw,oc->nohw", patch, w[:, :, i, j])
    return out + b.reshape(1, -1, 1, 1)


def reference(p, x):
    h = np.maximum(conv_np(x, p["w1"], p["b1"], 1), 0)
    h = np.maximum(conv_np(h, p["w2"], p["b2"], 2), 0)
    return h.mean(axis=(2, 3)) @ p["w3"].T + p["b3"]


class GpuEngine:
    """The network in tinygrad, compiled once with TinyJit."""

    def __init__(self, p, device):
        self.device = device
        self.p = {k: Tensor(v, device=device).realize() for k, v in p.items()}

        @TinyJit
        def forward(x):
            h = x.conv2d(self.p["w1"], self.p["b1"], padding=1).relu()
            h = h.conv2d(self.p["w2"], self.p["b2"], padding=1, stride=2).relu()
            return (h.mean(axis=(2, 3)) @ self.p["w3"].T + self.p["b3"]).realize()
        self.forward = forward

    def __call__(self, x):
        return self.forward(Tensor(x, device=self.device)).numpy()


def onnx_model(p):
    init = [numpy_helper.from_array(v, k) for k, v in p.items()]
    nodes = [helper.make_node("Conv", ["x", "w1", "b1"], ["c1"], pads=[1, 1, 1, 1]),
             helper.make_node("Relu", ["c1"], ["r1"]),
             helper.make_node("Conv", ["r1", "w2", "b2"], ["c2"], pads=[1, 1, 1, 1], strides=[2, 2]),
             helper.make_node("Relu", ["c2"], ["r2"]),
             helper.make_node("GlobalAveragePool", ["r2"], ["g"]),
             helper.make_node("Flatten", ["g"], ["f"]),
             helper.make_node("Gemm", ["f", "w3", "b3"], ["y"], transB=1)]
    graph = helper.make_graph(nodes, "uno_demo", [helper.make_tensor_value_info("x", TensorProto.FLOAT, list(SHAPE))],
                              [helper.make_tensor_value_info("y", TensorProto.FLOAT, [1, 10])], init)
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 13)])
    model.ir_version = 8
    onnx.checker.check_model(model)
    return model.SerializeToString()


class NpuEngine:
    """The network in ONNX Runtime: on the Hexagon NPU through QNN when that provider exists."""

    def __init__(self, p):
        have = ort.get_available_providers()
        providers = [("QNNExecutionProvider", {"backend_path": "libQnnHtp.so"})] if "QNNExecutionProvider" in have else []
        self.session = ort.InferenceSession(onnx_model(p), providers=providers + ["CPUExecutionProvider"])
        self.device = self.session.get_providers()[0]

    def __call__(self, x):
        return self.session.run(None, {"x": x})[0]


def run(engine, frames, out, spans, until=None):
    """One pass over the frames; with `until`, keep passing over them until that event is set."""
    while True:
        for i, x in enumerate(frames):
            t = time.perf_counter()
            out[i] = engine(x)
            spans.append((t, time.perf_counter()))
        if until is None or until.is_set():
            return


def main():
    gpu_p, npu_p = weights(1), weights(2)                       # two different networks, as in real use
    # the camera side writes every frame once into a shared ring; both networks read views of it
    ring = FrameRing(SHAPE, slots=FRAMES)
    for i in range(FRAMES):
        ring.slot()[:] = np.random.default_rng(100 + i).standard_normal(SHAPE)
        ring.publish()
    frames = [ring.view(i) for i in range(FRAMES)]
    zero_copy = all(np.shares_memory(f, ring.frames) for f in frames)
    gpu = GpuEngine(gpu_p, os.environ.get("UNO_GPU_DEVICE", Device.DEFAULT))
    npu = NpuEngine(npu_p)
    gpu(frames[0]), gpu(frames[0]), npu(frames[0])              # compile and warm up before timing

    t0 = time.perf_counter()
    serial = [None] * FRAMES, [None] * FRAMES
    run(gpu, frames, serial[0], [])
    run(npu, frames, serial[1], [])
    t_serial = time.perf_counter() - t0

    out_gpu, out_npu, span_gpu, span_npu = [None] * FRAMES, [None] * FRAMES, [], []
    done = threading.Event()                                    # the NPU keeps working for as long as the GPU does
    worker = threading.Thread(target=run, args=(npu, frames, out_npu, span_npu, done))
    t0 = time.perf_counter()
    worker.start()
    run(gpu, frames, out_gpu, span_gpu)                         # tinygrad stays on the main thread
    done.set()
    worker.join()
    t_both = time.perf_counter() - t0

    err_gpu = max(float(np.abs(out_gpu[i] - reference(gpu_p, frames[i])).max()) for i in range(FRAMES))
    err_npu = max(float(np.abs(out_npu[i] - reference(npu_p, frames[i])).max()) for i in range(FRAMES))
    overlap = max(0.0, min(span_gpu[-1][1], span_npu[-1][1]) - max(span_gpu[0][0], span_npu[0][0]))
    on_target = gpu.device == "QCOM" and npu.device == "QNNExecutionProvider"

    print(f"GPU network: tinygrad on {gpu.device:<24} {FRAMES / (span_gpu[-1][1] - span_gpu[0][0]):7.1f} frames/s  "
          f"max error {err_gpu:.2e}")
    print(f"NPU network: ONNX Runtime on {npu.device:<17} {len(span_npu) / (span_npu[-1][1] - span_npu[0][0]):7.1f} frames/s  "
          f"max error {err_npu:.2e}")
    print(f"one after the other {t_serial * 1e3:.0f} ms, together {t_both * 1e3:.0f} ms, "
          f"both busy for {overlap * 1e3:.0f} ms of that")
    if not on_target:
        print("note: not the UNO box: this run checks the code path, not the Adreno GPU or the Hexagon NPU")
    print(f"frames handed to both networks without a copy: {'yes' if zero_copy else 'NO'}")
    ok = zero_copy and err_gpu < 1e-3 and err_npu < 1e-3 and overlap > 0.5 * (span_gpu[-1][1] - span_gpu[0][0])
    del frames
    ring.close(unlink=True)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
