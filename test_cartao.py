"""Testes do simulador. Rode com:  python -m unittest -v"""

import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import cartao
from cartao import (
    ArquivoInvalido,
    Cartao,
    SaldoInsuficiente,
    ValorInvalido,
    carregar,
    formatar,
    parse_recarga,
    parse_valor,
    plural,
    salvar,
)

D = Decimal
PROGRAMA = Path(__file__).resolve().with_name("cartao_onibus.py")


class Relogio:
    """Relógio falso: o teste controla o tempo."""

    def __init__(self) -> None:
        self.agora = datetime(2026, 1, 5, 8, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.agora

    def avancar(self, **kwargs) -> None:
        self.agora += timedelta(**kwargs)


class TestDinheiro(unittest.TestCase):
    def test_formatar(self):
        self.assertEqual(formatar(D("16.2")), "R$ 16,20")
        self.assertEqual(formatar(D("0")), "R$ 0,00")

    def test_plural(self):
        self.assertEqual(plural(1, "viagem", "viagens"), "1 viagem")
        self.assertEqual(plural(0, "viagem", "viagens"), "0 viagens")
        self.assertEqual(plural(3, "viagem", "viagens"), "3 viagens")

    def test_parse_valor_aceita_virgula_e_ponto(self):
        self.assertEqual(parse_valor("10"), D("10.00"))
        self.assertEqual(parse_valor("10,50"), D("10.50"))
        self.assertEqual(parse_valor(" 7.5 "), D("7.50"))

    def test_parse_valor_arredonda_para_centavos(self):
        self.assertEqual(parse_valor("10,555"), D("10.56"))

    def test_parse_valor_rejeita_lixo(self):
        for texto in ["", "abc", "Infinity", "-Infinity", "NaN", "1e30", "1e999999", "1,2,3"]:
            with self.subTest(texto=texto):
                with self.assertRaises(ValorInvalido):
                    parse_valor(texto)

    def test_parse_recarga_limites(self):
        self.assertEqual(parse_recarga("500"), D("500.00"))
        for texto in ["0", "0,001", "-5", "500,01", "1e20"]:
            with self.subTest(texto=texto):
                with self.assertRaises(ValorInvalido):
                    parse_recarga(texto)


class TestViagens(unittest.TestCase):
    def setUp(self):
        self.relogio = Relogio()

    def novo(self, saldo="20.00", **kwargs):
        return Cartao(D(saldo), agora=self.relogio, **kwargs)

    def test_cinco_viagens_e_a_sexta_recusada(self):
        c = self.novo()
        esperados = ["16.20", "12.40", "8.60", "4.80", "1.00"]
        for esperado in esperados:
            c.pagar_viagem()
            self.relogio.avancar(hours=3)  # fora da janela de integração
            self.assertEqual(c.saldo, D(esperado))
        with self.assertRaises(SaldoInsuficiente):
            c.pagar_viagem()
        self.assertEqual(c.saldo, D("1.00"))  # nada foi descontado

    def test_saldo_exato_zera(self):
        c = self.novo("3.80")
        c.pagar_viagem()
        self.assertEqual(c.saldo, D("0.00"))

    def test_um_centavo_a_menos_recusa(self):
        c = self.novo("3.79")
        with self.assertRaises(SaldoInsuficiente):
            c.pagar_viagem()
        self.assertEqual(c.saldo, D("3.79"))

    def test_mensagem_de_saldo_insuficiente(self):
        c = self.novo("1.00")
        with self.assertRaises(SaldoInsuficiente) as ctx:
            c.pagar_viagem()
        self.assertIn("R$ 1,00", str(ctx.exception))
        self.assertIn("R$ 3,80", str(ctx.exception))

    def test_viagens_possiveis(self):
        self.assertEqual(self.novo("20.00").viagens_possiveis(), 5)
        self.assertEqual(self.novo("3.79").viagens_possiveis(), 0)
        self.assertEqual(self.novo("20.00", tarifa="meia").viagens_possiveis(), 10)

    def test_passagem_configuravel(self):
        c = self.novo("10.00", passagem=D("4.50"))
        c.pagar_viagem()
        self.assertEqual(c.saldo, D("5.50"))

    def test_passagem_invalida(self):
        with self.assertRaises(ValorInvalido):
            Cartao(D("10"), passagem=D("0"))


class TestRecarga(unittest.TestCase):
    def test_recarga_soma_e_registra(self):
        c = Cartao(D("1.00"))
        lanc = c.recarregar(D("10.50"))
        self.assertEqual(c.saldo, D("11.50"))
        self.assertEqual((lanc.tipo, lanc.valor, lanc.saldo_apos), ("recarga", D("10.50"), D("11.50")))

    def test_recarga_fora_do_limite_nao_altera_saldo(self):
        c = Cartao(D("1.00"))
        for valor in [D("0"), D("-1"), D("500.01")]:
            with self.assertRaises(ValorInvalido):
                c.recarregar(valor)
        self.assertEqual(c.saldo, D("1.00"))
        self.assertEqual(c.historico, [])


class TestTarifas(unittest.TestCase):
    def setUp(self):
        self.relogio = Relogio()

    def test_meia_custa_metade(self):
        c = Cartao(D("10.00"), tarifa="meia", agora=self.relogio)
        self.assertEqual(c.valor_da_tarifa(), D("1.90"))
        c.pagar_viagem()
        self.assertEqual(c.saldo, D("8.10"))

    def test_meia_arredonda_centavo(self):
        c = Cartao(D("10.00"), passagem=D("3.55"), agora=self.relogio)
        self.assertEqual(c.valor_da_tarifa("meia"), D("1.78"))  # 1,775 -> 1,78

    def test_trocar_tarifa(self):
        c = Cartao(agora=self.relogio)
        c.trocar_tarifa("meia")
        self.assertEqual(c.tarifa, "meia")
        with self.assertRaises(ValueError):
            c.trocar_tarifa("vip")

    def test_integracao_dentro_da_janela_e_gratis(self):
        c = Cartao(D("20.00"), agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(minutes=90)
        self.assertTrue(c.integracao_disponivel())
        lanc = c.pagar_viagem()
        self.assertEqual(lanc.tipo, "integracao")
        self.assertEqual(c.saldo, D("16.20"))  # só a primeira foi cobrada

    def test_integracao_na_borda_de_2h(self):
        c = Cartao(D("20.00"), agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(hours=2)
        self.assertTrue(c.integracao_disponivel())
        self.relogio.avancar(seconds=1)
        self.assertFalse(c.integracao_disponivel())

    def test_integracao_funciona_com_saldo_zero(self):
        c = Cartao(D("3.80"), agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(minutes=10)
        c.pagar_viagem()  # não deve levantar SaldoInsuficiente
        self.assertEqual(c.saldo, D("0.00"))

    def test_integracao_nao_encadeia(self):
        c = Cartao(D("20.00"), agora=self.relogio)
        c.pagar_viagem()  # paga
        self.relogio.avancar(minutes=30)
        c.pagar_viagem()  # integração
        self.relogio.avancar(minutes=30)
        self.assertFalse(c.integracao_disponivel())
        lanc = c.pagar_viagem()  # paga de novo
        self.assertEqual(lanc.tipo, "viagem")
        self.assertEqual(c.saldo, D("12.40"))

    def test_recarga_no_meio_nao_cancela_integracao(self):
        c = Cartao(D("20.00"), agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(minutes=5)
        c.recarregar(D("10"))
        self.assertTrue(c.integracao_disponivel())

    def test_sem_viagens_nao_ha_integracao(self):
        self.assertFalse(Cartao(agora=self.relogio).integracao_disponivel())

    def test_relogio_voltando_nao_da_integracao(self):
        c = Cartao(D("20.00"), agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(hours=-1)
        self.assertFalse(c.integracao_disponivel())


class TestHistorico(unittest.TestCase):
    def test_historico_limitado(self):
        relogio = Relogio()
        c = Cartao(D("0"), agora=relogio)
        for _ in range(cartao.MAX_HISTORICO + 25):
            c.recarregar(D("1"))
        self.assertEqual(len(c.historico), cartao.MAX_HISTORICO)
        self.assertEqual(c.historico[-1].saldo_apos, c.saldo)


class TestArquivo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.caminho = Path(self.tmp.name) / "saldo.json"
        self.relogio = Relogio()

    def cartao_com_movimento(self):
        c = Cartao(D("20.00"), tarifa="meia", agora=self.relogio)
        c.pagar_viagem()
        c.recarregar(D("5"))
        return c

    def corrompidos(self):
        return sorted(Path(self.tmp.name).glob("saldo.json.corrompido-*"))

    def test_ida_e_volta(self):
        original = self.cartao_com_movimento()
        salvar(original, self.caminho)
        lido, aviso = carregar(self.caminho, agora=self.relogio)
        self.assertIsNone(aviso)
        self.assertEqual(lido.saldo, original.saldo)
        self.assertEqual(lido.tarifa, "meia")
        self.assertEqual(lido.historico, original.historico)

    def test_arquivo_inexistente_cria_cartao_novo(self):
        c, aviso = carregar(self.caminho, saldo_inicial=D("7.00"), agora=self.relogio)
        self.assertIsNone(aviso)
        self.assertEqual(c.saldo, D("7.00"))
        self.assertFalse(self.caminho.exists())  # só grava quando houver mudança

    def test_saldo_salvo_vence_saldo_inicial(self):
        salvar(self.cartao_com_movimento(), self.caminho)
        c, _ = carregar(self.caminho, saldo_inicial=D("999"), agora=self.relogio)
        self.assertEqual(c.saldo, D("23.10"))

    def test_nao_deixa_temporarios(self):
        salvar(self.cartao_com_movimento(), self.caminho)
        self.assertEqual([p.name for p in Path(self.tmp.name).iterdir()], ["saldo.json"])

    def test_json_quebrado_vai_para_quarentena(self):
        self.caminho.write_text("{ isto não é json", encoding="utf-8")
        c, aviso = carregar(self.caminho, agora=self.relogio)
        self.assertIsNotNone(aviso)
        self.assertEqual(c.saldo, cartao.SALDO_INICIAL)
        self.assertFalse(self.caminho.exists())
        self.assertEqual(len(self.corrompidos()), 1)
        self.assertEqual(self.corrompidos()[0].read_text(encoding="utf-8"), "{ isto não é json")

    def test_bytes_invalidos_tambem(self):
        self.caminho.write_bytes(b"\xff\xfe\x00lixo")
        _, aviso = carregar(self.caminho, agora=self.relogio)
        self.assertIsNotNone(aviso)
        self.assertEqual(len(self.corrompidos()), 1)

    def test_conteudos_invalidos(self):
        valido = self.cartao_com_movimento().para_dict()

        def com(**mudancas):
            copia = json.loads(json.dumps(valido))
            copia.update(mudancas)
            return copia

        casos = {
            "lista no lugar de objeto": [],
            "versão errada": com(versao=99),
            "saldo negativo": com(saldo="-1.00"),
            "saldo infinito": com(saldo="Infinity"),
            "saldo número, não texto": com(saldo=20),
            "saldo com 3 casas": com(saldo="1.234"),
            "tarifa desconhecida": com(tarifa="vip"),
            "histórico não é lista": com(historico="x"),
            "lançamento sem campos": com(historico=[{}]),
            "saldo não bate com o extrato": com(saldo="999.00"),
        }
        for nome, dados in casos.items():
            with self.subTest(nome):
                with self.assertRaises(ArquivoInvalido):
                    Cartao.de_dict(dados, agora=self.relogio)

    def test_edicao_manual_inconsistente_vai_para_quarentena(self):
        salvar(self.cartao_com_movimento(), self.caminho)
        dados = json.loads(self.caminho.read_text(encoding="utf-8"))
        dados["saldo"] = "9999.00"  # alguém "se deu" um aumento
        self.caminho.write_text(json.dumps(dados), encoding="utf-8")
        c, aviso = carregar(self.caminho, agora=self.relogio)
        self.assertIsNotNone(aviso)
        self.assertEqual(c.saldo, cartao.SALDO_INICIAL)
        self.assertEqual(len(self.corrompidos()), 1)

    def test_erro_de_leitura_nao_sobrescreve(self):
        self.caminho.mkdir()  # um diretório no lugar do arquivo -> OSError
        with self.assertRaises(OSError):
            carregar(self.caminho, agora=self.relogio)
        self.assertTrue(self.caminho.is_dir())


class TestProgramaDeTerminal(unittest.TestCase):
    """Roda o programa de verdade, como o usuário rodaria."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.arquivo = Path(self.tmp.name) / "saldo.json"

    def rodar(self, entrada: str, *args: str):
        return subprocess.run(
            [sys.executable, str(PROGRAMA), "--arquivo", str(self.arquivo), *args],
            input=entrada,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_fluxo_completo_e_persistencia(self):
        r1 = self.rodar("\nr\n10,50\ns\n")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("Saldo final: R$ 26,70", r1.stdout)
        r2 = self.rodar("e\ns\n")  # nova execução: lembra do saldo
        self.assertIn("Saldo recuperado", r2.stdout)
        self.assertIn("Saldo final: R$ 26,70", r2.stdout)
        self.assertIn("Extrato", r2.stdout)
        self.assertIn("Recarga", r2.stdout)

    def test_ctrl_d_nao_gera_traceback(self):
        r = self.rodar("")  # fim da entrada logo de cara
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("Até logo", r.stdout)

    def test_ctrl_d_no_meio_da_recarga(self):
        r = self.rodar("r\n")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)

    def test_entradas_ruins_nao_derrubam(self):
        r = self.rodar("r\nInfinity\nr\n1e999999\nr\n600\nx\ns\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("Valor inválido"), 3)
        self.assertIn("Opção inválida", r.stdout)
        self.assertIn("Saldo final: R$ 20,00", r.stdout)

    def test_saldo_insuficiente_avisa(self):
        r = self.rodar("\n" * 7 + "s\n", "--saldo-inicial", "5")
        self.assertIn("Saldo insuficiente", r.stdout)

    def test_arquivo_corrompido_avisa_e_segue(self):
        self.arquivo.write_text("lixo", encoding="utf-8")
        r = self.rodar("s\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("estava inválido", r.stdout)
        self.assertIn("Saldo final: R$ 20,00", r.stdout)

    def test_sem_salvar_nao_cria_arquivo(self):
        self.rodar("\ns\n", "--sem-salvar")
        self.assertFalse(self.arquivo.exists())

    def test_resetar(self):
        self.rodar("\ns\n")
        r = self.rodar("s\n", "--resetar")
        self.assertIn("Saldo final: R$ 20,00", r.stdout)

    def test_argumento_invalido(self):
        r = self.rodar("", "--passagem", "abc")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)

    def test_troca_de_tarifa_e_integracao(self):
        r = self.rodar("t\n\n\ns\n")  # meia (1,90), paga, integração grátis
        self.assertIn("Integração", r.stdout)
        self.assertIn("Saldo final: R$ 18,10", r.stdout)

    def test_plural_na_tela(self):
        r = self.rodar("s\n", "--saldo-inicial", "3,80")
        self.assertIn("dá para fazer 1 viagem\n", r.stdout)


if __name__ == "__main__":
    unittest.main()
