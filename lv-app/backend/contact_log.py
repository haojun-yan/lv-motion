"""Publish contact event summaries and retain detailed worker diagnostics for TXT."""
import json
import os
from pathlib import Path
import re
from uuid import uuid4


def record(notify, output, text, level="Info", *, phase=None, contacts=None, interval=None, geometryFailure=False):
    event = dict(text=text, level=level, phase=phase, interval=interval)
    if geometryFailure:
        event["geometryFailure"] = True
    if contacts:
        name = f"contact-{uuid4().hex}.jsonl"
        with (Path(output) / name).open("x", encoding="utf-8") as stream:
            for contact in contacts:
                stream.write(json.dumps(contact, ensure_ascii=False, allow_nan=False, sort_keys=True) + "\n")
        event["details"] = name
    notify(contactEvent=event)


class ContactLog:
    """Own detail files across isolated trial and candidate workers."""

    def __init__(self, directory, emit, *, verbose=None):
        self.directory = directory / ".contact-localization"
        self.emit = emit
        self.verbose = os.environ.get("LV_CONTACT_LOG_VERBOSE") == "1" if verbose is None else verbose
        self.files = []
        self.reported_failures = set()

    def receive(self, event, source, stage, trial=None):
        labels = []
        if trial is not None:
            labels.append(f"Trial {trial}")
        phase = event.get("phase")
        if phase is not None:
            labels.append(f"{'phase' if labels else 'Phase'} {phase}")
        elif stage == "reconstruct":
            labels.append("motion interpolation" if labels else "Motion interpolation")
        context = " · ".join(labels)
        text = event["text"]
        if phase is not None:
            text = text.removeprefix(f"Phase {phase}. ").removeprefix(f"Phase {phase}: ")
            if event.get("geometryFailure"):
                self.reported_failures.add((stage, trial, phase))
        if stage == "reconstruct" and phase is None:
            text = f"Motion interpolation: {text}"
        elif context:
            text = f"{context}. {text}"
        self.emit(text, event["level"])

        name = event.get("details")
        if name:
            if not re.fullmatch(r"contact-[0-9a-f]{32}\.jsonl", name):
                raise ValueError("Invalid contact localization file name.")
            self.directory.mkdir(exist_ok=True)
            path = (source / name).replace(self.directory / name)
            self.files.append((stage, trial, context, event.get("interval"), path))

    def details(self, terminal, rejected):
        rejected = set(rejected)
        selected = [entry for entry in self.files
                    if self.verbose or terminal == "failed" or (entry[0], entry[1]) in rejected]
        if selected:
            yield "[Contact localization details]"
        for _, _, context, interval, path in selected:
            heading = context or "Motion interpolation"
            if interval is not None:
                heading += " | " + json.dumps(interval, ensure_ascii=False, sort_keys=True)
            yield heading
            seen = set()
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    contact = json.loads(line)
                    description = contact["description"]
                    if description not in seen:
                        yield "  " + description
                        seen.add(description)

