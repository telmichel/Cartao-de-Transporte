"""
Cartão de Ônibus 🚌
Desconta a passagem do saldo e mostra o valor restante a cada viagem.
"""
import sys
from decimal import ROUND_HALF_UP, Decimal

SALDO_INICIAL = Decimal("20.00")
PASSAGEM = Decimal("3.80")
CENTAVO = Decimal("0.01")


def formatar(valor: Decimal) -> str:
    """Transforma 16.2 em 'R$ 16,20' (padrão brasileiro)."""
    return f"R$ {valor:.2f}".replace(".", ",")


def pagar_passagem(saldo: Decimal) -> Decimal:
    """Desconta a passagem se houver saldo suficiente e devolve o novo saldo."""
    if saldo < PASSAGEM:
        print(f"❌ Saldo insuficiente! Você tem {formatar(saldo)} "
              f"e a passagem custa {formatar(PASSAGEM)}.")
        return saldo
    saldo -= PASSAGEM
    print(f"✅ Passagem paga! Saldo atual: {formatar(saldo)}")
    return saldo


def recarregar(saldo: Decimal) -> Decimal:
    """Pede um valor de recarga e soma ao saldo."""
    texto = input("Quanto deseja recarregar? R$ ").replace(",", ".")
    try:
        valor = Decimal(texto)
        if not valor.is_finite():  # rejeita Infinity e NaN
            raise ValueError
        # Arredonda para 2 casas (centavos); valores gigantes geram erro aqui
        valor = valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)
        if valor <= 0:
            raise ValueError
    except Exception:
        print("⚠️ Valor inválido. Digite algo como 10 ou 10,50.")
        return saldo
    saldo += valor
    print(f"💰 Recarga feita! Saldo atual: {formatar(saldo)}")
    return saldo


def main() -> None:
    # Evita erro de acentuação/emojis em consoles Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    saldo = SALDO_INICIAL
    print(f"🚌 Bem-vindo! Saldo inicial: {formatar(saldo)}")

    try:
        while True:
            viagens = int(saldo // PASSAGEM)
            print(f"\n(Dá para fazer {viagens} viagem(ns) com esse saldo)")
            opcao = input("[Enter] pagar passagem | [r] recarregar | [s] sair: ").strip().lower()

            if opcao == "":
                saldo = pagar_passagem(saldo)
            elif opcao == "r":
                saldo = recarregar(saldo)
            elif opcao == "s":
                break
            else:
                print("⚠️ Opção inválida.")
    except (EOFError, KeyboardInterrupt):
        # Ctrl+D (fim da entrada) ou Ctrl+C: encerra com elegância, sem traceback
        print()

    print(f"👋 Até logo! Saldo final: {formatar(saldo)}")


if __name__ == "__main__":
    main()
