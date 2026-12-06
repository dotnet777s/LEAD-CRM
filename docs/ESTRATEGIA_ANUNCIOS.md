# Estratégia de anúncios: lead qualificado na hora da compra

Verba: R$ 1.500/mês com impostos, cerca de R$ 1.300 de mídia (uns R$ 43 por dia). No CRM, o campo "Verba do mês" deve ficar em 1.300. Objetivo: vender o máximo de carros. Unidade: Olinda.
Rascunho para revisão. Sem acesso à conta da Meta ainda, então nada aqui foi medido: são hipóteses a testar.

## 1. O que a verba permite (e o que não)
- A Meta aprende bem com cerca de 50 resultados por semana em cada conjunto. Com R$ 49/dia isso não acontece em "venda" nem em "visita". Por isso: **poucos conjuntos, poucos anúncios, nada de dividir a verba em muitas campanhas**.
- Otimizar para o evento mais fundo só quando houver volume. No começo otimiza-se para **Lead** (formulário em 2 passos já filtra) e usa-se o resto (qualificado, visita, venda) para decidir o que pausar e o que escalar. Quando passar de umas 30 a 50 qualificações por mês, testar otimizar para QualifiedLead.
- Julgar anúncio por **custo por visita e por venda**, nunca só por custo por lead. Lead barato que não responde é o pior cenário.

## Decisões (2026-12-06)
- **Anúncio direto para o WhatsApp** (mensagem), porque a página de captura trouxe pouco volume. A página fica como teste futuro.
- **Mudanças feitas à mão no Gerenciador da Meta**, para não arriscar bloqueio. O CRM só lê e sugere (`META_ADS_COMANDOS` desligado por padrão; os botões de pausar e de verba só aparecem se for ligado).
- Como a Meta não recebe a qualidade do lead (Evolution, não a API oficial), ela otimiza por **conversa iniciada**. A qualidade é medida no CRM: o lead é ligado ao anúncio pelo ID que vem na mensagem, e a IA de atendimento e o follow-up transformam a conversa em visita. Por isso a decisão de pausar e escalar usa custo por visita e por venda.

## 2. Estrutura enxuta (3 frentes)
| Frente | Papel | Parte da verba | Público |
|---|---|---|---|
| Captação | achar quem está comprando agora | ~65% | Grande Recife (raio de uns 35 km de Olinda), 25 a 55 anos, público amplo (Advantage+), excluindo clientes e leads recentes |
| Reencontro | fechar quem já mostrou interesse | ~25% | quem viu página de carro e não chamou (7 a 14 dias), quem interagiu com o Instagram, quem clicou e não preencheu |
| Teste | criativo ou oferta nova | ~10% | mesmo da captação, um anúncio por vez |

- Um anúncio por carro em destaque (preço e carro corretos na página). Carro vendido sai do ar sozinho (alerta já existe; falta pausar com um clique).
- Verba parada em carro de pouca procura vai para o carro que gera conversa.

## 3. Intenção de compra: como separar curioso de comprador
- **No anúncio**: preço do carro à mostra, parcela estimada, "entrada no cartão em até 21x" e "aceitamos seu carro". Quem não tem como comprar se auto-exclui no clique, o que sobe a qualidade e derruba o custo por visita.
- **No formulário (2 passos)**: pagamento, entrada, troca e prazo já classificam A, B e C. Classe A é o que a IA e o consultor atendem primeiro.
- **No CRM**: só QualifiedLead, Schedule e Purchase voltam para a Meta, para ela aprender a achar esse perfil.
- **Velocidade**: lead de anúncio respondido em minutos agenda muito mais. A IA de atendimento e o follow-up cuidam disso (ver IA_ATENDIMENTO.md).

## 4. Criativo (junto do motor de vídeo)
- Regras fixas: sem cor, sem km, só opcional que se destaca, preço nunca na primeira cena, chamada final sempre para o WhatsApp, sem prometer crédito.
- Formato 9:16 para Reels e Stories (onde está o público de carro usado em Recife); imagem de feed como reserva.
- Cada carro: 3 ganchos diferentes nos 3 primeiros segundos. Roda tudo por uns R$ 30 de gasto cada. Pausa quem estiver acima de 2x o custo por visita mediano; o vencedor vira o padrão do próximo vídeo.
- Frequência acima de 3 na captação: trocar o criativo, não aumentar a verba.

## 5. Ritmo de operação
- **Diário (2 min, no CRM)**: alertas (carro fora do estoque, gasto sem lead, verba acima do teto).
- **Semanal (segunda)**: ranking por custo por visita e por venda, lista do que pausar, escalar e testar, com o motivo. Você confirma, o CRM executa.
- **Mensal**: revisão da divisão da verba e das hipóteses acima, com os números reais.

## 6. O que o CRM vai ganhar (em ordem)
1. **Recomendações com motivo** (pausar, escalar, trocar criativo), usando custo por visita e por venda por anúncio, que o CRM já calcula. Feito: aparecem em Anúncios > "Sugestões para esta semana"; você aplica no Gerenciador.
2. **Plano de carros para anunciar** (feito, em Anúncios): pontua o estoque (procura medida por visualizações e conversas, tempo parado, fotos, preço) e sugere quais carros merecem verba na semana, e quanto.
3. **Públicos a partir do CRM**: enviar para a Meta (em formato anonimizado) a lista de compradores para excluir e, com volume, criar públicos parecidos; e os que viram carro e não chamaram para o Reencontro.
4. ~~Criar campanha pelo CRM~~ descartado: campanhas são criadas à mão. O CRM entrega o plano (carros, verba por frente, criativos) para você montar.
5. **Relatório semanal** automático com decisão sugerida.

## 7. Riscos e limites
- Volume baixo gera números instáveis: decidir só com gasto mínimo por anúncio (uns R$ 30) e pelo menos uma semana.
- Mensagens do WhatsApp (Evolution) não são eventos de conversa oficiais da Meta; por isso o formulário é o caminho principal de medição.
- Eventos enviados à Meta de quem veio do WhatsApp dependem da decisão de privacidade (`META_CAPI_ANUNCIO_WHATSAPP`).
- Nenhuma ação que gaste verba é feita sem a sua confirmação.

## 8. O que falta de você
- Conta de anúncios e token no `.env` do servidor (ver ANUNCIOS.md), mais a UTM nos anúncios. Com isso eu leio o que já rodou e ajusto esta estratégia aos números reais.
- Dizer se hoje o anúncio leva para a página de captura, para o WhatsApp direto, ou os dois, e qual era a verba/dia durante os 4 dias de teste.
