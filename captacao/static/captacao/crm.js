(function () {
  var d = document, dlg = d.getElementById('dlg'), box = d.getElementById('dlg-box'), toast = d.getElementById('toast');
  var ultimo = null, ctx = null, tocar = false;
  try { tocar = localStorage.getItem('som') === '1'; } catch (e) {}

  function csrf() { return (d.body.getAttribute('hx-headers') || '').match(/"X-CSRFToken":\s*"([^"]+)"/)?.[1] || ''; }
  function mostrar(msg) {
    toast.textContent = msg; toast.hidden = false;
    clearTimeout(mostrar.t); mostrar.t = setTimeout(function () { toast.hidden = true; }, 5000);
  }
  function beep() {
    if (!tocar) return;
    try {
      ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
      [0, 0.22].forEach(function (atraso) {
        var o = ctx.createOscillator(), g = ctx.createGain();
        o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
        g.gain.setValueAtTime(0.2, ctx.currentTime + atraso); g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + atraso + 0.18);
        o.start(ctx.currentTime + atraso); o.stop(ctx.currentTime + atraso + 0.2);
      });
    } catch (e) {}
  }

  // erros de ações (ex.: envio pela API recusado) aparecem como aviso
  d.body.addEventListener('htmx:responseError', function (e) { var t = (e.detail.xhr && e.detail.xhr.responseText) || ''; if (t && t.length < 300) mostrar(t); });

  // ---- Story em preparo: não prende a tela; avisa (em qualquer página) quando as cenas ficam prontas ----
  function pendentes(lista) {
    try {
      if (lista) localStorage.setItem('tc_pecas', JSON.stringify(lista));
      return JSON.parse(localStorage.getItem('tc_pecas') || '[]');
    } catch (e) { return []; }
  }
  function avisoPronto(info) {
    var falhou = info.status === 'erro';
    toast.textContent = (falhou ? '⚠ Não deu certo: ' : '🎬 Cenas prontas: ') + (info.titulo || 'Story') + '  ';
    var a = d.createElement('a'); a.href = info.url; a.textContent = falhou ? 'Abrir →' : 'Revisar →'; a.style.cssText = 'color:inherit;text-decoration:underline';
    var x = d.createElement('button'); x.type = 'button'; x.textContent = ' ✕'; x.setAttribute('aria-label', 'Fechar aviso'); x.style.cssText = 'background:none;border:0;color:inherit;cursor:pointer;font-weight:800';
    x.onclick = function () { toast.hidden = true; };
    toast.appendChild(a); toast.appendChild(x);
    clearTimeout(mostrar.t); toast.hidden = false;   // fica até a pessoa abrir ou fechar
    beep(); if (navigator.vibrate) navigator.vibrate(200);
  }
  var olhando = null;
  function conferir() {
    clearTimeout(olhando);
    var ids = pendentes();
    if (!ids.length) return;
    fetch('/estudio/pecas/estado/?ids=' + ids.join(','), { credentials: 'same-origin' })
      .then(function (r) { return r.ok ? r.json() : {}; })
      .then(function (estados) {
        var sobra = pendentes().filter(function (id) {
          var s = estados[id];
          if (!s || s.status === 'preparando') return true;
          if (s.status !== 'descartado') avisoPronto(s);
          return false;
        });
        pendentes(sobra);
      })
      .catch(function () {})
      .then(function () { if (pendentes().length) olhando = setTimeout(conferir, 5000); });
  }
  d.body.addEventListener('storyCriado', function (e) {
    if (dlg.open) dlg.close();
    pendentes(pendentes().concat(e.detail.id).slice(-10));
    mostrar('Story criado! Estou montando as cenas e aviso quando estiverem prontas.');
    var envio = d.getElementById('cp-envio');   // na página do carro, o cartão novo aparece na hora
    if (envio) htmx.ajax('GET', envio.dataset.atualizar, { target: '#vcarro', swap: 'outerHTML' });
    olhando = setTimeout(conferir, 5000);
  });
  conferir();

  // ---- diálogo (painel do lead e formulários) ----
  d.body.addEventListener('htmx:afterSwap', function (e) {
    if (e.detail.target === box && !dlg.open) dlg.showModal();
  });
  d.body.addEventListener('fecharDlg', function () { if (dlg.open) dlg.close(); });
  dlg.addEventListener('close', function () { box.innerHTML = ''; htmx.trigger(d.body, 'quadroAtualizar'); });
  dlg.addEventListener('click', function (e) { if (e.target === dlg) dlg.close(); });

  function rotuloSom(b) { b.classList.toggle('on', tocar); var t = b.querySelector('span'); if (t) t.textContent = tocar ? 'Som ligado' : 'Som desligado'; }
  // ---- som ----
  d.addEventListener('click', function (e) {
    var b = e.target.closest('#som'); if (!b) return;
    tocar = !tocar; try { localStorage.setItem('som', tocar ? '1' : '0'); } catch (x) {}
    rotuloSom(b); if (tocar) beep();
  });

  // ---- WhatsApp: abre a conversa e marca o atendimento ----
  d.addEventListener('click', function (e) {
    var a = e.target.closest('.js-wa'); if (!a) return;
    try {
      fetch(a.dataset.marcar, { method: 'POST', keepalive: true, headers: { 'X-CSRFToken': csrf() } })
        .then(function () { htmx.trigger(d.body, 'quadroAtualizar'); });
    } catch (x) {}
  });

  // ---- abas (celular) ----
  function aba(etapa) {
    d.querySelectorAll('.abas button').forEach(function (b) { b.classList.toggle('ativa', b.dataset.etapa === etapa); });
    d.querySelectorAll('.col').forEach(function (c) { c.classList.toggle('ativa', c.dataset.etapa === etapa); });
    try { localStorage.setItem('aba', etapa); } catch (x) {}
  }
  d.addEventListener('click', function (e) { var b = e.target.closest('.abas button'); if (b) aba(b.dataset.etapa); });

  // ---- arrastar (computador) ----
  function iniciarSortable(raiz) {
    if (!window.Sortable) return;
    raiz.querySelectorAll('.lista').forEach(function (el) {
      Sortable.create(el, {
        group: 'leads', animation: 150, delay: 180, delayOnTouchOnly: true, ghostClass: 'sortable-ghost', chosenClass: 'sortable-chosen',
        onStart: function () { window.__arrastando = true; },
        onEnd: function (ev) {
          window.__arrastando = false;
          var de = ev.from.dataset.etapa, para = ev.to.dataset.etapa, card = ev.item;
          if (de === para) return;
          var comForm = (raiz.dataset.comForm || '').split(',');
          if (comForm.indexOf(para) >= 0) {
            htmx.ajax('GET', card.dataset.moverUrl + '?etapa=' + para, { target: '#dlg-box', swap: 'innerHTML' });
          } else {
            htmx.ajax('POST', card.dataset.diretoUrl, { values: { etapa: para }, swap: 'none' });
          }
        }
      });
    });
  }

  // ---- SLA ao vivo (verde < 5 min, amarelo < 30, vermelho acima) ----
  function atualizarSla() {
    var agora = Date.now() / 1000;
    d.querySelectorAll('.card[data-sla]').forEach(function (c) {
      var s = agora - Number(c.dataset.ts), el = c.querySelector('.sla'); if (!el) return;
      var m = Math.floor(s / 60);
      el.className = 'sla ' + (s < 300 ? 'ok' : s < 1800 ? 'warn' : 'late');
      el.textContent = m < 60 ? m + ' min' : Math.floor(m / 60) + ' h';
    });
  }
  setInterval(atualizarSla, 15000);

  d.body.addEventListener('htmx:beforeRequest', function (e) {
    if (window.__arrastando && e.detail.elt && e.detail.elt.id === 'quadro') e.preventDefault();
  });

  d.body.addEventListener('htmx:afterSwap', function (e) {
    var q = e.detail.target; if (!q || q.id !== 'quadro') return;
    var dados = q.querySelector('#qdados');
    var novo = dados ? Number(dados.dataset.ultimo) : 0;
    if (ultimo !== null && novo > ultimo) { mostrar('Novo lead chegou!'); beep(); d.title = '(●) Novo lead · TopCar'; setTimeout(function () { d.title = 'TopCar · Leads'; }, 8000); }
    ultimo = novo;
    var raiz = q.querySelector('.quadro'); if (raiz) iniciarSortable(raiz);
    var salva = null; try { salva = localStorage.getItem('aba'); } catch (x) {}
    aba(salva && q.querySelector('.col[data-etapa="' + salva + '"]') ? salva : 'novo');
    atualizarSla();
  });

  var som = d.getElementById('som'); if (som) rotuloSom(som);
  d.addEventListener('click', function (e) { var f = e.target.closest('#filtrar'); if (!f) return; var barra = d.getElementById('filtros'); var aberto = barra.classList.toggle('abrir'); f.setAttribute('aria-expanded', aberto); });

  // ---- menu lateral (celular) ----
  var app = d.querySelector('.app');
  d.addEventListener('click', function (e) {
    if (e.target.closest('#menu-btn')) app.classList.toggle('menu-aberto');
    else if (e.target.closest('#veu')) app.classList.remove('menu-aberto');
  });

  // ---- conversas ----
  var chat = d.getElementById('chat');
  function rolarFim(el, forcar) {
    if (!el) return;
    if (forcar || el.scrollHeight - el.scrollTop - el.clientHeight < 140) el.scrollTop = el.scrollHeight;
  }
  d.body.addEventListener('htmx:beforeSwap', function (e) {
    var t = e.detail.target; if (t && t.id === 'c-msgs') t._perto = t.scrollHeight - t.scrollTop - t.clientHeight < 140;
  });
  d.body.addEventListener('htmx:afterSwap', function (e) {
    var t = e.detail.target; if (!t) return;
    if (t.id === 'c-conv') {
      if (chat) chat.classList.add('em-conversa');
      rolarFim(d.getElementById('c-msgs'), true);
      var ta = d.querySelector('#c-form textarea'); if (ta && !ta.disabled && matchMedia('(hover:hover)').matches) ta.focus();
      var m = d.querySelector('#c-conv .c-topo h2');
      d.querySelectorAll('.c-item').forEach(function (b) { b.classList.remove('ativo'); });
    } else if (t.id === 'c-msgs') { rolarFim(t, !!t._perto); }
  });
  d.addEventListener('keydown', function (e) {
    var ta = e.target.closest && e.target.closest('#c-form textarea');
    if (ta && e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (ta.value.trim()) htmx.trigger(ta.form, 'submit'); }
  });
  d.addEventListener('change', function (e) {
    var s = e.target.closest('#c-rapidas'); if (!s || !s.value) return;
    var ta = d.querySelector('#c-form textarea');
    if (ta && !ta.disabled) { ta.value = s.value; ta.focus(); } else { try { navigator.clipboard.writeText(s.value); mostrar('Texto copiado'); } catch (x) {} }
    s.value = '';
  });
  d.addEventListener('input', function (e) {
    var ta = e.target.closest('#c-form textarea'); if (!ta) return; ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 140) + 'px';
  });
  d.addEventListener('click', function (e) {
    var it = e.target.closest('.c-item'); if (!it) return;
    d.querySelectorAll('.c-item').forEach(function (b) { b.classList.toggle('ativo', b === it); });
    it.classList.remove('nl'); var un = it.querySelector('.un'); if (un) un.remove();
    var aberto = d.querySelector('#c-estado input[name=lead]'); if (aberto) aberto.value = it.dataset.lead;   // mantém o destaque na atualização
    try { history.replaceState(null, '', '/conversas/?lead=' + it.dataset.lead); } catch (x) {}
  });
  d.addEventListener('DOMContentLoaded', function () { rolarFim(d.getElementById('c-msgs'), true); });

  // abas e filtros da lista: marca o escolhido e guarda nos campos que a atualização automática envia (captura: antes do htmx)
  d.addEventListener('click', function (e) {
    var b = e.target.closest('.abas-c button, .c-filtros button'); if (!b) return;
    var nome = b.dataset.aba ? 'aba' : 'f', campo = d.querySelector('#c-estado input[name=' + nome + ']');
    if (campo) campo.value = b.dataset.aba || b.dataset.f;
    b.parentNode.querySelectorAll('button').forEach(function (x) { x.classList.toggle('on', x === b); });
  }, true);

  // ---- responder e reagir a uma mensagem ----
  function responderA(id, trecho) {
    d.querySelectorAll('.in-responder').forEach(function (i) { i.value = id; });
    var box = d.getElementById('responder-box'); if (!box) return;
    box.hidden = !id; d.getElementById('responder-txt').textContent = trecho || '';
    var ta = d.querySelector('#c-form textarea'); if (id && ta && !ta.disabled) ta.focus();
  }
  d.addEventListener('click', function (e) {
    var r = e.target.closest('[data-responder]');
    if (r) { responderA(r.dataset.responder, r.dataset.trecho); return; }
    if (e.target.closest('#responder-x')) { responderA('', ''); return; }
    var rg = e.target.closest('[data-reagir]');
    var meu = rg && rg.parentNode.querySelector('.menu-reacao');
    d.querySelectorAll('.menu-reacao').forEach(function (m) { if (m !== meu && !m.contains(e.target)) m.hidden = true; });
    if (meu) meu.hidden = !meu.hidden;
  });
  // a conversa se atualiza sozinha, mas não pode fechar o menu de reação nem cortar um áudio ou vídeo tocando
  d.body.addEventListener('htmx:beforeRequest', function (e) {
    var t = e.detail.elt; if (!t || t.id !== 'c-msgs') return;
    var tocando = [].some.call(t.querySelectorAll('audio,video'), function (m) { return !m.paused; });
    if (tocando || t.querySelector('.menu-reacao:not([hidden])')) e.preventDefault();
  });

  // ---- barra de ações da conversa (estilo Avise Aí) ----
  d.addEventListener('click', function (e) {
    var b = e.target.closest('[data-preencher]');
    if (b) {
      fetch(b.dataset.preencher, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (j) {
        var ta = d.querySelector('#c-form textarea');
        if (j.erro) { mostrar(j.erro); return; }
        if (ta && !ta.disabled) { ta.value = j.texto; ta.dispatchEvent(new Event('input')); ta.focus(); }
        else { try { navigator.clipboard.writeText(j.texto); mostrar('Texto copiado'); } catch (x) {} }
      });
      return;
    }
    var item = e.target.closest('.lista-mais > button'); if (item) item.closest('.mais-acoes').open = false;   // escolheu no menu: fecha
    if (e.target.closest('[data-fechar]')) { var pf = e.target.closest('.painel-ferr'); if (pf) pf.hidden = true; return; }
    var a = e.target.closest('[data-abrir]');
    if (a) {
      var pop = a.closest('details.pop'); if (pop) pop.open = false;
      var alvo = d.querySelector(a.dataset.abrir); if (!alvo) return;
      if (alvo.tagName === 'DETAILS') { var pai = alvo.closest('.mais-ferr'); if (pai) pai.open = true; alvo.open = !alvo.open; alvo.scrollIntoView({ block: 'nearest' }); }
      else {
        var abrir = alvo.hidden;
        d.querySelectorAll('.painel-ferr').forEach(function (p) { p.hidden = true; });
        alvo.hidden = !abrir;
        d.querySelectorAll('.ferr-chip').forEach(function (c) { c.setAttribute('aria-expanded', c.dataset.abrir === a.dataset.abrir && abrir ? 'true' : 'false'); });
        var inp = alvo.querySelector('input:not([type=hidden]),select'); if (inp && abrir) { inp.focus(); alvo.scrollIntoView({ block: 'nearest' }); }
      }
      return;
    }
    var rp = e.target.closest('[data-rapida]');
    if (rp) {
      var q = d.querySelector('#c-form textarea');
      if (q && !q.disabled) { q.value = rp.dataset.rapida; q.dispatchEvent(new Event('input')); q.focus(); }
      var dr = rp.closest('details'); if (dr) dr.open = false;
      return;
    }
    var em = e.target.closest('[data-emoji]');
    if (em) {
      var t = d.querySelector('#c-form textarea');
      if (t && !t.disabled) { var i = t.selectionStart || t.value.length; t.value = t.value.slice(0, i) + em.dataset.emoji + t.value.slice(i); t.focus(); }
      var det = em.closest('details'); if (det) det.open = false;
      return;
    }
    // fecha menus (pop) ao clicar fora
    d.querySelectorAll('details.pop[open]').forEach(function (p) { if (!p.contains(e.target)) p.open = false; });
  });

  // ---- anexos: escolher, ver prévia, legenda e enviar (também arrastando ou colando) ----
  function mostrarPrevia(f) {
    var prev = d.getElementById('anexo-prev'); if (!prev || !f) return;
    d.getElementById('ap-nome').textContent = f.name;
    d.getElementById('ap-tam').textContent = ' · ' + (f.size > 1048576 ? (f.size / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(f.size / 1024)) + ' KB');
    var th = d.getElementById('ap-thumb'); th.innerHTML = '';
    if (/^image\//.test(f.type)) { var im = d.createElement('img'); im.src = URL.createObjectURL(f); im.alt = ''; th.appendChild(im); }
    else th.textContent = /^video\//.test(f.type) ? '🎬' : /^audio\//.test(f.type) ? '🎵' : '📄';
    prev.hidden = false; var l = prev.querySelector('input[type=text]'); if (l) l.focus();
  }
  function fecharPrevia() { var p = d.getElementById('anexo-prev'); if (p) p.hidden = true; var i = d.getElementById('in-anexo'); if (i) i.value = ''; }
  function escolherArquivo(file) {
    var i = d.getElementById('in-anexo'); if (!i || !file) return;
    var dt = new DataTransfer(); dt.items.add(file); i.files = dt.files; mostrarPrevia(file);
  }
  d.addEventListener('click', function (e) {
    var b = e.target.closest('[data-anexo]');
    if (b) { var i = d.getElementById('in-anexo'); i.accept = b.dataset.anexo; i.click(); var p = b.closest('details'); if (p) p.open = false; return; }
    if (e.target.closest('#ap-cancelar')) fecharPrevia();
  });
  d.addEventListener('change', function (e) { if (e.target.id === 'in-anexo' && e.target.files[0]) mostrarPrevia(e.target.files[0]); });
  d.addEventListener('dragover', function (e) { if (e.target.closest && e.target.closest('#c-msgs')) e.preventDefault(); });
  d.addEventListener('drop', function (e) { if (e.target.closest && e.target.closest('#c-msgs') && e.dataTransfer.files[0]) { e.preventDefault(); escolherArquivo(e.dataTransfer.files[0]); } });
  d.addEventListener('paste', function (e) {
    var arq = e.clipboardData && [].slice.call(e.clipboardData.files || [])[0];
    if (arq && d.getElementById('in-anexo')) { e.preventDefault(); escolherArquivo(arq); }
  });
  d.body.addEventListener('htmx:afterSwap', function (e) { if (e.detail.target && e.detail.target.id === 'c-conv') fecharPrevia(); });

  // ---- gravar áudio (mensagem de voz) ----
  var rec = null, trechos = [], tempo = 0, relogio = null, fluxo = null;
  function pararRelogio() { clearInterval(relogio); relogio = null; }
  function encerrarGravacao() {
    pararRelogio(); if (fluxo) fluxo.getTracks().forEach(function (t) { t.stop(); }); fluxo = null;
    var g = d.getElementById('gravando'), l = d.getElementById('linha-comp'); if (g) g.hidden = true; if (l) l.hidden = false;
  }
  d.addEventListener('click', function (e) {
    if (e.target.closest('#mic')) {
      if (!navigator.mediaDevices || !window.MediaRecorder) { mostrar('Este navegador não grava áudio. Use o Chrome, Edge ou Firefox (em endereço https).'); return; }
      navigator.mediaDevices.getUserMedia({ audio: true }).then(function (s) {
        fluxo = s; trechos = []; tempo = 0;
        var tipo = ['audio/ogg;codecs=opus', 'audio/webm;codecs=opus', 'audio/webm', 'audio/mp4'].filter(function (t) { return MediaRecorder.isTypeSupported(t); })[0] || '';
        rec = tipo ? new MediaRecorder(s, { mimeType: tipo }) : new MediaRecorder(s);
        rec.ondataavailable = function (ev) { if (ev.data && ev.data.size) trechos.push(ev.data); };
        rec.start(250);
        d.getElementById('linha-comp').hidden = true; d.getElementById('gravando').hidden = false;
        d.getElementById('rec-tempo').textContent = '0:00';
        relogio = setInterval(function () { tempo++; d.getElementById('rec-tempo').textContent = Math.floor(tempo / 60) + ':' + ('0' + (tempo % 60)).slice(-2); if (tempo >= 300) d.getElementById('rec-enviar').click(); }, 1000);
      }).catch(function () { mostrar('Permita o uso do microfone para gravar o áudio.'); });
      return;
    }
    if (e.target.closest('#rec-cancelar')) { if (rec && rec.state !== 'inactive') { rec.onstop = null; rec.stop(); } trechos = []; encerrarGravacao(); return; }
    if (e.target.closest('#rec-enviar')) {
      if (!rec || rec.state === 'inactive') return;
      var form = d.getElementById('f-anexo'); var url = form ? form.getAttribute('hx-post') : null;
      rec.onstop = function () {
        var blob = new Blob(trechos, { type: rec.mimeType || 'audio/webm' }); trechos = []; encerrarGravacao();
        if (blob.size < 800) { mostrar('Áudio muito curto.'); return; }
        var fd = new FormData(); fd.append('arquivo', blob, 'audio.webm'); fd.append('gravado', '1');
        var resp = d.querySelector('#c-form .in-responder'); if (resp && resp.value) fd.append('responder', resp.value);
        fetch(url, { method: 'POST', body: fd, headers: { 'X-CSRFToken': csrf() }, credentials: 'same-origin' }).then(function (r) { return r.text(); }).then(function (html) {
          var alvo = d.getElementById('c-conv'); alvo.innerHTML = html; if (window.htmx) htmx.process(alvo); rolarFim(d.getElementById('c-msgs'), true);
          htmx.trigger(d.body, 'conversasAtualizar');
        }).catch(function () { mostrar('Não foi possível enviar o áudio.'); });
      };
      rec.stop();
    }
  });

  // ---- tema claro/escuro, menu recolhido e "Mais" (celular) ----
  var raiz = d.documentElement, icTema = d.querySelector('#tema use');
  function pintarTema() { if (icTema) icTema.setAttribute('href', raiz.getAttribute('data-theme') === 'light' ? '#s-moon' : '#s-sun'); }
  pintarTema();
  d.addEventListener('click', function (e) {
    if (e.target.closest('#tema')) {
      var novo = raiz.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      raiz.setAttribute('data-theme', novo); try { localStorage.setItem('tema', novo); } catch (x) {} pintarTema();
    } else if (e.target.closest('#recolher')) {
      raiz.classList.toggle('recolher'); try { localStorage.setItem('menu', raiz.classList.contains('recolher') ? '1' : '0'); } catch (x) {}
    } else if (e.target.closest('#mais')) {
      d.getElementById('app').classList.toggle('sheet-aberta');
    } else if (e.target.closest('#veu') || e.target.closest('#sheet a')) {
      d.getElementById('app').classList.remove('sheet-aberta');
    }
    d.querySelectorAll('details.usuario[open]').forEach(function (u) { if (!u.contains(e.target)) u.open = false; });
  });
})();

// ---- copiar texto (data-copiar="..."): funciona também sem https (celular na rede local)
document.addEventListener('click', function (e) {
  var b = e.target.closest('[data-copiar]'); if (!b) return;
  var texto = b.getAttribute('data-copiar'), rotulo = b.textContent;
  function avisar(m) { b.textContent = m; setTimeout(function () { b.textContent = rotulo; }, 2000); }
  function antigo() {
    var t = document.createElement('textarea'); t.value = texto; t.style.position = 'fixed'; t.style.opacity = '0';
    document.body.appendChild(t); t.select(); var ok = document.execCommand('copy'); t.remove();
    avisar(ok ? '✔ Copiado' : 'Não consegui copiar');
  }
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(texto).then(function () { avisar('✔ Copiado'); }, antigo); else antigo();
});

// Diálogo "Novo Story": explica a dinâmica escolhida logo abaixo dos botões.
document.addEventListener('change', function (e) {
  if (!e.target.matches || !e.target.matches('.nv input[name=dinamica]')) return;
  var dica = e.target.closest('fieldset').querySelector('.nv-dica');
  if (dica) dica.textContent = e.target.dataset.dica || 'O vídeo vai direto ao WhatsApp.';
});
