/* Editor fácil do Studio: cenas → fala → música → efeitos → vídeo. Tudo em uma tela, com o rascunho já montado pelo Studio. */
(function () {
  'use strict';
  var raiz = document.getElementById('ed');
  if (!raiz) return;
  var API = raiz.dataset.api, ORIGEM = raiz.dataset.origem || '', VOLTAR = raiz.dataset.voltar || '/estudio/esteira/';
  var ED = JSON.parse(document.getElementById('ed-dados').textContent);
  var BIB = JSON.parse(document.getElementById('ed-bib').textContent);
  var passo = 1, timerSalvar = null, timerEstado = null, aviso = '', ocupado = false;
  var player = new Audio();
  var PASSOS = [[1, 'Cenas', 'Escolha e ajuste as imagens'], [2, 'Fala', 'Texto e voz do locutor'], [3, 'Música', 'Trilha de fundo'], [4, 'Efeitos', 'Sons nas viradas'], [5, 'Vídeo', 'Revisar e gerar']];

  function $(s, r) { return (r || document).querySelector(s); }
  function esc(t) { return String(t == null ? '' : t).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function csrf() { var m = document.cookie.match(/csrftoken=([^;]+)/); return m ? m[1] : ''; }
  function num(v, pad) { var n = parseFloat(String(v).replace(',', '.')); return isNaN(n) ? pad : n; }
  function fmt(s) { return (Math.round(s * 10) / 10).toFixed(1).replace('.', ',') + ' s'; }

  function chamar(acao, metodo, corpo) {
    var op = { method: metodo, headers: { 'X-CSRFToken': csrf() } };
    if (corpo instanceof FormData) op.body = corpo;
    else if (corpo !== undefined) { op.headers['Content-Type'] = 'application/json'; op.body = JSON.stringify(corpo); }
    return fetch(API + acao + '/', op).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok) throw new Error(j.erro || 'Erro ' + r.status); return j; });
    });
  }

  // ---------------------------------------------------------------- dados derivados
  function miniatura(c) {
    var lista = c.tipo === 'take' ? ED.disponiveis.takes : ED.disponiveis.fotos;
    for (var i = 0; i < lista.length; i++) if (lista[i].arquivo === c.arquivo) return lista[i].thumb ? ORIGEM + lista[i].thumb : '';
    return '';
  }
  function vozDa(c) { var v = ED.voz.arquivos && ED.voz.arquivos[c.id]; return v || null; }
  function vozAtual(c) { var v = vozDa(c); return v && v.texto === c.fala; }
  function duracaoCena(c) { var v = ED.voz.ligada && vozAtual(c) && c.fala.trim() ? vozDa(c).dur + 0.3 : 0; return Math.max(num(c.dur, 3), v); }
  function total() { return ED.cenas.reduce(function (s, c) { return s + duracaoCena(c); }, 0); }
  function item(id) { for (var i = 0; i < BIB.length; i++) if (BIB[i].id === id) return BIB[i]; return null; }
  function telaHtml(c) {
    return (c.na_tela ? '📺 Na tela: <b>' + esc(c.na_tela) + '</b>' : '📺 Sem texto na tela') + (c.tela_manual ? ' <small>(texto escrito por você)</small>' : '') +
      (c.avisos || []).map(function (a) { return '<br><span class="err">⚠ ' + esc(a) + '</span>'; }).join('');
  }
  function atualizarTelas() {
    raiz.querySelectorAll('[data-tela]').forEach(function (el) { var c = ED.cenas[+el.dataset.tela]; if (c) el.innerHTML = telaHtml(c); });
  }
  function novoId() { return 'c' + Math.random().toString(36).slice(2, 8); }

  // ---------------------------------------------------------------- salvar
  function salvar() {
    clearTimeout(timerSalvar);
    var corpo = { titulo: ED.titulo, cenas: ED.cenas, musica: ED.musica, efeitos_auto: ED.efeitos_auto, voz: { ligada: ED.voz.ligada, estilo: ED.voz.estilo } };
    return chamar('dados', 'PUT', corpo).then(function (e) { if (e.cenas) ED.cenas = e.cenas; $('#ed-salvo').textContent = 'Salvo ✓'; atualizarTelas(); }).catch(function (e) { aviso = e.message; $('#ed-salvo').textContent = 'Não salvou'; mostrarAviso(); });
  }
  function agendarSalvar() { $('#ed-salvo').textContent = 'Salvando…'; clearTimeout(timerSalvar); timerSalvar = setTimeout(salvar, 700); atualizarResumo(); }

  function mostrarAviso() { var a = $('#ed-aviso'); if (a) { a.textContent = aviso ? '⚠ ' + aviso : ''; a.hidden = !aviso; } }

  // ---------------------------------------------------------------- estrutura
  function montar() {
    raiz.innerHTML =
      '<div class="ed-topo"><div><b>' + esc(ED.titulo) + '</b><small id="ed-salvo" style="margin-left:10px;color:var(--mu)"></small></div>' +
      '<div class="ed-topo-dir"><span id="ed-resumo" style="color:var(--mu)"></span><a class="btn sec sm" href="' + esc(VOLTAR) + '">Sair</a></div></div>' +
      '<div class="ed-passos">' + PASSOS.map(function (p) { return '<button data-passo="' + p[0] + '" class="ed-passo"><i>' + p[0] + '</i><span><b>' + p[1] + '</b><small>' + p[2] + '</small></span></button>'; }).join('') + '</div>' +
      '<div id="ed-linha" class="ed-linha"></div><p id="ed-aviso" class="err" hidden></p>' +
      '<div id="ed-painel" class="box"></div>' +
      '<div class="ed-rodape"><button class="btn sec" id="ed-voltar">← Voltar</button><button class="btn" id="ed-proximo">Próximo →</button></div>';
    raiz.querySelectorAll('.ed-passo').forEach(function (b) { b.onclick = function () { ir(+b.dataset.passo); }; });
    $('#ed-voltar').onclick = function () { ir(passo - 1); };
    $('#ed-proximo').onclick = function () { ir(passo + 1); };
    ir(1);
  }
  function ir(n) {
    if (n < 1 || n > 5) return;
    passo = n; aviso = '';
    player.pause();
    raiz.querySelectorAll('.ed-passo').forEach(function (b) { b.classList.toggle('on', +b.dataset.passo === passo); });
    $('#ed-voltar').style.visibility = passo === 1 ? 'hidden' : 'visible';
    $('#ed-proximo').style.display = passo === 5 ? 'none' : '';
    desenhar();
  }
  function desenhar() { [null, p1, p2, p3, p4, p5][passo](); linhaDoTempo(); atualizarResumo(); mostrarAviso(); $('#ed-salvo').textContent = $('#ed-salvo').textContent || ''; }

  function atualizarResumo() { var r = $('#ed-resumo'); if (r) r.textContent = ED.cenas.length + ' cenas · ' + fmt(total()); }
  function linhaDoTempo() {
    var t = total() || 1;
    $('#ed-linha').innerHTML = ED.cenas.map(function (c, i) {
      var m = miniatura(c);
      return '<div class="ed-bloco" style="flex:' + duracaoCena(c).toFixed(2) + '" title="Cena ' + (i + 1) + ' · ' + fmt(duracaoCena(c)) + '"><div style="background-image:url(\'' + esc(m) + '\')"></div><small>' + (i + 1) + '</small>' +
        (ED.voz.ligada && c.fala.trim() ? '<em>🎙</em>' : '') + '</div>';
    }).join('');
  }

  // ---------------------------------------------------------------- passo 1: cenas
  function p1() {
    var opts = ED.disponiveis.takes.map(function (t) { return '<option value="take|' + esc(t.arquivo) + '">🎥 ' + esc(t.rotulo) + ' · ' + fmt(t.dur || 3) + '</option>'; }).join('') +
      ED.disponiveis.fotos.map(function (f, i) { return '<option value="foto|' + esc(f.arquivo) + '">🖼 Foto ' + (i + 1) + '</option>'; }).join('');
    $('#ed-painel').innerHTML =
      '<h2>1 · Cenas do vídeo</h2><p class="ed-dica">Cada cena é um trecho de take ou uma foto com um texto na tela. Ajuste o tempo, mude os textos, mude a ordem. O preço só deve aparecer depois da apresentação do carro.</p>' +
      '<div class="ed-cenas">' + ED.cenas.map(function (c, i) {
        var m = miniatura(c);
        return '<div class="ed-cena" data-i="' + i + '"><div class="ed-thumb" style="background-image:url(\'' + esc(m) + '\')"><b>' + (i + 1) + '</b></div><div class="ed-campos">' +
          (c.tipo === 'take' ? '<label>Imagem<select data-take="1"><option value="">Automática: segue o que é falado</option>' + ED.disponiveis.takes.map(function (t, n) {
            return '<option value="' + esc(t.arquivo) + '" ' + (c.take_fixo && c.arquivo === t.arquivo ? 'selected' : '') + '>Sempre o take ' + (n + 1) + ': ' + esc(t.rotulo) + '</option>'; }).join('') + '</select></label>' : '') +
          '<div class="ed-linha2"><label>Duração (s)<input type="number" step="0.1" min="0.8" max="20" data-k="dur" value="' + num(c.dur, 3) + '"></label>' +
          (c.tipo === 'take' ? '<label>Começa em (s)<input type="number" step="0.1" min="0" data-k="ini" value="' + num(c.ini, 0) + '"></label>' : '<span></span>') + '</div>' +
          '<label>Título na tela<input type="text" data-k="titulo" maxlength="80" value="' + esc(c.titulo) + '"></label>' +
          '<label>Destaque (texto grande)<input type="text" data-k="destaque" maxlength="80" value="' + esc(c.destaque) + '"></label>' +
          '<label>Detalhe (texto pequeno)<input type="text" data-k="detalhe" maxlength="140" value="' + esc(c.detalhe) + '"></label>' +
          '<small data-tela="' + i + '">' + telaHtml(c) + '</small>' +
          '<div class="ed-acoes">' + (c.tela_manual ? '<button class="btn sm sec" data-auto="1">Texto automático pela fala</button>' : '') + '<button class="btn sm sec" data-mov="-1" ' + (i === 0 ? 'disabled' : '') + '>↑ Subir</button><button class="btn sm sec" data-mov="1" ' + (i === ED.cenas.length - 1 ? 'disabled' : '') + '>↓ Descer</button>' +
          '<button class="btn sm red" data-del="1">Remover</button></div></div></div>';
      }).join('') + '</div>' +
      '<div class="ed-nova"><select id="ed-nova">' + opts + '</select><button class="btn sm" id="ed-add">+ Adicionar cena</button></div>';
    $('#ed-painel').querySelectorAll('.ed-cena').forEach(function (el) {
      var i = +el.dataset.i;
      el.querySelectorAll('input[data-k]').forEach(function (inp) {
        inp.oninput = function () {
          var k = inp.dataset.k;
          ED.cenas[i][k] = (k === 'dur' || k === 'ini') ? num(inp.value, 0) : inp.value;
          if (k !== 'dur' && k !== 'ini') ED.cenas[i].tela_manual = true;
          agendarSalvar(); linhaDoTempo();
        };
      });
      var sel = el.querySelector('[data-take]');
      if (sel) sel.onchange = function () { ED.cenas[i].take_fixo = !!sel.value; if (sel.value) ED.cenas[i].arquivo = sel.value; salvar().then(function () { p1(); linhaDoTempo(); }); };
      var auto = el.querySelector('[data-auto]');
      if (auto) auto.onclick = function () { ED.cenas[i].tela_manual = false; salvar().then(p1); };
      el.querySelectorAll('[data-mov]').forEach(function (b) { b.onclick = function () { var j = i + +b.dataset.mov; var t = ED.cenas[i]; ED.cenas[i] = ED.cenas[j]; ED.cenas[j] = t; salvar(); p1(); linhaDoTempo(); }; });
      el.querySelector('[data-del]').onclick = function () {
        if (ED.cenas.length <= 1) { aviso = 'O vídeo precisa de ao menos uma cena.'; mostrarAviso(); return; }
        ED.cenas.splice(i, 1); salvar(); p1(); linhaDoTempo();
      };
    });
    $('#ed-add').onclick = function () {
      var v = $('#ed-nova').value; if (!v) return;
      var p = v.split('|');
      ED.cenas.push({ id: novoId(), tipo: p[0], arquivo: p.slice(1).join('|'), ini: 0, dur: 2.5, titulo: '', destaque: '', detalhe: '', fala: '', efeito: '', take_fixo: false });
      salvar(); p1(); linhaDoTempo();
    };
  }

  // ---------------------------------------------------------------- passo 2: fala
  function p2() {
    var estilos = Object.keys(ED.vozes).map(function (k) { return '<option value="' + k + '" ' + (k === ED.voz.estilo ? 'selected' : '') + '>' + esc(ED.vozes[k]) + '</option>'; }).join('');
    $('#ed-painel').innerHTML =
      '<h2>2 · Fala (locução)</h2><p class="ed-dica">Escreva o que o locutor diz em cada cena. A voz é humanizada: a abertura entra com energia, o preço com ênfase e a chamada final firme. A cena se estica sozinha para caber a fala. O que você citar (item, garantia, financiamento) entra na tela e a imagem acompanha. Depois de corrigir um texto, regrave só aquela cena: a nova voz entra no vídeo.</p>' +
      '<div class="ed-linha2"><label class="chk"><input type="checkbox" id="ed-voz-on" ' + (ED.voz.ligada ? 'checked' : '') + '> Narrar este vídeo</label>' +
      '<label>Estilo da voz<select id="ed-estilo">' + estilos + '</select></label></div>' +
      '<div class="ed-falas">' + ED.cenas.map(function (c, i) {
        var v = vozDa(c), ok = v && vozAtual(c);
        return '<div class="ed-fala" data-i="' + i + '"><div class="ed-fala-n">' + (i + 1) + '</div><div style="flex:1"><textarea rows="2" data-fala="1" placeholder="Sem fala nesta cena">' + esc(c.fala) + '</textarea>' +
          '<small data-tela="' + i + '" style="display:block;margin:4px 0 6px">' + telaHtml(c) + '</small>' +
          '<div class="ed-acoes">' + '<button class="btn sm" data-gravar="1">🎙 ' + (v ? 'Regravar esta fala' : 'Gravar esta fala') + '</button>' +
          (v ? '<button class="btn sm sec" data-ouvir="1">▶ Ouvir</button>' : '') +
          (v && !ok ? '<span class="badge pendente">texto mudou: regrave</span>' : v ? '<span class="badge enviado">gravada · ' + fmt(v.dur) + '</span>' : (c.fala.trim() ? '<span class="badge pendente">falta gravar</span>' : '')) + '</div></div></div>';
      }).join('') + '</div>' +
      '<div class="ed-acoes" style="margin-top:12px"><button class="btn" id="ed-gravar-todas">🎙 Gravar todas as falas</button><span id="ed-grav" style="color:var(--mu)"></span></div>';
    $('#ed-voz-on').onchange = function () { ED.voz.ligada = this.checked; agendarSalvar(); linhaDoTempo(); };
    $('#ed-estilo').onchange = function () { ED.voz.estilo = this.value; agendarSalvar(); };
    $('#ed-painel').querySelectorAll('.ed-fala').forEach(function (el) {
      var i = +el.dataset.i;
      el.querySelector('[data-fala]').oninput = function () { ED.cenas[i].fala = this.value; agendarSalvar(); linhaDoTempo(); };
      el.querySelector('[data-fala]').onchange = function () { p2(); };
      el.querySelector('[data-gravar]').onclick = function () { gravar([ED.cenas[i].id]); };
      var o = el.querySelector('[data-ouvir]');
      if (o) o.onclick = function () { tocar(ORIGEM + '/studio/media/' + ED.projeto + '/' + vozDa(ED.cenas[i]).url); };
    });
    $('#ed-gravar-todas').onclick = function () { gravar(null); };
  }
  function gravar(ids) {
    if (ocupado) return;
    ocupado = true; aviso = '';
    var s = $('#ed-grav'); if (s) s.textContent = 'Gravando a voz…';
    salvar().then(function () { return chamar('narrar', 'POST', ids ? { cenas: ids } : {}); })
      .then(function () { return esperarVoz(); })
      .then(function (voz) { ED.voz = voz; ED.voz.ligada = true; if (voz.status === 'erro') aviso = voz.erro || 'Não consegui gravar a voz agora (limite da IA). Tente de novo em alguns minutos.'; })
      ['catch'](function (e) { aviso = e.message; })
      .then(function () { ocupado = false; p2(); linhaDoTempo(); atualizarResumo(); mostrarAviso(); if (!aviso) { var g = $('#ed-grav'); if (g) g.textContent = 'Pronto! As falas já entram no vídeo.'; } });
  }
  function esperarVoz() {
    return new Promise(function (resolve, reject) {
      (function volta() {
        chamar('estado', 'GET').then(function (e) {
          var v = e.voz || {};
          var s = $('#ed-grav'); if (s && v.status === 'gravando') s.textContent = 'Gravando a voz… ' + (v.feitas || 0) + ' de ' + (v.total || '?');
          if (v.status === 'gravando') setTimeout(volta, 2000); else resolve(v);
        })['catch'](reject);
      })();
    });
  }

  // ---------------------------------------------------------------- áudio de pré-escuta
  function tocar(src) { player.pause(); player.src = src; player.play().catch(function () { aviso = 'Não consegui tocar o áudio.'; mostrarAviso(); }); }

  // ---------------------------------------------------------------- passo 3: música
  function p3() {
    var musicas = BIB.filter(function (b) { return b.tipo === 'musica'; });
    var atual = ED.musica ? ED.musica.id : '';
    $('#ed-painel').innerHTML =
      '<h2>3 · Música de fundo</h2><p class="ed-dica">O Studio já sugeriu uma trilha para este tipo de vídeo. Ouça e troque à vontade. A música abaixa sozinha quando o locutor fala. Para usar músicas de verdade (licenciadas), adicione os seus arquivos MP3/WAV.</p>' +
      '<div class="ed-musicas"><button class="ed-musica ' + (!atual ? 'on' : '') + '" data-id="">🔇<b>Sem música</b></button>' + musicas.map(function (m) {
        return '<div class="ed-musica ' + (m.id === atual ? 'on' : '') + '" data-id="' + esc(m.id) + '"><button class="ed-play" data-ouvir="' + esc(m.arquivo) + '" title="Ouvir">▶</button>' +
          '<div class="ed-musica-t"><b>' + esc(m.nome) + '</b><small>' + esc(m.categoria) + (m.bpm ? ' · ' + m.bpm + ' BPM' : '') + (m.origem === 'enviada' ? ' · minha' : '') + (m.origem === 'jamendo' ? ' · ' + esc(m.artista || '') + ' · ' + esc(m.licenca || '') : '') + '</small></div></div>';
      }).join('') + '</div>' +
      '<div class="ed-linha2" style="margin-top:14px"><label>Volume da música <span id="ed-vol-n">' + Math.round((ED.musica ? ED.musica.volume : 0.4) * 100) + '%</span><input type="range" id="ed-vol" min="0" max="100" value="' + Math.round((ED.musica ? ED.musica.volume : 0.4) * 100) + '"></label>' +
      '<label class="chk"><input type="checkbox" id="ed-duck" ' + (!ED.musica || ED.musica.duck ? 'checked' : '') + '> Abaixar quando alguém fala</label></div>' +
      '<div class="ed-acoes"><label class="btn sm sec" style="cursor:pointer">+ Adicionar minha música<input type="file" id="ed-up-m" accept="audio/*" hidden></label><span id="ed-up-s" style="color:var(--mu)"></span></div>' +
      '<div class="ed-acoes" id="ed-trilhas" style="margin-top:8px;color:var(--mu)"></div>';
    trilhasEstado();
    $('#ed-painel').querySelectorAll('.ed-musica').forEach(function (el) {
      el.onclick = function (ev) {
        if (ev.target.classList.contains('ed-play')) { tocar(ORIGEM + '/studio/biblioteca/' + ev.target.dataset.ouvir); return; }
        var id = el.dataset.id;
        ED.musica = id ? { id: id, volume: ED.musica ? ED.musica.volume : 0.4, duck: $('#ed-duck').checked } : null;
        agendarSalvar(); p3();
      };
    });
    $('#ed-vol').oninput = function () { $('#ed-vol-n').textContent = this.value + '%'; if (ED.musica) { ED.musica.volume = this.value / 100; agendarSalvar(); } };
    $('#ed-duck').onchange = function () { if (ED.musica) { ED.musica.duck = this.checked; agendarSalvar(); } };
    $('#ed-up-m').onchange = function () { enviarAudio(this, 'enviar-musica', 'musica'); };
  }
  // trilhas abertas (API Jamendo): músicas novas, livres para uso comercial, com crédito
  function trilhasEstado() {
    var el = $('#ed-trilhas'); if (!el) return;
    chamar('trilhas', 'GET').then(function (s) {
      el = $('#ed-trilhas'); if (!el) return;
      if (!s.configurado) { el.innerHTML = 'Quer músicas novas toda semana? Cadastre a chave gratuita do Jamendo no servidor (JAMENDO_CLIENT_ID) e o Studio busca trilhas abertas sozinho.'; return; }
      if (s.ocupado) { el.innerHTML = 'Buscando músicas novas…'; setTimeout(trilhasEstado, 3000); return; }
      el.innerHTML = '<button class="btn sm sec" id="ed-trilhas-b">🔄 Buscar músicas novas</button><span>' + s.remotas + ' trilhas abertas na biblioteca' + (s.novas ? ' · ' + s.novas + ' novas agora' : '') + (s.erros && s.erros.length ? ' · ⚠ ' + esc(s.erros[0]) : '') + '. O crédito do autor vai na legenda.</span>';
      $('#ed-trilhas-b').onclick = function () {
        this.disabled = true;
        chamar('trilhas', 'POST', {}).then(function () { return esperarTrilhas(); }).then(function () { return chamar('biblioteca', 'GET'); })
          .then(function (b) { BIB = b; if (passo === 3) p3(); })['catch'](function (e) { aviso = e.message; mostrarAviso(); trilhasEstado(); });
      };
    })['catch'](function () {});
  }
  function esperarTrilhas() {
    return new Promise(function (ok, no) {
      (function volta() { chamar('trilhas', 'GET').then(function (s) { if (s.ocupado) setTimeout(volta, 3000); else ok(s); })['catch'](no); })();
    });
  }
  function enviarAudio(inp, acao, tipo) {
    var f = inp.files[0]; if (!f) return;
    var s = $('#ed-up-s'); if (s) s.textContent = 'Enviando…';
    var fd = new FormData(); fd.append('arquivo', f);
    chamar(acao, 'POST', fd).then(function (novo) {
      BIB.push(novo);
      if (tipo === 'musica') { ED.musica = { id: novo.id, volume: ED.musica ? ED.musica.volume : 0.4, duck: true }; agendarSalvar(); p3(); } else { p4(); }
    }).catch(function (e) { aviso = e.message; mostrarAviso(); if (s) s.textContent = ''; });
  }

  // ---------------------------------------------------------------- passo 4: efeitos
  function p4() {
    var efeitos = BIB.filter(function (b) { return b.tipo === 'efeito'; });
    var cats = {};
    efeitos.forEach(function (e) { (cats[e.categoria] = cats[e.categoria] || []).push(e); });
    function opcoes(sel) {
      return '<option value="" ' + (!sel ? 'selected' : '') + '>Automático (variado)</option><option value="nenhum" ' + (sel === 'nenhum' ? 'selected' : '') + '>Nenhum</option>' +
        Object.keys(cats).map(function (c) { return '<optgroup label="' + esc(c) + '">' + cats[c].map(function (e) { return '<option value="' + esc(e.id) + '" ' + (e.id === sel ? 'selected' : '') + '>' + esc(e.nome) + '</option>'; }).join('') + '</optgroup>'; }).join('');
    }
    $('#ed-painel').innerHTML =
      '<h2>4 · Efeitos sonoros</h2><p class="ed-dica">Há ' + efeitos.length + ' efeitos diferentes (transições, impactos, subidas, preço, carro…). No modo automático o Studio escolhe um efeito diferente a cada virada de cena e evita repetir os usados nos últimos vídeos.</p>' +
      '<label class="chk"><input type="checkbox" id="ed-efauto" ' + (ED.efeitos_auto ? 'checked' : '') + '> Efeitos automáticos e variados</label>' +
      '<div class="ed-efs" ' + (ED.efeitos_auto ? 'style="opacity:.5"' : '') + '><p style="color:var(--mu);margin:8px 0">Ou escolha cena por cena (desmarque o automático):</p>' + ED.cenas.map(function (c, i) {
        return '<div class="ed-ef"><span>Cena ' + (i + 1) + ' <small style="color:var(--mu)">' + esc(c.titulo || c.destaque || '') + '</small></span><select data-i="' + i + '">' + opcoes(c.efeito) + '</select>' +
          '<button class="btn sm sec" data-ouvir="' + i + '">▶</button></div>';
      }).join('') + '</div>' +
      '<div class="ed-acoes" style="margin-top:12px"><label class="btn sm sec" style="cursor:pointer">+ Adicionar meu efeito<input type="file" id="ed-up-e" accept="audio/*" hidden></label><span id="ed-up-s" style="color:var(--mu)"></span></div>';
    $('#ed-efauto').onchange = function () { ED.efeitos_auto = this.checked; agendarSalvar(); p4(); };
    $('#ed-painel').querySelectorAll('select[data-i]').forEach(function (s) {
      s.onchange = function () { ED.cenas[+s.dataset.i].efeito = s.value; ED.efeitos_auto = false; $('#ed-efauto').checked = false; agendarSalvar(); };
    });
    $('#ed-painel').querySelectorAll('button[data-ouvir]').forEach(function (b) {
      b.onclick = function () { var id = ED.cenas[+b.dataset.ouvir].efeito; var e = item(id); if (e) tocar(ORIGEM + '/studio/biblioteca/' + e.arquivo); else { aviso = 'Escolha um efeito da lista para ouvir.'; mostrarAviso(); } };
    });
    $('#ed-up-e').onchange = function () { enviarAudio(this, 'enviar-efeito', 'efeito'); };
  }

  // ---------------------------------------------------------------- passo 5: vídeo
  // validação: as regras da loja aplicadas ao vídeo montado
  function validar() {
    var txt = function (c) { return [c.titulo, c.destaque, c.detalhe, c.fala].join(' '); };
    var r = [], primeira = ED.cenas[0], ultima = ED.cenas[ED.cenas.length - 1], tudo = ED.cenas.map(txt).join(' ');
    var preco = /R\$|\breais\b/i;
    r.push([!(primeira && preco.test(txt(primeira))), 'Preço fora da primeira cena (a abertura apresenta o carro)', 'A primeira cena fala de preço: apresente o carro antes.']);
    r.push([/whats/i.test(txt(ultima || {})) || /whats/i.test(tudo), 'Chamada para o WhatsApp no vídeo', 'Falta a chamada para o WhatsApp (cena final).']);
    r.push([!/aprova(ç|c)(ã|a)o|cr[eé]dito (garantido|liberado)|sem consulta|sem an[aá]lise|nome sujo/i.test(tudo), 'Sem promessa de crédito aprovado', 'Há texto que promete aprovação de crédito: remova.']);
    var antigas = ED.voz.ligada ? ED.cenas.filter(function (c) { return c.fala.trim() && vozDa(c) && !vozAtual(c); }).length : 0;
    r.push([!antigas, 'Voz de acordo com o texto', antigas + ' fala(s) mudaram depois da gravação: o vídeo sairia com a voz antiga. Volte ao passo 2 e grave todas.']);
    var foraDaFicha = ED.cenas.reduce(function (l, c) { return l.concat(c.avisos || []); }, []);
    r.push([!foraDaFicha.length, 'Itens falados conferem com a ficha', foraDaFicha.join(' ')]);
    var limite = ED.tipo === 'reels' ? 90 : 60;
    r.push([total() <= limite, 'Duração dentro do limite (' + limite + ' s)', 'O vídeo tem ' + Math.round(total()) + ' s: o limite é ' + limite + ' s.']);
    r.push([ED.cenas.length >= 3, 'Ao menos 3 cenas', 'Poucas cenas: inclua mais takes.']);
    return r.map(function (x) { return { ok: x[0], texto: x[0] ? x[1] : x[2] }; });
  }
  function p5() {
    var checks = validar();
    var m = ED.musica ? item(ED.musica.id) : null;
    var nVoz = ED.voz.ligada ? ED.cenas.filter(function (c) { return c.fala.trim() && vozAtual(c); }).length : 0;
    var semGravar = ED.voz.ligada ? ED.cenas.filter(function (c) { return c.fala.trim() && !vozAtual(c); }).length : 0;
    var pronto = ED.status === 'pronto' && ED.saida;
    $('#ed-painel').innerHTML =
      '<h2>5 · Validar e gerar o vídeo</h2>' +
      '<h3 style="margin:0 0 6px;font-size:14px">Validação</h3><ul class="ed-resumo">' + checks.map(function (c) { return '<li>' + (c.ok ? '✅ ' : '⚠️ <b>') + esc(c.texto) + (c.ok ? '' : '</b>') + '</li>'; }).join('') + '</ul>' +
      '<ul class="ed-resumo"><li>🎞 <b>' + ED.cenas.length + ' cenas</b> · ' + fmt(total()) + '</li><li>🎙 ' + (nVoz ? '<b>' + nVoz + ' falas</b> do locutor' : 'Sem locução') + (semGravar ? ' <span class="badge pendente">' + semGravar + ' ainda sem voz: volte ao passo 2</span>' : '') + '</li>' +
      '<li>🎵 ' + (m ? '<b>' + esc(m.nome) + '</b> (' + Math.round(ED.musica.volume * 100) + '%)' : 'Sem música') + '</li><li>💥 ' + (ED.efeitos_auto ? 'Efeitos automáticos e variados' : 'Efeitos escolhidos por cena') + '</li></ul>' +
      '<div class="ed-acoes"><button class="btn" id="ed-gerar" ' + (ED.status === 'na fila' || ED.status === 'renderizando' ? 'disabled' : '') + '>🎬 ' + (pronto ? 'Gerar de novo' : 'Gerar o vídeo') + '</button><span id="ed-est" style="color:var(--mu)"></span></div>' +
      '<div id="ed-saida">' + (pronto ? saida() : '') + '</div>';
    $('#ed-gerar').onclick = gerarVideo;
    if (ED.status === 'na fila' || ED.status === 'renderizando') acompanhar();
  }
  function saida() {
    var s = ED.saida;
    return '<div class="ed-video"><video src="' + esc(ORIGEM + s.video) + '" poster="' + esc(ORIGEM + s.previa) + '" controls playsinline></video>' +
      '<div class="ed-acoes"><a class="btn" href="' + esc(ORIGEM + s.arquivo) + '" download>⬇ Baixar vídeo</a><a class="btn sec" href="' + esc(VOLTAR) + '">Voltar para a esteira</a></div>' +
      (ED.peca ? '<p style="color:var(--brand)">✔ Vídeo ligado à peça da esteira: ela já aparece como pronta.</p>' : '') + '</div>';
  }
  function gerarVideo() {
    aviso = '';
    $('#ed-gerar').disabled = true;
    salvar().then(function () { return chamar('renderizar', 'POST', {}); })
      .then(function (e) { ED.status = e.status; acompanhar(); })
      .catch(function (e) { aviso = e.message; mostrarAviso(); $('#ed-gerar').disabled = false; });
  }
  function acompanhar() {
    clearTimeout(timerEstado);
    chamar('estado', 'GET').then(function (e) {
      ED.status = e.status;
      var t = $('#ed-est'); if (t) t.textContent = e.status === 'erro' ? '' : (e.etapa || 'na fila') + '…';
      if (e.status === 'pronto') { ED.saida = e.saida; if (passo === 5) p5(); return; }
      if (e.status === 'erro') { aviso = e.erro || 'Não consegui gerar o vídeo.'; if (passo === 5) p5(); mostrarAviso(); return; }
      timerEstado = setTimeout(acompanhar, 2000);
    }).catch(function () { timerEstado = setTimeout(acompanhar, 4000); });
  }

  montar();
})();
