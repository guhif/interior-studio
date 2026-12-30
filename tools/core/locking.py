"""Cross-process file locking to block concurrent project writes safely."""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


class ProjectLockError(RuntimeError):
    """Raised when another writer currently holds the project lock."""


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


@contextmanager
def acquire_project_lock(project_path: Path, timeout_sec: float = 0.25, stale_sec: float = 120.0):
    """Atomically acquire an exclusive `.write.lock` inside project state/."""
    state_dir = project_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_file = state_dir / ".write.lock"

    deadline = time.monotonic() + timeout_sec
    fd = None
    while True:
        try:
            fd = os.open(str(lock_file), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            payload = {
                "pid": os.getpid(),
                "acquired_at": time.time(),
            }
            os.write(fd, json.dumps(payload).encode("utf-8"))
            os.close(fd)
            fd = None
            break
        except FileExistsError:
            # Check for stale lock from dead process
            try:
                raw = json.loads(lock_file.read_text(encoding="utf-8"))
                holder_pid = int(raw.get("pid", -1))
                age = time.time() - float(raw.get("acquired_at", 0))
                if (holder_pid > 0 and not _pid_alive(holder_pid)) or age > stale_sec:
                    lock_file.unlink(missing_ok=True)
                    continue
            except Exception:
                pass

            if time.monotonic() >= deadline:
                holder = ""
                try:
                    holder = lock_file.read_text(encoding="utf-8").strip()
                except Exception:
                    pass
                raise ProjectLockError(
                    f"Concurrent write blocked: project lock is held ({lock_file.name}: {holder})"
                )
            time.sleep(0.05)

    try:
        yield lock_file
    finally:
        try:
            lock_file.unlink(missing_ok=True)
        except OSError:
            pass
