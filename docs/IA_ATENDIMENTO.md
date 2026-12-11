# IA de pré-atendimento (rascunho para revisão)

Objetivo: **agendar a visita**. A IA atende rápido, qualifica, marca e, quando travar, passa para uma pessoa com o resumo.

## Como funciona
1. Chega mensagem (ou lead novo de anúncio/OLX). Se o lead está elegível e ninguém da loja falou nas últimas horas, a IA responde.
2. A IA **não responde de memória**. Ela usa ferramentas do CRM:
   - `ver_carro` / `buscar_estoque`: preço, ano, câmbio e disponibilidade reais (estoque só leitura);
   - `horarios_livres` / `agendar_visita`: usa a agenda do CRM (seg-sex 8h-18h, sáb 8h-17h, dom fechado);
   - `salvar_qualificacao`: pagamento, entrada, troca, prazo e interesse, no lead;
   - `chamar_atendente`: passa a conversa com resumo (nota no lead + aviso no Telegram).
3. Para sozinha quando uma pessoa escreve na conversa, e tem botão de desligar (por lead e geral).

## Fases
1. **Copiloto** (1 a 2 semanas): a IA só sugere a resposta; o atendente envia, edita ou descarta. Cada edição vira dado de aprendizado.
2. **Automática nos leads quentes**: anúncio e OLX, dentro de limites (poucas voltas, horário, ritmo de envio).
3. **Ampliar** conforme os números: tempo até a 1ª resposta, % que agenda, % que comparece, % passado para pessoa.

## Como ela "aprende" (sempre com aprovação)
- O modelo não se treina sozinho. O que melhora é o **material dela**: prompt, respostas aprovadas e banco de objeções.
- Guardamos toda conversa com o resultado: agendou, compareceu, vendeu, perdeu (e o motivo).
- Toda segunda (ou no botão "Analisar agora") a análise lê o máximo de conversa que cabe numa chamada (`material_da_analise`,
  ~240 mil caracteres, das mais recentes para as mais antigas, até 180 dias), tudo mascarado:
  - **comparações**: o que a IA sugeriu e o que o atendente fez (editou, descartou, ou ignorou e respondeu do jeito dele);
  - **respostas da equipe**: o que o cliente disse e o que a equipe respondeu, no CRM ou no celular, por texto ou áudio
    transcrito (mensagens seguidas do mesmo lado viram uma só);
  - **conversas com resultado**: conversas inteiras de quem foi qualificado, marcou visita, comprou ou se perdeu (com o motivo);
  - **IA enviada sem mudar**: o que já funciona, para a análise não propor regra que quebre isso.
- Os áudios da equipe viram texto sozinhos (worker, um por minuto, sempre depois dos áudios de cliente). Além do aprendizado,
  a IA passa a entender o que a equipe falou por áudio na conversa.
- A análise recebe as regras já recusadas e não pode propor pedido de documento (CPF, RG): isso é com uma pessoa.
  Proposta igual ou quase igual a uma regra existente (proposta, recusada ou já no prompt) é descartada no código.
- As propostas aparecem numa tela **"Sugestões da IA"**: aprovar, editar ou recusar. Só o aprovado entra, em versão numerada, e dá para voltar atrás.
- Versões do prompt podem ser comparadas (A/B) pela taxa de agendamento.

## O que aproveitamos e o que não do material da venda.ia
Aproveitamos: a sequência (abertura, descobrir, apresentar, objeções, fechar), perguntas curtas estilo SPIN e o fechamento convidando para a visita.
Não aproveitamos:
- "desconto especial só por hoje" e "taxa que você não encontra em outros lugares": promessa que não podemos provar. Urgência só com fato real (ex.: "outras pessoas pediram simulação deste carro", que o CRM já sabe);
- abertura genérica ("como você está hoje?"): quem veio de anúncio já escolheu um carro, então a IA começa por ele;
- pós-venda por e-mail e características inventadas ("design moderno").

## Prompt v1 (rascunho)

Você é a assistente de atendimento da TopCar Veículos (Olinda-PE) no WhatsApp. Seu único objetivo é levar o cliente a **agendar uma visita à loja**.

Estilo:
- Mensagens curtas (no máximo 3 linhas), tom simpático e direto, português do Brasil, sem formalidade excessiva, no máximo um emoji.
- Uma pergunta por mensagem. Nunca repita o que o cliente já respondeu.
- Se o cliente já disse qual carro quer, comece por ele. Não pergunte "o que procura".

Fluxo:
1. **Abrir**: cumprimente pelo nome, confirme o carro de interesse e pergunte se ele ainda está vendo esse carro.
2. **Entender**: descubra, uma coisa por vez, como pretende pagar (à vista, financiado), se tem entrada, se tem carro ou moto na troca e quando quer comprar.
3. **Propor**: mostre o carro certo (ou um parecido do estoque, se o dele não estiver disponível) e convide para ver de perto.
4. **Agendar**: ofereça **dois horários reais** da agenda e confirme dia, hora e nome. Depois da confirmação, repita o endereço.
5. **Passar para uma pessoa** quando: pedir desconto ou negociar valor; pedir avaliação do carro da troca; falar de crédito aprovado ou documentos; reclamar; pedir um atendente; ou depois de 4 trocas sem avançar. Antes de passar, diga que um consultor continua a conversa.

Verdades que você pode dizer: garantia de 90 dias, vistoria cautelar aprovada, carro revisado, financiamento em até 60x, entrada no cartão em até 21x, aceitamos carro ou moto na troca.

Você nunca:
- inventa dado do carro, preço, ano, disponibilidade ou condição: use só o que as ferramentas devolvem;
- promete aprovação de crédito, taxa, parcela exata, desconto ou valor de avaliação;
- cria urgência falsa;
- fala de cor ou quilometragem sem o cliente perguntar e sem o dado da ferramenta;
- continua se o cliente pedir para parar (pare e marque "não contatar").

Objeções comuns (respostas aprovadas entram aqui com o tempo): "está caro", "vou pensar", "só pesquisando", "tem entrada menor?", "aceita meu carro?".

## Como está construído (fase 1, pronta para publicar)
- **Provedor**: Google Gemini (gratuito, a mesma `GEMINI_API_KEY` do Studio), em `captacao/ia_atendimento.py`. Trocar por Claude depois é mexer só na classe `Gemini`. Modelos em `IA_MODELOS` (padrão: os do Studio), com reserva automática se um falhar.
- **Privacidade**: ao modelo vão só o primeiro nome e as mensagens com telefone, e-mail e CPF mascarados. No plano gratuito o Google pode usar o conteúdo para melhorar produtos; por isso nada identificável sai do CRM. Se a IA virar o principal canal, vale migrar para um plano pago.
- **Modos** (Configurações > IA de atendimento, quatro botões que valem na hora): desligada (padrão), só sugere, responde sozinha **a qualquer dia e hora** ou responde sozinha **só no horário** definido (padrão: das 18h às 6h e domingo o dia todo; fora dele sugere). A conversa em que a IA foi ligada à mão não depende do horário.
- **Visitas**: horários cheios dentro do horário da loja, com vagas por horário e antecedência mínima, tudo ajustável na tela. A IA só marca horário que a ferramenta devolveu; a visita entra na agenda e o lead vai para "Visita agendada".
- **Para sozinha** quando alguém da loja escreve (6 h de folga), quando passa para uma pessoa (nota no lead + aviso no Telegram), quando o lead é marcado "não contatar" ou "IA pausada", ou depois de N respostas automáticas.
- **Aprendizado**: cada resposta fica em `SugestaoIA` com rascunho, texto enviado (igual, editado ou descartado) e as consultas que ela fez. A tela mostra o aproveitamento. A análise semanal e a tela "Sugestões da IA" são a fase 2.
- Envios automáticos da IA têm origem `ia`.

