"""Testes da interface de terminal. Rode com:  python -m unittest -v"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from typing import Callable, Iterator, Optional

from armazenamento import ArmazenamentoError, Repositorio, abrir
from cartao_onibus import conversar, executar_cli, importar_json, main
from importacao import ImportacaoInvalida
from util_testes import JSON_ANTIGO, Relogio

PROGRAMA = Path(__file__).resolve().with_name("cartao_onibus.py")


def roteiro(*respostas: str) -> Callable[[str], str]:
    """Entrada falsa: devolve as respostas em ordem; acabando, simula Ctrl+D."""
    itens: Iterator[str] = iter(respostas)

    def entrada(_prompt: str) -> str:
        try:
            return next(itens)
        except StopIteration:
            raise EOFError from None

    return entrada


class TestInterfaceInjetada(unittest.TestCase):
    def setUp(self):
        self.relogio = Relogio()
        self.saida: list[str] = []

    def rodar(self, *respostas: str, saldo_inicial: int = 2_000, aviso: Optional[str] = None) -> str:
        repo, _ = abrir(None, saldo_inicial=saldo_inicial, agora=self.relogio)
        self.addCleanup(repo.close)
        executar_cli(repo, entrada=roteiro(*respostas), saida=self.saida.append, aviso=aviso)
        self.repo = repo
        return "\n".join(self.saida)

    def test_fluxo_de_viagens(self):
        # Entre uma viagem e outra passam 3h para não cair em integração
        repo, _ = abrir(None, agora=self.relogio)
        self.addCleanup(repo.close)
        saida: list[str] = []

        def entrada_com_tempo(_prompt: str) -> str:
            self.relogio.avancar(hours=3)
            return next(itens)

        itens = iter(["", "", "", "", "", "", "s"])
        executar_cli(repo, entrada=entrada_com_tempo, saida=saida.append)
        texto = "\n".join(saida)
        self.assertEqual(texto.count("Passagem paga"), 5)
        self.assertIn("Saldo insuficiente", texto)
        self.assertIn("Faltam R$ 2,80", texto)
        self.assertIn("Saldo final: R$ 1,00", texto)

    def test_p_e_pagar_tambem_pagam(self):
        texto = self.rodar("p", "s")
        self.assertIn("Passagem paga! Saldo atual: R$ 16,20", texto)

    def test_recarga_pede_de_novo_ate_acertar(self):
        texto = self.rodar("r", "abc", "Infinity", "1e999999", "600", "1.000", "10,5", "s")
        self.assertEqual(texto.count("Formato inválido"), 4)
        self.assertEqual(texto.count("O máximo por recarga"), 1)
        self.assertIn("Recarga feita! Saldo atual: R$ 30,50", texto)

    def test_milhar_brasileiro_e_lido_mas_respeita_o_teto(self):
        texto = self.rodar("r", "R$ 1.000,00", "400,00", "s", saldo_inicial=0)
        self.assertNotIn("Formato inválido", texto)  # o formato foi entendido...
        self.assertIn("O máximo por recarga é R$ 500,00", texto)  # ...mas passa do teto
        self.assertIn("Saldo atual: R$ 400,00", texto)

    def test_enter_vazio_cancela_a_recarga(self):
        texto = self.rodar("r", "", "s")
        self.assertIn("Recarga cancelada", texto)
        self.assertIn("Saldo final: R$ 20,00", texto)

    def test_teto_de_saldo(self):
        texto = self.rodar(*(["r", "500"] * 4), "r", "1", "", "s", saldo_inicial=0)
        self.assertEqual(texto.count("Recarga feita"), 4)  # 4 x R$ 500 = R$ 2.000 = teto
        self.assertIn("O saldo máximo do cartão é R$ 2.000,00", texto)
        self.assertIn("cabem mais R$ 0,00", texto)

    def test_opcao_invalida(self):
        self.assertIn("Opção inválida", self.rodar("x", "s"))

    def test_ctrl_d_no_menu_e_na_recarga(self):
        self.assertIn("Até logo", self.rodar())  # EOF logo de cara
        self.saida.clear()
        self.assertIn("Até logo", self.rodar("r"))  # EOF no meio da recarga

    def test_ctrl_c_encerra(self):
        repo, _ = abrir(None)
        self.addCleanup(repo.close)

        def entrada(_prompt: str) -> str:
            raise KeyboardInterrupt

        conversar(repo, entrada, self.saida.append)  # não deve levantar

    def test_extrato_e_tarifa(self):
        texto = self.rodar("e", "t", "", "", "e", "s")
        self.assertIn("Ainda não há movimentações", texto)
        self.assertIn("Tarifa meia: passagem de R$ 1,90", texto)
        self.assertIn("Integração! Viagem grátis", texto)  # 2ª viagem em seguida
        self.assertIn("Extrato (últimos 2 de 2)", texto)

    def test_plural_na_tela(self):
        texto = self.rodar("s", saldo_inicial=380)
        self.assertIn("dá para fazer 1 viagem", texto)
        self.assertNotIn("1 viagens", texto)

    def test_aviso_de_cartao_recuperado_e_de_quarentena(self):
        texto = self.rodar("s", aviso="alguma coisa deu errado")
        self.assertIn("⚠️ alguma coisa deu errado", texto)


class TestProgramaDeTerminal(unittest.TestCase):
    """Roda o programa de verdade, como o usuário rodaria."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.arquivo = Path(self.tmp.name) / "cartao.sqlite3"

    def rodar(self, entrada: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(PROGRAMA), "--arquivo", str(self.arquivo), *args],
            input=entrada,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )

    def test_fluxo_completo_e_persistencia(self):
        r1 = self.rodar("\nr\n10,50\ns\n")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("Saldo final: R$ 26,70", r1.stdout)
        r2 = self.rodar("e\ns\n")  # nova execução lembra do saldo
        self.assertIn("Saldo recuperado", r2.stdout)
        self.assertIn("Saldo final: R$ 26,70", r2.stdout)
        self.assertIn("Recarga", r2.stdout)

    def test_ctrl_d_nao_gera_traceback(self):
        for entrada in ["", "r\n"]:
            with self.subTest(entrada=entrada):
                r = self.rodar(entrada)
                self.assertEqual(r.returncode, 0)
                self.assertNotIn("Traceback", r.stderr)
                self.assertIn("Até logo", r.stdout)

    def test_entradas_ruins_nao_derrubam(self):
        r = self.rodar("r\nInfinity\n1e999999\n9" + "9" * 5_000 + "\n\nx\ns\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("Formato inválido"), 3)
        self.assertIn("Opção inválida", r.stdout)
        self.assertIn("Saldo final: R$ 20,00", r.stdout)

    def test_arquivo_corrompido_avisa_e_segue(self):
        self.arquivo.write_bytes(b"lixo" * 50)
        r = self.rodar("s\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("estava inválido", r.stdout)
        self.assertIn("Saldo final: R$ 20,00", r.stdout)
        self.assertEqual(len(list(self.arquivo.parent.glob("*.corrompido-*"))), 1)

    def test_sem_salvar_nao_cria_arquivo(self):
        self.rodar("\ns\n", "--sem-salvar")
        self.assertFalse(self.arquivo.exists())

    def test_resetar(self):
        self.rodar("\ns\n")
        r = self.rodar("s\n", "--resetar")
        self.assertIn("Saldo final: R$ 20,00", r.stdout)

    def test_opcoes_de_valor(self):
        r = self.rodar("\ns\n", "--saldo-inicial", "1.000,00", "--passagem", "4,50")
        self.assertIn("Saldo final: R$ 995,50", r.stdout)

    def test_argumentos_invalidos(self):
        for args in (["--passagem", "abc"], ["--passagem", "0"], ["--saldo-inicial", "1.000"],
                     ["--saldo-inicial", "99999"], ["--passagem", "9" * 400]):
            with self.subTest(args=args):
                r = self.rodar("", *args)
                self.assertEqual(r.returncode, 2)
                self.assertNotIn("Traceback", r.stderr)

    def test_diretorio_no_lugar_do_arquivo(self):
        self.arquivo.mkdir()
        r = self.rodar("s\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Não consegui abrir", r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        self.assertTrue(self.arquivo.is_dir())

    def test_main_direto_com_cartao_so_na_memoria(self):
        # main() sem subprocesso: com stdin vazio (Ctrl+D logo de cara) termina em 0
        import io
        import contextlib
        import unittest.mock as mock

        saida = io.StringIO()
        with mock.patch("builtins.input", side_effect=EOFError), contextlib.redirect_stdout(saida):
            codigo = main(["--sem-salvar"])
        self.assertEqual(codigo, 0)
        self.assertIn("Até logo", saida.getvalue())


class TestImportacaoNoPrograma(unittest.TestCase):
    """O saldo.json fica "ao lado do programa", então copiamos o programa para uma pasta de teste."""

    ARQUIVOS = ["cartao_onibus.py", "cartao.py", "armazenamento.py", "importacao.py"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name)
        for nome in self.ARQUIVOS:
            shutil.copy(PROGRAMA.with_name(nome), self.pasta / nome)
        self.legado = self.pasta / "saldo.json"
        self.legado.write_text(JSON_ANTIGO, encoding="utf-8")

    def rodar(self, entrada: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.pasta / "cartao_onibus.py"), *args],
            input=entrada,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )

    def test_importa_o_saldo_json_ao_lado_do_programa(self):
        r = self.rodar("e\ns\n", "--importar-json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Importei 4 movimentações", r.stdout)
        self.assertIn("apaguei o arquivo antigo", r.stdout)
        self.assertIn("Extrato (últimos 4 de 4)", r.stdout)
        self.assertIn("Saldo final: R$ 24,80", r.stdout)
        self.assertFalse(self.legado.exists())  # importado e conferido: pode apagar
        self.assertIn("Saldo final: R$ 24,80", self.rodar("s\n").stdout)  # e os dados seguem no cartão

    def test_manter_json_nao_apaga(self):
        r = self.rodar("s\n", "--importar-json", "--manter-json")
        self.assertIn("O arquivo antigo foi mantido", r.stdout)
        self.assertEqual(self.legado.read_text(encoding="utf-8"), JSON_ANTIGO)  # intacto

    def test_sem_salvar_nunca_apaga(self):
        """Sem gravar o cartão, apagar o arquivo antigo faria os dados sumirem de vez."""
        r = self.rodar("s\n", "--sem-salvar", "--importar-json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Importei 4 movimentações", r.stdout)
        self.assertIn("o arquivo antigo foi mantido", r.stdout)
        self.assertEqual(self.legado.read_text(encoding="utf-8"), JSON_ANTIGO)

    def test_cartao_importado_e_lembrado_na_proxima_vez(self):
        self.rodar("s\n", "--importar-json")
        r = self.rodar("s\n")
        self.assertIn("Saldo recuperado", r.stdout)
        self.assertIn("Saldo final: R$ 24,80", r.stdout)
        self.assertNotIn("Achei um saldo.json", r.stdout)  # já tem movimentações: sem dica

    def test_dica_quando_ha_saldo_json_e_cartao_vazio(self):
        r = self.rodar("s\n")
        self.assertIn("Achei um saldo.json de versões antigas", r.stdout)
        self.assertIn("--importar-json", r.stdout)
        self.assertIn("Saldo final: R$ 20,00", r.stdout)  # sem importar, nada muda sozinho

    def test_sem_saldo_json_nao_ha_dica(self):
        self.legado.unlink()
        self.assertNotIn("saldo.json", self.rodar("s\n").stdout)

    def test_caminho_explicito(self):
        outro = self.pasta / "backup_antigo.json"
        self.legado.rename(outro)
        r = self.rodar("s\n", "--importar-json", str(outro))
        self.assertIn("Importei 4 movimentações de backup_antigo.json", r.stdout)
        self.assertFalse(outro.exists())

    def test_recusa_se_o_cartao_ja_tem_movimentacoes(self):
        self.rodar("\ns\n")  # cria cartão novo e paga uma viagem
        r = self.rodar("s\n", "--importar-json")
        self.assertEqual(r.returncode, 1)
        self.assertIn("já tem movimentações", r.stdout)
        self.assertIn("--resetar", r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.legado.read_text(encoding="utf-8"), JSON_ANTIGO)  # NÃO apagou
        self.assertIn("Saldo final: R$ 16,20", self.rodar("s\n").stdout)  # cartão intacto

    def test_resetar_junto_substitui_o_cartao(self):
        self.rodar("\ns\n")
        r = self.rodar("s\n", "--importar-json", "--resetar")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Saldo final: R$ 24,80", r.stdout)
        self.assertFalse(self.legado.exists())

    def test_arquivos_ruins_dao_erro_claro_sem_traceback(self):
        casos = {
            "json quebrado": "{ nao e json",
            "saldo que não fecha": JSON_ANTIGO.replace('"saldo": "24.80"', '"saldo": "99.99"'),
            "valor em formato estranho": JSON_ANTIGO.replace('"saldo": "24.80"', '"saldo": "1e5"'),
        }
        for nome, conteudo in casos.items():
            with self.subTest(nome):
                self.legado.write_text(conteudo, encoding="utf-8")
                r = self.rodar("s\n", "--importar-json", "--resetar")
                self.assertEqual(r.returncode, 1)
                self.assertIn("Não consegui importar", r.stdout)
                self.assertNotIn("Traceback", r.stderr)
                self.assertEqual(self.legado.read_text(encoding="utf-8"), conteudo)  # NÃO apagou

    def test_arquivo_inexistente(self):
        r = self.rodar("s\n", "--importar-json", str(self.pasta / "nao_existe.json"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("Não consegui importar", r.stdout)
        self.assertNotIn("Traceback", r.stderr)


class TestImportarJsonSeguranca(unittest.TestCase):
    """O que acontece quando algo dá errado DEPOIS de importar e ANTES de apagar."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.origem = Path(self.tmp.name) / "saldo.json"
        self.origem.write_text(JSON_ANTIGO, encoding="utf-8")
        self.saida: list[str] = []

    def test_falha_ao_apagar_nao_derruba_e_os_dados_ficam(self):
        repo, _ = abrir(None)
        self.addCleanup(repo.close)
        with mock.patch.object(Path, "unlink", side_effect=PermissionError(13, "Permissão negada")):
            importar_json(repo, self.origem, self.saida.append, apagar=True)  # não levanta
        self.assertIn("Não consegui apagar o arquivo antigo", self.saida[0])
        self.assertTrue(self.origem.exists())
        self.assertEqual(repo.carregar().saldo, 2_480)  # a importação valeu

    def test_conferencia_que_falha_mantem_o_arquivo(self):
        class RepoQueNaoGrava(Repositorio):
            def importar(self, *args, **kwargs):  # finge que importou, mas não gravou nada
                return None

        repo = RepoQueNaoGrava(":memory:")
        self.addCleanup(repo.close)
        with self.assertRaises(ArmazenamentoError) as ctx:
            importar_json(repo, self.origem, self.saida.append, apagar=True)
        self.assertIn("conferência", str(ctx.exception))
        self.assertEqual(self.origem.read_text(encoding="utf-8"), JSON_ANTIGO)  # NÃO apagou
        self.assertEqual(self.saida, [])  # e não disse que deu certo

    def test_conferencia_pega_movimento_faltando_mesmo_com_saldo_certo(self):
        class RepoQueSumiuComUm(Repositorio):
            def extrato(self, limite):  # saldo correto, mas um movimento "desapareceu"
                linhas, total = super().extrato(limite)
                return linhas, total - 1

        repo = RepoQueSumiuComUm(":memory:")
        self.addCleanup(repo.close)
        with self.assertRaises(ArmazenamentoError) as ctx:
            importar_json(repo, self.origem, self.saida.append, apagar=True)
        self.assertIn("conferência", str(ctx.exception))
        self.assertTrue(self.origem.exists())  # NÃO apagou

    def test_importacao_invalida_mantem_o_arquivo(self):
        self.origem.write_text("{ quebrado", encoding="utf-8")
        repo, _ = abrir(None)
        self.addCleanup(repo.close)
        with self.assertRaises(ImportacaoInvalida):
            importar_json(repo, self.origem, self.saida.append, apagar=True)
        self.assertTrue(self.origem.exists())


if __name__ == "__main__":
    unittest.main()
