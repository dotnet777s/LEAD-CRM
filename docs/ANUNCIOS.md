# Gestão de anúncios no CRM

Tela: **Resultados > Gestão de anúncios** (só gestor).

- Lê da Meta os anúncios, conjuntos, campanhas e o gasto por dia (de hora em hora e no botão "Atualizar agora").
- Cruza com os leads: custo por lead, qualificado, visita e venda, por anúncio.
- Avisa: carro anunciado fora do estoque, gasto sem lead, pouco clique, verba acima do teto.
- **Sugestões da semana**: pausar, escalar, trocar criativo ou aguardar, com o motivo em números. Quem aplica é você, no Gerenciador da Meta.
- Comandos (desligados por padrão; para ligar, `META_ADS_COMANDOS=1` no .env, e o token precisa de `ads_management`): ligar e pausar anúncio; mudar a verba diária.
  Nenhum aumento passa de verba do mês ÷ 30,4. O CRM não cria campanha nem muda público.

## Conectar (quem administra a conta de anúncios)

1. Em business.facebook.com > Configurações do negócio > Usuários > **Usuários do sistema**, crie um.
2. Em "Atribuir ativos", dê a ele a conta de anúncios (gerenciar campanhas).
3. "Gerar novo token", escolhendo um app do seu negócio, com `ads_read`. É o suficiente: o CRM só lê e sugere.
   (`ads_management` só se um dia ligar os comandos.)
4. No servidor, em `/opt/adcrm/.env`: `META_AD_ACCOUNT_ID=` (o número da conta) e `META_ADS_TOKEN=`.
5. `systemctl restart adcrm-web adcrm-meta`.

O token dá poder sobre a verba: nunca o envie por mensagem.

## Parâmetros de URL nos anúncios

`utm_source=facebook&utm_medium=paid&utm_campaign={{campaign.name}}&utm_content={{ad.name}}&utm_term={{ad.id}}`

Com `utm_term={{ad.id}}` o lead é ligado ao anúncio certo mesmo com nomes repetidos.
