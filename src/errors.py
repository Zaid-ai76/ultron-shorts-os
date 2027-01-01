"""Typed errors used by the upgraded worker pipeline."""


class UpgradeError(RuntimeError):
    """Base error for controlled pipeline failures."""


class StageFailure(UpgradeError):
    """A stage failed and the run should be recorded as failed."""


class PolicyViolation(UpgradeError):
    """A hard policy gate rejected an artifact."""


class StateConflict(UpgradeError):
    """Shared state changed concurrently and must not be overwritten."""

