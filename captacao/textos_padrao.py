"""Textos padrão do follow-up e da agenda, com quebra de linha. Os antigos (de uma linha só) ficam aqui para a atualização
saber o que pode trocar: só mexe em quem ainda está com o texto original, nunca no que a loja editou."""

PASSOS = [
    dict(ordem=1, espera_dias=0, espera_horas=1, hora_envio=None, variantes=[
        "Olá, {nome}! 👋\n\nAqui é da TopCar Veículos. Vi que você se interessou pelo {carro}.\n\nFicou alguma dúvida sobre valores ou condições? Posso te ajudar por aqui.",
        "Olá, {nome}, tudo bem?\n\nFalo da TopCar Veículos. Você demonstrou interesse no {carro}.\n\nAinda faz sentido para você? Fico à disposição.",
        "Olá, {nome}! 😊\n\nSei que a rotina é corrida, então serei breve: continuo à disposição para ajudar com o {carro}.\n\nQuer retomar de onde paramos?"]),
    dict(ordem=2, espera_dias=1, espera_horas=0, hora_envio=10, variantes=[
        "Olá, {nome}!\n\nConseguiu ver minha mensagem anterior?\n\nPosso enviar mais fotos e as condições de pagamento do {carro}.",
        "{nome}, passando rapidinho 👋\n\nSe quiser, simulo a parcela do {carro} com a entrada que você preferir.",
        "Olá, {nome}!\n\nSe ainda estiver pensando no {carro}, posso te mostrar também outras opções parecidas.\n\nQuer ver?"]),
    dict(ordem=3, espera_dias=2, espera_horas=0, hora_envio=10, variantes=[
        "Olá, {nome}!\n\nSurgiram algumas opções interessantes aqui na loja.\n\nVocê ainda está procurando um carro?",
        "{nome}, tudo bem?\n\nQueria saber se você ainda tem interesse no {carro}. Se sim, te passo as condições atuais.",
        "Olá, {nome}, uma pergunta rápida:\n\nvocê ainda busca um carro ou já resolveu? Assim sei como te ajudar melhor."]),
    dict(ordem=4, espera_dias=3, espera_horas=0, hora_envio=10, variantes=[
        "Olá, {nome}!\n\nComo não tivemos retorno, vou encerrar o atendimento por agora para não incomodar.\n\nQuando quiser retomar, é só me chamar por aqui. 🤝",
        "Olá, {nome}, vou pausar nosso atendimento por aqui.\n\nSe ainda fizer sentido, responda esta mensagem que continuamos de onde paramos.",
        "{nome}, não quero ser insistente, então este é meu último contato por ora.\n\nSe precisar, estou à disposição. 🤝"]),
]

TEXTO_PORTAL = ("Olá, {nome}! 👋\n\nAqui é da TopCar Veículos. Recebemos seu interesse no {carro}.\n\n"
                "Posso te passar mais detalhes e as condições de pagamento?")

CONFIRMACAO = ("Olá, {nome}! ✅\n\nSua visita à TopCar Veículos está agendada:\n📅 {dia}, {data}\n🕒 {hora}\n📍 {endereco}\n\n"
               "Qualquer imprevisto, é só avisar por aqui.")
LEMBRETE = ("Olá, {nome}! 👋\n\nLembrando da sua visita à TopCar Veículos {quando}, às {hora}.\n📍 {endereco}\n\nTe esperamos!")
POS = ("Olá, {nome}! 😊\n\nObrigado pela visita à TopCar Veículos.\n\nSe ficou alguma dúvida ou quiser simular o pagamento, é só me chamar por aqui.")

ANTIGOS_CONFIRMACAO = ("Olá, {nome}! Sua visita à TopCar Veículos está agendada para {dia}, {data}, às {hora}. "
                       "Endereço: {endereco}. Qualquer imprevisto, é só avisar por aqui.")
ANTIGOS_LEMBRETE = "Olá, {nome}! Lembrando da sua visita à TopCar Veículos {quando}, às {hora}. Endereço: {endereco}. Te esperamos!"
ANTIGOS_POS = ("Olá, {nome}! Obrigado pela visita à TopCar Veículos. Se ficou alguma dúvida ou quiser simular "
               "o pagamento, é só me chamar por aqui.")
ANTIGO_TEXTO_PORTAL = ("Olá, {nome}! Aqui é da TopCar Veículos. Recebemos seu interesse em {carro}. "
                       "Posso te passar mais detalhes e as condições de pagamento?")
ANTIGOS_PASSOS = [
    ["Olá, {nome}! Tudo bem? Aqui é da TopCar Veículos. Passando para saber se ficou alguma dúvida sobre {carro}. Posso ajudar com valores ou condições?",
     "Olá, {nome}, tudo bem? Falo da TopCar Veículos. Você demonstrou interesse em {carro}. Ainda faz sentido para você? Fico à disposição.",
     "Olá, {nome}! Sei que a rotina é corrida, então serei breve: continuo à disposição para ajudar com {carro}. Quer retomar de onde paramos?"],
    ["Olá, {nome}! Conseguiu ver minha mensagem anterior? Posso enviar mais fotos e as condições de pagamento de {carro}.",
     "{nome}, passando rapidamente: se quiser, simulo a parcela de {carro} com a entrada que você preferir.",
     "Olá, {nome}! Se ainda estiver pensando em {carro}, posso te mostrar também outras opções parecidas. Quer ver?"],
    ["Olá, {nome}! Surgiram algumas opções interessantes aqui na loja. Você ainda está procurando um carro?",
     "{nome}, tudo bem? Queria saber se você ainda tem interesse em {carro}. Se sim, passo as condições atuais.",
     "Olá, {nome}, uma pergunta rápida: você ainda busca um carro ou já resolveu? Assim sei como ajudar melhor."],
    ["Olá, {nome}! Como não tivemos retorno, vou encerrar o atendimento por agora para não incomodar. Quando quiser retomar, é só me chamar por aqui.",
     "Olá, {nome}, vou pausar nosso atendimento por aqui. Se ainda fizer sentido, responda esta mensagem que continuamos de onde paramos.",
     "{nome}, não quero ser insistente, então este é meu último contato por ora. Se precisar, estou à disposição."],
]
