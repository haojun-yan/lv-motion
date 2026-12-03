"""LV Motion desktop host."""
import ctypes
import os
from pathlib import Path

# Qt's Windows wheels link the unsuffixed Windows ICU ABI. Conda ships
# similarly named ICU DLLs with versioned symbols for its own components.
if os.name == 'nt':
    root = Path(__file__).resolve().parents[1]
    runtime = root / 'runtime' / 'python'
    os.environ.update(PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1',
                      PYTHONUTF8='1', PYTHONPATH=str(root))
    local_paths = list(map(str, (runtime / 'Library' / 'bin', runtime, runtime / 'Scripts', root / 'runtime' / 'node')))
    old_paths = os.environ.get('PATH', '').split(os.pathsep)
    os.environ['PATH'] = os.pathsep.join(local_paths + [p for p in old_paths if p not in local_paths])
    system = Path(os.environ['SystemRoot']) / 'System32'
    _windows_icu = [ctypes.WinDLL(str(system / name)) for name in ('icuuc.dll', 'icuin.dll')]

