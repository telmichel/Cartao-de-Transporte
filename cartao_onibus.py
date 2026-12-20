"""Simulador de cartão de ônibus 🚌

Execute com:  python cartao_onibus.py
Ajuda:        python cartao_onibus.py --help

As regras ficam em cartao.py; aqui só há a conversa com o usuário.
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal
from pathlib import Path
from typing import Optional

from cartao import (
    PASSAGEM,
    RECARGA_MAXIMA,
    SALDO_INICIAL,
    TARIFAS,
    Cartao,
    CartaoError,
    Lancamento,
    SaldoInsuficiente,
    ValorInvalido,
    carregar,
    formatar,
    parse_recarga,
    parse_valor,
    plural,
    salvar,
)

ARQUIVO_PADRAO = Path(__file__).resolve().with_name("saldo.json")
LANCAMENTOS_NO_EXTRATO = 10

DESCRICAO = {"viagem": "Viagem", "integracao": "Integração", "recarga": "Recarga"}


# --------------------------------------------------------------------------
# Argumentos de linha de comando
# --------------------------------------------------------------------------
def _valor_arg(minimo_exclusivo: bool):
    def converter(texto: str) -> Decimal:
        try:
            valor = parse_valor(texto)
        except ValorInvalido as erro:
            raise argparse.ArgumentTypeError(f"valor inválido: {texto!r}. {erro}")
        if valor < 0 or (minimo_exclusivo and valor == 0):
            raise argparse.ArgumentTypeError(
                f"o valor precisa ser {'maior que' if minimo_exclusivo else 'pelo menos'} zero"
            )
        return valor

    return converter


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Simulador de cartão de ônibus. O saldo é guardado em arquivo "
        "entre uma execução e outra.",
    )
    parser.add_argument(
        "--passagem",
        type=_valor_arg(minimo_exclusivo=True),
        default=PASSAGEM,
        metavar="VALOR",
        help=f"preço da passagem inteira (padrão: {formatar(PASSAGEM)})",
    )
    parser.add_argument(
        "--saldo-inicial",
        type=_valor_arg(minimo_exclusivo=False),
        default=SALDO_INICIAL,
        metavar="VALOR",
        help=f"saldo de um cartão novo (padrão: {formatar(SALDO_INICIAL)}); "
        "ignorado se já existe saldo salvo",
    )
    parser.add_argument(
        "--arquivo",
        type=Path,
        default=ARQUIVO_PADRAO,
        metavar="CAMINHO",
        help=f"onde guardar o saldo (padrão: {ARQUIVO_PADRAO.name} ao lado do programa)",
    )
    parser.add_argument(
        "--sem-salvar",
        action="store_true",
        help="não lê nem grava arquivo: o saldo vale só nesta execução",
    )
    parser.add_argument(
        "--resetar",
        action="store_true",
        help="apaga o saldo salvo e começa um cartão novo",
    )
    return parser


# --------------------------------------------------------------------------
# Salvamento (nunca derruba o programa)
# --------------------------------------------------------------------------
class Salvador:
    def __init__(self, caminho: Optional[Path]) -> None:
        self.caminho = caminho
        self._avisou = False

    def __call__(self, cartao: Cartao) -> None:
        if self.caminho is None:
            return
        try:
            salvar(cartao, self.caminho)
        except OSError as erro:
            if not self._avisou:
                self._avisou = True
                print(
                    f"⚠️ Não consegui salvar o saldo ({erro.strerror or erro}). "
                    "Ele vale só nesta execução."
                )


# --------------------------------------------------------------------------
# Telas
# --------------------------------------------------------------------------
def mostrar_status(cartao: Cartao) -> None:
    viagens = plural(cartao.viagens_possiveis(), "viagem", "viagens")
    print(
        f"\n💳 Saldo: {formatar(cartao.saldo)} | tarifa {cartao.tarifa} "
        f"({formatar(cartao.valor_da_tarifa())}) | dá para fazer {viagens}"
    )
    if cartao.integracao_disponivel():
        print("🔁 Integração disponível: a próxima viagem sai de graça!")


def _linha_extrato(lancamento: Lancamento) -> str:
    quando = lancamento.quando.astimezone().strftime("%d/%m %H:%M")
    sinal = "+" if lancamento.tipo == "recarga" else "-"
    nome = DESCRICAO[lancamento.tipo]
    if lancamento.tipo != "recarga":
        nome += f" ({lancamento.tarifa})"
    return (
        f"{quando} | {nome:<22} | {sinal + formatar(lancamento.valor):>11} "
        f"| saldo {formatar(lancamento.saldo_apos)}"
    )


def mostrar_extrato(cartao: Cartao) -> None:
    if not cartao.historico:
        print("🧾 Ainda não há movimentações.")
        return
    recentes = cartao.historico[-LANCAMENTOS_NO_EXTRATO:]
    print(f"🧾 Extrato (últimos {len(recentes)} de {len(cartao.historico)}):")
    for lancamento in recentes:
        print("  " + _linha_extrato(lancamento))


def pagar(cartao: Cartao) -> None:
    try:
        lancamento = cartao.pagar_viagem()
    except SaldoInsuficiente as erro:
        print(f"❌ {erro}")
        return
    if lancamento.tipo == "integracao":
        print(f"🔁 Integração! Viagem grátis. Saldo atual: {formatar(cartao.saldo)}")
    else:
        print(f"✅ Passagem paga! Saldo atual: {formatar(cartao.saldo)}")


def recarregar(cartao: Cartao) -> None:
    texto = input(f"Quanto deseja recarregar? (máx. {formatar(RECARGA_MAXIMA)}) R$ ")
    try:
        cartao.recarregar(parse_recarga(texto))
    except ValorInvalido as erro:
        print(f"⚠️ Valor inválido. {erro}")
        return
    print(f"💰 Recarga feita! Saldo atual: {formatar(cartao.saldo)}")


def alternar_tarifa(cartao: Cartao) -> None:
    atual = TARIFAS.index(cartao.tarifa)
    cartao.trocar_tarifa(TARIFAS[(atual + 1) % len(TARIFAS)])
    print(
        f"🎫 Tarifa {cartao.tarifa}: passagem de {formatar(cartao.valor_da_tarifa())}."
    )


# --------------------------------------------------------------------------
# Programa
# --------------------------------------------------------------------------
def conversar(cartao: Cartao, salvar_cartao: Salvador) -> None:
    """Loop do menu. Ctrl+D / Ctrl+C encerram sem traceback."""
    try:
        while True:
            mostrar_status(cartao)
            opcao = input(
                "[Enter] pagar passagem | [r] recarregar | [e] extrato | "
                "[t] trocar tarifa | [s] sair: "
            ).strip().lower()

            if opcao == "":
                pagar(cartao)
                salvar_cartao(cartao)
            elif opcao == "r":
                recarregar(cartao)
                salvar_cartao(cartao)
            elif opcao == "e":
                mostrar_extrato(cartao)
            elif opcao == "t":
                alternar_tarifa(cartao)
                salvar_cartao(cartao)
            elif opcao == "s":
                break
            else:
                print("⚠️ Opção inválida.")
    except (EOFError, KeyboardInterrupt):
        print()  # Ctrl+D (fim da entrada) ou Ctrl+C: sai com elegância


def main(argv: Optional[list[str]] = None) -> int:
    args = criar_parser().parse_args(argv)

    # Evita erro de acentuação/emojis em consoles Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    caminho = None if args.sem_salvar else args.arquivo

    if args.resetar and caminho is not None:
        try:
            caminho.unlink(missing_ok=True)
            print("🧹 Saldo salvo apagado. Começando um cartão novo.")
        except OSError as erro:
            print(f"❌ Não consegui apagar {caminho}: {erro.strerror or erro}")
            return 1

    if caminho is None:
        cartao, aviso = Cartao(args.saldo_inicial, args.passagem), None
    else:
        try:
            cartao, aviso = carregar(caminho, args.saldo_inicial, args.passagem)
        except (OSError, CartaoError) as erro:
            print(f"❌ Não consegui ler {caminho}: {getattr(erro, 'strerror', None) or erro}")
            return 1

    print("🚌 Bem-vindo ao simulador de cartão de ônibus!")
    if aviso:
        print(f"⚠️ {aviso}")
    elif cartao.historico:
        print("💾 Saldo recuperado da última vez.")

    conversar(cartao, Salvador(caminho))

    print(f"👋 Até logo! Saldo final: {formatar(cartao.saldo)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
