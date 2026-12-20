# 🚌 Simulador de Cartão de Ônibus

Programa de terminal em Python que simula um cartão de ônibus: desconta a
passagem, mostra o saldo a cada viagem, avisa quando o saldo é insuficiente e
**lembra do saldo** entre uma execução e outra.

> É uma simulação de estudo, sem ligação com nenhum sistema real de transporte.

## Como executar

1. Tenha o **Python 3** instalado (confira com `python --version`; em alguns
   sistemas o comando é `python3`). Foi testado nas versões 3.11, 3.12 e 3.13
   e deve funcionar a partir da 3.8. Não precisa instalar nada além disso.
2. Abra um terminal na pasta do projeto.
3. Rode:

   ```bash
   python cartao_onibus.py
   ```

Menu do programa:

| Tecla     | O que faz                                                          |
|-----------|--------------------------------------------------------------------|
| `Enter`   | paga uma passagem e mostra o saldo restante                        |
| `r`       | recarrega o cartão (até R$ 500,00 por vez; aceita `10` ou `10,50`) |
| `e`       | mostra o extrato (últimas 10 movimentações)                        |
| `t`       | alterna entre tarifa **inteira** e **meia**                        |
| `s`       | sai (`Ctrl+D` e `Ctrl+C` também saem sem erro)                     |

## Regras da simulação

- Cartão novo: saldo de **R$ 20,00**; passagem inteira de **R$ 3,80**.
- **Meia** custa metade da inteira (R$ 1,90), arredondando para o centavo.
- **Integração:** se a última viagem foi *paga* há no máximo **2 horas**, a
  próxima viagem é **grátis**. Uma viagem de integração não gera outra
  integração.
- Se o saldo for menor que a passagem, o programa avisa e **não desconta nada**.
- Dinheiro é calculado com `Decimal`, nunca `float`, para não haver erros de
  arredondamento.

## Opções de linha de comando

```bash
python cartao_onibus.py --help
python cartao_onibus.py --passagem 4,50          # outro preço de passagem
python cartao_onibus.py --saldo-inicial 50       # saldo de um cartão NOVO
python cartao_onibus.py --arquivo meu_saldo.json # onde guardar o saldo
python cartao_onibus.py --sem-salvar             # não lê nem grava arquivo
python cartao_onibus.py --resetar                # apaga o saldo salvo e recomeça
```

## Onde fica o saldo

No arquivo `saldo.json`, ao lado do programa (ele já está no `.gitignore`).
O arquivo é gravado em duas etapas (arquivo temporário + troca), então, se o
programa for interrompido no meio da gravação, o `saldo.json` não fica pela metade.

Se o arquivo estiver corrompido ou com o saldo incoerente com o extrato, o
programa **não apaga nada**: move o arquivo para `saldo.json.corrompido-<data>`,
avisa e começa um cartão novo. Observação honesta: a checagem pega erros e
edições descuidadas, mas **não é segurança** — quem editar o saldo *e* o extrato
de forma consistente passa. É um cartão de brinquedo. 🙂

## Testes

Usam só a biblioteca padrão (`unittest`):

```bash
python -m unittest -v
```

## Organização

| Arquivo             | Papel                                                          |
|---------------------|----------------------------------------------------------------|
| `cartao.py`         | regras do cartão e leitura/gravação do arquivo (sem `print`)   |
| `cartao_onibus.py`  | interface de terminal (menu, mensagens, argumentos)            |
| `test_cartao.py`    | testes das regras e do programa de ponta a ponta               |

## Licença

Distribuído sob a licença MIT. Veja o arquivo [LICENSE](LICENSE).
