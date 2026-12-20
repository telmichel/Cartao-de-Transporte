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


# Arquivo REAL gerado pelo código das versões antigas (valores em reais, como texto).
JSON_ANTIGO = """{
  "versao": 1,
  "saldo": "24.80",
  "tarifa": "meia",
  "historico": [
    {"quando": "2026-12-20T09:00:00+00:00", "tipo": "viagem", "tarifa": "inteira",
     "valor": "3.80", "saldo_apos": "16.20"},
    {"quando": "2026-12-20T09:30:00+00:00", "tipo": "integracao", "tarifa": "meia",
     "valor": "0.00", "saldo_apos": "16.20"},
    {"quando": "2026-12-20T12:30:00+00:00", "tipo": "viagem", "tarifa": "meia",
     "valor": "1.90", "saldo_apos": "14.30"},
    {"quando": "2026-12-20T12:30:00+00:00", "tipo": "recarga", "tarifa": "meia",
     "valor": "10.50", "saldo_apos": "24.80"}
  ]
}
"""
