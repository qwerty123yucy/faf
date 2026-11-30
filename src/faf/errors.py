"""Diagnostic collection and operational error types."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Problems:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def error(self, message: str) -> None:
        self.errors.append(message)

    def warning(self, message: str) -> None:
        self.warnings.append(message)

    def extend(self, other: "Problems") -> None:
        self.errors.extend(other.errors)
        self.warnings.extend(other.warnings)

    @property
    def ok(self) -> bool:
        return not self.errors


class AssuranceError(RuntimeError):
    """Operational error preventing trusted validation or release execution."""
