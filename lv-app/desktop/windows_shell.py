"""Windows taskbar identity and the project-local Shell link."""
from contextlib import contextmanager
import ctypes as c
from pathlib import Path
import subprocess
import uuid


APP_ID = "HeartResearch.LVMotion"
TITLE = "LV Motion"
ROOT = Path(__file__).resolve().parents[1]
ICON = ROOT / "resources" / "lv-motion.ico"
PYTHONW = ROOT / "runtime" / "python" / "pythonw.exe"
ARGUMENTS = ["-B", "-s", str(ROOT / "desktop" / "start.pyw")]

HRESULT = c.c_long
PTR = c.c_void_p
STRING = c.c_wchar_p
IID = c.c_ubyte * 16


def guid(value):
    return IID.from_buffer_copy(uuid.UUID(value).bytes_le)


PROPERTY_STORE = guid("886d8eeb-8cf2-4446-8d02-cdba1dbdcf99")
APP_PROPERTIES = guid("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3")


class PropertyKey(c.Structure):
    _fields_ = [("fmtid", IID), ("pid", c.c_uint32)]


class PropVariant(c.Structure):
    # All supported Windows runtimes are 64-bit. The union fits two pointers.
    _fields_ = [("vt", c.c_ushort), ("reserved", c.c_ushort * 3),
                ("text", STRING), ("padding", PTR)]


def checked(status):
    if status < 0:
        raise OSError(f"Windows Shell returned HRESULT 0x{status & 0xffffffff:08x}.")


def method(obj, index, *types):
    table = c.cast(obj, c.POINTER(c.POINTER(PTR))).contents
    return c.WINFUNCTYPE(HRESULT, PTR, *types)(table[index])


@contextmanager
def interface(pointer):
    try:
        yield pointer
    finally:
        method(pointer, 2)(pointer)  # IUnknown::Release


def query(pointer, iid):
    result = PTR()
    checked(method(pointer, 0, PTR, PTR)(pointer, c.byref(iid), c.byref(result)))
    return interface(result)


def set_property(store, pid, text):
    value = PropVariant()
    if text is not None:
        value.vt, value.text = 31, text  # VT_LPWSTR; None is VT_EMPTY.
    key = PropertyKey(APP_PROPERTIES, pid)
    checked(method(store, 6, PTR, PTR)(store, c.byref(key), c.byref(value)))


def set_process_identity():
    checked(c.windll.shell32.SetCurrentProcessExplicitAppUserModelID(STRING(APP_ID)))


def window_identity(hwnd, *, clear=False):
    store = PTR()
    checked(c.windll.shell32.SHGetPropertyStoreForWindow(PTR(hwnd), c.byref(PROPERTY_STORE), c.byref(store)))
    with interface(store):
        properties = {2: subprocess.list2cmdline([str(PYTHONW), "-I", "-B", "-m", "desktop"]),
                      3: str(ICON) + ",0", 4: TITLE, 5: APP_ID}
        for pid, value in properties.items():
            try:
                set_property(store, pid, None if clear else value)
            except OSError as exc:
                raise OSError(f"AppUserModel property {pid}: {exc}") from exc


def create_shortcut():
    shell_link = guid("00021401-0000-0000-c000-000000000046")
    link_iid = guid("000214f9-0000-0000-c000-000000000046")
    persist_file = guid("0000010b-0000-0000-c000-000000000046")
    ole = c.windll.ole32
    checked(ole.CoInitializeEx(None, 2))
    try:
        pointer = PTR()
        checked(ole.CoCreateInstance(c.byref(shell_link), None, 1, c.byref(link_iid), c.byref(pointer)))
        with interface(pointer) as link:
            # IShellLinkW setters: target, arguments, working directory, description and icon.
            checked(method(link, 20, STRING)(link, str(PYTHONW)))
            checked(method(link, 11, STRING)(link, subprocess.list2cmdline(ARGUMENTS)))
            checked(method(link, 9, STRING)(link, str(ROOT)))
            checked(method(link, 7, STRING)(link, TITLE))
            checked(method(link, 17, STRING, c.c_int)(link, str(ICON), 0))
            with query(link, PROPERTY_STORE) as store:
                set_property(store, 5, APP_ID)
                checked(method(store, 7)(store))
            destination = ROOT / (TITLE + ".lnk")
            with query(link, persist_file) as file:
                checked(method(file, 6, STRING, c.c_int)(file, str(destination), 1))
            return destination
    finally:
        ole.CoUninitialize()


if __name__ == "__main__":
    print(create_shortcut())
