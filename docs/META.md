# Anúncios da Meta e o CRM

## O que o CRM informa à Meta

| Quando | Evento | Por onde |
|---|---|---|
| Abre o catálogo ou a página do carro | PageView, ViewContent | Pixel e API de Conversões |
| Envia o formulário | Lead | Pixel e API de Conversões |
| Clica para abrir o WhatsApp | Contact | Pixel e API de Conversões |
| Lead passa para Qualificado | QualifiedLead | API de Conversões |
| Visita agendada | Schedule (e QualifiedLead, se ainda não foi) | API de Conversões |
| Venda | Purchase com o valor (e QualifiedLead, se ainda não foi) | API de Conversões |

Pixel e servidor usam o mesmo `event_id`, então a Meta não conta duas vezes. Dados pessoais vão em hash. Da página, só
quem aceitou os cookies. A qualidade depende de a equipe **mover o lead de etapa** e informar o valor na venda.

## Anúncio que abre o WhatsApp

O lead é etiquetado e o CRM guarda o ID do anúncio. Com `META_CAPI_ANUNCIO_WHATSAPP=1`, as etapas dele também são
informadas (correspondência pelo telefone). Os eventos de **mensagens** da Meta (`business_messaging`) exigem a API
oficial do WhatsApp, que a Evolution não é: por isso a Meta pode não atribuir todas essas conversões ao anúncio.

## Conferir

`python manage.py meta_testar --codigo TESTxxxxx` (o código está em Gerenciador de Eventos > Testar eventos). A fila
aparece no CRM em **Eventos Meta**.
