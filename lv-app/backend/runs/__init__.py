"""Manage a registration run, its frozen geometry, and independently retriable exports."""
from contextlib import contextmanager
import copy
import json
import math
from pathlib import Path
import secrets
import tempfile
import threading
import time

from .config import COMPLETION_EVENTS, NAMES, format_parameters
from ..contact_log import ContactLog
from ..exports.names import LOG
from ..exports import export_file, write_log
from ..inputs import LABELS, json_mesh
from ..presentation import format_continuous
from ..registration.geometry import geometry_description
from .processes import Cancelled, DeviceError, GeometryError, Stagnated, TrialWatchdog, execute


class CandidateSearchError(ValueError):
    def __init__(self, message, **failure):
        super().__init__(message)
        self.failure = failure


class Job:
    def __init__(self, identifier, directory, request, validation, files, output_dir, started, *, device_model=None,
                 on_solver=None, verified_kernel_devices=None):
        self.verified_kernel_devices = set() if verified_kernel_devices is None else verified_kernel_devices
        self.directory = directory
        self.request = request
        self.validation = validation
        self.files = files
        self.destination = output_dir
        self.id = identifier
        self.started = started
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.th = None
        self.state = "running"
        self.stage = "validate"
        self.timed_search_start = None
        self.completed = self.total = 1
        self.unit = "dataset"
        self.detail = "Frozen input geometry verified"
        self.motion_step = None
        self.error = None
        self.failure = None
        self.geometry_failure = None
        self.log = []
        self.contact_log = ContactLog(directory, self.event)
        self.rejected_contact_attempts = set()
        self.timing = {"validate": time.monotonic() - started}
        self.finished = None
        self.idle = 0.
        self.results_ready = False
        self.values = request["parameters"]["manual"].copy()
        self.search = None
        self.solver = None
        self.solver_stage = self.stage
        self.solver_sequence = 0
        self.on_solver = on_solver
        self.metrics = []
        self.diagnostics = []
        self.geometry_checks = []
        self.saved = []
        self.failed = {}
        self.trials = []
        self.log_identity = None
        self.event(f"Loaded {len(request['pairs'])} input mesh pairs. Using phase {request['reference']} as the reference.")
        model = (device_model or "").strip() or "model unavailable"
        self.event(f"Computation device: {model.rstrip('.')}.")
        (directory / "request.json").write_text(json.dumps(request, allow_nan=False), encoding="utf-8")

    def elapsed(self):
        return (self.finished or time.monotonic()) - self.started - self.idle

    def event(self, text, level="Info"):
        with self.lock:
            self.log.append({"elapsed": self.elapsed(), "level": level, "text": text})

    def progress(self, completed=0, total=1, unit="", detail="", solver=None, motionStep=None, **extra):
        with self.lock:
            self.completed, self.total, self.unit, self.detail = completed, total, unit, detail
            motion_changed = self.motion_step != motionStep
            self.motion_step = motionStep
            self._set_solver(solver, motion_changed=motion_changed)

    def _set_solver(self, solver, *, motion_changed=False):
        # Called under the job lock so the event and a concurrent status read
        # carry the same version of the solver, including a stage/phase reset.
        if self.stage == self.solver_stage and self.solver == solver and not motion_changed:
            return
        self.solver_stage, self.solver = self.stage, solver
        self.solver_sequence += 1
        if self.on_solver is not None:
            self.on_solver(dict(id=self.id, solverSequence=self.solver_sequence, stage=self.stage, solver=solver,
                                completed=self.completed, total=self.total, unit=self.unit, detail=self.detail,
                                motionStep=self.motion_step))

    @contextmanager
    def measuring(self, stage, *, seconds=None, **initial_progress):
        with self.lock:
            start = time.monotonic()
            self.stage = stage
            if seconds is None:
                self.progress(**initial_progress)
            else:
                self.timed_search_start = start
                self.progress(total=seconds, unit="s")
        try:
            yield start
        finally:
            with self.lock:
                end = time.monotonic()
                self.timing[stage] = self.timing.get(stage, 0) + end - start
                if seconds is not None:
                    self.completed = self.completed_at(end)
                    self.timed_search_start = None

    def completed_at(self, now):
        if self.timed_search_start is None:
            return self.completed
        return math.floor(min(self.total, max(0, now - self.timed_search_start)))

    def check(self):
        if self.cancel.is_set():
            raise Cancelled("Run cancelled.")

    def status(self):
        with self.lock:
            return copy.deepcopy(dict(id=self.id, state=self.state, stage=self.stage, completed=self.completed_at(time.monotonic()),
                total=self.total, unit=self.unit, detail=self.detail, motionStep=self.motion_step,
                elapsed=self.elapsed(), log=self.log,
                error=self.error, failure=self.failure, geometryFailure=self.geometry_failure, search=self.search,
                solver=self.solver, solverSequence=self.solver_sequence,
                appliedParameters=self.values, trials=self.trials,
                retryable=self.results_ready and self.state in ("partial", "cancelled", "failed") and bool(self.failed),
                timing={"totalSeconds": self.elapsed(), "stageSeconds": self.timing},
                artifacts={"path": str(self.destination) if self.destination else None,
                           "files": self.saved, "failed": self.failed}))

    def worker_events(self, on_progress, source, stage, trial=None):
        def receive(message):
            if "contactEvent" in message:
                self.contact_log.receive(message["contactEvent"], source, stage, trial)
            else:
                on_progress(message)
        return receive

    def run_worker(self, args, event=None, deadline=None):
        execute("backend.worker", args, self.directory, event or (lambda _: None), cancel=self.cancel,
                deadline=deadline, threads=self.request["compute"]["cpuThreads"],
                watchdog=TrialWatchdog() if args[0] == "trial" else None)

    def tune(self):
        stop = self.request["parameters"]["stop"]
        seconds = stop["timeSeconds"] if stop["kind"] == "time" else None
        with self.measuring("search", seconds=seconds) as start:
            self.run_trials(stop, start)

    def run_trials(self, stop, start):
        import optuna
        parameters = self.request["parameters"]
        sampler = parameters["sampler"]
        study = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(
            seed=secrets.randbits(32), n_startup_trials=sampler["startup"], n_ei_candidates=sampler["candidates"]))
        deadline = start + stop["timeSeconds"] if stop["kind"] == "time" else None
        maximum = stop.get("trials") if deadline is None else None
        self.progress(total=stop["timeSeconds"] if deadline is not None else maximum,
                      unit="s" if deadline is not None else "trials", detail="Selecting representative target phases")
        selection_path = self.directory / "search_phases.json"
        targets = [i for i, pair in enumerate(self.request["pairs"]) if pair["phase"] != self.request["reference"]]
        if len(targets) <= 3:
            indices = targets
            selection_path.write_text(json.dumps(indices), encoding="utf-8")
        else:
            try:
                self.run_worker(["select-phases"], deadline=deadline)
            except TimeoutError as error:
                self.event("The search reached its time limit while selecting representative target phases.", "Warning")
                raise CandidateSearchError("The search reached its time limit before any trial produced a valid score.",
                                           kind="no-valid-trials", reason="time-limit") from error
            indices = json.loads(selection_path.read_text(encoding="utf-8"))
        self.trial_phases = [self.request["pairs"][i]["phase"] for i in indices]
        phases = ", ".join(map(str, self.trial_phases))
        self.event(f"All LDDMM parameter search trials use phases {phases} as representative targets.")
        counted = consecutive_stalls = 0
        trial_timed_out = False
        while (maximum is None or counted < maximum) and (deadline is None or time.monotonic() < deadline):
            self.check()
            trial = study.ask()
            number = trial.number + 1
            values = self.values.copy()
            for name, row in parameters["search"].items():
                if row["active"]:
                    suggest = trial.suggest_float if name in NAMES[:2] else trial.suggest_int
                    values[name] = suggest(name, row["lower"], row["upper"])
            def update(part):
                detail = f"Trial {number}: {part.get('detail','')}"
                solver = {"trial": number, **part.get("solver", {})}
                if not part.get("solver") and part.get("detail"):
                    solver["message"] = part["detail"]
                if deadline is not None:
                    with self.lock:
                        self.detail = detail
                        self._set_solver(solver)
                else:
                    self.progress(counted, maximum, "trials", detail, solver)
            update({})
            display = format_parameters(values)
            self.event(f"Started trial {number} with parameters: {display}.")
            record = dict(trial=number, parameters=values, score=None, state="failed", phases=self.trial_phases)
            try:
                (self.directory / "trial.json").unlink(missing_ok=True)
                reporter = self.worker_events(update, self.directory, "search", number)
                self.run_worker(["trial", "--values", json.dumps(values)], reporter, deadline)
                trial_result = json.loads((self.directory / "trial.json").read_text(encoding="utf-8"))
                score = trial_result["score"]
                if not math.isfinite(score):
                    raise ValueError("Nonfinite trial score.")
                study.tell(trial, score)
                record.update(state="completed", score=score)
                self.event(f"Trial {number} produced search score {format_continuous(score)} on phases "
                           f"{phases} using 16,384 samples per direction.")
                with self.lock:
                    if self.search is None or score < self.search["score"]:
                        self.search = {"trial": number, "score": score, "parameters": values.copy()}
            except Cancelled:
                study.tell(trial, state=optuna.trial.TrialState.FAIL)
                record.update(state="cancelled")
                raise
            except DeviceError as error:
                study.tell(trial, state=optuna.trial.TrialState.FAIL)
                record.update(error=str(error))
                raise
            except Stagnated as error:
                study.tell(trial, state=optuna.trial.TrialState.FAIL)
                record.update(state="stagnated", error=str(error))
                consecutive_stalls += 1
                message = (f"Trial {number} was stopped after {format_continuous(error.seconds)} seconds without progress during {error.stage}."
                           if error.stage and error.seconds is not None else f"Trial {number} was stopped: {str(error).rstrip('.')}.")
                if maximum is not None:
                    message += " This trial did not count toward the trial limit."
                self.event(message, "Warning")
            except Exception as error:
                study.tell(trial, state=optuna.trial.TrialState.FAIL)
                if isinstance(error, TimeoutError):
                    trial_timed_out = True
                    message = (f"The LDDMM parameter search reached its time limit; "
                               f"trial {number} was stopped before scoring completed.")
                    record.update(error=message)
                    self.event(message, "Warning")
                    break
                detail = str(error) or type(error).__name__
                summary = detail
                if isinstance(error, GeometryError):
                    self.rejected_contact_attempts.add(("search", number))
                    context = error.context("registration")
                    record["geometryFailure"] = context
                    detail = geometry_description(context, detail)
                    summary = (f"Geometric validation failed at phase {error.phase}."
                               if ("search", number, error.phase) in self.contact_log.reported_failures else detail)
                record["error"] = detail
                self.event(f"Trial {number} did not complete. {summary.rstrip('.')}.", "Warning")
            finally:
                with self.lock:
                    self.trials.append(record)
                if record["state"] != "stagnated":
                    counted += 1
                    consecutive_stalls = 0
            # Trial-count searches must terminate even when every new proposal stalls.
            if maximum is not None and consecutive_stalls >= 5:
                break
        self.check()
        if self.search is None:
            if maximum is not None and consecutive_stalls >= 5:
                raise CandidateSearchError(f"The search stopped after {consecutive_stalls} consecutive trials without progress.",
                                           kind="no-valid-trials", reason="stagnated", count=consecutive_stalls)
            limit = "time" if deadline is not None else "trial"
            raise CandidateSearchError(f"The search reached its {limit} limit before any trial produced a valid score.", kind="no-valid-trials",
                                       reason="time-limit" if deadline is not None else "trial-limit")
        if maximum is not None and consecutive_stalls >= 5:
            self.event(f"The search stopped after {consecutive_stalls} consecutive trials without progress.", "Warning")
        elif deadline is None:
            self.event("The search reached its trial limit.")
        elif not trial_timed_out:
            self.event("The search reached its time limit.")
        count = len(self.ranked_candidates())
        self.event(f"Ranked {count} scored {'trial' if count == 1 else 'trials'} by search score in ascending order.")

    def ranked_candidates(self):
        return sorted((r for r in self.trials if r["state"] == "completed"),
                      key=lambda r: (r["score"], r["trial"]))

    def prepare_results(self):
        ranked = self.ranked_candidates()
        enabled = self.request["interpolation"].get("enabled", True)
        for rank, candidate in enumerate(ranked or [None], 1):
            self.check()
            trial = candidate["trial"] if candidate is not None else None
            if candidate is not None:
                with self.lock:
                    self.values = candidate["parameters"].copy()
                    candidate["verification"] = "started"
                self.event(f"Evaluating trial {candidate['trial']} (rank {rank} of {len(ranked)}) at full resolution.")
            with tempfile.TemporaryDirectory(prefix="candidate-", dir=self.directory) as temp:
                directory = Path(temp)
                # Workers read frozen inputs from the run and write only candidate
                # outputs here until verification and measurement both succeed.
                location = ["--candidate-dir", str(directory)]
                try:
                    with self.measuring("register"):
                        count = len(self.request["pairs"]) - 1
                        targets = "1 target phase" if count == 1 else f"all {count} target phases"
                        self.event(f"Starting Deformetrica registration for {targets}.")
                        reporter = self.worker_events(lambda msg: self.progress(**msg), directory, "register", trial)
                        self.run_worker(["fit", "--values", json.dumps(self.values), *location], reporter)
                    self.check()
                    if enabled:
                        with self.measuring("reconstruct", motionStep={"kind": "building"}):
                            if trial is not None:
                                self.event(f"Starting motion interpolation for trial {trial}.")
                            reporter = self.worker_events(lambda msg: self.progress(**msg), directory, "reconstruct", trial)
                            self.run_worker(["reconstruct", *location], reporter)
                except GeometryError as error:
                    if candidate is None:
                        raise
                    stage = "registration" if self.stage == "register" else "interpolation"
                    context = error.context(stage)
                    detail = geometry_description(context, str(error))
                    with self.lock:
                        candidate.update(verification="rejected", geometryError=detail, geometryFailure=context)
                        if error.counts is not None:
                            candidate["rejectedGeometry"] = {"phase": error.phase, **error.counts}
                    self.rejected_contact_attempts.update((("register", trial), ("reconstruct", trial)))
                    self.event(f"Trial {trial} failed geometric validation during {stage}. {detail}", "Warning")
                    message = f"Trial {trial} was rejected after geometric validation."
                    if rank < len(ranked):
                        message += " Evaluating the next ranked candidate."
                    self.event(message, "Warning")
                    continue
                self.check()
                measure_step = {"kind": "measuring"} if enabled else None
                with self.measuring("reconstruct" if enabled else "register", motionStep=measure_step,
                                    total=count, unit="phases", detail="Measuring accepted registered surfaces"):
                    self.run_worker(["measure", *location], lambda msg: self.progress(**msg, motionStep=measure_step))
                result = json.loads((directory / "final.json").read_text(encoding="utf-8"))
                self.check()
                for product in directory.iterdir():
                    product.replace(self.directory / product.name)
                with self.lock:
                    self.metrics = result["rows"]
                    self.diagnostics = result["diagnostics"]
                    self.geometry_checks = result["geometryChecks"]
                    if candidate is not None:
                        candidate["verification"] = "accepted"
                        self.search = {key: candidate[key] for key in ("trial", "score", "parameters")}
                    self.results_ready = True
                self.event(f"Computed surface-distance metrics for {len(self.metrics)} directional comparisons "
                           "using 65,536 samples per comparison.")
                if candidate is not None:
                    self.event(f"Trial {candidate['trial']} passed all applicable geometric checks and was selected "
                               "as the final registration result.")
                return
        message = ("The candidate parameter set did not meet the geometric validity criteria." if len(ranked) == 1
                   else f"All {len(ranked)} ranked candidates failed geometric validation.")
        raise CandidateSearchError(message, kind="geometry-exhausted", candidateCount=len(ranked))

    def run(self, retry):
        terminal = "failed"
        failure = None
        try:
            if not retry:
                with self.measuring("validate"):
                    phase = self.request["reference"]
                    self.progress(detail=f"Checking reference geometry at phase {phase}")
                    self.event(f"Checking reference mesh geometry at phase {phase}.")
                    self.run_worker(["check-reference"])
                    device = self.request["compute"]["device"]
                    if device not in self.verified_kernel_devices:
                        self.progress(detail="Verifying registration kernels")
                        self.run_worker(["check-kernels"])
                        self.verified_kernel_devices.add(device)
                if any(r["active"] for r in self.request["parameters"]["search"].values()):
                    self.tune()
                self.prepare_results()
            if self.files:
                with self.measuring("export"):
                    names = [n for n in self.files if n != LOG and n not in self.saved]
                    for i, name in enumerate(names):
                        self.check()
                        self.progress(i, len(names), "files", name)
                        self.event(f"Exporting {name}.")
                        try:
                            export_file(self, name)
                        except Cancelled:
                            raise
                        except Exception as error:
                            with self.lock:
                                self.failed[name] = str(error)
                            self.event(f"Could not export {name}: {str(error).rstrip('.')}.", "Error")
                        self.progress(i+1, len(names), "files", name)
            self.check()
            terminal = "partial" if any(n != LOG for n in self.failed) else "completed"
        except Cancelled:
            terminal = "cancelled"
            self.error = "Run cancelled by the user."
            self.event(self.error, "Warning")
            if self.results_ready:
                with self.lock:
                    for name in self.files:
                        if name != LOG and name not in self.saved:
                            self.failed.setdefault(name, "Cancelled before publication.")
        except GeometryError as error:
            stage = {"validate": "reference", "register": "registration", "reconstruct": "interpolation"}[self.stage]
            self.geometry_failure = error.context(stage)
            if stage == "reference":
                self.geometry_failure["phase"] = self.request["reference"]
            self.error = geometry_description(self.geometry_failure, str(error))
            if error.counts is not None:
                self.geometry_checks = [{"phase": error.phase, **error.counts}]
            self.event(self.error, "Error")
        except Exception as error:
            self.error = str(error) or type(error).__name__
            if isinstance(error, DeviceError):
                self.verified_kernel_devices.discard(self.request["compute"]["device"])
            if isinstance(error, CandidateSearchError):
                failure = error.failure
            self.event(self.error, "Error")
        finally:
            if LOG in self.files:
                self.event(f"Exporting {LOG}.")
                try:
                    write_log(self, terminal)
                except Exception as error:
                    with self.lock:
                        self.failed[LOG] = str(error)
                        if LOG in self.saved:
                            self.saved.remove(LOG)
                    self.event(f"Could not export {LOG}: {str(error).rstrip('.')}.", "Error")
                    if terminal == "completed":
                        terminal = "partial"
            if terminal in COMPLETION_EVENTS:
                self.event(*COMPLETION_EVENTS[terminal])
            if self.destination and not self.saved and not self.failed:
                try:
                    self.destination.rmdir()
                    self.destination = None
                except OSError:
                    pass
            with self.lock:
                self.state = terminal
                self.failure = failure
                self.finished = time.monotonic()
                self._set_solver(None)

    def launch(self, retry=False):
        with self.lock:
            if retry:
                if not self.results_ready or self.state not in ("partial", "failed", "cancelled") or not self.failed:
                    raise ValueError("This run has no failed artifacts to retry.")
                self.cancel.clear()
                self.error = None
                self.idle += time.monotonic() - self.finished
                self.finished = None
                self.state = "running"
                self.event("Retrying failed exports in the original output folder.")
            self.th = threading.Thread(target=self.run, args=(retry,), name=f"LV-run-{self.id[:8]}", daemon=True)
            self.th.start()

    def mesh(self, index, kind, surface):
        import numpy as np
        pairs = self.request["pairs"]
        if type(index) is not int or not 0 <= index < len(pairs) or kind not in ("target", "registered") or surface not in LABELS:
            raise ValueError("Select a valid run phase, mesh kind and surface.")
        if kind == "registered" and not self.results_ready:
            raise ValueError("Registered surfaces have not passed geometry verification.")
        ref = next(i for i, p in enumerate(pairs) if p["phase"] == self.request["reference"])
        base = index if kind == "target" else ref
        with np.load(self.directory / f"input_{base}_{surface}.npz", allow_pickle=False) as data:
            faces, points = data["faces"], data["points"]
        if kind == "registered" and index != ref:
            points = np.load(self.directory / f"registered_{index}_{surface}.npy", allow_pickle=False)
        return json_mesh(points, faces)
