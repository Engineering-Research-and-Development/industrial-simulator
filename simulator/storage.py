"""Centralised storage configuration and safe filesystem helpers.

All persistent files (scenario JSON, checkpoints and saved runs) live below directories resolved
here, from (highest priority first) explicit arguments, ``SIM_SCENARIO_DIR`` /
``SIM_CHECKPOINT_DIR`` / ``SIM_RUN_DIR``, ``SIM_DATA_DIR`` (``<data>/scenarios``,
``<data>/checkpoints``, ``<data>/runs``) and finally the repository defaults used in local
development (``scenarios/``, ``checkpoints/``, ``runs/`` next to the package).

The built-in scenarios shipped with the code are copied (*seeded*) into the scenario directory when
it is a different directory, so that a persistent volume contains both the examples and the user's
own scenarios. Seeding never overwrites a file and does not resurrect a built-in the user deleted.

Every filesystem error is translated into a :class:`~simulator.errors.StorageError` subclass with an
actionable message instead of escaping as an anonymous HTTP 500.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Mapping

from .errors import NotFoundError, StorageError, StorageFullError, StoragePermissionError

log = logging.getLogger("simulator.storage")

ROOT = Path(__file__).resolve().parent.parent
BUILTIN_SCENARIO_DIR = ROOT / "scenarios"
DEFAULT_CHECKPOINT_DIR = ROOT / "checkpoints"
DEFAULT_RUN_DIR = ROOT / "runs"
SEED_MARKER = ".seeded-builtins"


def _uid_hint() -> str:
    getuid = getattr(os, "getuid", None)
    return f" (the server runs as uid {getuid()})" if getuid else ""


def _permission_hint(path: Path) -> str:
    return (f"make sure '{path}' is writable by the server process{_uid_hint()}. In Docker, mount a volume at "
            "SIM_DATA_DIR (default /data); for a bind mount run `chown -R 10001 <host dir>` or start the "
            "container with `--user $(id -u):$(id -g)`. Locally, set SIM_DATA_DIR to a writable directory.")


@contextmanager
def fs_errors(action: str, path: Path) -> Iterator[None]:
    """Translate ``OSError`` raised while performing ``action`` on ``path`` into a ``StorageError``."""
    try:
        yield
    except StorageError:
        raise
    except PermissionError as exc:
        raise StoragePermissionError(f"cannot {action}: permission denied on '{path}'",
                                     hint=_permission_hint(path), path=str(path)) from exc
    except FileNotFoundError as exc:
        raise NotFoundError(f"cannot {action}: '{path}' does not exist") from exc
    except OSError as exc:
        reason = exc.strerror or str(exc) or type(exc).__name__
        if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)):
            raise StorageFullError(f"cannot {action}: no space left on device for '{path}'",
                                   hint="free disk space or enlarge the data volume", path=str(path)) from exc
        if exc.errno == errno.EROFS:
            raise StoragePermissionError(f"cannot {action}: '{path}' is on a read-only filesystem",
                                         hint=_permission_hint(path), path=str(path)) from exc
        raise StorageError(f"cannot {action} '{path}': {reason}", path=str(path)) from exc


def _read_umask() -> int:
    mask = os.umask(0o022)
    os.umask(mask)
    return mask


# mkstemp creates files as 0600; saved files must honour the umask like a plain open() would.
_FILE_MODE = 0o666 & ~_read_umask()


def atomic_write(path: Path, data: bytes | str, *, action: str) -> Path:
    """Write ``data`` to ``path`` atomically (unique temp file + fsync + rename); never leaves partial files."""
    payload = data.encode("utf-8") if isinstance(data, str) else data
    with fs_errors(action, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, _FILE_MODE)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return path


def check_writable(directory: Path) -> str | None:
    """Create ``directory`` if needed and probe it with a temp file. Returns an error message or None."""
    try:
        with fs_errors("prepare storage directory", directory):
            directory.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=directory, prefix=".write-test-", suffix=".tmp")
            os.close(fd)
            os.unlink(tmp)
    except (StorageError, NotFoundError) as exc:
        hint = getattr(exc, "hint", "")
        return f"{exc}{' – ' + hint if hint else ''}"
    return None


@dataclass
class StorageConfig:
    scenario_dir: Path
    checkpoint_dir: Path
    run_dir: Path
    builtin_scenario_dir: Path = BUILTIN_SCENARIO_DIR
    data_dir: Path | None = None
    problems: dict[str, str] = field(default_factory=dict)

    @classmethod
    def resolve(cls, *, data_dir: str | os.PathLike | None = None, scenario_dir: str | os.PathLike | None = None,
                checkpoint_dir: str | os.PathLike | None = None, run_dir: str | os.PathLike | None = None,
                env: Mapping[str, str] | None = None) -> "StorageConfig":
        env = os.environ if env is None else env

        def pick(explicit, var: str, sub: str, default: Path) -> Path:
            value = explicit or env.get(var) or None
            if value:
                return Path(value).expanduser().resolve()
            return (data / sub) if data else default

        raw = data_dir or env.get("SIM_DATA_DIR") or None
        data = Path(raw).expanduser().resolve() if raw else None
        return cls(scenario_dir=pick(scenario_dir, "SIM_SCENARIO_DIR", "scenarios", BUILTIN_SCENARIO_DIR),
                   checkpoint_dir=pick(checkpoint_dir, "SIM_CHECKPOINT_DIR", "checkpoints", DEFAULT_CHECKPOINT_DIR),
                   run_dir=pick(run_dir, "SIM_RUN_DIR", "runs", DEFAULT_RUN_DIR), data_dir=data)

    def prepare(self) -> "StorageConfig":
        """Create the directories, seed built-in scenarios and record any problem (logged, not fatal)."""
        self.problems = {}
        for key, d in (("scenarios", self.scenario_dir), ("checkpoints", self.checkpoint_dir),
                       ("runs", self.run_dir)):
            problem = check_writable(d)
            if problem:
                self.problems[key] = problem
                log.error("storage directory for %s is not usable: %s", key, problem)
        if "scenarios" not in self.problems:
            try:
                seeded = seed_builtin_scenarios(self.builtin_scenario_dir, self.scenario_dir)
                if seeded:
                    log.info("seeded built-in scenarios into %s: %s", self.scenario_dir, ", ".join(seeded))
            except StorageError as exc:
                self.problems["scenarios"] = f"{exc}{' – ' + exc.hint if exc.hint else ''}"
                log.error("cannot seed built-in scenarios: %s", self.problems["scenarios"])
        return self

    def info(self) -> dict:
        """Directories and a live writability check (no side effects) plus problems found by ``prepare``."""
        dirs = {"scenarios": self.scenario_dir, "checkpoints": self.checkpoint_dir, "runs": self.run_dir}

        def writable(d: Path) -> bool:
            while not d.exists() and d.parent != d:
                d = d.parent
            return os.access(d, os.W_OK | os.X_OK)

        return {"data_dir": str(self.data_dir) if self.data_dir else None,
                **{f"{k}_dir": str(v) for k, v in dirs.items()},
                "writable": {k: k not in self.problems and writable(v) for k, v in dirs.items()},
                "problems": dict(self.problems)}


def seed_builtin_scenarios(builtin_dir: Path, target_dir: Path) -> list[str]:
    """Copy built-in scenario files missing from ``target_dir``. Each built-in is seeded at most once."""
    if not builtin_dir.is_dir() or builtin_dir.resolve() == target_dir.resolve():
        return []
    marker = target_dir / SEED_MARKER
    done: set[str] = set()
    with fs_errors("read the seed marker", marker):
        if marker.is_file():
            try:
                done = set(json.loads(marker.read_text(encoding="utf-8")))
            except (ValueError, TypeError):
                done = set()
    seeded = []
    for src in sorted(builtin_dir.glob("*.json")):
        sid = src.stem
        if sid in done:
            continue
        dst = target_dir / src.name
        if not dst.exists():
            with fs_errors(f"seed built-in scenario '{sid}'", dst):
                shutil.copyfile(src, dst)
            seeded.append(sid)
        done.add(sid)
    atomic_write(marker, json.dumps(sorted(done)) + "\n", action="write the seed marker")
    return seeded
