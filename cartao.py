"""Regras do cartão de ônibus.

Aqui não há print() nem input(): só a lógica, para ser fácil de testar.
A interface de terminal fica em cartao_onibus.py.

Valores em dinheiro usam Decimal (nunca float) e sempre têm 2 casas.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Optional

CENTAVO = Decimal("0.01")
SALDO_INICIAL = Decimal("20.00")
PASSAGEM = Decimal("3.80")
RECARGA_MAXIMA = Decimal("500.00")
JANELA_INTEGRACAO = timedelta(hours=2)
MAX_HISTORICO = 500  # lançamentos guardados; os mais antigos são descartados
VERSAO_ARQUIVO = 1

TARIFAS = ("inteira", "meia")
TIPOS = ("viagem", "integracao", "recarga")


# --------------------------------------------------------------------------
# Erros
# --------------------------------------------------------------------------
class CartaoError(Exception):
    """Base de todos os erros deste módulo."""


class ValorInvalido(CartaoError):
    """Valor em dinheiro que não faz sentido (texto, negativo, infinito...)."""


class SaldoInsuficiente(CartaoError):
    def __init__(self, saldo: Decimal, valor: Decimal) -> None:
        super().__init__(
            f"Saldo insuficiente! Você tem {formatar(saldo)} "
            f"e a passagem custa {formatar(valor)}."
        )
        self.saldo = saldo
        self.valor = valor


class ArquivoInvalido(CartaoError):
    """O arquivo de saldo existe, mas está corrompido ou incoerente."""


# --------------------------------------------------------------------------
# Utilidades de dinheiro
# --------------------------------------------------------------------------
def formatar(valor: Decimal) -> str:
    """Transforma Decimal('16.2') em 'R$ 16,20' (padrão brasileiro)."""
    return f"R$ {valor:.2f}".replace(".", ",")


def plural(n: int, singular: str, plural_: str) -> str:
    """plural(1, 'viagem', 'viagens') -> '1 viagem'."""
    return f"{n} {singular if n == 1 else plural_}"


def parse_valor(texto: object) -> Decimal:
    """Converte texto como '10' ou '10,50' em Decimal com 2 casas.

    Rejeita lixo, Infinity, NaN e números grandes demais. Valores com mais de
    2 casas são arredondados para centavos (10,555 -> 10,56).
    """
    bruto = str(texto).strip().replace(",", ".")
    try:
        valor = Decimal(bruto)
        if not valor.is_finite():
            raise ValueError
        return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        # InvalidOperation também cobre números gigantes (1e30, 1e999999)
        raise ValorInvalido("Digite algo como 10 ou 10,50.") from None


def parse_recarga(texto: object) -> Decimal:
    """Como parse_valor, mas exige valor positivo e dentro do limite."""
    valor = parse_valor(texto)
    if valor <= 0:
        raise ValorInvalido("A recarga precisa ser maior que zero.")
    if valor > RECARGA_MAXIMA:
        raise ValorInvalido(f"O máximo por recarga é {formatar(RECARGA_MAXIMA)}.")
    return valor


# --------------------------------------------------------------------------
# Lançamentos (extrato)
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Lancamento:
    quando: datetime
    tipo: str  # "viagem" (paga), "integracao" (grátis) ou "recarga"
    tarifa: str  # "inteira" ou "meia"
    valor: Decimal  # sempre >= 0; o sinal vem do tipo
    saldo_apos: Decimal

    def para_dict(self) -> dict:
        return {
            "quando": self.quando.isoformat(timespec="seconds"),
            "tipo": self.tipo,
            "tarifa": self.tarifa,
            "valor": str(self.valor),
            "saldo_apos": str(self.saldo_apos),
        }

    @classmethod
    def de_dict(cls, dados: object) -> "Lancamento":
        try:
            if not isinstance(dados, dict):
                raise ValueError("lançamento não é um objeto")
            quando = datetime.fromisoformat(dados["quando"])
            if quando.tzinfo is None:
                quando = quando.astimezone()
            tipo, tarifa = dados["tipo"], dados["tarifa"]
            if tipo not in TIPOS or tarifa not in TARIFAS:
                raise ValueError("tipo ou tarifa desconhecidos")
            valor = _decimal_do_arquivo(dados["valor"])
            saldo_apos = _decimal_do_arquivo(dados["saldo_apos"])
        except (KeyError, TypeError, ValueError, InvalidOperation) as erro:
            raise ArquivoInvalido(f"lançamento inválido ({erro})") from None
        return cls(quando, tipo, tarifa, valor, saldo_apos)


def _decimal_do_arquivo(texto: object) -> Decimal:
    """Lê um valor do arquivo: precisa ser texto, finito, >= 0, com 2 casas."""
    if not isinstance(texto, str):
        raise ValueError("valor não é texto")
    valor = Decimal(texto)
    if not valor.is_finite() or valor < 0 or valor != valor.quantize(CENTAVO):
        raise ValueError(f"valor inválido: {texto!r}")
    return valor


# --------------------------------------------------------------------------
# O cartão
# --------------------------------------------------------------------------
def _agora_local() -> datetime:
    return datetime.now().astimezone()


class Cartao:
    def __init__(
        self,
        saldo: Decimal = SALDO_INICIAL,
        passagem: Decimal = PASSAGEM,
        tarifa: str = "inteira",
        historico: Optional[list[Lancamento]] = None,
        agora: Callable[[], datetime] = _agora_local,
    ) -> None:
        if passagem <= 0:
            raise ValorInvalido("A passagem precisa ser maior que zero.")
        if saldo < 0:
            raise ValorInvalido("O saldo não pode ser negativo.")
        if tarifa not in TARIFAS:
            raise ValueError(f"tarifa desconhecida: {tarifa!r}")
        self.saldo = saldo
        self.passagem = passagem
        self.tarifa = tarifa
        self.historico: list[Lancamento] = list(historico or [])
        self._agora = agora

    # ---- consultas ------------------------------------------------------
    def valor_da_tarifa(self, tarifa: Optional[str] = None) -> Decimal:
        """Preço da passagem: inteira = valor cheio, meia = metade."""
        tarifa = tarifa or self.tarifa
        if tarifa == "meia":
            return (self.passagem / 2).quantize(CENTAVO, rounding=ROUND_HALF_UP)
        return self.passagem

    def integracao_disponivel(self) -> bool:
        """True se a próxima viagem sai de graça.

        Vale quando a última viagem foi PAGA há no máximo 2 horas. Uma viagem
        de integração não gera outra integração (evita viajar de graça para
        sempre). Recargas no meio do caminho não atrapalham.
        """
        for lancamento in reversed(self.historico):
            if lancamento.tipo in ("viagem", "integracao"):
                if lancamento.tipo != "viagem":
                    return False
                decorrido = self._agora() - lancamento.quando
                return timedelta(0) <= decorrido <= JANELA_INTEGRACAO
        return False

    def viagens_possiveis(self) -> int:
        """Quantas viagens pagas o saldo atual cobre, na tarifa atual."""
        return int(self.saldo // self.valor_da_tarifa())

    # ---- operações ------------------------------------------------------
    def pagar_viagem(self) -> Lancamento:
        """Desconta a passagem (ou aplica a integração grátis)."""
        if self.integracao_disponivel():
            return self._registrar("integracao", Decimal("0.00"))
        valor = self.valor_da_tarifa()
        if self.saldo < valor:
            raise SaldoInsuficiente(self.saldo, valor)
        self.saldo -= valor
        return self._registrar("viagem", valor)

    def recarregar(self, valor: Decimal) -> Lancamento:
        """Soma uma recarga já validada (use parse_recarga antes)."""
        if valor <= 0 or valor > RECARGA_MAXIMA:
            raise ValorInvalido("Valor de recarga fora do permitido.")
        self.saldo += valor
        return self._registrar("recarga", valor)

    def trocar_tarifa(self, tarifa: str) -> None:
        if tarifa not in TARIFAS:
            raise ValueError(f"tarifa desconhecida: {tarifa!r}")
        self.tarifa = tarifa

    def _registrar(self, tipo: str, valor: Decimal) -> Lancamento:
        lancamento = Lancamento(
            quando=self._agora(),
            tipo=tipo,
            tarifa=self.tarifa,
            valor=valor,
            saldo_apos=self.saldo,
        )
        self.historico.append(lancamento)
        del self.historico[:-MAX_HISTORICO]
        return lancamento

    # ---- (de)serialização ----------------------------------------------
    def para_dict(self) -> dict:
        return {
            "versao": VERSAO_ARQUIVO,
            "saldo": str(self.saldo),
            "tarifa": self.tarifa,
            "historico": [l.para_dict() for l in self.historico],
        }

    @classmethod
    def de_dict(
        cls,
        dados: object,
        passagem: Decimal = PASSAGEM,
        agora: Callable[[], datetime] = _agora_local,
    ) -> "Cartao":
        """Reconstrói um cartão validando TUDO: o arquivo é entrada não confiável."""
        try:
            if not isinstance(dados, dict):
                raise ValueError("o arquivo não contém um objeto JSON")
            if dados.get("versao") != VERSAO_ARQUIVO:
                raise ValueError(f"versão não suportada: {dados.get('versao')!r}")
            saldo = _decimal_do_arquivo(dados["saldo"])
            tarifa = dados["tarifa"]
            if tarifa not in TARIFAS:
                raise ValueError(f"tarifa desconhecida: {tarifa!r}")
            bruto = dados["historico"]
            if not isinstance(bruto, list):
                raise ValueError("histórico não é uma lista")
            historico = [Lancamento.de_dict(item) for item in bruto]
        except ArquivoInvalido:
            raise
        except (KeyError, TypeError, ValueError, InvalidOperation) as erro:
            raise ArquivoInvalido(str(erro)) from None

        # O último lançamento precisa bater com o saldo gravado. Isso pega
        # edição manual descuidada (não é segurança: quem editar os dois
        # campos consistentemente passa. É um cartão de brinquedo!).
        if historico and historico[-1].saldo_apos != saldo:
            raise ArquivoInvalido(
                "o saldo não bate com o último lançamento do extrato"
            )
        return cls(saldo, passagem, tarifa, historico[-MAX_HISTORICO:], agora)


# --------------------------------------------------------------------------
# Arquivo de saldo
# --------------------------------------------------------------------------
def salvar(cartao: Cartao, caminho: Path) -> None:
    """Grava o cartão de forma atômica: nunca deixa um arquivo pela metade."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    fd, temporario = tempfile.mkstemp(
        dir=caminho.parent, prefix=caminho.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
            json.dump(cartao.para_dict(), arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, caminho)
    except BaseException:
        try:
            os.unlink(temporario)
        except OSError:
            pass
        raise


def carregar(
    caminho: Path,
    saldo_inicial: Decimal = SALDO_INICIAL,
    passagem: Decimal = PASSAGEM,
    agora: Callable[[], datetime] = _agora_local,
) -> tuple[Cartao, Optional[str]]:
    """Carrega o cartão do arquivo. Devolve (cartão, aviso_ou_None).

    - Arquivo inexistente: cartão novo com o saldo inicial.
    - Arquivo corrompido/incoerente: é movido para 'saldo.json.corrompido-...'
      (para você poder inspecionar) e começa um cartão novo, com aviso.
    - Erro de leitura (permissão etc.): propaga OSError. Não sobrescrevemos
      um arquivo que não conseguimos nem ler.
    """
    caminho = Path(caminho)
    if not caminho.exists():
        return Cartao(saldo_inicial, passagem, agora=agora), None

    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        return Cartao.de_dict(dados, passagem, agora), None
    except (ValueError, ArquivoInvalido) as erro:
        # ValueError cobre JSONDecodeError e UnicodeDecodeError
        carimbo = agora().strftime("%Y%m%d-%H%M%S")
        destino = caminho.with_name(f"{caminho.name}.corrompido-{carimbo}")
        os.replace(caminho, destino)
        aviso = (
            f"O arquivo de saldo estava inválido ({erro}). "
            f"Guardei uma cópia em {destino.name} e comecei um cartão novo."
        )
        return Cartao(saldo_inicial, passagem, agora=agora), aviso
