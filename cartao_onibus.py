"""Simulador de cartão de ônibus 🚌

Execute com:  python cartao_onibus.py
Ajuda:        python cartao_onibus.py --help

As regras ficam em cartao.py e o armazenamento (SQLite) em armazenamento.py;
aqui só há a conversa com o usuário.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable, Optional, Sequence

from armazenamento import ArmazenamentoError, Repositorio, abrir
from importacao import ler_json_antigo
from cartao import (
    MAX_RECARGA,
    PASSAGEM,
    SALDO_INICIAL,
    Cartao,
    CartaoError,
    Lancamento,
    Tarifa,
    converter_para_centavos,
    em_reais,
    plural,
    validar_passagem,
    validar_saldo_inicial,
)

Entrada = Callable[[str], str]
Saida = Callable[[str], None]

ARQUIVO_PADRAO = Path(__file__).resolve().with_name("cartao.sqlite3")
ARQUIVO_LEGADO = Path(__file__).resolve().with_name("saldo.json")  # formato das versões antigas
LANCAMENTOS_NO_EXTRATO = 10

DESCRICAO = {"viagem": "Viagem", "integracao": "Integração", "recarga": "Recarga"}
PROXIMA_TARIFA: dict[Tarifa, Tarifa] = {"inteira": "meia", "meia": "inteira"}


# --------------------------------------------------------------------------
# Argumentos de linha de comando
# --------------------------------------------------------------------------
def _valor_arg(validar: Callable[[int], int]) -> Callable[[str], int]:
    def converter(texto: str) -> int:
        try:
            return validar(converter_para_centavos(texto))
        except CartaoError as erro:
            raise argparse.ArgumentTypeError(f"{texto!r}: {erro}") from None

    return converter


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Simulador de cartão de ônibus. O saldo é guardado num arquivo "
        "SQLite entre uma execução e outra.",
    )
    parser.add_argument(
        "--passagem",
        type=_valor_arg(validar_passagem),
        default=PASSAGEM,
        metavar="VALOR",
        help=f"preço da passagem inteira (padrão: {em_reais(PASSAGEM)})",
    )
    parser.add_argument(
        "--saldo-inicial",
        type=_valor_arg(validar_saldo_inicial),
        default=SALDO_INICIAL,
        metavar="VALOR",
        help=f"saldo de um cartão NOVO (padrão: {em_reais(SALDO_INICIAL)}); "
        "ignorado se já existe cartão salvo",
    )
    parser.add_argument(
        "--arquivo",
        type=Path,
        default=ARQUIVO_PADRAO,
        metavar="CAMINHO",
        help=f"onde guardar o cartão (padrão: {ARQUIVO_PADRAO.name} ao lado do programa)",
    )
    parser.add_argument(
        "--sem-salvar",
        action="store_true",
        help="não usa arquivo: o cartão vale só nesta execução",
    )
    parser.add_argument(
        "--resetar",
        action="store_true",
        help="apaga o cartão salvo e começa um novo",
    )
    parser.add_argument(
        "--importar-json",
        nargs="?",
        const=ARQUIVO_LEGADO,
        default=None,
        type=Path,
        metavar="CAMINHO",
        help=f"traz o saldo e o extrato de um {ARQUIVO_LEGADO.name} das versões antigas "
        f"(sem CAMINHO, usa o {ARQUIVO_LEGADO.name} ao lado do programa). Só funciona "
        "num cartão sem movimentações; depois de importar e conferir, o arquivo antigo "
        "é apagado (veja --manter-json)",
    )
    parser.add_argument(
        "--manter-json",
        action="store_true",
        help="com --importar-json: não apaga o arquivo antigo depois de importar",
    )
    return parser


# --------------------------------------------------------------------------
# Telas
# --------------------------------------------------------------------------
def mostrar_status(cartao: Cartao, saida: Saida) -> None:
    viagens = plural(cartao.viagens_possiveis(), "viagem", "viagens")
    saida(
        f"\n💳 Saldo: {em_reais(cartao.saldo)} | tarifa {cartao.tarifa} "
        f"({em_reais(cartao.valor_da_tarifa())}) | dá para fazer {viagens}"
    )
    if cartao.integracao_disponivel():
        saida("🔁 Integração disponível: a próxima viagem sai de graça!")
    elif cartao.faltam() > 0:
        saida(f"⚠️ Saldo insuficiente para a próxima viagem. Faltam {em_reais(cartao.faltam())}.")


def _linha_extrato(lancamento: Lancamento) -> str:
    quando = lancamento.quando.astimezone().strftime("%d/%m %H:%M")
    sinal = "+" if lancamento.tipo == "recarga" else "-"
    nome = DESCRICAO[lancamento.tipo]
    if lancamento.tipo != "recarga":
        nome += f" ({lancamento.tarifa})"
    return (
        f"{quando} | {nome:<22} | {sinal + em_reais(lancamento.valor):>13} "
        f"| saldo {em_reais(lancamento.saldo_apos)}"
    )


def mostrar_extrato(repo: Repositorio, saida: Saida) -> None:
    recentes, total = repo.extrato(LANCAMENTOS_NO_EXTRATO)
    if not recentes:
        saida("🧾 Ainda não há movimentações.")
        return
    saida(f"🧾 Extrato (últimos {len(recentes)} de {total}):")
    for lancamento in recentes:
        saida("  " + _linha_extrato(lancamento))


# --------------------------------------------------------------------------
# Ações (cada uma é uma transação no banco)
# --------------------------------------------------------------------------
def pagar(repo: Repositorio, saida: Saida) -> None:
    try:
        lancamento = repo.executar(lambda cartao: cartao.pagar_viagem())
    except CartaoError as erro:  # saldo insuficiente ou banco indisponível
        saida(f"❌ {erro}")
        return
    if lancamento.tipo == "integracao":
        saida(f"🔁 Integração! Viagem grátis. Saldo atual: {em_reais(lancamento.saldo_apos)}")
    else:
        saida(f"✅ Passagem paga! Saldo atual: {em_reais(lancamento.saldo_apos)}")


def recarregar(repo: Repositorio, entrada: Entrada, saida: Saida) -> None:
    """Pede o valor até ser válido; Enter vazio cancela."""
    while True:
        texto = entrada(f"Quanto deseja recarregar? (máx. {em_reais(MAX_RECARGA)}, Enter cancela) R$ ")
        if not texto.strip():
            saida("Recarga cancelada.")
            return
        try:
            valor = converter_para_centavos(texto)
            lancamento = repo.executar(lambda cartao: cartao.recarregar(valor))
        except ArmazenamentoError as erro:
            saida(f"❌ {erro}")
            return
        except CartaoError as erro:
            saida(f"⚠️ {erro}")
            continue
        saida(f"💰 Recarga feita! Saldo atual: {em_reais(lancamento.saldo_apos)}")
        return


def alternar_tarifa(repo: Repositorio, saida: Saida) -> None:
    def operacao(cartao: Cartao) -> tuple[Tarifa, int]:
        cartao.trocar_tarifa(PROXIMA_TARIFA[cartao.tarifa])
        return cartao.tarifa, cartao.valor_da_tarifa()

    try:
        tarifa, valor = repo.executar(operacao)
    except CartaoError as erro:
        saida(f"❌ {erro}")
        return
    saida(f"🎫 Tarifa {tarifa}: passagem de {em_reais(valor)}.")


# --------------------------------------------------------------------------
# Programa
# --------------------------------------------------------------------------
def conversar(repo: Repositorio, entrada: Entrada, saida: Saida) -> None:
    """Loop do menu. Ctrl+D / Ctrl+C encerram sem traceback."""
    try:
        while True:
            try:
                mostrar_status(repo.carregar(), saida)
            except CartaoError as erro:
                saida(f"❌ {erro}")
                return
            opcao = entrada(
                "[Enter] pagar passagem | [r] recarregar | [e] extrato | "
                "[t] trocar tarifa | [s] sair: "
            ).strip().lower()

            if opcao in ("", "p", "pagar"):
                pagar(repo, saida)
            elif opcao in ("r", "recarregar"):
                recarregar(repo, entrada, saida)
            elif opcao in ("e", "extrato"):
                try:
                    mostrar_extrato(repo, saida)
                except CartaoError as erro:
                    saida(f"❌ {erro}")
            elif opcao in ("t", "tarifa"):
                alternar_tarifa(repo, saida)
            elif opcao in ("s", "sair"):
                return
            else:
                saida("⚠️ Opção inválida.")
    except (EOFError, KeyboardInterrupt):
        saida("")  # Ctrl+D (fim da entrada) ou Ctrl+C: sai com elegância


def executar_cli(
    repo: Repositorio,
    *,
    entrada: Optional[Entrada] = None,
    saida: Optional[Saida] = None,
    aviso: Optional[str] = None,
) -> None:
    # Resolvidos aqui (e não como valor padrão) para pegar o input/print atuais:
    # um padrão `= input` ficaria preso ao input de quando a função foi definida.
    entrada = entrada or input
    saida = saida or print
    saida("🚌 Bem-vindo ao simulador de cartão de ônibus!")
    if aviso:
        saida(f"⚠️ {aviso}")
    else:
        try:
            if repo.extrato(1)[1] > 0:
                saida("💾 Saldo recuperado da última vez.")
        except CartaoError:
            pass  # o loop abaixo mostra o problema, se houver

    conversar(repo, entrada, saida)

    try:
        saida(f"👋 Até logo! Saldo final: {em_reais(repo.carregar().saldo)}")
    except CartaoError:
        saida("👋 Até logo!")


def importar_json(repo: Repositorio, origem: Path, saida: Saida, *, apagar: bool = False) -> None:
    """Traz um saldo.json antigo para o cartão e, se pedido, apaga o arquivo antigo.

    O arquivo só é apagado depois de importar E de reler o cartão no banco e
    conferir saldo e quantidade de movimentações. Se algo falhar, ele fica.
    """
    dados = ler_json_antigo(origem)
    repo.importar(dados.saldo_inicial, dados.tarifa, dados.lancamentos)
    if repo.carregar().saldo != dados.saldo or repo.extrato(1)[1] != len(dados.lancamentos):
        raise ArmazenamentoError(
            "a conferência depois de importar falhou. O arquivo antigo foi mantido."
        )
    resumo = (
        f"📥 Importei {plural(len(dados.lancamentos), 'movimentação', 'movimentações')} "
        f"de {origem.name} | saldo: {em_reais(dados.saldo)} | tarifa {dados.tarifa}."
    )
    if not apagar:
        saida(f"{resumo} O arquivo antigo foi mantido.")
        return
    try:
        origem.unlink()
    except OSError as erro:
        saida(f"{resumo} Não consegui apagar o arquivo antigo ({erro.strerror or erro}); ele foi mantido.")
    else:
        saida(f"{resumo} Conferi tudo e apaguei o arquivo antigo (os dados já estão no cartão).")


def _apagar_cartao(caminho: Path) -> None:
    for arquivo in (caminho, caminho.with_name(caminho.name + "-journal")):
        arquivo.unlink(missing_ok=True)


def _cartao_vazio(repo: Repositorio) -> bool:
    try:
        return repo.extrato(1)[1] == 0
    except CartaoError:
        return False


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = criar_parser().parse_args(argv)

    # Evita erro de acentuação/emojis em consoles Windows
    reconfigurar = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigurar):
        try:
            reconfigurar(encoding="utf-8")
        except (OSError, ValueError):
            pass

    caminho: Optional[Path] = None if args.sem_salvar else args.arquivo

    try:
        if args.resetar and caminho is not None:
            _apagar_cartao(caminho)
            print("🧹 Cartão salvo apagado. Começando um cartão novo.")
        repo, aviso = abrir(caminho, saldo_inicial=args.saldo_inicial, passagem=args.passagem)
    except (OSError, CartaoError) as erro:
        print(f"❌ Não consegui abrir o cartão: {getattr(erro, 'strerror', None) or erro}")
        return 1

    with repo:
        if args.importar_json is not None:
            try:
                apagar = not args.manter_json and caminho is not None
                importar_json(repo, args.importar_json, print, apagar=apagar)
                if args.sem_salvar and not args.manter_json:
                    print("ℹ️ Como --sem-salvar não grava o cartão, o arquivo antigo foi mantido.")
            except (OSError, CartaoError) as erro:
                print(f"❌ Não consegui importar: {getattr(erro, 'strerror', None) or erro}")
                return 1
        elif caminho is not None and ARQUIVO_LEGADO.exists() and _cartao_vazio(repo):
            print(
                f"💡 Achei um {ARQUIVO_LEGADO.name} de versões antigas. Para trazer o saldo e "
                "o extrato para este cartão, saia e rode:  python cartao_onibus.py --importar-json"
            )
        executar_cli(repo, aviso=aviso)
    return 0


if __name__ == "__main__":
    sys.exit(main())
