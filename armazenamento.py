"""Armazenamento do cartão em SQLite.

A ideia central: ler o saldo, aplicar a regra e gravar o resultado acontecem
dentro de UMA transação (``BEGIN IMMEDIATE``). Assim, dois programas abertos
ao mesmo tempo não conseguem ler o mesmo saldo e gravar um por cima do outro.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Callable, Iterator, Optional, Sequence, TypeVar, Union

from cartao import (
    MAX_RECARGA,
    MAX_SALDO,
    PASSAGEM,
    SALDO_INICIAL,
    Cartao,
    CartaoError,
    Lancamento,
    Tarifa,
    TipoLancamento,
    agora_local,
    validar_passagem,
    validar_saldo_inicial,
)

T = TypeVar("T")

VERSAO_BANCO = 1
MEMORIA = ":memory:"

_COLUNAS = ["id", "quando", "tipo", "tarifa", "valor", "saldo_apos"]

_SQL_CONFIG = """
CREATE TABLE config (
    chave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
)
"""
_SQL_MOVIMENTOS = """
CREATE TABLE movimentos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    quando     TEXT    NOT NULL,
    tipo       TEXT    NOT NULL CHECK (tipo IN ('viagem', 'integracao', 'recarga')),
    tarifa     TEXT    NOT NULL CHECK (tarifa IN ('inteira', 'meia')),
    valor      INTEGER NOT NULL CHECK (valor >= 0),
    saldo_apos INTEGER NOT NULL CHECK (saldo_apos >= 0)
)
"""
_SQL_SELECT = "SELECT quando, tipo, tarifa, valor, saldo_apos FROM movimentos"


# --------------------------------------------------------------------------
# Erros
# --------------------------------------------------------------------------
class ArmazenamentoError(CartaoError):
    """Base dos erros de armazenamento."""


class BancoInvalido(ArmazenamentoError):
    """O arquivo existe, mas está corrompido, incoerente ou não é deste programa."""


class BancoIndisponivel(ArmazenamentoError):
    """Não deu para usar o arquivo agora (em uso, sem permissão...). Não mexemos nele."""


class CartaoJaTemMovimentos(ArmazenamentoError):
    """Só dá para importar num cartão sem movimentações (senão contaria em dobro)."""


def _traduzir(erro: sqlite3.Error) -> ArmazenamentoError:
    texto = str(erro)
    # DatabaseError "puro" = "file is not a database" / "database disk image is malformed".
    # As subclasses (OperationalError etc.) são problemas de acesso, não de conteúdo.
    if type(erro) is sqlite3.DatabaseError:
        return BancoInvalido(texto)
    if isinstance(erro, sqlite3.OperationalError) and ("locked" in texto or "busy" in texto):
        return BancoIndisponivel(
            "o arquivo do cartão está em uso por outro programa. Tente de novo."
        )
    return BancoIndisponivel(texto)


# --------------------------------------------------------------------------
# Leitura e validação (o arquivo é entrada não confiável)
# --------------------------------------------------------------------------
def _tarifa(valor: object) -> Tarifa:
    if valor == "inteira":
        return "inteira"
    if valor == "meia":
        return "meia"
    raise BancoInvalido(f"tarifa desconhecida no banco: {valor!r}")


def _tipo(valor: object) -> TipoLancamento:
    if valor == "viagem":
        return "viagem"
    if valor == "integracao":
        return "integracao"
    if valor == "recarga":
        return "recarga"
    raise BancoInvalido(f"tipo de lançamento desconhecido no banco: {valor!r}")


def _centavos(valor: object) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 0:
        raise BancoInvalido(f"valor inválido no banco: {valor!r}")
    return valor


def _lancamento(linha: tuple[object, ...]) -> Lancamento:
    quando_txt, tipo, tarifa, valor, saldo_apos = linha
    try:
        if not isinstance(quando_txt, str):
            raise ValueError("data não é texto")
        quando = datetime.fromisoformat(quando_txt)
        if quando.tzinfo is None:
            quando = quando.astimezone()
    except ValueError as erro:
        raise BancoInvalido(f"data inválida no banco: {quando_txt!r}") from erro
    return Lancamento(quando, _tipo(tipo), _tarifa(tarifa), _centavos(valor), _centavos(saldo_apos))


def _tabelas(con: sqlite3.Connection) -> set[str]:
    linhas = con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {str(linha[0]) for linha in linhas if not str(linha[0]).startswith("sqlite_")}


def _config(con: sqlite3.Connection, chave: str) -> str:
    linha = con.execute("SELECT valor FROM config WHERE chave = ?", (chave,)).fetchone()
    if linha is None:
        raise BancoInvalido(f"configuração ausente no banco: {chave}")
    return str(linha[0])


def _saldo_inicial_do_banco(con: sqlite3.Connection) -> int:
    try:
        return _centavos(int(_config(con, "saldo_inicial")))
    except ValueError as erro:
        raise BancoInvalido("saldo inicial inválido no banco") from erro


def _saldo_atual(con: sqlite3.Connection) -> int:
    linha = con.execute("SELECT saldo_apos FROM movimentos ORDER BY id DESC LIMIT 1").fetchone()
    return _saldo_inicial_do_banco(con) if linha is None else _centavos(linha[0])


def _criar(con: sqlite3.Connection, saldo_inicial: int) -> None:
    """Cria o banco do zero, sem corrida: confere de novo já dentro da transação."""
    con.execute("BEGIN IMMEDIATE")
    try:
        if not _tabelas(con):
            con.execute(_SQL_CONFIG)
            con.execute(_SQL_MOVIMENTOS)
            con.executemany(
                "INSERT INTO config (chave, valor) VALUES (?, ?)",
                [("saldo_inicial", str(saldo_inicial)), ("tarifa", "inteira")],
            )
            con.execute(f"PRAGMA user_version = {VERSAO_BANCO}")
        con.execute("COMMIT")
    except BaseException:
        if con.in_transaction:
            con.execute("ROLLBACK")
        raise


def _validar(con: sqlite3.Connection) -> None:
    versao = con.execute("PRAGMA user_version").fetchone()[0]
    if versao != VERSAO_BANCO:
        raise BancoInvalido(f"esse arquivo não é um cartão deste programa (versão {versao})")
    if not {"config", "movimentos"} <= _tabelas(con):
        raise BancoInvalido("faltam tabelas no banco")
    colunas = [str(linha[1]) for linha in con.execute("PRAGMA table_info(movimentos)")]
    if colunas != _COLUNAS:
        raise BancoInvalido("a tabela de movimentos tem colunas inesperadas")
    _tarifa(_config(con, "tarifa"))

    # Toda linha precisa ser legível (datas, tipos, números): assim um banco
    # adulterado é detectado ao abrir, não no meio de uma viagem.
    for linha in con.execute(_SQL_SELECT + " ORDER BY id"):
        _lancamento(tuple(linha))

    # O saldo gravado precisa bater com saldo inicial + recargas - viagens.
    # Pega edição descuidada (não é segurança: quem editar tudo de forma
    # consistente passa. É um cartão de brinquedo!).
    soma = con.execute(
        "SELECT COALESCE(SUM(CASE tipo WHEN 'recarga' THEN valor "
        "WHEN 'viagem' THEN -valor ELSE 0 END), 0) FROM movimentos"
    ).fetchone()[0]
    esperado = _saldo_inicial_do_banco(con) + soma if isinstance(soma, int) else None
    if esperado is None or _saldo_atual(con) != esperado:
        raise BancoInvalido("o saldo não bate com o extrato")


def _preparar(con: sqlite3.Connection, saldo_inicial: int) -> None:
    rapido = con.execute("PRAGMA quick_check").fetchone()
    if rapido is None or rapido[0] != "ok":
        raise BancoInvalido("o banco de dados está danificado")
    if con.execute("PRAGMA user_version").fetchone()[0] == 0 and not _tabelas(con):
        _criar(con, saldo_inicial)  # arquivo novo ou vazio (0 bytes)
    # A validação lê várias coisas; sem transação, outro programa poderia gravar
    # no meio e o saldo "não bateria" com o extrato por pura coincidência de
    # horário, o que mandaria um banco saudável para a quarentena.
    con.execute("BEGIN")
    try:
        _validar(con)
    finally:
        if con.in_transaction:
            con.execute("ROLLBACK")


# --------------------------------------------------------------------------
# Repositório
# --------------------------------------------------------------------------
class Repositorio:
    """Guarda o cartão num arquivo SQLite (ou na memória, com ``":memory:"``)."""

    def __init__(
        self,
        caminho: Union[str, Path],
        *,
        saldo_inicial: int = SALDO_INICIAL,
        passagem: int = PASSAGEM,
        max_recarga: int = MAX_RECARGA,
        max_saldo: int = MAX_SALDO,
        agora: Callable[[], datetime] = agora_local,
        timeout: float = 10.0,
    ) -> None:
        self._saldo_inicial = validar_saldo_inicial(saldo_inicial)
        self._passagem = validar_passagem(passagem)
        self._max_recarga = max_recarga
        self._max_saldo = max_saldo
        self._agora = agora
        try:
            # isolation_level=None: nós controlamos BEGIN/COMMIT explicitamente.
            self._con = sqlite3.connect(str(caminho), timeout=timeout, isolation_level=None)
        except sqlite3.Error as erro:
            raise _traduzir(erro) from erro
        try:
            _preparar(self._con, self._saldo_inicial)
        except sqlite3.Error as erro:
            self._con.close()
            raise _traduzir(erro) from erro
        except BaseException:
            self._con.close()
            raise

    # ---- ciclo de vida --------------------------------------------------
    def close(self) -> None:
        self._con.close()

    def __enter__(self) -> "Repositorio":
        return self

    def __exit__(
        self,
        tipo: Optional[type[BaseException]],
        erro: Optional[BaseException],
        pilha: Optional[TracebackType],
    ) -> None:
        self.close()

    # ---- transações -----------------------------------------------------
    @contextmanager
    def _transacao(self, inicio: str) -> Iterator[None]:
        try:
            self._con.execute(inicio)
        except sqlite3.Error as erro:
            raise _traduzir(erro) from erro
        try:
            yield
            self._con.execute("COMMIT")
        except BaseException as erro:
            if self._con.in_transaction:
                try:
                    self._con.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
            if isinstance(erro, sqlite3.Error):
                raise _traduzir(erro) from erro
            raise

    def _ler_cartao(self) -> Cartao:
        con = self._con
        ultima = con.execute(
            _SQL_SELECT + " WHERE tipo IN ('viagem', 'integracao') ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return Cartao(
            _saldo_atual(con),
            self._passagem,
            _tarifa(_config(con, "tarifa")),
            None if ultima is None else _lancamento(tuple(ultima)),
            max_recarga=self._max_recarga,
            max_saldo=self._max_saldo,
            agora=self._agora,
        )

    def _insert(self, item: Lancamento) -> None:
        self._con.execute(
            "INSERT INTO movimentos (quando, tipo, tarifa, valor, saldo_apos) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                item.quando.isoformat(timespec="seconds"),
                item.tipo,
                item.tarifa,
                item.valor,
                item.saldo_apos,
            ),
        )

    def _gravar(self, cartao: Cartao) -> None:
        for item in cartao.novos:
            self._insert(item)
        self._con.execute("UPDATE config SET valor = ? WHERE chave = 'tarifa'", (cartao.tarifa,))

    # ---- API pública ----------------------------------------------------
    def carregar(self) -> Cartao:
        """Lê o cartão atual (leitura consistente, sem gravar nada)."""
        with self._transacao("BEGIN"):
            return self._ler_cartao()

    def executar(self, operacao: Callable[[Cartao], T]) -> T:
        """Lê, aplica ``operacao`` e grava, tudo numa transação só.

        Se a operação levantar erro (saldo insuficiente, valor inválido...),
        nada é gravado.
        """
        with self._transacao("BEGIN IMMEDIATE"):
            cartao = self._ler_cartao()
            resultado = operacao(cartao)
            self._gravar(cartao)
        return resultado

    def importar(
        self, saldo_inicial: int, tarifa: Tarifa, lancamentos: Sequence[Lancamento]
    ) -> None:
        """Traz um cartão de fora (ex.: o saldo.json antigo) para este banco.

        Só funciona se o cartão ainda não tem movimentações. É tudo ou nada:
        se algo não bater, nada é gravado. O teto de saldo não vale aqui: quem
        tinha mais que o teto continua com o seu dinheiro (só não consegue
        recarregar de novo enquanto estiver acima dele).
        """
        with self._transacao("BEGIN IMMEDIATE"):
            total = self._con.execute("SELECT COUNT(*) FROM movimentos").fetchone()[0]
            if total:
                raise CartaoJaTemMovimentos(
                    "este cartão já tem movimentações. Para importar mesmo assim, "
                    "use --resetar junto (isso apaga o cartão atual)."
                )
            self._con.execute(
                "UPDATE config SET valor = ? WHERE chave = 'saldo_inicial'", (str(saldo_inicial),)
            )
            self._con.execute("UPDATE config SET valor = ? WHERE chave = 'tarifa'", (tarifa,))
            for item in lancamentos:
                self._insert(item)
            _validar(self._con)  # se não "fechar", levanta e desfaz tudo

    def extrato(self, limite: int = 10) -> tuple[list[Lancamento], int]:
        """Últimos ``limite`` lançamentos (do mais antigo ao mais novo) e o total."""
        with self._transacao("BEGIN"):
            linhas = self._con.execute(
                _SQL_SELECT + " ORDER BY id DESC LIMIT ?", (limite,)
            ).fetchall()
            total = int(self._con.execute("SELECT COUNT(*) FROM movimentos").fetchone()[0])
            return [_lancamento(tuple(linha)) for linha in reversed(linhas)], total


# --------------------------------------------------------------------------
# Abertura com quarentena
# --------------------------------------------------------------------------
def abrir(
    caminho: Optional[Path],
    *,
    saldo_inicial: int = SALDO_INICIAL,
    passagem: int = PASSAGEM,
    max_recarga: int = MAX_RECARGA,
    max_saldo: int = MAX_SALDO,
    agora: Callable[[], datetime] = agora_local,
    timeout: float = 10.0,
) -> tuple[Repositorio, Optional[str]]:
    """Abre o cartão. Devolve (repositório, aviso_ou_None).

    - ``caminho=None``: cartão só na memória (some ao sair).
    - Arquivo inexistente ou vazio: cria um cartão novo.
    - Arquivo corrompido/incoerente: é movido para ``<nome>.corrompido-<data>``
      (para você poder inspecionar), começa um cartão novo e devolve um aviso.
    - Arquivo em uso, sem permissão etc.: NÃO mexe no arquivo; levanta
      ``BancoIndisponivel``.
    """
    destino: Union[str, Path] = MEMORIA if caminho is None else caminho

    def criar() -> Repositorio:
        return Repositorio(
            destino,
            saldo_inicial=saldo_inicial,
            passagem=passagem,
            max_recarga=max_recarga,
            max_saldo=max_saldo,
            agora=agora,
            timeout=timeout,
        )

    try:
        return criar(), None
    except BancoInvalido as erro:
        if caminho is None:
            raise
        carimbo = agora().strftime("%Y%m%d-%H%M%S")
        quarentena = caminho.with_name(f"{caminho.name}.corrompido-{carimbo}")
        os.replace(caminho, quarentena)
        # Um journal sobrando não pode ser aplicado ao banco novo: vai junto.
        journal = caminho.with_name(caminho.name + "-journal")
        if journal.exists():
            os.replace(journal, quarentena.with_name(quarentena.name + "-journal"))
        aviso = (
            f"O arquivo do cartão estava inválido ({erro}). "
            f"Guardei uma cópia em {quarentena.name} e comecei um cartão novo."
        )
        return criar(), aviso
