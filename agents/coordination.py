"""Process-lifetime advisory lock for a shared local studio directory."""

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, TypeVar

T = TypeVar("T")


class StudioBusy(RuntimeError):
    pass


@contextmanager
def studio_run_lock(output_dir: Path) -> Iterator[None]:
    """Fail immediately if another process owns this studio's local lock."""
    output_dir.mkdir(parents=True, exist_ok=True)
    # Keep the file in place. The OS releases the lock when the process exits.
    with (output_dir / ".studio.lock").open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise StudioBusy("Another studio process is using this output directory.") from exc
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StudioBusy("Another studio process is using this output directory.") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def run_studio_task(output_dir: Path, task: Callable[..., T], *args, **kwargs) -> T:
    try:
        with studio_run_lock(output_dir):
            if (output_dir / "studio_sync_conflict.json").exists():
                raise SystemExit("Unresolved studio sync conflict. Review local and cloud state before removing studio_sync_conflict.json.")
            return task(*args, **kwargs)
    except StudioBusy as exc:
        raise SystemExit(str(exc)) from exc
