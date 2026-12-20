"""Testes do armazenamento em SQLite. Rode com:  python -m unittest -v"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from armazenamento import (
    BancoIndisponivel,
    BancoInvalido,
    Repositorio,
    abrir,
)
from cartao import LimiteExcedido, SaldoInsuficiente, ValorInvalido
from util_testes import Relogio


class BaseComArquivo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name)
        self.caminho = self.pasta / "cartao.sqlite3"
        self.relogio = Relogio()

    def abrir(self, **kwargs):
        repo, aviso = abrir(self.caminho, agora=self.relogio, **kwargs)
        self.addCleanup(repo.close)
        return repo, aviso

    def quarentenas(self):
        return sorted(
            p for p in self.pasta.glob("cartao.sqlite3.corrompido-*") if not p.name.endswith("-journal")
        )

    def adulterar(self, sql, *params):
        con = sqlite3.connect(self.caminho)
        con.execute(sql, params)
        con.commit()
        con.close()


class TestPersistencia(BaseComArquivo):
    def test_cartao_novo_e_ida_e_volta(self):
        repo, aviso = self.abrir()
        self.assertIsNone(aviso)
        self.assertEqual(repo.carregar().saldo, 2_000)
        repo.executar(lambda c: c.pagar_viagem())
        repo.executar(lambda c: c.recarregar(1_050))
        repo.close()

        repo2, aviso2 = self.abrir()
        self.assertIsNone(aviso2)
        self.assertEqual(repo2.carregar().saldo, 2_000 - 380 + 1_050)

    def test_saldo_inicial_fica_gravado_no_banco(self):
        repo, _ = self.abrir(saldo_inicial=500)
        repo.close()
        repo2, _ = self.abrir(saldo_inicial=99_999)  # ignorado: o cartão já existe
        self.assertEqual(repo2.carregar().saldo, 500)

    def test_tarifa_e_integracao_persistem(self):
        repo, _ = self.abrir()
        repo.executar(lambda c: c.trocar_tarifa("meia"))
        repo.executar(lambda c: c.pagar_viagem())
        repo.close()
        self.relogio.avancar(minutes=30)
        repo2, _ = self.abrir()
        cartao = repo2.carregar()
        self.assertEqual(cartao.tarifa, "meia")
        self.assertTrue(cartao.integracao_disponivel())  # lembrou da última viagem
        self.assertEqual(repo2.executar(lambda c: c.pagar_viagem()).tipo, "integracao")

    def test_extrato_em_ordem_e_com_limite(self):
        repo, _ = self.abrir()
        for _ in range(7):
            repo.executar(lambda c: c.recarregar(100))
            self.relogio.avancar(hours=3)
        recentes, total = repo.extrato(3)
        self.assertEqual(total, 7)
        self.assertEqual([l.saldo_apos for l in recentes], [2_500, 2_600, 2_700])
        self.assertEqual(repo.extrato(10)[0][0].saldo_apos, 2_100)

    def test_operacao_que_falha_nao_grava_nada(self):
        repo, _ = self.abrir(saldo_inicial=100)
        with self.assertRaises(SaldoInsuficiente):
            repo.executar(lambda c: c.pagar_viagem())
        with self.assertRaises(ValorInvalido):
            repo.executar(lambda c: c.recarregar(0))
        self.assertEqual(repo.extrato()[1], 0)
        self.assertEqual(repo.carregar().saldo, 100)

    def test_erro_no_meio_da_operacao_desfaz_tudo(self):
        repo, _ = self.abrir()

        def operacao(cartao):
            cartao.recarregar(1_000)
            raise RuntimeError("falha no meio")

        with self.assertRaises(RuntimeError):
            repo.executar(operacao)
        self.assertEqual(repo.carregar().saldo, 2_000)
        self.assertEqual(repo.extrato()[1], 0)

    def test_em_memoria(self):
        repo, aviso = abrir(None)
        self.addCleanup(repo.close)
        self.assertIsNone(aviso)
        repo.executar(lambda c: c.pagar_viagem())
        self.assertEqual(repo.carregar().saldo, 1_620)

    def test_argumentos_invalidos(self):
        with self.assertRaises(ValorInvalido):
            Repositorio(":memory:", passagem=0)
        with self.assertRaises(ValorInvalido):
            Repositorio(":memory:", saldo_inicial=-1)


class TestConcorrencia(BaseComArquivo):
    def test_dois_repositorios_alternando_nao_perdem_viagens(self):
        """O bug da versão em JSON: dois programas, uma viagem cada, saldo errado."""
        a, _ = self.abrir()
        b, _ = abrir(self.caminho, agora=self.relogio)
        self.addCleanup(b.close)
        a.executar(lambda c: c.pagar_viagem())
        self.relogio.avancar(hours=3)
        b.executar(lambda c: c.pagar_viagem())
        self.assertEqual(a.carregar().saldo, 2_000 - 2 * 380)
        self.assertEqual(b.extrato()[1], 2)

    def test_threads_gravando_ao_mesmo_tempo(self):
        self.abrir()[0].close()  # cria o banco antes
        n_threads, por_thread = 6, 15
        erros: list[BaseException] = []

        def trabalhar():
            try:
                with Repositorio(self.caminho, saldo_inicial=2_000) as repo:
                    for _ in range(por_thread):
                        repo.executar(lambda c: c.recarregar(1))
            except BaseException as erro:  # noqa: BLE001
                erros.append(erro)

        threads = [threading.Thread(target=trabalhar) for _ in range(n_threads)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(erros, [])
        repo, _ = self.abrir()
        self.assertEqual(repo.carregar().saldo, 2_000 + n_threads * por_thread)
        self.assertEqual(repo.extrato()[1], n_threads * por_thread)

    def test_conferir_saldo_e_gravar_acontecem_juntos(self):
        """Duas threads disputam o último espaço do cartão: só uma pode conseguir."""
        repo, _ = self.abrir(saldo_inicial=190_000)  # R$ 1.900: cabem mais R$ 100
        repo.close()
        resultados: list[str] = []
        largada = threading.Barrier(2)

        def tentar():
            with Repositorio(self.caminho, agora=self.relogio) as r:
                largada.wait(timeout=10)
                try:
                    r.executar(lambda c: c.recarregar(10_000))  # R$ 100,00
                    resultados.append("recarregou")
                except LimiteExcedido:
                    resultados.append("recusou")

        threads = [threading.Thread(target=tentar) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=60)
        self.assertEqual(sorted(resultados), ["recarregou", "recusou"])
        with Repositorio(self.caminho) as r:
            self.assertEqual(r.carregar().saldo, 200_000)

    def test_abrir_enquanto_outro_grava_nao_manda_banco_saudavel_para_quarentena(self):
        """Regressão: validar ao abrir sem transação lia um saldo "no meio" de uma
        gravação alheia, achava que o banco estava adulterado e o descartava."""
        self.abrir()[0].close()  # cria o banco
        parar = threading.Event()
        erros: list[BaseException] = []

        def escritor():
            try:
                with Repositorio(self.caminho) as repo:
                    while not parar.is_set():
                        repo.executar(lambda c: c.recarregar(1))
            except BaseException as erro:  # noqa: BLE001
                erros.append(erro)

        def leitor():
            try:
                for _ in range(40):
                    repo, aviso = abrir(self.caminho)
                    repo.close()
                    if aviso is not None:
                        erros.append(AssertionError(aviso))
            except BaseException as erro:  # noqa: BLE001
                erros.append(erro)

        gravando = threading.Thread(target=escritor)
        leitores = [threading.Thread(target=leitor) for _ in range(4)]
        gravando.start()
        for t in leitores:
            t.start()
        for t in leitores:
            t.join(timeout=60)
        parar.set()
        gravando.join(timeout=60)
        self.assertEqual(erros, [])
        self.assertEqual(self.quarentenas(), [])

    def test_banco_travado_nao_vai_para_quarentena(self):
        repo, _ = self.abrir(timeout=0.2)
        outro = sqlite3.connect(self.caminho, isolation_level=None)
        self.addCleanup(outro.close)
        outro.execute("BEGIN IMMEDIATE")  # outro programa segurando o banco
        with self.assertRaises(BancoIndisponivel):
            repo.executar(lambda c: c.pagar_viagem())
        outro.execute("ROLLBACK")
        self.assertEqual(self.quarentenas(), [])
        repo.executar(lambda c: c.pagar_viagem())  # liberou: volta a funcionar
        self.assertEqual(repo.carregar().saldo, 1_620)


class TestBancoRuim(BaseComArquivo):
    def assertQuarentena(self, aviso, esperado_no_aviso=""):
        self.assertIsNotNone(aviso)
        self.assertIn(esperado_no_aviso, aviso)
        self.assertEqual(len(self.quarentenas()), 1)

    def test_arquivo_vazio_vira_cartao_novo(self):
        self.caminho.write_bytes(b"")  # o bug do outro candidato: ficava travado
        repo, aviso = self.abrir()
        self.assertIsNone(aviso)
        self.assertEqual(repo.carregar().saldo, 2_000)

    def test_lixo_no_lugar_do_banco_vai_para_quarentena(self):
        conteudo = b"isto nao e sqlite " * 20
        self.caminho.write_bytes(conteudo)
        repo, aviso = self.abrir()
        self.assertQuarentena(aviso)
        self.assertEqual(self.quarentenas()[0].read_bytes(), conteudo)  # nada se perdeu
        self.assertEqual(repo.carregar().saldo, 2_000)

    def test_saldo_adulterado_vai_para_quarentena(self):
        repo, _ = self.abrir()
        repo.executar(lambda c: c.pagar_viagem())
        repo.close()
        self.adulterar("UPDATE movimentos SET saldo_apos = 999999")
        repo2, aviso = self.abrir()
        self.assertQuarentena(aviso, "saldo")
        self.assertEqual(repo2.carregar().saldo, 2_000)

    def test_saldo_inicial_adulterado_vai_para_quarentena(self):
        repo, _ = self.abrir()
        repo.executar(lambda c: c.pagar_viagem())
        repo.close()
        self.adulterar("UPDATE config SET valor = '999999' WHERE chave = 'saldo_inicial'")
        _, aviso = self.abrir()
        self.assertQuarentena(aviso)

    def test_banco_de_outro_programa_vai_para_quarentena(self):
        con = sqlite3.connect(self.caminho)
        con.execute("CREATE TABLE movimentos (id INTEGER, valor INTEGER)")
        con.commit()
        con.close()
        _, aviso = self.abrir()
        self.assertQuarentena(aviso)

    def test_versao_desconhecida_vai_para_quarentena(self):
        repo, _ = self.abrir()
        repo.close()
        self.adulterar("PRAGMA user_version = 99")
        _, aviso = self.abrir()
        self.assertQuarentena(aviso, "versão 99")

    def test_tarifa_invalida_vai_para_quarentena(self):
        repo, _ = self.abrir()
        repo.close()
        self.adulterar("UPDATE config SET valor = 'vip' WHERE chave = 'tarifa'")
        _, aviso = self.abrir()
        self.assertQuarentena(aviso)

    def test_tipos_estranhos_nas_celulas_vao_para_quarentena(self):
        repo, _ = self.abrir()
        repo.executar(lambda c: c.pagar_viagem())
        repo.close()
        self.adulterar("UPDATE movimentos SET valor = 'abc'")  # texto no lugar de número
        _, aviso = self.abrir()
        self.assertQuarentena(aviso)

    def test_data_invalida_vai_para_quarentena(self):
        repo, _ = self.abrir()
        repo.executar(lambda c: c.pagar_viagem())
        repo.close()
        self.adulterar("UPDATE movimentos SET quando = 'ontem'")
        _, aviso = self.abrir()
        self.assertQuarentena(aviso)

    def test_constraints_do_banco_barram_dados_ruins(self):
        repo, _ = self.abrir()
        repo.close()
        con = sqlite3.connect(self.caminho)
        self.addCleanup(con.close)
        with self.assertRaises(sqlite3.IntegrityError):  # saldo negativo
            con.execute(
                "INSERT INTO movimentos (quando, tipo, tarifa, valor, saldo_apos) "
                "VALUES ('2026-01-01T00:00:00+00:00', 'viagem', 'inteira', 380, -1)"
            )
        with self.assertRaises(sqlite3.IntegrityError):  # tipo desconhecido
            con.execute(
                "INSERT INTO movimentos (quando, tipo, tarifa, valor, saldo_apos) "
                "VALUES ('2026-01-01T00:00:00+00:00', 'roubo', 'inteira', 380, 1)"
            )

    def test_diretorio_no_lugar_do_arquivo_nao_e_tocado(self):
        self.caminho.mkdir()
        with self.assertRaises(BancoIndisponivel):
            abrir(self.caminho, agora=self.relogio)
        self.assertTrue(self.caminho.is_dir())
        self.assertEqual(self.quarentenas(), [])

    def test_so_na_memoria_nao_cria_arquivos(self):
        repo, _ = abrir(None)
        repo.close()
        self.assertEqual(list(self.pasta.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
