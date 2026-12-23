"""Build log lines, written as they happen.

Every line is redacted before it is kept in memory, so an unredacted secret is never stored.
Lines are inserted in small batches a few times a second; the API's live stream reads them
from the database, so the dashboard shows them within about a second.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.redaction import Redactor
from app.models import BuildLog
from app.models.enums import BuildStep, LogStream

logger = logging.getLogger("pweb.worker")
FLUSH_SECONDS = 0.3


def next_sequence(db: Session, deployment_id: uuid.UUID) -> int:
    last = db.scalar(
        select(func.max(BuildLog.sequence)).where(BuildLog.deployment_id == deployment_id)
    )
    return -1 if last is None else last


class LogSink:
    def __init__(
        self,
        sessions: sessionmaker[Session],
        deployment_id: uuid.UUID,
        secrets: list[str],
        max_lines: int,
    ) -> None:
        self._sessions = sessions
        self.deployment_id = deployment_id
        self._secrets = list(secrets)
        self._redact = Redactor(self._secrets)
        self._max_lines = max_lines
        self._lock = threading.Lock()
        self._buffer: list[dict] = []
        self._written = 0
        self._truncated = False
        self._closed = threading.Event()
        with sessions() as db:
            self._sequence = next_sequence(db, deployment_id)
        self._thread = threading.Thread(target=self._flush_loop, daemon=True)
        self._thread.start()

    def add_secret(self, value: str) -> None:
        """Hide a value that became known during the build, such as a clone token."""
        with self._lock:
            self._secrets.append(value)
            self._redact = Redactor(self._secrets)

    def write(self, stream: LogStream, step: BuildStep | None, message: str) -> None:
        with self._lock:
            text = self._redact(message.replace("\x00", ""))
            if self._written >= self._max_lines and stream != LogStream.SYSTEM:
                if not self._truncated:
                    self._truncated = True
                    text = (
                        f"The log reached {self._max_lines} lines. Further build output is not "
                        "kept; the build continues."
                    )
                    stream = LogStream.SYSTEM
                else:
                    return
            self._sequence += 1
            self._written += 1
            self._buffer.append(
                {
                    "deployment_id": self.deployment_id,
                    "sequence": self._sequence,
                    "stream": stream,
                    "step": step,
                    "message": text,
                    "created_at": datetime.now(UTC),
                }
            )

    def system(self, step: BuildStep | None, message: str) -> None:
        self.write(LogStream.SYSTEM, step, message)

    def output(self, step: BuildStep) -> callable:
        """A handler for a sandbox step's output lines."""

        def handle(stream: str, line: str) -> None:
            self.write(LogStream.STDERR if stream == "stderr" else LogStream.STDOUT, step, line)

        return handle

    def flush(self) -> None:
        with self._lock:
            batch, self._buffer = self._buffer, []
        if not batch:
            return
        try:
            with self._sessions() as db:
                db.execute(insert(BuildLog), batch)
                db.commit()
        except SQLAlchemyError:
            # The deployment may have been deleted with its project. The build stops when its
            # lease is gone; losing its last lines then does not matter.
            logger.warning("Could not store %s log lines of %s", len(batch), self.deployment_id)

    def _flush_loop(self) -> None:
        while not self._closed.wait(FLUSH_SECONDS):
            self.flush()

    def close(self) -> None:
        self._closed.set()
        self._thread.join(timeout=5)
        self.flush()
