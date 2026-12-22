import itertools
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field

from clawmachine_manage.common import REPOSITORY_ROOT

# Farbcodes entfernen, falls ein Befehl trotz fehlendem Terminal welche ausgibt.
ANSI_ESCAPE_PATTERN = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MAXIMUM_KEPT_LINES = 5000


class JobAlreadyRunningError(Exception):
    pass


@dataclass
class Job:
    """Ein laufender oder beendeter Befehl, dessen Ausgabe die Web-UI anzeigt."""

    job_id: int
    title: str
    command: list[str]
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    exit_code: int | None = None
    output_lines: list[str] = field(default_factory=list)
    # Zeilen, die wegen MAXIMUM_KEPT_LINES vorn abgeschnitten wurden. Die Web-UI
    # fragt mit absoluter Zeilennummer (offset) nach, das bleibt so stimmig.
    dropped_line_count: int = 0

    @property
    def is_running(self) -> bool:
        return self.exit_code is None

    def to_dict(self, offset: int = 0) -> dict:
        first_kept_index = max(offset - self.dropped_line_count, 0)
        return {
            "id": self.job_id,
            "title": self.title,
            "command": " ".join(self.command),
            "isRunning": self.is_running,
            "exitCode": self.exit_code,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "lines": self.output_lines[first_kept_index:],
            "nextOffset": self.dropped_line_count + len(self.output_lines),
        }


class JobRunner:
    """Führt immer nur einen Befehl gleichzeitig aus: Start, Stop, Update und OTA
    würden sich gegenseitig in die Quere kommen (gleiche Container, gleiches Repo)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.current_job: Job | None = None
        self.job_ids = itertools.count(1)

    def start(self, title: str, command: list[str]) -> Job:
        with self.lock:
            if self.current_job is not None and self.current_job.is_running:
                raise JobAlreadyRunningError(self.current_job.title)
            job = Job(job_id=next(self.job_ids), title=title, command=command)
            self.current_job = job

        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def current_job_snapshot(self, offset: int = 0) -> dict | None:
        """Aktueller bzw. zuletzt gelaufener Befehl ab Zeile offset (für die Web-UI)."""
        with self.lock:
            if self.current_job is None:
                return None
            return self.current_job.to_dict(offset)

    def _append_line(self, job: Job, line: str):
        with self.lock:
            job.output_lines.append(line)
            overflow = len(job.output_lines) - MAXIMUM_KEPT_LINES
            if overflow > 0:
                del job.output_lines[:overflow]
                job.dropped_line_count += overflow

    def _run(self, job: Job):
        environment = {
            **os.environ,
            # rich (manage) schreibt ohne Terminal sonst sehr schmal bzw. puffert.
            "COLUMNS": "110",
            "TERM": "dumb",
            "NO_COLOR": "1",
            "PYTHONUNBUFFERED": "1",
        }
        try:
            process = subprocess.Popen(
                job.command,
                cwd=REPOSITORY_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                errors="replace",
                env=environment,
            )
            for line in process.stdout:
                self._append_line(job, ANSI_ESCAPE_PATTERN.sub("", line.rstrip("\n")))
            exit_code = process.wait()
        except OSError as error:
            self._append_line(job, f"Befehl konnte nicht gestartet werden: {error}")
            exit_code = -1

        with self.lock:
            job.finished_at = time.time()
            job.exit_code = exit_code


job_runner = JobRunner()
