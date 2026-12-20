# 🚌 Simulador de Cartão de Ônibus

Programa de terminal em Python que simula um cartão de ônibus: desconta a
passagem, mostra o saldo a cada viagem, avisa quando o saldo é insuficiente e
**lembra do cartão** entre uma execução e outra, guardando tudo num arquivo
SQLite.

> É uma simulação de estudo, sem ligação com nenhum sistema real de transporte.

## Como executar

1. Tenha o **Python 3** instalado (confira com `python --version`; em alguns
   sistemas o comando é `python3`). Foi testado nas versões 3.11, 3.12 e 3.13.
   Não precisa instalar nada além disso: o SQLite já vem com o Python.
2. Abra um terminal na pasta do projeto.
3. Rode:

   ```bash
   python cartao_onibus.py
   ```

Menu do programa:

| Tecla            | O que faz                                                         |
|------------------|-------------------------------------------------------------------|
| `Enter` ou `p`   | paga uma passagem e mostra o saldo restante                       |
| `r`              | recarrega o cartão (até R$ 500,00 por vez; `Enter` cancela)       |
| `e`              | mostra o extrato (últimas 10 movimentações)                       |
| `t`              | alterna entre tarifa **inteira** e **meia**                       |
| `s`              | sai (`Ctrl+D` e `Ctrl+C` também saem sem erro)                    |

Valores aceitos na recarga: `10`, `10,5`, `10,50`, `10.50`, `R$ 25,90` e
`1.000,00`. Recusados de propósito: `1.000` (mil ou um real?), frações de
centavo (`0,006`), `1e5`, `inf`, números negativos e lixo.

## Regras da simulação

- Cartão novo: saldo de **R$ 20,00**; passagem inteira de **R$ 3,80**.
- Recarga: no máximo **R$ 500,00** por vez, e o cartão guarda no máximo
  **R$ 2.000,00**.
- **Meia** custa metade da inteira (R$ 1,90), arredondando o centavo para cima.
- **Integração:** se a última viagem foi *paga* há no máximo **2 horas**, a
  próxima viagem é **grátis**. Uma viagem de integração não gera outra
  integração.
- Se o saldo for menor que a passagem, o programa avisa quanto falta e **não
  desconta nada**.
- Todo dinheiro é guardado em **centavos inteiros**, nunca em `float`, para
  não haver erros de arredondamento.

## Opções de linha de comando

```bash
python cartao_onibus.py --help
python cartao_onibus.py --passagem 4,50          # outro preço de passagem
python cartao_onibus.py --saldo-inicial 50       # saldo de um cartão NOVO
python cartao_onibus.py --arquivo meu_cartao.sqlite3   # onde guardar o cartão
python cartao_onibus.py --sem-salvar             # não usa arquivo (só nesta execução)
python cartao_onibus.py --resetar                # apaga o cartão salvo e recomeça
python cartao_onibus.py --importar-json          # traz o saldo.json de versões antigas
python cartao_onibus.py --importar-json --manter-json   # importa, mas não apaga o saldo.json
```

## Onde fica o cartão

No arquivo `cartao.sqlite3`, ao lado do programa (já está no `.gitignore`).
Ele guarda o saldo inicial, a tarifa escolhida e todas as movimentações.

**Dois programas ao mesmo tempo funcionam.** Ler o saldo, conferir se ele
basta e gravar o resultado acontecem numa **única transação**. Assim, duas
janelas abertas não conseguem gastar o mesmo saldo nem gravar uma por cima da
outra.

**Arquivo ruim não é sobrescrito.**

| Situação                                              | O que o programa faz                                                                                  |
|-------------------------------------------------------|-------------------------------------------------------------------------------------------------------|
| Arquivo não existe ou está vazio                      | cria um cartão novo                                                                                   |
| Corrompido, de outro programa ou com saldo incoerente | move para `cartao.sqlite3.corrompido-<data>`, avisa e começa um cartão novo                           |
| Em uso por outro programa, ou não dá para abrir (o caminho é uma pasta, a pasta não existe...) | avisa e **não mexe no arquivo**                                                       |

Observação honesta: a checagem de coerência (saldo inicial + recargas −
viagens = saldo gravado) pega erros e edições descuidadas, mas **não é
segurança**: quem editar o saldo *e* o extrato de forma consistente passa. É um
cartão de brinquedo. 🙂

## Trazendo o saldo de versões antigas

As primeiras versões guardavam o cartão num `saldo.json`. Para trazer o saldo, a
tarifa e o extrato para o SQLite:

```bash
python cartao_onibus.py --importar-json                    # usa o saldo.json ao lado do programa
python cartao_onibus.py --importar-json caminho/antigo.json   # ou outro arquivo
```

- Se o programa encontrar um `saldo.json` e o cartão ainda estiver vazio, ele só
  **avisa** como importar. Nada é importado sozinho.
- Depois de importar, o programa **confere** (saldo e número de movimentações) e só
  então **apaga o arquivo antigo**, porque os dados já estão no cartão. Se a
  conferência falhar, ou se não for possível apagar, o arquivo é mantido e o
  programa avisa.
- O arquivo antigo também é mantido com `--manter-json` e com `--sem-salvar`
  (que não grava o cartão, então apagar o arquivo perderia os dados).
- Só funciona num cartão **sem movimentações** (senão tudo seria contado em
  dobro). Para substituir um cartão que já tem uso, junte `--resetar`, que
  **apaga o cartão atual**.
- O arquivo é conferido por inteiro antes de entrar: formato dos valores
  (`"16.20"`), tipos, datas e se o extrato "fecha" (cada saldo precisa ser o
  anterior mais ou menos a movimentação). É tudo ou nada: se algo não bater, nada é
  gravado.
- As versões antigas guardavam só as últimas 500 movimentações; o saldo de
  partida é calculado a partir da primeira que sobrou.
- Se o saldo antigo passar de R$ 2.000,00, ele é mantido (você não perde
  dinheiro), mas só dá para recarregar de novo quando ficar abaixo do teto.

## Testes

Usam só a biblioteca padrão (`unittest`):

```bash
python -m unittest -v
```

Os testes cobrem as regras, o armazenamento (inclusive várias threads
gravando ao mesmo tempo e bancos adulterados), a importação e o programa rodando
de verdade.
Se você tiver o `mypy`, `python -m mypy --strict cartao.py armazenamento.py
importacao.py cartao_onibus.py` também passa sem erros.

## Organização

| Arquivo              | Papel                                                              |
|----------------------|--------------------------------------------------------------------|
| `cartao.py`          | regras do cartão e leitura de valores (sem `print`, sem banco)     |
| `armazenamento.py`   | gravação em SQLite, transações e quarentena de arquivos ruins      |
| `importacao.py`      | leitura e conferência do `saldo.json` das versões antigas          |
| `cartao_onibus.py`   | interface de terminal (menu, mensagens, argumentos)                |
| `test_*.py`          | testes (`util_testes.py` só tem um relógio falso para eles)        |

## Licença

Distribuído sob a licença MIT. Veja o arquivo [LICENSE](LICENSE).
