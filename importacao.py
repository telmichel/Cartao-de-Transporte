"""Importação do ``saldo.json`` das versões antigas do programa.

Aquelas versões guardavam o cartão em JSON, com dinheiro em REAIS escrito como
texto (``"16.20"``). O arquivo é entrada não confiável (pode ter sido editado
ou estar quebrado), então tudo é conferido, inclusive se o extrato "fecha":
cada saldo precisa ser o anterior mais ou menos o valor da movimentação.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from cartao import CartaoError, Lancamento, Tarifa, TipoLancamento

VERSAO_JSON_ANTIGO: Final = 1
_FORMATO_ANTIGO: Final = re.compile(r"\d{1,15}\.\d{2}", re.ASCII)  # até 15 dígitos: cabe no SQLite
_MAX_MOVIMENTOS: Final = 100_000


class ImportacaoInvalida(CartaoError):
    """O arquivo antigo está quebrado, incoerente ou não é um cartão deste programa."""


@dataclass(frozen=True)
class DadosAntigos:
    saldo_inicial: int  # centavos: o saldo ANTES da primeira movimentação guardada
    saldo: int  # centavos
    tarifa: Tarifa
    lancamentos: list[Lancamento]


def _centavos(valor: object, campo: str) -> int:
    """Lê texto no formato exato que as versões antigas gravavam: "16.20"."""
    if not isinstance(valor, str):
        raise ImportacaoInvalida(f'{campo}: esperava um texto como "16.20", veio {valor!r}')
    if not _FORMATO_ANTIGO.fullmatch(valor):
        raise ImportacaoInvalida(f"{campo}: valor inválido {valor!r} (esperado, por exemplo, \"16.20\")")
    return int(valor.replace(".", ""))


def _tarifa(valor: object) -> Tarifa:
    if valor == "inteira":
        return "inteira"
    if valor == "meia":
        return "meia"
    raise ImportacaoInvalida(f"tarifa desconhecida: {valor!r}")


def _tipo(valor: object) -> TipoLancamento:
    if valor == "viagem":
        return "viagem"
    if valor == "integracao":
        return "integracao"
    if valor == "recarga":
        return "recarga"
    raise ImportacaoInvalida(f"tipo de movimentação desconhecido: {valor!r}")


def _efeito(tipo: TipoLancamento, valor: int) -> int:
    """Quanto a movimentação muda o saldo (em centavos)."""
    if tipo == "viagem":
        return -valor
    if tipo == "recarga":
        return valor
    return 0


def _lancamento(item: object, numero: int) -> Lancamento:
    if not isinstance(item, dict):
        raise ImportacaoInvalida(f"movimentação {numero}: não é um objeto")
    try:
        texto_data = item["quando"]
        if not isinstance(texto_data, str):
            raise ValueError
        quando = datetime.fromisoformat(texto_data)
        if quando.tzinfo is None:
            quando = quando.astimezone()
        tipo, tarifa = _tipo(item["tipo"]), _tarifa(item["tarifa"])
        valor = _centavos(item["valor"], f"movimentação {numero}, valor")
        saldo_apos = _centavos(item["saldo_apos"], f"movimentação {numero}, saldo")
    except (KeyError, ValueError):
        raise ImportacaoInvalida(f"movimentação {numero}: campos faltando ou data inválida") from None
    if tipo == "integracao" and valor != 0:
        raise ImportacaoInvalida(f"movimentação {numero}: integração deveria custar zero")
    if tipo != "integracao" and valor == 0:
        raise ImportacaoInvalida(f"movimentação {numero}: valor zero em {tipo}")
    return Lancamento(quando, tipo, tarifa, valor, saldo_apos)


def interpretar(dados: object) -> DadosAntigos:
    """Valida o conteúdo já lido do JSON antigo e o converte para centavos."""
    if not isinstance(dados, dict):
        raise ImportacaoInvalida("o arquivo não contém um objeto JSON")
    if dados.get("versao") != VERSAO_JSON_ANTIGO:
        raise ImportacaoInvalida(f"versão não suportada: {dados.get('versao')!r}")
    saldo = _centavos(dados.get("saldo"), "saldo")
    tarifa = _tarifa(dados.get("tarifa"))
    bruto = dados.get("historico")
    if not isinstance(bruto, list):
        raise ImportacaoInvalida("o histórico não é uma lista")
    if len(bruto) > _MAX_MOVIMENTOS:
        raise ImportacaoInvalida("histórico grande demais")

    lancamentos = [_lancamento(item, i) for i, item in enumerate(bruto, start=1)]

    # O extrato precisa "fechar": cada saldo = saldo anterior + efeito da movimentação.
    for i, atual in enumerate(lancamentos[1:], start=2):
        esperado = lancamentos[i - 2].saldo_apos + _efeito(atual.tipo, atual.valor)
        if atual.saldo_apos != esperado:
            raise ImportacaoInvalida(f"movimentação {i}: o saldo não bate com a anterior")

    if not lancamentos:
        return DadosAntigos(saldo, saldo, tarifa, [])
    if lancamentos[-1].saldo_apos != saldo:
        raise ImportacaoInvalida("o saldo não bate com a última movimentação")
    primeira = lancamentos[0]
    inicial = primeira.saldo_apos - _efeito(primeira.tipo, primeira.valor)
    if inicial < 0:
        raise ImportacaoInvalida("o saldo antes da primeira movimentação ficaria negativo")
    return DadosAntigos(inicial, saldo, tarifa, lancamentos)


def ler_json_antigo(caminho: Path) -> DadosAntigos:
    """Lê e valida um ``saldo.json`` antigo. Erros de leitura (``OSError``) propagam."""
    try:
        conteudo = json.loads(caminho.read_text(encoding="utf-8"))
    except ValueError as erro:  # JSON quebrado ou bytes que não são UTF-8
        raise ImportacaoInvalida(f"não é um JSON válido ({erro})") from None
    return interpretar(conteudo)
