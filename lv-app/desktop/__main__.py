"""Start from the application directory with python -m desktop."""
import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--debug-port", type=int)
    parser.add_argument("--data-root")
    parser.add_argument("--headless", action="store_true", help="Render for background desktop testing.")
    args = parser.parse_args()
    headless = args.headless or os.environ.get("LV_HEADLESS_TEST") == "1"
    if args.debug_port:
        if not 0 < args.debug_port < 65536:
            parser.error("--debug-port must be a valid TCP port.")
        os.environ["QTWEBENGINE_REMOTE_DEBUGGING"] = f"127.0.0.1:{args.debug_port}"
    from .windows_shell import ICON, TITLE, set_process_identity, window_identity
    try:
        set_process_identity()
    except OSError as error:
        if sys.stderr:
            print(f"Windows process identity: {error}", file=sys.stderr)
    from PySide6.QtCore import QEvent, QFile, QIODevice, QObject, QSettings, Qt, QUrl, Signal, Slot
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox, QWidget
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from backend import App
    from .resources import Resources, pack_mesh, DIST

    if not (DIST / "index.html").is_file():
        raise SystemExit("Frontend build missing. Build the application before launching.")
    if headless:
        QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
    qt = QApplication([sys.argv[0]])
    if headless:
        class HiddenWindows(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Polish and isinstance(obj, QWidget) and obj.isWindow():
                    obj.setAttribute(Qt.WA_DontShowOnScreen)
                return False
        hidden_windows = HiddenWindows(qt)
        qt.installEventFilter(hidden_windows)
    qt.setApplicationName(TITLE)
    qt.setWindowIcon(QIcon(str(ICON)))
    from pathlib import Path
    data_root = Path(args.data_root).resolve() if args.data_root else Path(__file__).resolve().parents[1] / "app-data"
    data_root.mkdir(parents=True, exist_ok=True)
    preferences = QSettings(str(data_root / "preferences.ini"), QSettings.IniFormat)
    backend = App(work_root=data_root)
    workers = ThreadPoolExecutor(max_workers=3)
    def resource(route, params):
        if route not in ("mesh", "run/mesh"):
            raise ValueError("Unknown mesh resource.")
        if "index" in params:
            params["index"] = int(params["index"])
        return pack_mesh(backend.dispatch(route, params)), "application/octet-stream"

    resources = Resources(resource)

    class Page(QWebEnginePage):
        def acceptNavigationRequest(self, url, kind, is_main_frame):
            return url.toString().startswith(resources.url)

    class Bridge(QObject):
        response = Signal(str, str)
        finished = Signal(str, str, str)
        solverProgress = Signal(str)

        def __init__(self, window):
            super().__init__(window)
            self.window = window
            self.active_id = None
            self.starting = False
            self.finished.connect(self.deliver)

        @Slot(str, str, str)
        def deliver(self, request_id, route, data):
            payload = json.loads(data)
            value = payload.get("value") or {}
            if route in ("run/start", "run/retry"):
                self.starting = False
                if value.get("id"):
                    self.active_id = value["id"]
            if route == "run/status" and value.get("state") in ("completed", "partial", "failed", "cancelled"):
                if self.active_id == value.get("id"):
                    self.active_id = None
            self.response.emit(request_id, data)

        @Slot(str, str, str)
        def request(self, request_id, route, raw):
            try:
                if route == "theme":
                    value = json.loads(raw).get("value")
                    if value in ("light", "dark"):
                        preferences.setValue("appearance/theme", value)
                    theme = preferences.value("appearance/theme", "light")
                    self.response.emit(request_id, json.dumps({"value": theme}))
                    return
                routes = {"hardware", "validate", "folder", "run/start", "run/status", "run/cancel", "run/retry", "run/result"}
                if route not in routes:
                    raise ValueError("Unknown desktop operation.")
                body = json.loads(raw)
                if route == "folder" and not body.get("path"):
                    title = "Choose mesh folder" if body.get("kind") == "input" else "Choose output folder"
                    path = QFileDialog.getExistingDirectory(self.window, title)
                    if not path:
                        self.response.emit(request_id, '{"value":null}')
                        return
                    body["path"] = path
                if route in ("run/start", "run/retry"):
                    if self.active_id or self.starting:
                        raise ValueError("A run is already active.")
                    self.starting = True
                def done(future):
                    try:
                        data = json.dumps({"value": future.result()}, allow_nan=False)
                    except Exception as exc:
                        data = json.dumps({"error": str(exc)})
                    self.finished.emit(request_id, route, data)
                def dispatch():
                    value = backend.dispatch(route, body)
                    if route == "run/status":
                        offset = max(0, int(body.get("logOffset", 0)))
                        value["log"] = value["log"][offset:]
                        value.pop("trials", None)
                    return value
                workers.submit(dispatch).add_done_callback(done)
            except Exception as exc:
                self.response.emit(request_id, json.dumps({"error": str(exc)}))

    class Window(QMainWindow):
        def closeEvent(self, event):
            if bridge.active_id or bridge.starting:
                choice = QMessageBox.question(self, "Close LV Motion", "Cancel the active task and close LV Motion?",
                                              QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if choice != QMessageBox.Yes:
                    event.ignore()
                    return
            try:
                window_identity(int(self.winId()), clear=True)
            except OSError:
                pass
            event.accept()

    window = Window()
    if headless:
        window.setAttribute(Qt.WA_DontShowOnScreen)
    window.setWindowTitle(TITLE)
    window.setWindowIcon(qt.windowIcon())
    window.resize(1360, 920)
    view = QWebEngineView(window)
    profile = QWebEngineProfile(view)
    profile.setHttpCacheType(QWebEngineProfile.MemoryHttpCache)
    page = Page(profile, view)
    view.setPage(page)
    window.setCentralWidget(view)
    channel = QWebChannel(page)
    bridge = Bridge(window)
    backend.on_solver = lambda snapshot: bridge.solverProgress.emit(json.dumps(snapshot, allow_nan=False))
    channel.registerObject("desktop", bridge)
    page.setWebChannel(channel)
    source = QFile(":/qtwebchannel/qwebchannel.js")
    if not source.open(QIODevice.ReadOnly):
        raise RuntimeError("Qt WebChannel JavaScript resource is unavailable.")
    script = QWebEngineScript()
    script.setName("Qt WebChannel")
    script.setInjectionPoint(QWebEngineScript.DocumentCreation)
    script.setWorldId(QWebEngineScript.MainWorld)
    script.setSourceCode(bytes(source.readAll()).decode())
    page.scripts().insert(script)
    view.load(QUrl(resources.url))
    try:
        window_identity(int(window.winId()))
    except OSError as error:
        if sys.stderr:
            print(f"Windows taskbar identity: {error}", file=sys.stderr)
    window.show()
    try:
        return qt.exec()
    finally:
        workers.shutdown(wait=True, cancel_futures=True)
        backend.close()
        resources.close()


if __name__ == "__main__":
    sys.exit(main())
