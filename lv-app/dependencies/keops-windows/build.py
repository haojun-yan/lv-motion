"""Build LV Motion's native Windows Genred distribution from verified upstream sources.

Run with the staged app Python. The work directory must be empty. No machine-wide
compiler, CUDA Toolkit, writable home directory, or GPU is needed to compile.
"""
import argparse
import base64
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

VERSION = "2.3+lvwin.1"
COMMIT = "e890b208a4b5fd8e4e69d6c4314ee6656797ed94"
ZIP_HASH = "5dccbd89cfd5117ab4bc178c1a9c2a0896959912cf2e46ae8c947c7abbd50778"
TOOL_HASH = "d955112db27ebbefec0b1fc77d4fcfe7b51ed767912e74e4e00b4a63e9d3ac97"
NATIVE_DIR = Path(__file__).resolve().parent


def replace_once(path, old, new):
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise RuntimeError(f"Unexpected upstream file {path.name}: {old}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def unpack(archive, target, expected):
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != expected:
            raise ValueError(f"Unverified build input {archive.name}")
    with zipfile.ZipFile(archive) as z:
        z.extractall(target)
    return next(target.iterdir())


def prepare_package(root, upstream):
    package = root / "pykeops"
    source = upstream / "pykeops" / "pykeops"
    (package / "_native").mkdir(parents=True, exist_ok=True)
    for name in ("common/__init__.py", "common/get_options.py", "common/parse_type.py",
                 "common/operations.py", "common/utils.py", "torch/generic/generic_red.py"):
        target = package / name
        target.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(source / name, target)
    (package / "__init__.py").write_text(
        f'__version__ = "{VERSION}"\nverbose = False\ndefault_device_id = 0\n', encoding="utf-8")
    (package / "config.py").write_text(
        'torch_found = True\n\ndef __getattr__(name):\n    if name == "gpu_available":\n'
        '        import torch\n        return torch.cuda.is_available()\n    raise AttributeError(name)\n', encoding="utf-8")
    (package / "torch" / "__init__.py").write_text("from .generic.generic_red import Genred\n", encoding="utf-8")
    (package / "torch" / "generic" / "__init__.py").touch()
    (package / "common" / "keops_io").mkdir(exist_ok=True)
    shutil.copyfile(NATIVE_DIR / "binder.py", package / "common" / "keops_io" / "__init__.py")
    replace_once(package / "common" / "get_options.py", "from pykeops.torch.utils import is_on_device",
                 "def is_on_device(tensor):\n                    return tensor.is_cuda")
    replace_once(package / "common" / "operations.py", "    tools = get_tools(binding)\n    # Post-processing",
                 '    if reduction_op == "Sum":\n        return out\n    tools = get_tools(binding)\n    # Post-processing')
    return package


def reduction_signatures():
    """Derive the exact forward and backward signatures from the pinned Deformetrica interface."""
    from pykeops.torch import Genred
    from pykeops.common.parse_type import get_type

    gaussian = "Exp(-G*SqDist(X,Y)) * P"
    ops = [
        (gaussian, ["G = Pm(1)", "X = Vi(3)", "Y = Vj(3)", "P = Vj(3)"], 3),
        (gaussian, ["G = Pm(1)", "X = Vi(3)", "Y = Vj(3)", "P = Vj(1)"], 1),
        ("Exp(-(WeightedSqDist(G, X, Y))) * Square((Nx|Ny)) * P",
         ["G = Pm(1)", "X = Vi(3)", "Y = Vj(3)", "Nx = Vi(3)", "Ny = Vj(3)", "P = Vj(1)"], 1),
        ("(Px|Py) * Exp(-G*SqDist(X,Y)) * (X-Y)",
         ["G = Pm(1)", "X = Vi(3)", "Y = Vj(3)", "Px = Vi(3)", "Py = Vj(3)"], 3),
    ]
    for text, inputs, dim in ops:
        op = Genred(text, inputs, reduction_op="Sum", axis=1)
        yield op.formula, op.aliases
        eta = f"Var({op.nargs},{dim},0)"
        res = f"Var({op.nargs+1},{dim},0)"
        for i, alias in enumerate(op.aliases):
            _, category, dimension, position = get_type(alias, position_in_list=i)
            var = f"Var({position},{dimension},{category})"
            yield f"Grad_WithSavedForward({op.formula},{var},{eta},{res})", op.aliases + [eta, res]


def generate(upstream, package, work):
    # KeOps' linker normally probes the host when imported. Generation uses the
    # same MapReduce constructors and kernels, while build and launch are explicit.
    (upstream / "keopscore/keopscore/windows_compilations/__init__.py").write_text("", encoding="utf-8")
    gpu_link = upstream / "keopscore/keopscore/binders/nvrtc/Gpu_link_compile.py"
    gpu_link.write_text("class Gpu_link_compile:\n    pass\n", encoding="utf-8")
    os.environ["KEOPS_CACHE_FOLDER"] = str(work / "generator-cache")
    os.environ.pop("CUDA_PATH", None)
    sys.path[:0] = [str(package.parent), str(upstream / "keopscore")]
    from keopscore.mapreduce.MapReduce import MapReduce
    from keopscore.mapreduce.cpu.CpuReduc import CpuReduc
    from keopscore.mapreduce.gpu.GpuReduc1D import GpuReduc1D
    from pykeops.common.parse_type import get_type

    cpp = ['#include <omp.h>']
    cu = []
    reductions = {}
    for formula, aliases in reduction_signatures():
        key = hashlib.sha256(json.dumps([formula, aliases], separators=(",", ":")).encode()).hexdigest()[:24]
        symbolic_aliases = []
        for i, alias in enumerate(aliases):
            name, cat, dim, pos = get_type(alias, i)
            symbolic_aliases.append((name + "=" if name else "") + f"Var({pos},{dim},{cat})")
        for gpu, cls in ((0, CpuReduc), (1, GpuReduc1D)):
            op = object.__new__(cls)
            MapReduce.__init__(op, formula, symbolic_aliases, len(aliases), "float", "float", "block_sum",
                               gpu, gpu, 0, 0, 1, 0 if gpu else -1)
            op.gencode_filename = "k_" + key
            op.get_code()
            if gpu:
                cu.append(op.code.replace("GpuConv1DOnDevice", "lv_" + key).replace("signed long int", "int"))
            else:
                cpp.append(op.code)
                cpp.append(f'extern "C" __declspec(dllexport) void lv_{key}(long n,long m,float* out,'
                           f'float** args,int threads) {{ omp_set_num_threads(threads); '
                           f'CpuConv_k_{key}<float>(n,m,out,args); }}')
        signature = [get_type(alias, i)[1:3] for i, alias in enumerate(aliases)]
        reductions[key] = dict(arguments=signature, dimension=op.red_formula.dim,
                               axis=op.red_formula.tagI, shared_width=op.varloader.dimy,
                               formula=formula, aliases=aliases)
    (work / "kernels.cpp").write_text("\n".join(cpp), encoding="utf-8")
    (work / "kernels.cu").write_text("\n".join(cu), encoding="utf-8")
    (package / "_native" / "kernels.json").write_text(json.dumps(
        dict(upstream=COMMIT, dtype="float32", reductions=reductions), indent=2), encoding="utf-8")


def build_cpu(toolchain, work, native):
    binary = toolchain / "bin"
    compile_cpp = binary / "x86_64-w64-mingw32-clang++.exe"
    def run(*args):
        subprocess.run([str(x) for x in args], cwd=work, check=True)
    run(compile_cpp, "-O3", "-std=c++17", "-fopenmp", "-c", "kernels.cpp", "-o", "kernels.o")
    undef = subprocess.check_output([str(binary / "llvm-nm.exe"), "-u", str(work / "kernels.o")], text=True)
    omp_symbols = [line.split()[-1] for line in undef.splitlines() if "__kmpc_" in line or "omp_set_" in line]
    (work / "omp.def").write_text("LIBRARY libiomp5md.dll\nEXPORTS\n" + "\n".join(omp_symbols), encoding="utf-8")
    run(binary / "x86_64-w64-mingw32-dlltool.exe", "-d", "omp.def", "-l", "omplink.a")
    run(compile_cpp, "-shared", "kernels.o", "omplink.a", "-static-libstdc++",
        "-Wl,--no-insert-timestamp", "-s", "-o", native / "lv_keops_cpu.dll")


def build_ptx(work, native):
    import torch
    torch_lib = Path(torch.__file__).parent / "lib"
    nvrtc = C.CDLL(str(torch_lib / "nvrtc64_120_0.dll"))
    program = C.c_void_p()
    def checked(status):
        if status:
            size = C.c_size_t()
            nvrtc.nvrtcGetProgramLogSize(program, C.byref(size))
            log = C.create_string_buffer(max(size.value, 1))
            nvrtc.nvrtcGetProgramLog(program, log)
            raise RuntimeError(f"NVRTC {status}: {log.value.decode(errors='replace')}")
    checked(nvrtc.nvrtcCreateProgram(C.byref(program), (work / "kernels.cu").read_bytes(),
                                     b"kernels.cu", 0, None, None))
    try:
        options = (C.c_char_p * 2)(b"--gpu-architecture=compute_75", b"--use_fast_math")
        checked(nvrtc.nvrtcCompileProgram(program, len(options), options))
        size = C.c_size_t()
        checked(nvrtc.nvrtcGetPTXSize(program, C.byref(size)))
        buffer = C.create_string_buffer(size.value)
        checked(nvrtc.nvrtcGetPTX(program, buffer))
        (native / "lv_keops.ptx").write_bytes(buffer.value)
    finally:
        nvrtc.nvrtcDestroyProgram(C.byref(program))


def wheel(package, upstream, dest):
    dist = f"pykeops-{VERSION}.dist-info"
    meta = package.parent / dist
    meta.mkdir(exist_ok=True)
    shutil.copyfile(upstream / "licence.txt", meta / "LICENSE")
    (meta / "WHEEL").write_text("Wheel-Version: 1.0\nGenerator: lv-motion-keops\n"
                               "Root-Is-Purelib: false\nTag: py3-none-win_amd64\n", encoding="utf-8")
    (meta / "METADATA").write_text(f"Metadata-Version: 2.1\nName: pykeops\nVersion: {VERSION}\n"
                                  "Summary: LV Motion native Windows build of KeOps Genred\n"
                                  "License: MIT\nRequires-Dist: torch\nRequires-Dist: numpy\n", encoding="utf-8")
    output = dest / f"pykeops-{VERSION}-py3-none-win_amd64.whl"
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        def write_entry(name, data):
            info = zipfile.ZipInfo(name, (2024, 1, 1, 0, 0, 0))
            info.create_system = 0
            z.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        entries = []
        for path in sorted(p for p in package.parent.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
            name = path.relative_to(package.parent).as_posix()
            data = path.read_bytes()
            hashed = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            write_entry(name, data)
            entries.append(f"{name},sha256={hashed},{len(data)}")
        write_entry(dist + "/RECORD", "\n".join(entries + [dist + "/RECORD,,"]) + "\n")
    print(output, hashlib.sha256(output.read_bytes()).hexdigest())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--upstream-zip", required=True, type=Path)
    ap.add_argument("--toolchain-zip", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()
    work = Path("\\\\?\\" + str(args.work.resolve()))
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise ValueError("Use an empty build directory.")
    upstream = unpack(args.upstream_zip, work / "source", ZIP_HASH)
    toolchain = unpack(args.toolchain_zip, work / "llvm", TOOL_HASH)
    package = prepare_package(work / "wheel", upstream)
    generate(upstream, package, work)
    native = package / "_native"
    build_cpu(toolchain, work, native)
    build_ptx(work, native)
    args.output.mkdir(parents=True, exist_ok=True)
    wheel(package, upstream, args.output.resolve())


if __name__ == "__main__":
    main()
