"""Windows AOT loader for the three-dimensional FP32 reductions used by Deformetrica."""
import ctypes as C
from functools import lru_cache
import hashlib
import json
from pathlib import Path

import torch

NATIVE = Path(__file__).resolve().parents[2] / "_native"
MANIFEST = json.loads((NATIVE / "kernels.json").read_text(encoding="utf-8"))


def signature(formula, aliases):
    encoded = json.dumps([formula, aliases], separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


@lru_cache(maxsize=1)
def _cpu_library():
    # PyTorch loads its bundled Intel OpenMP runtime before native kernels execute.
    return C.CDLL(str(NATIVE / "lv_keops_cpu.dll"))


@lru_cache(maxsize=None)
def _cpu_function(key):
    function = getattr(_cpu_library(), "lv_" + key)
    function.argtypes = [C.c_int, C.c_int, C.c_void_p, C.POINTER(C.c_void_p), C.c_int]
    function.restype = None
    return function


@lru_cache(maxsize=1)
def _driver():
    # Load the display driver's 64-bit DLL from the system directory only.
    lib = C.WinDLL("nvcuda.dll", winmode=0x800)
    for name, types in {
        "cuModuleLoadData": [C.POINTER(C.c_void_p), C.c_void_p],
        "cuModuleGetFunction": [C.POINTER(C.c_void_p), C.c_void_p, C.c_char_p],
        "cuLaunchKernel": [C.c_void_p] + [C.c_uint] * 7 + [C.c_void_p, C.POINTER(C.c_void_p), C.c_void_p],
        "cuGetErrorName": [C.c_int, C.POINTER(C.c_char_p)],
    }.items():
        func = getattr(lib, name)
        func.argtypes = types
        func.restype = C.c_int
    return lib


def _check(code, operation):
    if code:
        name = C.c_char_p()
        _driver().cuGetErrorName(code, C.byref(name))
        raise RuntimeError(f"KeOps {operation} failed: {(name.value or str(code).encode()).decode()} ({code})")


@lru_cache(maxsize=None)
def _gpu_module(index):
    # Modules belong to the active PyTorch device's primary context, until worker exit.
    with torch.cuda.device(index):
        torch.cuda.current_stream(index)
        image = (NATIVE / "lv_keops.ptx").read_bytes()
        module = C.c_void_p()
        _check(_driver().cuModuleLoadData(C.byref(module), image), "loading GPU module")
        return module


@lru_cache(maxsize=None)
def _gpu_function(index, key):
    function = C.c_void_p()
    _check(_driver().cuModuleGetFunction(C.byref(function), _gpu_module(index),
                                         ("lv_" + key).encode()), "locating GPU kernel")
    return function


class WindowsReduction:
    """Satisfies the Genred binder interface with prebuilt KeOps CPU and CUDA code."""

    def __init__(self, gpu, grid, device_memory, ranges, device_id, formula, aliases, nargs,
                 dtype, binding, flags):
        if (grid or ranges or binding != "torch" or dtype != "float32" or
                bool(gpu) != bool(device_memory)):
            raise ValueError("LV Motion KeOps requires unbatched 3D float32 inputs on the selected device.")
        if (flags.get("dtype_acc", "auto") not in ("auto", "float32") or flags.get("use_double_acc") or
                flags.get("sum_scheme", "auto") not in ("auto", "block_sum") or not flags.get("use_fast_math", True)):
            raise ValueError("Requested KeOps compile options differ from the packaged kernels.")
        self.key = signature(formula, aliases)
        try:
            metadata = MANIFEST["reductions"][self.key]
        except KeyError as exc:
            raise ValueError(f"Unsupported reduction in the LV Motion KeOps build: {formula}, {aliases}") from exc
        self.gpu = bool(gpu)
        self.device_id = device_id
        self.arguments = metadata["arguments"]
        self.dimout = metadata["dimension"]
        self.tagIJ = metadata["axis"]
        self.shared_width = metadata["shared_width"]

    def import_module(self):
        return self

    def genred_pytorch(self, device, ranges, nx, ny, nbatchdims, out, *args):
        if ranges or nbatchdims:
            raise ValueError("The packaged KeOps reductions require unbatched, dense index ranges.")
        if self.gpu and device.index != self.device_id:
            raise ValueError("KeOps worker's selected CUDA device differs from the input device.")
        if len(args) != len(self.arguments) or min(nx, ny) < 0 or max(nx, ny) > 2**31 - 1:
            raise ValueError("Unsupported KeOps array length.")
        for arg, (category, dim) in zip(args, self.arguments):
            expected = (nx, dim) if category == 0 else (ny, dim) if category == 1 else (dim,)
            if (arg.device != device or arg.dtype != torch.float32 or
                    tuple(arg.shape) != expected or not arg.is_contiguous()):
                raise ValueError(f"KeOps array shape, scalar type or device differs from the kernel: expected {expected}.")
        outer, inner = (ny, nx) if self.tagIJ else (nx, ny)
        if out is None:
            out = torch.empty((outer, self.dimout), device=device, dtype=torch.float32)
        elif (tuple(out.shape) != (outer, self.dimout) or not out.is_contiguous() or
              out.device != device or out.dtype != torch.float32):
            raise ValueError("Invalid KeOps output buffer.")
        if not outer:
            return out
        ptrs = [arg.data_ptr() for arg in args]
        if not self.gpu:
            _cpu_function(self.key)(outer, inner, out.data_ptr(), (C.c_void_p * len(args))(*ptrs), torch.get_num_threads())
            return out
        with torch.cuda.device(device):
            stream = torch.cuda.current_stream(device)
            pointers = torch.tensor(ptrs, dtype=torch.int64, device=device)
            n, m = C.c_int(outer), C.c_int(inner)
            result, inputs = C.c_void_p(out.data_ptr()), C.c_void_p(pointers.data_ptr())
            values = (C.c_void_p * 4)(*(C.addressof(v) for v in (n, m, result, inputs)))
            block = 128
            _check(_driver().cuLaunchKernel(
                _gpu_function(device.index, self.key), (outer + block - 1) // block, 1, 1,
                block, 1, 1, self.shared_width * block * 4, stream.cuda_stream, values, None),
                "launching GPU reduction")
            # Record usage of input buffers supplied on a different stream.
            for tensor in args:
                tensor.record_stream(stream)
            out.record_stream(stream)
        return out


keops_binder = {"nvrtc": WindowsReduction, "cpp": WindowsReduction}
