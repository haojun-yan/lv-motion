"""Full-resolution joint KeOps registration through Deformetrica's terminal mesh writer."""
import gc
import logging
import math
import os
from pathlib import Path
import sys
import sysconfig
import tempfile
import time

import numpy as np
import torch
import vtk
from ..inputs import LABELS, read_triangles
from .geometry import polydata

SEED = 28741

def _native_imports():
    # Python's Windows file importer can miss existing modules beyond MAX_PATH.
    # Once imported, the package retains its extended __path__ for later submodules.
    package_dir = None
    if os.name == 'nt' and 'deformetrica' not in sys.modules:
        path = os.path.abspath(sysconfig.get_path('purelib'))
        if not path.startswith('\\\\?\\'):
            package_dir = ('\\\\?\\UNC\\' + path[2:] if path.startswith('\\\\') else '\\\\?\\' + path)
            sys.path.insert(0, package_dir)
    try:
        import deformetrica
        from deformetrica import Deformetrica, GpuMode
        from deformetrica.core.model_tools.deformations.exponential import Exponential
        from deformetrica.support import kernels
    except ImportError as error:
        raise RuntimeError('The packaged Deformetrica dependency could not be imported.') from error
    finally:
        if package_dir is not None:
            sys.path.remove(package_dir)
    if deformetrica.__version__ != '4.3.0+windows.3':
        raise RuntimeError('Full-resolution fitting requires the bundled Deformetrica 4.3.0+windows.3.')
    return deformetrica, Deformetrica, GpuMode, Exponential, kernels


def _write_mesh(path, points, faces):
    writer = vtk.vtkPolyDataWriter()
    writer.SetFileName(str(path))
    writer.SetFileTypeToBinary()
    writer.SetInputData(polydata(points, faces))
    if writer.Write() != 1:
        raise RuntimeError(f'Could not write the native input surface: {path}')


def read_terminal_meshes(directory, phase, reference, center, scale):
    expected = {side: directory / f'DeterministicAtlas__Reconstruction__{side}__subject_phase_{phase}.vtk'
                for side in LABELS}
    if set(directory.glob('*.vtk')) != set(expected.values()):
        raise ValueError(f'Expected the two terminal surfaces for phase {phase}.')
    moved = {}
    for side, path in expected.items():
        points, faces, _, _ = read_triangles(path)
        source_points, source_faces = reference[side]
        if points.shape != source_points.shape or not np.array_equal(faces, source_faces):
            raise ValueError(f'Terminal {side} topology differs from the reference at phase {phase}.')
        moved[side] = points * scale + center
        if not np.isfinite(moved[side]).all():
            raise ValueError(f'Terminal {side} coordinates are nonfinite at phase {phase}.')
    return moved


def _integration_samples(model, reference, center, scale, count):
    """Stream final native RK2 landmarks, preserving the terminal writer's object order."""
    names = list(model.objects_name)
    if sorted(names) != sorted(LABELS):
        raise ValueError("The native integration samples have unexpected surface names.")
    path = model.exponential.template_points_t["landmark_points"]
    if len(path) != count:
        raise ValueError("The native registration returned an incomplete integration trajectory.")
    lengths = [len(reference[name][0]) for name in names]
    for tensor in path:
        points = tensor.detach().cpu().numpy()
        if points.shape != (sum(lengths), 3) or not np.isfinite(points).all():
            raise ValueError("A native integration sample has invalid landmark coordinates.")
        coordinates = points.astype(np.float64) * scale + center
        yield dict(zip(names, np.split(coordinates, np.cumsum(lengths)[:-1])))


def fit_phase(data, center, scale, phase, parameters, *, device, on_iteration=None, on_terminal=None):
    """Fit one full-resolution pair and return its native terminal surfaces in input units."""
    package, Deformetrica, GpuMode, _, _ = _native_imports()
    if device not in ('cpu', 'cuda') or (device == 'cuda' and not torch.cuda.is_available()):
        raise ValueError(f'Unavailable computation device: {device}')
    # KERNEL is the native GPU default: kernels execute on CUDA while SciPy and
    # the parameter vectors remain on CPU. It also supports native noise init.
    gpu_mode = GpuMode.KERNEL if device == 'cuda' else GpuMode.NONE
    from deformetrica.support.kernels.abstract_kernel import AbstractKernel
    kernel_device = AbstractKernel._move_to_device(torch.zeros((1, 3)), gpu_mode).device.type
    if kernel_device != device:
        raise RuntimeError(f'Kernel device mismatch: requested {device}, actual {kernel_device}. Verify the packaged Deformetrica installation.')
    sigma_v = float(parameters['sigma_v_over_L'])
    sigma_w = sigma_v * float(parameters['sigma_w_over_sigma_v'])
    count = parameters['iterations']
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError('The reference mesh extent must be finite and positive.')
    statistics = {'objective_evaluations': 0, 'iterations': 0, 'objective': None}
    started = time.monotonic()
    if device == 'cuda':
        torch.cuda.reset_peak_memory_stats()

    def progress(state):
        statistics['objective_evaluations'] += 1
        previous_iteration = statistics['iterations']
        statistics['iterations'] = int(state['current_iteration'])
        statistics['objective'] = -float(state['current_log_likelihood'])
        if statistics['objective_evaluations'] == 1 or statistics['iterations'] > previous_iteration:
            if on_iteration:
                objective = statistics['objective']
                on_iteration(f"Phase {phase}: {device.upper()} iteration {statistics['iterations']}/{count}, "
                             f"objective {objective:.6g}", iteration=statistics['iterations'], iterationLimit=count,
                             objective=objective if math.isfinite(objective) else None)
        return True

    with tempfile.TemporaryDirectory(prefix='n') as temporary:
        # The parent owns this extended-length Windows workspace and removes it
        # if a deadline or cancellation interrupts native optimization.
        temporary = Path(temporary)
        templates, targets = {}, {}
        for label in LABELS:
            reference, reference_faces = data['reference'][label]
            target, target_faces = data[phase][label]
            reference_path = temporary / f'{label}_r.vtk'
            target_path = temporary / f'{label}_t.vtk'
            _write_mesh(reference_path, (reference-center)/scale, reference_faces)
            _write_mesh(target_path, (target-center)/scale, target_faces)
            templates[label] = dict(filename=str(reference_path), deformable_object_type='SurfaceMesh',
                                    attachment_type='varifold', kernel_type='keops', kernel_width=sigma_w,
                                    noise_std=-1.0)
            targets[label] = str(target_path)
        dataset = dict(dataset_filenames=[[targets]], subject_ids=[f'phase_{phase}'], visit_ages=[[0.0]])
        model_options = dict(dimension=3, dtype='float32', dense_mode=False,
                             deformation_kernel_type='keops', shoot_kernel_type='keops', deformation_kernel_width=sigma_v,
                             number_of_time_points=parameters['number_of_time_points'],
                             freeze_template=True, freeze_control_points=True, freeze_momenta=False,
                             use_rk2_for_shoot=True, use_rk2_for_flow=True,
                             gpu_mode=gpu_mode, number_of_processes=1, random_seed=SEED)
        estimator_options = dict(optimization_method_type='ScipyLBFGS', max_iterations=count,
                                 gpu_mode=gpu_mode, callback=progress, verbose=0,
                                 save_every_n_iters=count+2, print_every_n_iters=20)
        directory = temporary / 'o'
        api = Deformetrica(output_dir=str(directory), verbosity='WARNING', log_to_file=False)
        model = None
        try:
            model = api.estimate_registration(templates, dataset, model_options=model_options,
                                              estimator_options=estimator_options, write_output=True, terminal_meshes_only=True)
            noise_variances = np.asarray(model.objects_noise_variance).copy()
            if not np.isfinite(noise_variances).all() or np.any(noise_variances <= 0):
                raise ValueError('Native automatic noise initialization produced nonpositive or nonfinite variance.')
            if statistics['objective'] is None or not math.isfinite(statistics['objective']):
                raise ValueError('Native registration produced a nonfinite fitted state.')
            moved = read_terminal_meshes(directory, phase, data['reference'], center, scale)
            if on_terminal is not None:
                moved = on_terminal(moved, lambda: _integration_samples(
                    model, data['reference'], center, scale, parameters['number_of_time_points']))
            result = dict(phase=int(phase), sigma_v_over_L=sigma_v,
                          number_of_time_points=parameters['number_of_time_points'],
                          use_rk2_for_shoot=True, use_rk2_for_flow=True,
                          dtype='float32', device=device, kernel_device=kernel_device, gpu_mode=gpu_mode.name.lower(),
                          attachment_kernel='keops', deformation_kernel='keops', terminal_write_seconds=model.terminal_write_seconds,
                          backend_version=package.__version__, noise_variances=noise_variances.tolist(),
                          elapsed=time.monotonic()-started,
                          peak_cuda_memory_bytes=int(torch.cuda.max_memory_allocated()) if device == 'cuda' else None,
                          **statistics)
        finally:
            if model is not None:
                model.cleanup()
            del model
            del api
            for handler in logging.getLogger().handlers[:]:
                handler.close()
                logging.getLogger().removeHandler(handler)
            gc.collect()
            if device == 'cuda':
                torch.cuda.empty_cache()
    return moved, result
