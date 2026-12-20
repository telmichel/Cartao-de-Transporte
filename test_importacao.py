"""Testes da importação do saldo.json antigo. Rode com:  python -m unittest -v"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from typing import Any

from armazenamento import BancoInvalido, CartaoJaTemMovimentos, Repositorio, abrir
from cartao import LimiteExcedido
from importacao import ImportacaoInvalida, interpretar, ler_json_antigo
from util_testes import JSON_ANTIGO, Relogio


def antigo(**mudancas: Any) -> dict[str, Any]:
    """O JSON de exemplo como dicionário, com alterações."""
    dados: dict[str, Any] = json.loads(JSON_ANTIGO)
    dados.update(mudancas)
    return dados


def mov(tipo: str, valor: str, saldo_apos: str, tarifa: str = "inteira") -> dict[str, str]:
    return {
        "quando": "2026-12-20T09:00:00+00:00",
        "tipo": tipo,
        "tarifa": tarifa,
        "valor": valor,
        "saldo_apos": saldo_apos,
    }


class TestInterpretar(unittest.TestCase):
    def test_arquivo_real_das_versoes_antigas(self):
        d = interpretar(antigo())
        self.assertEqual((d.saldo_inicial, d.saldo, d.tarifa), (2_000, 2_480, "meia"))
        self.assertEqual(
            [(l.tipo, l.tarifa, l.valor, l.saldo_apos) for l in d.lancamentos],
            [
                ("viagem", "inteira", 380, 1_620),
                ("integracao", "meia", 0, 1_620),
                ("viagem", "meia", 190, 1_430),
                ("recarga", "meia", 1_050, 2_480),
            ],
        )

    def test_sem_historico_o_saldo_inicial_e_o_saldo(self):
        d = interpretar(antigo(saldo="7.35", historico=[]))
        self.assertEqual((d.saldo_inicial, d.saldo, d.lancamentos), (735, 735, []))

    def test_historico_aparado_comeca_no_meio(self):
        """As versões antigas guardavam só os últimos 500: o 1º lançamento não é o começo."""
        d = interpretar(antigo(saldo="14.30", historico=[mov("viagem", "1.90", "14.30")]))
        self.assertEqual(d.saldo_inicial, 1_620)  # saldo antes da primeira movimentação
        d = interpretar(antigo(saldo="30.00", historico=[mov("recarga", "10.00", "30.00")]))
        self.assertEqual(d.saldo_inicial, 2_000)

    def test_arquivo_lido_do_disco(self):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = Path(pasta) / "saldo.json"
            caminho.write_text(JSON_ANTIGO, encoding="utf-8")
            self.assertEqual(ler_json_antigo(caminho).saldo, 2_480)
            with self.assertRaises(OSError):
                ler_json_antigo(Path(pasta) / "nao_existe.json")
            for lixo in ["{ nao e json", "", "\ufeff", "[1, 2]", "null"]:
                caminho.write_text(lixo, encoding="utf-8")
                with self.subTest(lixo=lixo), self.assertRaises(ImportacaoInvalida):
                    ler_json_antigo(caminho)
            caminho.write_bytes(b"\xff\xfe\x00lixo")
            with self.assertRaises(ImportacaoInvalida):
                ler_json_antigo(caminho)

    def test_recusa_conteudos_ruins(self):
        ok = antigo()["historico"]
        casos: dict[str, Any] = {
            "lista no lugar de objeto": [],
            "versão desconhecida": antigo(versao=2),
            "sem versão": {k: v for k, v in antigo().items() if k != "versao"},
            "saldo número, não texto": antigo(saldo=24.8),
            "saldo com 3 casas": antigo(saldo="24.800"),
            "saldo com 1 casa": antigo(saldo="24.8"),
            "saldo negativo": antigo(saldo="-1.00"),
            "saldo notação científica": antigo(saldo="1e5", historico=[]),
            "saldo infinito": antigo(saldo="Infinity", historico=[]),
            "saldo com vírgula": antigo(saldo="24,80"),
            # Sem outros sinais de erro: só o FORMATO do número pode denunciar estes.
            "3 casas, sem histórico": antigo(saldo="24.800", historico=[]),
            "1 casa, sem histórico": antigo(saldo="24.8", historico=[]),
            "sem casas, sem histórico": antigo(saldo="24", historico=[]),
            "valor com 3 casas, extrato coerente": antigo(
                saldo="14.30", historico=[mov("viagem", "1.900", "14.30")]
            ),
            "saldo_apos com 1 casa, extrato coerente": antigo(
                saldo="14.3", historico=[mov("viagem", "1.90", "14.3")]
            ),
            "saldo gigante": antigo(saldo="9" * 40 + ".00", historico=[]),
            "dígitos de outro alfabeto": antigo(saldo="٢٤.٨٠", historico=[]),
            "tarifa desconhecida": antigo(tarifa="vip"),
            "histórico não é lista": antigo(historico="x"),
            "histórico sem saldo": {k: v for k, v in antigo().items() if k != "historico"},
            "item que não é objeto": antigo(historico=[1]),
            "item sem campos": antigo(historico=[{}]),
            "tipo desconhecido": antigo(historico=[mov("roubo", "1.00", "24.80")], saldo="24.80"),
            "data inválida": antigo(historico=[{**ok[3], "quando": "ontem"}]),
            "data não é texto": antigo(historico=[{**ok[3], "quando": 5}]),
            "integração que custa": antigo(historico=[*ok[:1], {**ok[1], "valor": "1.00"}, *ok[2:]]),
            "viagem de valor zero": antigo(historico=[*ok[:2], {**ok[2], "valor": "0.00"}, ok[3]]),
            "cadeia quebrada no meio": antigo(historico=[*ok[:2], {**ok[2], "saldo_apos": "99.00"}, ok[3]]),
            "saldo não bate com o último": antigo(saldo="25.00"),
            "começo negativo": antigo(saldo="5.00", historico=[mov("recarga", "10.00", "5.00")]),
        }
        for nome, dados in casos.items():
            with self.subTest(nome), self.assertRaises(ImportacaoInvalida):
                interpretar(dados)


class TestImportarNoBanco(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.caminho = Path(self.tmp.name) / "cartao.sqlite3"
        self.relogio = Relogio()
        self.relogio.agora = self.relogio.agora.replace(month=12, day=20, hour=13)  # 30 min após a última viagem

    def abrir(self, **kwargs: Any) -> Repositorio:
        repo, _ = abrir(self.caminho, agora=self.relogio, **kwargs)
        self.addCleanup(repo.close)
        return repo

    def importar(self, repo: Repositorio) -> None:
        d = interpretar(antigo())
        repo.importar(d.saldo_inicial, d.tarifa, d.lancamentos)

    def test_importa_e_continua_funcionando(self):
        repo = self.abrir()
        self.importar(repo)
        cartao = repo.carregar()
        self.assertEqual((cartao.saldo, cartao.tarifa), (2_480, "meia"))
        self.assertTrue(cartao.integracao_disponivel())  # última viagem paga há 30 min
        self.assertEqual(repo.extrato(10)[1], 4)
        self.assertEqual(repo.executar(lambda c: c.pagar_viagem()).tipo, "integracao")

    def test_persiste_depois_de_fechar(self):
        repo = self.abrir()
        self.importar(repo)
        repo.close()
        repo2 = self.abrir()  # passa pela validação completa ao abrir
        self.assertEqual(repo2.carregar().saldo, 2_480)
        recentes, total = repo2.extrato(2)
        self.assertEqual(total, 4)
        self.assertEqual([l.saldo_apos for l in recentes], [1_430, 2_480])

    def test_depois_de_importar_da_para_usar_normalmente(self):
        repo = self.abrir()
        self.importar(repo)
        self.relogio.avancar(hours=5)
        repo.executar(lambda c: c.pagar_viagem())
        repo.executar(lambda c: c.recarregar(500))
        self.assertEqual(repo.carregar().saldo, 2_480 - 190 + 500)
        repo.close()
        self.assertEqual(self.abrir().carregar().saldo, 2_790)  # continua "fechando"

    def test_recusa_se_o_cartao_ja_tem_movimentacoes(self):
        repo = self.abrir()
        repo.executar(lambda c: c.recarregar(100))
        with self.assertRaises(CartaoJaTemMovimentos) as ctx:
            self.importar(repo)
        self.assertIn("--resetar", str(ctx.exception))
        self.assertEqual(repo.carregar().saldo, 2_100)  # nada mudou
        self.assertEqual(repo.extrato()[1], 1)

    def test_cartao_novo_com_outro_saldo_inicial_e_sobrescrito(self):
        repo = self.abrir(saldo_inicial=5_000)
        self.importar(repo)
        self.assertEqual(repo.carregar().saldo, 2_480)

    def test_tudo_ou_nada(self):
        """Lançamentos que não fecham: nada pode ficar gravado."""
        repo = self.abrir(saldo_inicial=777)
        d = interpretar(antigo())
        quebrado = [d.lancamentos[0], *d.lancamentos[1:3]]  # termina em 14,30, mas...
        with self.assertRaises(BancoInvalido):
            repo.importar(5_000, "meia", quebrado)  # saldo inicial errado: 5.000 - 380 != 1.620
        self.assertEqual(repo.extrato()[1], 0)
        cartao = repo.carregar()
        self.assertEqual((cartao.saldo, cartao.tarifa), (777, "inteira"))  # config intacta

    def test_saldo_acima_do_teto_e_mantido_mas_nao_recarrega(self):
        repo = self.abrir()
        repo.importar(300_000, "inteira", [])  # R$ 3.000: passa do teto de R$ 2.000
        self.assertEqual(repo.carregar().saldo, 300_000)
        with self.assertRaises(LimiteExcedido):
            repo.executar(lambda c: c.recarregar(100))
        self.assertEqual(repo.executar(lambda c: c.pagar_viagem()).saldo_apos, 299_620)  # gasta normal

    def test_banco_resultante_passa_na_validacao_do_sqlite(self):
        repo = self.abrir()
        self.importar(repo)
        repo.close()
        con = sqlite3.connect(self.caminho)
        self.addCleanup(con.close)
        self.assertEqual(con.execute("SELECT valor FROM config WHERE chave = 'saldo_inicial'").fetchone()[0], "2000")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM movimentos").fetchone()[0], 4)
        self.assertEqual(con.execute("PRAGMA quick_check").fetchone()[0], "ok")


if __name__ == "__main__":
    unittest.main()
