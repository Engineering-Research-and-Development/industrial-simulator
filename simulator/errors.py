"""Error types shared by the engine and the API layer."""


class SimulatorError(Exception):
    """Base class for all simulator errors."""

    status_code = 400


class ValidationError(SimulatorError):
    """Invalid configuration or request payload."""

    status_code = 422


class NotFoundError(SimulatorError):
    """Unknown identifier."""

    status_code = 404


class ConflictError(SimulatorError):
    """Operation not possible in the current state (e.g. would lose products)."""

    status_code = 409


class StorageError(SimulatorError):
    """A filesystem operation on scenario, checkpoint or run storage failed.

    ``hint`` tells the operator how to fix the problem (returned to API clients)."""

    status_code = 500

    def __init__(self, message: str, *, hint: str = "", path: str | None = None) -> None:
        super().__init__(message)
        self.hint = hint
        self.path = path


class StoragePermissionError(StorageError):
    """The storage directory is not readable/writable by the server process."""

    status_code = 503


class StorageFullError(StorageError):
    """No space left on the storage device (or quota exceeded)."""

    status_code = 507
