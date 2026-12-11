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
    if (t.id === 'c-lista-box') abrirFiltros();
    if (t.id === 'c-conv') {
      restaurarRascunho();
      naFila(leadAberto()).forEach(bolhaIndo);
      if (chat) chat.classList.add('em-conversa');
      rolarFim(d.getElementById('c-msgs'), true);
      var ta = d.querySelector('#c-form textarea'); if (ta && !ta.disabled && matchMedia('(hover:hover)').matches) ta.focus();
    } else if (t.id === 'c-msgs') { rolarFim(t, !!t._perto); }
  });
  // ---- rascunho: o que foi digitado fica guardado por conversa (etiqueta, etapa ou trocar de conversa não apagam) ----
  var rascunhos = {};
  try { rascunhos = JSON.parse(sessionStorage.getItem('rascunhos') || '{}'); } catch (x) {}
  function guardarRascunho(lead, texto) {
    if (texto) rascunhos[lead] = texto; else delete rascunhos[lead];
    try { sessionStorage.setItem('rascunhos', JSON.stringify(rascunhos)); } catch (x) {}
  }
  function restaurarRascunho() {
    var ta = d.querySelector('#c-form textarea'); if (!ta || ta.disabled) return;
    var texto = rascunhos[ta.form.dataset.lead]; if (!texto) return;
    ta.value = texto; ajustarAltura(ta);
  }
  function ajustarAltura(ta) { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 140) + 'px'; }

  // ---- enviar: o campo esvazia na hora; a mensagem aparece como "Enviando…" e sai em fila, na ordem ----
  var fila = [], enviando = false;
  function leadAberto() { var f = d.getElementById('c-form'); return f ? f.dataset.lead : ''; }
  function naFila(lead) { return fila.filter(function (i) { return i.lead === lead; }); }
  function bolhaIndo(item) {
    var box = d.getElementById('c-msgs'); if (!box) return;
    var vazio = box.querySelector('.c-vazio'); if (vazio) vazio.remove();
    var b = d.createElement('div'), t = d.createElement('span'), m = d.createElement('div');
    b.className = 'bolha out indo'; t.className = 'tx'; t.textContent = item.texto; m.className = 'meta-b'; m.textContent = 'Enviando…';
    b.appendChild(t); b.appendChild(m); box.appendChild(b); rolarFim(box, true);
  }
  function mostrarErroEnvio(texto) {
    var comp = d.querySelector('#c-conv .c-comp'); if (!comp) return;
    var el = comp.querySelector(':scope > .err');
    if (!texto) { if (el) el.remove(); return; }
    if (!el) { el = d.createElement('div'); el.className = 'err'; el.style.margin = '0'; comp.insertBefore(el, comp.firstChild); }
    el.textContent = texto;
  }
  function antes(el) { var l = []; for (var n = el.previousElementSibling; n; n = n.previousElementSibling) l.unshift(n); return l; }
  // atualiza só as mensagens e o topo: o campo de escrita não é trocado (não perde o que está sendo digitado nem fecha o teclado)
  function atualizarConversa(lead, doc) {
    if (leadAberto() !== lead) return;
    var conv = d.getElementById('c-conv'), box = d.getElementById('c-msgs'), novo = doc.getElementById('c-msgs');
    var novos = antes(novo);
    box.innerHTML = novo.innerHTML; htmx.process(box);
    naFila(lead).forEach(bolhaIndo); rolarFim(box, true);
    var velhos = antes(box);
    var usando = velhos.some(function (n) { return n.matches('details[open]') || n.querySelector('details[open]') || n.contains(d.activeElement); });
    if (!usando) {
      velhos.forEach(function (n) { n.remove(); });
      novos.forEach(function (n) { conv.insertBefore(n, box); htmx.process(n); });
    }
    var sug = d.getElementById('c-sug'), sugNova = doc.getElementById('c-sug');
    if (sug && sugNova) { sug.innerHTML = sugNova.innerHTML; htmx.process(sug); }
    mostrarErroEnvio('');
  }
  function falhou(item, motivo) {
    // o texto volta para o campo (junto com o que ainda estava na fila dessa conversa, para não sair fora de ordem)
    var texto = [item.texto].concat(naFila(item.lead).map(function (i) { return i.texto; })).join('\n');
    fila = fila.filter(function (i) { return i.lead !== item.lead; });
    var ta = leadAberto() === item.lead ? d.querySelector('#c-form textarea') : null;
    var depois = ta ? ta.value : rascunhos[item.lead];
    if (depois) texto += '\n' + depois;
    guardarRascunho(item.lead, texto);
    if (ta) {
      ta.value = texto; ajustarAltura(ta); ta.form.sugestao.value = item.sugestao;
      d.querySelectorAll('#c-msgs .indo').forEach(function (b) { b.remove(); });
      mostrarErroEnvio(motivo);
    } else { mostrar('Uma mensagem não foi enviada: ' + motivo); }
  }
  function proximoEnvio() {
    if (enviando || !fila.length) return;
    enviando = true;
    var item = fila[0], fd = new FormData();
    fd.append('texto', item.texto); fd.append('responder', item.responder); fd.append('sugestao', item.sugestao);
    function fim() { fila.shift(); enviando = false; }
    fetch(item.url, { method: 'POST', body: fd, headers: { 'X-CSRFToken': csrf() }, credentials: 'same-origin' }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.text();
    }).then(function (html) {
      var doc = new DOMParser().parseFromString(html, 'text/html');
      if (!doc.getElementById('c-msgs')) throw new Error('resposta');   // ex.: sessão expirada
      return doc;
    }).then(function (doc) {
      var erro = doc.querySelector('.c-comp > .err');
      fim();
      if (erro) falhou(item, erro.textContent); else atualizarConversa(item.lead, doc);
      htmx.trigger(d.body, 'conversasAtualizar'); proximoEnvio();
    }, function () {
      fim(); falhou(item, 'Não foi possível enviar. Confira a internet e a conversa antes de tentar de novo.'); proximoEnvio();
    });
  }
  d.addEventListener('submit', function (e) {
    var f = e.target; if (f.id !== 'c-form') return;
    e.preventDefault();
    var ta = f.querySelector('textarea'), texto = ta.value.trim(); if (!texto || ta.disabled) return;
    var item = { lead: f.dataset.lead, url: f.dataset.url, texto: texto, responder: f.responder.value, sugestao: f.sugestao.value };
    fila.push(item);
    ta.value = ''; ajustarAltura(ta); guardarRascunho(item.lead, ''); f.sugestao.value = ''; responderA('', ''); mostrarErroEnvio('');
    ta.focus(); bolhaIndo(item); proximoEnvio();
  });
  window.addEventListener('beforeunload', function (e) { if (fila.length) { e.preventDefault(); e.returnValue = ''; } });
  d.body.addEventListener('htmx:beforeSwap', function (e) {   // a atualização automática não apaga o "Enviando…"
    var t = e.detail.target; if (t && t.id === 'c-msgs' && naFila(leadAberto()).length) e.detail.shouldSwap = false;
  });

  // ---- tela da IA: a barra de salvar acompanha a rolagem depois da primeira alteração ----
  d.addEventListener('input', function (e) { var f = e.target.closest && e.target.closest('.ia-form'); if (f) f.classList.add('sujo'); });
  d.addEventListener('change', function (e) { var f = e.target.closest && e.target.closest('.ia-form'); if (f) f.classList.add('sujo'); });

  // ---- respostas rápidas digitando "/" ----
  function semAcento(t) { return t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); }
  function visiveis(det) { return [].filter.call(det.querySelectorAll('[data-rapida]'), function (b) { return !b.hidden; }); }
  function marcar(det, alvo) { det.querySelectorAll('[data-rapida]').forEach(function (b) { b.classList.toggle('sel', b === alvo); }); }
  function fecharBarra(det) {
    det.open = false; delete det.dataset.barra;
    det.querySelectorAll('[data-rapida]').forEach(function (b) { b.hidden = false; b.classList.remove('sel'); });
  }
  function filtrarRapidas(ta) {
    var det = d.querySelector('#c-conv details.rapidas'); if (!det) return;
    var m = /^\/([^\n]*)$/.exec(ta.value);
    if (!m) { if (det.dataset.barra) fecharBarra(det); return; }
    var busca = semAcento(m[1].trim());
    det.querySelectorAll('[data-rapida]').forEach(function (b) { b.hidden = semAcento(b.querySelector('b').textContent).indexOf(busca) < 0; });
    det.dataset.barra = '1'; det.open = !!visiveis(det).length; marcar(det, visiveis(det)[0]);
  }
  d.addEventListener('keydown', function (e) {
    var ta = e.target.closest && e.target.closest('#c-form textarea');
    var det = ta && d.querySelector('#c-conv details.rapidas[data-barra][open]');
    if (det) {
      var lista = visiveis(det), i = lista.indexOf(det.querySelector('[data-rapida].sel'));
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); marcar(det, lista[(i + (e.key === 'ArrowDown' ? 1 : lista.length - 1)) % lista.length]); return; }
      if ((e.key === 'Enter' && !e.shiftKey) || e.key === 'Tab') { e.preventDefault(); (lista[i] || lista[0]).click(); return; }
      if (e.key === 'Escape') { e.preventDefault(); fecharBarra(det); return; }
    }
    if (ta && e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); ta.form.requestSubmit(); }
  });
  d.addEventListener('change', function (e) {
    var s = e.target.closest('#c-rapidas'); if (!s || !s.value) return;
    var ta = d.querySelector('#c-form textarea');
    if (ta && !ta.disabled) { ta.value = s.value; ta.focus(); } else { try { navigator.clipboard.writeText(s.value); mostrar('Texto copiado'); } catch (x) {} }
    s.value = '';
  });
  d.addEventListener('input', function (e) {
    var ta = e.target.closest('#c-form textarea'); if (!ta) return;
    ajustarAltura(ta); guardarRascunho(ta.form.dataset.lead, ta.value); filtrarRapidas(ta);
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
  var maisAberto = false;
  function abrirFiltros() {
    var f = d.querySelector('.c-filtros'); if (!f) return;
    f.classList.toggle('aberto', maisAberto); f.querySelector('.mais-f').setAttribute('aria-expanded', maisAberto);
  }
  d.addEventListener('click', function (e) { if (e.target.closest('.mais-f')) { maisAberto = !maisAberto; abrirFiltros(); } });
  d.addEventListener('click', function (e) {
    var b = e.target.closest('.abas-c button, .c-filtros button[data-f]'); if (!b) return;
    if (b.dataset.f) maisAberto = false;
    var nome = b.dataset.aba ? 'aba' : 'f', campo = d.querySelector('#c-estado input[name=' + nome + ']');
    if (campo) campo.value = b.dataset.aba || b.dataset.f;
    b.closest('.abas-c, .c-filtros').querySelectorAll('button[data-aba], button[data-f]').forEach(function (x) { x.classList.toggle('on', x === b); });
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
        if (ta && !ta.disabled) { ta.value = j.texto; ta.dispatchEvent(new Event('input', { bubbles: true })); ta.focus(); }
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
      if (q && !q.disabled) { q.value = rp.dataset.rapida; q.dispatchEvent(new Event('input', { bubbles: true })); q.focus(); }
      var dr = rp.closest('details'); if (dr) dr.open = false;
      return;
    }
    var em = e.target.closest('[data-emoji]');
    if (em) {
      var t = d.querySelector('#c-form textarea');
      if (t && !t.disabled) { var i = t.selectionStart || t.value.length; t.value = t.value.slice(0, i) + em.dataset.emoji + t.value.slice(i); t.dispatchEvent(new Event('input', { bubbles: true })); t.focus(); }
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

  // ---- player das mensagens de voz ----
  var VELOCIDADES = [1, 1.5, 2], velocidade = 1;
  try { velocidade = Number(localStorage.getItem('velocidade')) || 1; } catch (x) {}
  function relogioAudio(s) { s = isFinite(s) ? Math.round(s) : 0; return Math.floor(s / 60) + ':' + ('0' + (s % 60)).slice(-2); }
  function pintarPlayer(a) {
    var p = a.closest('.player'); if (!p) return;
    var total = isFinite(a.duration) ? a.duration : 0, barra = p.querySelector('.pl-barra'), parado = a.paused;
    barra.value = total ? Math.round(a.currentTime / total * 1000) : 0;
    barra.style.setProperty('--p', barra.value / 10 + '%');
    p.querySelector('.pl-tempo').textContent = relogioAudio(a.currentTime || total);
    p.querySelector('.pl-bt use').setAttribute('href', parado ? '#s-play' : '#s-pause');
    p.querySelector('.pl-bt').setAttribute('aria-label', parado ? 'Ouvir áudio' : 'Pausar áudio');
    p.querySelector('.pl-vel').textContent = String(velocidade).replace('.', ',') + 'x';
  }
  ['play', 'pause', 'timeupdate', 'loadedmetadata', 'ended'].forEach(function (nome) {
    d.addEventListener(nome, function (e) { if (e.target.tagName === 'AUDIO') pintarPlayer(e.target); }, true);
  });
  d.addEventListener('error', function (e) {
    var p = e.target.tagName === 'AUDIO' && e.target.closest('.player'); if (p) p.querySelector('.pl-tempo').textContent = 'indisponível';
  }, true);
  d.addEventListener('click', function (e) {
    var p = e.target.closest('.player'); if (!p) return;
    var a = p.querySelector('audio');
    if (e.target.closest('.pl-vel')) {
      velocidade = VELOCIDADES[(VELOCIDADES.indexOf(velocidade) + 1) % VELOCIDADES.length];
      try { localStorage.setItem('velocidade', velocidade); } catch (x) {}
      a.playbackRate = velocidade; pintarPlayer(a);
    } else if (e.target.closest('.pl-bt')) {
      if (!a.paused) { a.pause(); return; }
      d.querySelectorAll('.player audio').forEach(function (o) { if (o !== a) o.pause(); });
      a.playbackRate = velocidade; a.play().catch(function () { mostrar('Não foi possível tocar este áudio.'); });
    }
  });
  d.addEventListener('input', function (e) {
    var b = e.target.closest('.pl-barra'); if (!b) return;
    var a = b.closest('.player').querySelector('audio');
    if (isFinite(a.duration)) { a.currentTime = b.value / 1000 * a.duration; pintarPlayer(a); }
  });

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
          var alvo = d.getElementById('c-conv'); alvo.innerHTML = html; if (window.htmx) htmx.process(alvo); restaurarRascunho(); rolarFim(d.getElementById('c-msgs'), true);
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
