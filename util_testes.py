"""Ajudantes compartilhados pelos testes (este arquivo não contém testes)."""

from datetime import datetime, timedelta, timezone


class Relogio:
    """Relógio falso: o teste controla o tempo."""

    def __init__(self) -> None:
        self.agora = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.agora

    def avancar(self, **kwargs: float) -> None:
        self.agora += timedelta(**kwargs)
