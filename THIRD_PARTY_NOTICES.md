# Third-party notices

The [repository license](LICENSE) covers LV Motion’s original work. The sample data have a separate notice in [the example directory](examples/synthetic-lv-mesh-data/). Dependencies keep their own copyright and license terms.

This source checkout obtains third-party packages during setup. The [Conda lock](lv-app/dependencies/conda-win-64.lock), [Python requirements](lv-app/dependencies/requirements-win-64.lock), [download manifest](lv-app/dependencies/downloads-win-64.json), and [frontend lock](lv-app/frontend/pnpm-lock.yaml) record the installation inputs. The packages carry notices for their bundled and transitive components.

## Locally built dependencies

### Deformetrica

The setup script downloads [Deformetrica 4.3.0](https://pypi.org/project/deformetrica/4.3.0/#files), applies the [Windows compatibility patch](lv-app/dependencies/vendor/windows_compatibility.patch), and builds `4.3.0+windows.3`. The patch changes the Windows build and runtime integration, including registration output and kernel selection.

Copyright © 2013–2018 Institut National de Recherche en Informatique et en Automatique (INRIA) and the University of Utah. The [INRIA Non-Commercial License](lv-app/dependencies/vendor/Deformetrica-LICENSE.txt) governs Deformetrica and its derivative work, including this patch. It limits use and requires the same terms when distributing the software or derivatives. Its publication-credit clause requires an appropriate software citation for studies using its results. See [Bône et al. (2018)](https://doi.org/10.1007/978-3-030-04747-4_1).

Before public release, verify the provenance of the upstream material in the patch and the right to distribute the modified files under the applicable INRIA terms.

### KeOps

The local `2.3+lvwin.1` wheel uses commit `e890b208a4b5fd8e4e69d6c4314ee6656797ed94` from the [KeOps Windows compatibility branch](https://github.com/getkeops/keops/pull/421). LV Motion adds a Windows-specific binder and build recipe for the kernel operations it uses. The build produces a CPU DLL and CUDA PTX using LLVM-MinGW 20250305 and NVRTC from the locked PyTorch wheel. The KeOps code is MIT-licensed. The [KeOps build license directory](lv-app/dependencies/keops-windows/licenses/) contains the KeOps MIT text and the LLVM-MinGW and MinGW-w64 notices. OpenMP and CUDA components supplied by PyTorch retain the notices shipped in that wheel.

## Upstream packages

| Component | Locked version and license notes |
| --- | --- |
| [CPython](https://docs.python.org/3.11/license.html) | 3.11.16 from conda-forge. Python Software Foundation license and bundled notices. |
| [IPC Toolkit](https://pypi.org/project/ipctk/1.6.1/) and [Tight-Inclusion](https://github.com/Continuous-Collision-Detection/Tight-Inclusion) | IPC Toolkit 1.6.1 distributes its MIT-licensed contact primitives and builds against Tight-Inclusion 1.0.6, also MIT. The Windows wheel contains an MSVC runtime component under Microsoft terms. |
| [Optuna](https://github.com/optuna/optuna/blob/master/LICENSE) | 5.1.0, MIT. The upstream package also supplies third-party notices. |
| [PyTorch](https://github.com/pytorch/pytorch/blob/main/LICENSE) and [torchvision](https://github.com/pytorch/vision/blob/main/LICENSE) | 2.11.0+cu128 and 0.26.0+cu128, BSD-3-Clause for the projects. The Windows CUDA wheels contain additional components covered by their own notices, including [NVIDIA CUDA 12.8](https://docs.nvidia.com/cuda/archive/12.8.0/eula/index.html) and [cuDNN](https://docs.nvidia.com/cudnn/reference/eula/). |
| [NumPy](https://github.com/numpy/numpy/blob/main/LICENSE.txt), [SciPy](https://github.com/scipy/scipy/blob/main/LICENSE.txt), and [VTK](https://github.com/Kitware/VTK/blob/master/Copyright.txt) | 2.4.6, 1.17.1, and 9.7.0. BSD-licensed project code with additional notices for bundled libraries. |
| [PySide6](https://doc.qt.io/qtforpython-6/licenses.html) and [Qt WebEngine](https://doc.qt.io/qt-6.11/qtwebengine-licensing.html) | PySide6, Shiboken6, and Qt 6.11.3. Qt terms vary by module. Qt WebEngine includes Chromium and its third-party notices. See [Qt’s module license list](https://doc.qt.io/qt-6.11/licensing.html). |
| [FFmpeg and FFprobe](https://www.ffmpeg.org/legal.html) | 8.1.2, conda-forge build `gpl_ha77653d_912`. The executable reports GPL-3.0-or-later and includes x264 and x265 support. LV Motion invokes FFmpeg as a separate process and uses `libx264` for MP4. See the [conda-forge build recipe](https://github.com/conda-forge/ffmpeg-feedstock) and [FFmpeg 8.1.2 source](https://github.com/FFmpeg/FFmpeg/tree/n8.1.2). |
| [React and React DOM](https://github.com/facebook/react/blob/main/LICENSE), [Three.js](https://github.com/mrdoob/three.js/blob/dev/LICENSE), [KaTeX](https://github.com/KaTeX/KaTeX/blob/main/LICENSE), and [Lucide](https://github.com/lucide-icons/lucide/blob/main/LICENSE) | React and React DOM 19.1.0, Three.js 0.179.1, and KaTeX 0.16.45 use MIT. Lucide React 0.468.0 uses ISC and retains original icon notices where applicable. The bundled KaTeX font metadata identifies the [SIL Open Font License 1.1](https://openfontlicense.org/open-font-license-official-text/). |
| [TypeScript](https://github.com/microsoft/TypeScript/blob/main/LICENSE.txt), [Vite](https://github.com/vitejs/vite/blob/main/LICENSE), [Node.js](https://github.com/nodejs/node/blob/main/LICENSE), and [pnpm](https://github.com/pnpm/pnpm/blob/main/LICENSE) | TypeScript 5.8.3, Apache-2.0. Vite 6.4.3, Node.js 24.22.3, and pnpm 11.25.0, MIT for project code. Node.js and the other tools also ship third-party notices. |

Windows runtime components obtained through conda-forge or Python wheels retain their applicable [Microsoft redistribution and runtime terms](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files).
