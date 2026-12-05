# Estoque online: o que o app de estoque precisa fazer para o CRM enxergar

Este documento é para quem for ajustar o **app de estoque** (na outra máquina), pessoa ou assistente de código.
O AutoCerto será desligado na loja. O app de estoque passa a ser o **único lugar onde carros são cadastrados e alterados**.
O CRM (outro app, que vai para um VPS) apenas **lê** esses dados num Postgres online (Neon).

```
App de estoque (loja)  --grava-->  Neon, esquema "loja"  <--lê--  CRM (VPS)
```

## Parte 1 — Primeiro: levantar o que o app de estoque é hoje

Antes de mudar qualquer coisa, responda e devolva este levantamento (ele define o ajuste dos dois lados):

1. Linguagem, framework e versão. Como se inicia o app.
2. Onde os dados ficam hoje: arquivo SQLite, JSON em pastas, Postgres local ou Neon. Caminho exato.
3. Estrutura do cadastro de carro (lista dos campos, com um exemplo sem dados pessoais).
4. Onde ficam as fotos, tamanho total e como se sabe qual é a foto de frente.
5. Quantos carros disponíveis e quantos vendidos existem.
6. Nomes das variáveis do `.env` (**só os nomes, nunca os valores**).

## Parte 2 — Exportar o app (código e dados separados)

**Código** (vai para um repositório **privado** no GitHub):

- Antes do primeiro commit, crie o `.gitignore` com: `.env`, bancos (`*.sqlite3`, `*.db`), pastas de fotos e dados, backups, `.venv/`, `node_modules/`, `__pycache__/`.
- Confira que nenhuma senha, chave ou URL com senha está escrita no código. Se estiver, mova para o `.env`.
- Inclua `requirements.txt` (ou equivalente) e um `.env.example` sem valores.

**Dados** (não vão para o GitHub):

- Feche o app e copie o banco e a pasta de fotos para um único ZIP. Leve por pendrive ou armazenamento privado.
- Guarde essa cópia como backup mesmo depois de tudo funcionar.
- Se o app for derivado do Studio, `python dados.py backup` já gera esse ZIP.
- O `.env` é copiado à mão, à parte.

## Parte 3 — O banco online

Rode no SQL Editor do Neon, como dono do banco. Troque as duas senhas antes. Nada aqui apaga ou altera tabelas existentes.

```sql
CREATE SCHEMA IF NOT EXISTS loja;

CREATE TABLE IF NOT EXISTS loja.veiculo (
  codigo        text PRIMARY KEY,                 -- id do carro no app de estoque: nunca muda, nunca é reaproveitado
  placa         text NOT NULL,                    -- só letras e números, maiúsculas
  marca         text NOT NULL,
  modelo        text NOT NULL,
  versao        text NOT NULL DEFAULT '',
  ano_modelo    integer NOT NULL CHECK (ano_modelo BETWEEN 1950 AND 2100),
  preco         numeric(12,2),
  km            integer,
  cor           text NOT NULL DEFAULT '',
  cambio        text NOT NULL DEFAULT '',
  combustivel   text NOT NULL DEFAULT '',
  motor         text NOT NULL DEFAULT '',
  portas        integer,
  opcionais     jsonb NOT NULL DEFAULT '[]',      -- lista de textos: ["Central multimídia", "Câmera de ré"]
  observacoes   text NOT NULL DEFAULT '',
  status        text NOT NULL DEFAULT 'preparacao' CHECK (status IN ('disponivel','preparacao','reservado','vendido')),
  unidade       text NOT NULL DEFAULT '',         -- 'Olinda', 'Recife' ou vazio
  data_entrada  date,
  data_venda    date,
  atualizado_em timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS loja.veiculo_foto (
  id            text PRIMARY KEY CHECK (length(id) <= 24),   -- id novo a cada foto nova (o CRM guarda cache pelo id)
  codigo        text NOT NULL REFERENCES loja.veiculo(codigo) ON DELETE CASCADE,
  ordem         integer NOT NULL DEFAULT 1,                  -- 1 = foto de frente (capa)
  jpeg          bytea NOT NULL CHECK (octet_length(jpeg) <= 600000),
  criado_em     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS veiculo_foto_codigo_idx ON loja.veiculo_foto (codigo, ordem);

CREATE OR REPLACE FUNCTION loja.marcar_atualizacao() RETURNS trigger LANGUAGE plpgsql AS
$$ BEGIN NEW.atualizado_em := now(); RETURN NEW; END $$;
DROP TRIGGER IF EXISTS veiculo_atualizado ON loja.veiculo;
CREATE TRIGGER veiculo_atualizado BEFORE UPDATE ON loja.veiculo FOR EACH ROW EXECUTE FUNCTION loja.marcar_atualizacao();

-- App de estoque: grava carros e fotos. Não apaga carro (venda é mudança de status).
CREATE ROLE estoque_app LOGIN PASSWORD 'TROQUE_SENHA_1';
GRANT USAGE ON SCHEMA loja TO estoque_app;
GRANT SELECT, INSERT, UPDATE ON loja.veiculo TO estoque_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON loja.veiculo_foto TO estoque_app;

-- CRM: somente leitura. Se o papel crm_app já existir, apague a linha CREATE ROLE.
CREATE ROLE crm_app LOGIN PASSWORD 'TROQUE_SENHA_2';
GRANT USAGE ON SCHEMA loja TO crm_app;
GRANT SELECT ON loja.veiculo, loja.veiculo_foto TO crm_app;
```

O esquema chama-se `loja` de propósito: no mesmo Neon já existem tabelas antigas em `public` (`veiculo`, `veiculo_foto`) e as do CRM
em `crm`. **Não grave em nenhuma delas.**

## Parte 4 — O que o app de estoque precisa implementar

1. **Conexão** pela variável `ESTOQUE_DATABASE_URL` no `.env`, com o usuário `estoque_app`, `sslmode=require`. Nunca com o usuário dono do banco.
2. **Gravação:** ao cadastrar, editar ou vender, grave no Neon (insert ou update pelo `codigo`).
3. **Sem internet:** guarde a alteração localmente e reenvie sozinho. A tela mostra quando foi o último envio e se há algo pendente.
4. **Vender:** `status = 'vendido'` e `data_venda`. Nunca apague o registro: o CRM guarda o histórico de leads por carro.
5. **Disponível só com foto:** um carro só pode ficar `disponivel` se tiver a foto de `ordem = 1`.
6. **Foto de frente:** antes de enviar, corrija a rotação, reduza o lado maior para 1600 px, salve em JPEG qualidade 80 e remova os dados EXIF (inclusive GPS). Grave o carro e a foto na mesma transação.
7. **Primeira carga:** um comando que envia todo o estoque atual e pode ser repetido sem duplicar.
8. **Conferência:** um comando que lista carros disponíveis sem foto, placas repetidas entre carros não vendidos e envios pendentes.

### Campos mínimos e campos que fazem falta

- Mínimo para o carro aparecer: `codigo`, `placa`, `marca`, `modelo`, `ano_modelo`, `status` e a foto de frente.
- `preco`, `versao`, `cambio` e `opcionais` são muito importantes: a página pública, os leads e os vídeos usam esses dados.
  Os vídeos só falam de itens que estão em `opcionais`.

### Placa

A placa é o que liga o carro novo ao carro que o CRM já tem. Com a placa correta, o link de anúncio, os leads e os vídeos
daquele carro são preservados. Placa errada ou vazia faz o carro entrar no CRM como se fosse outro.

## Parte 5 — Ordem da troca

1. Rodar o SQL da Parte 3.
2. App de estoque faz a primeira carga e passa na conferência.
3. Do lado do CRM: trocar a leitura do XML do AutoCerto pela leitura de `loja.*` (trabalho do CRM, não deste app).
4. Comparar os dois estoques (mesmas placas) antes de virar a chave.
5. Só então desligar o AutoCerto.

Até o passo 3 estar no ar, o CRM continua lendo o AutoCerto. Se o AutoCerto for desligado antes, o estoque do CRM
fica congelado e carros vendidos continuam anunciados.
