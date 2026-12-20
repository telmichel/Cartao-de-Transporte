"""Simulador de cartão de ônibus.

Saldo inicial: R$ 20,00 | Passagem: R$ 3,80
Valores em centavos (inteiros) para evitar erros de ponto flutuante.
"""

import sys

SALDO_INICIAL = 2000  # R$ 20,00
PASSAGEM = 380        # R$ 3,80


def formatar(centavos: int) -> str:
    """Formata centavos como R$ 0,00."""
    reais, cent = divmod(centavos, 100)
    return f"R$ {reais},{cent:02d}"


def main() -> None:
    # Evita erros de acentuação em consoles Windows
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    saldo = SALDO_INICIAL
    viagens = 0

    print("=== Simulador de Cartão de Ônibus ===")
    print(f"Saldo inicial: {formatar(saldo)}")
    print(f"Valor da passagem: {formatar(PASSAGEM)}")
    print("Pressione Enter para simular uma viagem ou digite 's' para sair.\n")

    while True:
        try:
            comando = input("> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if comando in ("s", "sair"):
            break

        if saldo < PASSAGEM:
            print(f"[AVISO] Saldo insuficiente! Saldo: {formatar(saldo)} | "
                  f"Passagem: {formatar(PASSAGEM)}. Faça uma recarga.")
            continue

        saldo -= PASSAGEM
        viagens += 1
        print(f"Viagem {viagens}: -{formatar(PASSAGEM)} | Saldo atual: {formatar(saldo)}")

    print(f"\nViagens realizadas: {viagens}")
    print(f"Saldo final: {formatar(saldo)}")


if __name__ == "__main__":
    main()
