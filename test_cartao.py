"""Testes das regras (domínio puro). Rode com:  python -m unittest -v"""

from __future__ import annotations

import unittest

from cartao import (
    Cartao,
    LimiteExcedido,
    SaldoInsuficiente,
    ValorInvalido,
    converter_para_centavos,
    em_reais,
    plural,
    validar_passagem,
    validar_saldo_inicial,
)
from util_testes import Relogio


class TestFormatacao(unittest.TestCase):
    def test_em_reais(self):
        casos = {
            0: "R$ 0,00",
            5: "R$ 0,05",
            380: "R$ 3,80",
            2_000: "R$ 20,00",
            100_000: "R$ 1.000,00",
            123_456_789: "R$ 1.234.567,89",
            -1: "-R$ 0,01",
            -123_456: "-R$ 1.234,56",
        }
        for centavos, esperado in casos.items():
            with self.subTest(centavos=centavos):
                self.assertEqual(em_reais(centavos), esperado)

    def test_em_reais_rejeita_tipos_errados(self):
        for invalido in [20.0, True, "2000", None]:
            with self.subTest(invalido=invalido), self.assertRaises(TypeError):
                em_reais(invalido)  # type: ignore[arg-type]

    def test_plural(self):
        self.assertEqual(plural(1, "viagem", "viagens"), "1 viagem")
        self.assertEqual(plural(0, "viagem", "viagens"), "0 viagens")
        self.assertEqual(plural(3, "viagem", "viagens"), "3 viagens")


class TestConverter(unittest.TestCase):
    def test_aceita_formatos_validos(self):
        casos = {
            "10": 1_000,
            "10,5": 1_050,
            "10,50": 1_050,
            "10.50": 1_050,
            "0,01": 1,
            "0": 0,
            "  R$ 25,90 ": 2_590,
            "r$1.000,00": 100_000,
            "1.250,5": 125_050,
            "1000,50": 100_050,
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(converter_para_centavos(texto), esperado)

    def test_recusa_ambiguo_perigoso_e_lixo(self):
        ruins = [
            "", "   ", "R$", "abc", "10,", ",50", "-10,00", "+10,00",
            "inf", "-inf", "Infinity", "nan", "1e5", "1e29", "1_0",
            "0,006", "10.555", "10,555",
            "1.000",  # mil ou um real? ambíguo: recusado de propósito
            "1.00,00", "1,000.00",
            "١٠",  # dígitos arábico-índicos
            "9" * 5_000,  # passa do limite de dígitos do int
        ]
        for entrada in ruins:
            with self.subTest(entrada=entrada[:30]), self.assertRaises(ValorInvalido):
                converter_para_centavos(entrada)

    def test_exige_texto(self):
        with self.assertRaises(TypeError):
            converter_para_centavos(10)  # type: ignore[arg-type]

    def test_validar_passagem_e_saldo_inicial(self):
        self.assertEqual(validar_passagem(380), 380)
        for ruim in [0, -1]:
            with self.assertRaises(ValorInvalido):
                validar_passagem(ruim)
        with self.assertRaises(LimiteExcedido):
            validar_passagem(200_001)
        self.assertEqual(validar_saldo_inicial(0), 0)
        with self.assertRaises(ValorInvalido):
            validar_saldo_inicial(-1)
        with self.assertRaises(LimiteExcedido):
            validar_saldo_inicial(200_001)


class TestViagens(unittest.TestCase):
    def setUp(self):
        self.relogio = Relogio()

    def novo(self, saldo=2_000, **kwargs):
        return Cartao(saldo, agora=self.relogio, **kwargs)

    def test_cinco_viagens_e_a_sexta_recusada(self):
        c = self.novo()
        for esperado in [1_620, 1_240, 860, 480, 100]:
            c.pagar_viagem()
            self.relogio.avancar(hours=3)  # fora da janela de integração
            self.assertEqual(c.saldo, esperado)
        with self.assertRaises(SaldoInsuficiente):
            c.pagar_viagem()
        self.assertEqual(c.saldo, 100)  # nada foi descontado
        self.assertEqual(len(c.novos), 5)  # a recusa não vira lançamento

    def test_saldo_exato_zera(self):
        c = self.novo(380)
        c.pagar_viagem()
        self.assertEqual(c.saldo, 0)

    def test_um_centavo_a_menos_recusa(self):
        c = self.novo(379)
        with self.assertRaises(SaldoInsuficiente):
            c.pagar_viagem()
        self.assertEqual(c.saldo, 379)

    def test_mensagem_de_saldo_insuficiente(self):
        c = self.novo(100)
        with self.assertRaises(SaldoInsuficiente) as ctx:
            c.pagar_viagem()
        self.assertIn("R$ 1,00", str(ctx.exception))
        self.assertIn("R$ 3,80", str(ctx.exception))

    def test_viagens_possiveis_e_faltam(self):
        self.assertEqual(self.novo(2_000).viagens_possiveis(), 5)
        self.assertEqual(self.novo(379).viagens_possiveis(), 0)
        self.assertEqual(self.novo(2_000, tarifa="meia").viagens_possiveis(), 10)
        self.assertEqual(self.novo(100).faltam(), 280)
        self.assertEqual(self.novo(2_000).faltam(), 0)

    def test_passagem_configuravel_e_invalida(self):
        c = self.novo(1_000, passagem=450)
        c.pagar_viagem()
        self.assertEqual(c.saldo, 550)
        with self.assertRaises(ValorInvalido):
            Cartao(1_000, passagem=0)

    def test_tipos_errados_sao_erro_de_programacao(self):
        with self.assertRaises(TypeError):
            Cartao(20.0)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            self.novo().recarregar(True)  # type: ignore[arg-type]
        with self.assertRaises(ValorInvalido):
            Cartao(-1)


class TestRecarga(unittest.TestCase):
    def test_recarga_soma_e_registra(self):
        c = Cartao(100)
        lanc = c.recarregar(1_050)
        self.assertEqual(c.saldo, 1_150)
        self.assertEqual((lanc.tipo, lanc.valor, lanc.saldo_apos), ("recarga", 1_050, 1_150))

    def test_limites(self):
        c = Cartao(1_000, max_recarga=5_000, max_saldo=5_500)
        for valor in [0, -100]:
            with self.assertRaises(ValorInvalido):
                c.recarregar(valor)
        with self.assertRaises(LimiteExcedido):
            c.recarregar(5_001)  # passa do teto por recarga
        with self.assertRaises(LimiteExcedido):
            c.recarregar(4_600)  # passaria do teto de saldo (1.000 + 4.600 > 5.500)
        self.assertEqual(c.saldo, 1_000)
        self.assertEqual(c.novos, [])
        c.recarregar(4_500)  # bate exatamente no teto
        self.assertEqual(c.saldo, 5_500)

    def test_mensagem_do_teto_de_saldo_diz_quanto_cabe(self):
        c = Cartao(199_000)
        with self.assertRaises(LimiteExcedido) as ctx:
            c.recarregar(5_000)
        self.assertIn("R$ 10,00", str(ctx.exception))

    def test_nao_ha_recarga_infinita(self):
        c = Cartao(0)
        for _ in range(4):  # 4 x R$ 500 = R$ 2.000 = teto
            c.recarregar(50_000)
        with self.assertRaises(LimiteExcedido):
            c.recarregar(1)
        self.assertEqual(c.saldo, 200_000)


class TestTarifas(unittest.TestCase):
    def setUp(self):
        self.relogio = Relogio()

    def test_meia_custa_metade_e_arredonda_para_cima(self):
        c = Cartao(1_000, tarifa="meia", agora=self.relogio)
        self.assertEqual(c.valor_da_tarifa(), 190)
        c.pagar_viagem()
        self.assertEqual(c.saldo, 810)
        self.assertEqual(Cartao(1_000, passagem=355).valor_da_tarifa("meia"), 178)  # 177,5
        self.assertEqual(Cartao(1_000, passagem=1).valor_da_tarifa("meia"), 1)

    def test_trocar_tarifa(self):
        c = Cartao(agora=self.relogio)
        c.trocar_tarifa("meia")
        self.assertEqual(c.tarifa, "meia")

    def test_integracao_dentro_da_janela_e_gratis(self):
        c = Cartao(2_000, agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(minutes=90)
        self.assertTrue(c.integracao_disponivel())
        self.assertEqual(c.pagar_viagem().tipo, "integracao")
        self.assertEqual(c.saldo, 1_620)  # só a primeira foi cobrada

    def test_integracao_na_borda_de_2h(self):
        c = Cartao(2_000, agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(hours=2)
        self.assertTrue(c.integracao_disponivel())
        self.relogio.avancar(seconds=1)
        self.assertFalse(c.integracao_disponivel())

    def test_integracao_funciona_com_saldo_zero(self):
        c = Cartao(380, agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(minutes=10)
        c.pagar_viagem()  # não levanta SaldoInsuficiente
        self.assertEqual(c.saldo, 0)
        self.assertEqual(c.faltam(), 380)  # integração já usada: a próxima é paga

    def test_integracao_nao_encadeia(self):
        c = Cartao(2_000, agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(minutes=30)
        c.pagar_viagem()  # integração
        self.relogio.avancar(minutes=30)
        self.assertFalse(c.integracao_disponivel())
        self.assertEqual(c.pagar_viagem().tipo, "viagem")
        self.assertEqual(c.saldo, 1_240)

    def test_recarga_no_meio_nao_cancela_integracao(self):
        c = Cartao(2_000, agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(minutes=5)
        c.recarregar(1_000)
        self.assertTrue(c.integracao_disponivel())

    def test_sem_viagens_nao_ha_integracao(self):
        self.assertFalse(Cartao(agora=self.relogio).integracao_disponivel())

    def test_relogio_voltando_nao_da_integracao(self):
        c = Cartao(2_000, agora=self.relogio)
        c.pagar_viagem()
        self.relogio.avancar(hours=-1)
        self.assertFalse(c.integracao_disponivel())


if __name__ == "__main__":
    unittest.main()
