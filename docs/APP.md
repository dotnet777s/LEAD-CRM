# App do CRM no celular (PWA)

O mesmo site, instalável na tela inicial, com avisos no celular. Sem loja de aplicativos.

## Instalar
- **Android (Chrome):** abrir o CRM, menu da conta (canto superior direito) > "Instalar o app".
- **iPhone (Safari, iOS 16.4 ou mais novo):** Compartilhar > "Adicionar à Tela de Início". Os avisos só funcionam depois de instalar.
- **Computador (Chrome/Edge):** ícone de instalar na barra de endereço, ou "Instalar o app" no menu da conta.

## Avisos
No menu da conta: "Ligar avisos neste aparelho" (cada aparelho liga o seu). Chegam: lead novo, mensagem do cliente no WhatsApp e conversa que a IA passou para uma pessoa. Tocar no aviso abre a conversa ou o lead. Convivem com o Telegram.

## Como funciona
- `/sw.js` (service worker): recebe os avisos e mostra uma página "Sem internet". Nenhum dado do CRM fica guardado no aparelho.
- As chaves dos avisos (VAPID) são geradas sozinhas na primeira vez e ficam no banco. Nada a preencher no `.env`.
- Aparelho que desinstalou é removido da lista no primeiro envio que falhar.
- Depende de HTTPS (o domínio já tem) e da biblioteca `pywebpush` (requirements.txt).
