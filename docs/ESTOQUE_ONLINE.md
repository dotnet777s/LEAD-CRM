# Estoque pelo banco da loja

O integrador da loja grava uma cópia do estoque no Postgres do servidor (schema `estoque`). O CRM **só lê**
(usuário `crm_leitura`, conexão em modo somente leitura) e guarda um espelho nas tabelas `estoque_*` dele.

## Como o CRM usa

- O id do carro no CRM é o `estoque.carros.id`.
- Só aparecem os carros **em loja** (`situacao_codigo = disponivel`). Preparação e reservado ficam guardados (o Studio
  mantém o conteúdo); vendido e apagado saem das telas e o Studio remove o conteúdo deles.
- Preço: `preco_classificados`.
- Só a primeira foto (`estoque.fotos`), baixada quando o `foto_id` muda.
- O serviço `adcrm-telegram` atualiza a cada 60 s. A loja só envia quando algo muda, por isso não há aviso de estoque parado.
- Se a origem vier vazia ou com menos de metade dos carros, nada é alterado.

## Variáveis no `.env`

`ESTOQUE_FONTE` (`autocerto` ou `integrador`), `ESTOQUE_PG_HOST`, `ESTOQUE_PG_PORTA`, `ESTOQUE_PG_BANCO`,
`ESTOQUE_PG_USUARIO`, `ESTOQUE_PG_SENHA`. Opcional: `ESTOQUE_PG_INTERVALO_SEG`.

## Virada (uma vez)

1. `manage.py testar_estoque_pg` — testa a conexão e mostra o que o CRM enxerga. Não grava.
2. `manage.py converter_ids_estoque` — mostra a tabela id atual → id novo (pela placa). Não grava.
3. Parar `adcrm-web`, `adcrm-telegram`, `adcrm-meta`, `adcrm-portais` e `adcrm-studio`.
4. Cópia de segurança: banco do CRM e pasta de dados do Studio.
5. `manage.py migrate`
6. `manage.py converter_ids_estoque --aplicar --studio-dados /var/lib/adcrm-studio --registro /root/backups/ids_estoque.json`
7. No `.env`: `ESTOQUE_FONTE=integrador`. Depois `manage.py sincronizar_estoque` e conferir com `manage.py estoque_status`.
8. Ligar os serviços.

Voltar atrás: parar os serviços, restaurar a cópia do banco e do Studio e pôr `ESTOQUE_FONTE=autocerto`.

Os links de anúncios antigos (`/v/<id>-slug/`) continuam funcionando: os ids anteriores ficam em `estoque_id_antigo`.

## Limites conhecidos

- A porta 32768 do Postgres está publicada para a internet. O CRM usa `127.0.0.1`.
- Carro sem placa, ou com placa diferente nos dois lados, entra como carro novo.
