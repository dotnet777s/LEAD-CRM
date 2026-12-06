// App do CRM: instalar na tela inicial e ligar os avisos no celular.
(function () {
  if (!('serviceWorker' in navigator)) return;
  var csrf = (document.body.getAttribute('hx-headers') || '').match(/"X-CSRFToken":\s*"([^"]+)"/);
  csrf = csrf ? csrf[1] : '';
  var caixa = document.getElementById('app-opcoes');
  var instalar = null, reg = null;
  var ios = /iphone|ipad|ipod/i.test(navigator.userAgent);
  var instalado = window.matchMedia('(display-mode: standalone)').matches || navigator.standalone;

  navigator.serviceWorker.register('/sw.js', {scope: '/'}).then(function (r) { reg = r; atualizar(); });
  window.addEventListener('beforeinstallprompt', function (e) { e.preventDefault(); instalar = e; atualizar(); });
  window.addEventListener('appinstalled', function () { instalar = null; instalado = true; atualizar(); });

  function b64(s) { s = (s + '='.repeat((4 - s.length % 4) % 4)).replace(/-/g, '+').replace(/_/g, '/');
    var r = atob(s), o = new Uint8Array(r.length); for (var i = 0; i < r.length; i++) o[i] = r.charCodeAt(i); return o; }
  function post(url, corpo) { return fetch(url, {method: 'POST', headers: {'X-CSRFToken': csrf, 'Content-Type': 'application/json'}, body: JSON.stringify(corpo)}); }

  function linha(texto, acao) {
    var b = document.createElement('button'); b.type = 'button'; b.textContent = texto; b.addEventListener('click', acao); caixa.appendChild(b);
  }
  function atualizar() {
    if (!caixa) return;
    caixa.innerHTML = '';
    if (instalar) linha('📲 Instalar o app', function () { instalar.prompt(); });
    else if (ios && !instalado) linha('📲 Instalar o app', function () { alert('No iPhone: toque em Compartilhar e depois em "Adicionar à Tela de Início". Os avisos só funcionam depois de instalar.'); });
    if (!('PushManager' in window) || !reg) return;
    if (ios && !instalado) return;
    reg.pushManager.getSubscription().then(function (s) {
      if (s) linha('🔕 Desligar avisos neste aparelho', function () { post('/app/push/sair/', {endpoint: s.endpoint}).then(function () { return s.unsubscribe(); }).then(atualizar); });
      else if (Notification.permission !== 'denied') linha('🔔 Ligar avisos neste aparelho', ligar);
      else linha('🔔 Avisos bloqueados no navegador', function () { alert('Libere as notificações deste site nas configurações do navegador.'); });
    });
  }
  function ligar() {
    Notification.requestPermission().then(function (p) {
      if (p !== 'granted') return atualizar();
      fetch('/app/push/chave/').then(function (r) { return r.json(); }).then(function (d) {
        return reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: b64(d.chave)});
      }).then(function (s) { return post('/app/push/inscrever/', s.toJSON()); }).then(atualizar)
        .catch(function () { alert('Não foi possível ligar os avisos agora.'); });
    });
  }
})();
