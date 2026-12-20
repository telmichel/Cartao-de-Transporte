"""Regras do cartão de ônibus (domínio puro).

Aqui não há print, input nem banco de dados: só regras, fáceis de testar.
Todo dinheiro é um ``int`` em CENTAVOS (R$ 3,80 = 380). Nunca float.

A tela fica em cartao_onibus.py e o armazenamento em armazenamento.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Final, Literal, Optional

Tarifa = Literal["inteira", "meia"]
TipoLancamento = Literal["viagem", "integracao", "recarga"]

SALDO_INICIAL: Final = 2_000  # R$ 20,00
PASSAGEM: Final = 380  # R$ 3,80
MAX_RECARGA: Final = 50_000  # R$ 500,00 por recarga
MAX_SALDO: Final = 200_000  # R$ 2.000,00 no cartão
JANELA_INTEGRACAO: Final = timedelta(hours=2)

_MILHAR_BR: Final = re.compile(r"(\d{1,3}(?:\.\d{3})+),(\d{1,2})", re.ASCII)
_SIMPLES: Final = re.compile(r"(\d+)(?:[,.](\d{1,2}))?", re.ASCII)


# --------------------------------------------------------------------------
# Erros
# --------------------------------------------------------------------------
class CartaoError(Exception):
    """Base de todos os erros esperados do programa."""


class ValorInvalido(CartaoError, ValueError):
    """Valor em dinheiro malformado, nulo ou negativo."""


class LimiteExcedido(CartaoError, ValueError):
    """A operação passaria de um teto (por recarga ou de saldo)."""


class SaldoInsuficiente(CartaoError):
    def __init__(self, saldo: int, valor: int) -> None:
        super().__init__(
            f"Saldo insuficiente! Você tem {em_reais(saldo)} "
            f"e a passagem custa {em_reais(valor)}."
        )
        self.saldo = saldo
        self.valor = valor


# --------------------------------------------------------------------------
# Dinheiro
# --------------------------------------------------------------------------
def _inteiro(valor: object, nome: str) -> int:
    """Erro de programação (não de usuário): só int puro, nunca bool/float."""
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise TypeError(f"'{nome}' deve ser int em centavos, recebido {type(valor).__name__}.")
    return valor


def em_reais(centavos: int) -> str:
    """Formata centavos no padrão brasileiro: 123456 -> 'R$ 1.234,56'."""
    _inteiro(centavos, "centavos")
    sinal = "-" if centavos < 0 else ""
    reais, resto = divmod(abs(centavos), 100)
    return f"{sinal}R$ {reais:,}".replace(",", ".") + f",{resto:02d}"


def converter_para_centavos(texto: str) -> int:
    """Converte o que o usuário digitou em centavos, sem ambiguidade.

    Aceita ``10``, ``10,5``, ``10,50``, ``10.50``, ``R$ 25,90`` e o formato
    brasileiro com milhar ``1.000,00``. Recusa o que é ambíguo ou perigoso:
    ``1.000`` (mil ou um real?), frações de centavo (``0,006``), ``1e5``,
    ``inf``/``nan``, sinais (``-10``) e dígitos de outros alfabetos.
    """
    if not isinstance(texto, str):
        raise TypeError(f"Esperado texto, recebido {type(texto).__name__}.")
    limpo = texto.strip()
    if limpo[:2].upper() == "R$":
        limpo = limpo[2:].strip()

    for padrao, milhar in ((_MILHAR_BR, True), (_SIMPLES, False)):
        encontrado = padrao.fullmatch(limpo)
        if encontrado is None:
            continue
        reais_txt, centavos_txt = encontrado.group(1), encontrado.group(2) or ""
        if milhar:
            reais_txt = reais_txt.replace(".", "")
        try:
            return int(reais_txt) * 100 + int(centavos_txt.ljust(2, "0"))
        except ValueError:  # número gigante (limite de dígitos do int)
            break
    raise ValorInvalido("Formato inválido. Digite valores como 10, 10,50 ou 1.000,00.")


def validar_passagem(centavos: int) -> int:
    _inteiro(centavos, "passagem")
    if centavos <= 0:
        raise ValorInvalido("A passagem precisa ser maior que zero.")
    if centavos > MAX_SALDO:
        raise LimiteExcedido(f"A passagem não pode passar de {em_reais(MAX_SALDO)}.")
    return centavos


def validar_saldo_inicial(centavos: int) -> int:
    _inteiro(centavos, "saldo inicial")
    if centavos < 0:
        raise ValorInvalido("O saldo inicial não pode ser negativo.")
    if centavos > MAX_SALDO:
        raise LimiteExcedido(f"O saldo inicial não pode passar de {em_reais(MAX_SALDO)}.")
    return centavos


def plural(n: int, singular: str, plural_: str) -> str:
    """plural(1, 'viagem', 'viagens') -> '1 viagem'."""
    return f"{n} {singular if n == 1 else plural_}"


# --------------------------------------------------------------------------
# Lançamentos (extrato)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Lancamento:
    quando: datetime
    tipo: TipoLancamento  # "viagem" (paga), "integracao" (grátis) ou "recarga"
    tarifa: Tarifa
    valor: int  # centavos, sempre >= 0; o sinal vem do tipo
    saldo_apos: int  # centavos


def agora_local() -> datetime:
    return datetime.now().astimezone()


# --------------------------------------------------------------------------
# O cartão
# --------------------------------------------------------------------------
class Cartao:
    """Estado do cartão e regras. Não sabe gravar em lugar nenhum.

    Cada operação cria ``Lancamento`` em ``self.novos``; quem guarda o cartão
    (armazenamento.py) grava esses lançamentos na mesma transação em que leu
    o saldo, e é isso que evita perder viagens com dois programas abertos.
    """

    def __init__(
        self,
        saldo: int = SALDO_INICIAL,
        passagem: int = PASSAGEM,
        tarifa: Tarifa = "inteira",
        ultima_viagem: Optional[Lancamento] = None,
        *,
        max_recarga: int = MAX_RECARGA,
        max_saldo: int = MAX_SALDO,
        agora: Callable[[], datetime] = agora_local,
    ) -> None:
        _inteiro(saldo, "saldo")
        _inteiro(max_recarga, "max_recarga")
        _inteiro(max_saldo, "max_saldo")
        if saldo < 0:
            raise ValorInvalido("O saldo não pode ser negativo.")
        if max_recarga <= 0 or max_saldo <= 0:
            raise ValorInvalido("Os limites precisam ser maiores que zero.")
        self.saldo = saldo
        self.passagem = validar_passagem(passagem)
        self.tarifa: Tarifa = tarifa
        self.max_recarga = max_recarga
        self.max_saldo = max_saldo
        self.novos: list[Lancamento] = []
        self._ultima_viagem = ultima_viagem
        self._agora = agora

    # ---- consultas ------------------------------------------------------
    def valor_da_tarifa(self, tarifa: Optional[Tarifa] = None) -> int:
        """Inteira = valor cheio; meia = metade, arredondando o centavo para cima."""
        if (tarifa or self.tarifa) == "meia":
            return (self.passagem + 1) // 2
        return self.passagem

    def integracao_disponivel(self) -> bool:
        """True se a próxima viagem sai de graça.

        Vale quando a última viagem foi PAGA há no máximo 2 horas. Uma viagem
        de integração não gera outra (senão viajaria de graça para sempre), e
        recargas no meio do caminho não atrapalham.
        """
        ultima = self._ultima_viagem
        if ultima is None or ultima.tipo != "viagem":
            return False
        decorrido = self._agora() - ultima.quando
        return timedelta(0) <= decorrido <= JANELA_INTEGRACAO

    def viagens_possiveis(self) -> int:
        """Quantas viagens pagas o saldo cobre, na tarifa atual."""
        return self.saldo // self.valor_da_tarifa()

    def faltam(self) -> int:
        """Centavos que faltam para a próxima viagem (0 se já dá para ir)."""
        if self.integracao_disponivel():
            return 0
        return max(0, self.valor_da_tarifa() - self.saldo)

    # ---- operações ------------------------------------------------------
    def pagar_viagem(self) -> Lancamento:
        """Desconta a passagem (ou aplica a integração grátis)."""
        if self.integracao_disponivel():
            return self._registrar("integracao", 0)
        valor = self.valor_da_tarifa()
        if self.saldo < valor:
            raise SaldoInsuficiente(self.saldo, valor)
        self.saldo -= valor
        return self._registrar("viagem", valor)

    def recarregar(self, valor: int) -> Lancamento:
        """Soma uma recarga, respeitando o teto por recarga e o teto de saldo."""
        _inteiro(valor, "valor")
        if valor <= 0:
            raise ValorInvalido("A recarga precisa ser maior que zero.")
        if valor > self.max_recarga:
            raise LimiteExcedido(f"O máximo por recarga é {em_reais(self.max_recarga)}.")
        if self.saldo + valor > self.max_saldo:
            cabe = max(0, self.max_saldo - self.saldo)
            raise LimiteExcedido(
                f"O saldo máximo do cartão é {em_reais(self.max_saldo)}. "
                f"Agora só cabem mais {em_reais(cabe)}."
            )
        self.saldo += valor
        return self._registrar("recarga", valor)

    def trocar_tarifa(self, tarifa: Tarifa) -> None:
        self.tarifa = tarifa

    def _registrar(self, tipo: TipoLancamento, valor: int) -> Lancamento:
        lancamento = Lancamento(self._agora(), tipo, self.tarifa, valor, self.saldo)
        self.novos.append(lancamento)
        if tipo != "recarga":
            self._ultima_viagem = lancamento
        return lancamento
