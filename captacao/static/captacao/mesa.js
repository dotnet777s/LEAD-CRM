/* Mesa de trabalho do Studio: prévia ao vivo (iframes isolados do motor HTML), edição de cena e biblioteca de modelos.
   As prévias rodam em iframe com sandbox (origem opaca, sem rede): a conversa com elas é só por postMessage. */
(function () {
  'use strict';
  var d = document;
  var ROTULOS = {
    kicker: 'Chamada pequena', linha1: 'Linha 1', linha2: 'Linha 2', marca: 'Marca', modelo: 'Modelo', ano: 'Ano', chips: 'Destaques',
    item: 'Item', beneficio: 'Benefício', icone: 'Ícone', titulo: 'Título', itens: 'Itens', rotulo: 'Texto acima do preço', valor: 'Preço',
    condicoes: 'Condições', selo: 'Selo', linha: 'Linha de apoio', chamada: 'Chamada', numero: 'WhatsApp', instagram: 'Instagram'
  };
  var ICONES = [['estrela', 'Estrela'], ['check', 'Check'], ['tela', 'Multimídia'], ['camera', 'Câmera'], ['radar', 'Sensor'], ['floco', 'Ar-condicionado'],
    ['banco', 'Bancos'], ['roda', 'Rodas'], ['velocimetro', 'Piloto automático'], ['cambio', 'Câmbio'], ['chama', 'Motor'], ['escudo', 'Garantia'],
    ['lupa', 'Vistoria'], ['chave', 'Revisão'], ['dinheiro', 'Financiamento'], ['cartao', 'Cartão'], ['troca', 'Troca'], ['conversa', 'WhatsApp'],
    ['seta', 'Seta'], ['pino', 'Local']];
  var OCULTOS = { indice: 1, total: 1 };  // "1 de 3" dos equipamentos: o Diretor de arte preenche

  function json(id) {
    var el = d.getElementById(id);
    if (!el) return null;
    try { return JSON.parse(el.textContent); } catch (e) { return null; }
  }
  function csrf() { var m = (d.body.getAttribute('hx-headers') || '').match(/"X-CSRFToken":\s*"([^"]+)"/); return m ? m[1] : ''; }
  function el(tag, attrs, filhos) {
    var e = d.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v != null && v !== false) e.setAttribute(k, v === true ? '' : v);
    });
    [].concat(filhos == null ? [] : filhos).forEach(function (f) { if (f != null) e.appendChild(typeof f === 'string' ? d.createTextNode(f) : f); });
    return e;
  }
  function falar(frame, msg) {  // a prévia tem origem opaca (sandbox): só "*" chega; nada sensível vai nessas mensagens
    try { frame.contentWindow.postMessage(Object.assign({ destino: 'motor' }, msg), '*'); } catch (e) { /* ainda carregando */ }
  }
  function ehTexto(papel, k) { return !OCULTOS[k] && k !== 'icone' && !(k === 'numero' && papel === 'preco'); }
  function digitos(v) { return (String(v || '').split(',')[0].match(/\d/g) || []).join(''); }

  /* ---------------------------------------------------------------- avisos que a prévia manda (zonas do Instagram, texto que não coube) */
  window.addEventListener('message', function (e) {
    var m = e.data;
    if (!m || m.origem !== 'motor') return;
    var frame = [].filter.call(d.querySelectorAll('iframe'), function (f) { return f.contentWindow === e.source; })[0];
    if (!frame) return;
    if (m.evento === 'pronto' && frame.__visivel === false) falar(frame, { acao: 'pausar' });
    var card = frame.closest('[data-cena], .ms-mod');
    var aviso = card && card.querySelector('[data-problemas]');
    if (!aviso) return;
    var lista = m.evento === 'erro' ? ['A prévia falhou: ' + (m.erro || 'erro no modelo')] : (m.problemas || []);
    aviso.textContent = lista.length ? '⚠ ' + lista.slice(0, 3).map(String).join(' · ') : '';
    aviso.hidden = !lista.length;
  });

  /* ---------------------------------------------------------------- só anima o que está na tela (poupa o computador e o celular) */
  var olho = 'IntersectionObserver' in window ? new IntersectionObserver(function (itens) {
    itens.forEach(function (i) {
      var f = i.target;
      if (f.tagName === 'IFRAME') {
        f.__visivel = i.isIntersecting;
        falar(f, { acao: i.isIntersecting ? 'tocar' : 'pausar' });
      } else if (i.isIntersecting) {  // modelo sem miniatura: carrega a prévia ao vivo quando aparece
        olho.unobserve(f);
        aoVivo(f);
      }
    });
  }, { rootMargin: '120px' }) : null;
  function observar(alvo) {
    if (alvo.__observado) return;
    alvo.__observado = true;
    if (olho) olho.observe(alvo); else if (alvo.tagName !== 'IFRAME') aoVivo(alvo);
  }

  /* ---------------------------------------------------------------- biblioteca: miniatura → prévia animada */
  function aoVivo(tela) {
    if (!tela || tela.querySelector('iframe')) return;
    var f = el('iframe', { src: tela.getAttribute('data-ao-vivo'), sandbox: 'allow-scripts', referrerpolicy: 'no-referrer', title: tela.getAttribute('data-titulo') || 'Prévia ao vivo' });
    tela.textContent = '';
    tela.appendChild(f);
    observar(f);
  }
  d.addEventListener('click', function (e) {
    var b = e.target.closest('[data-tocar]');
    if (b) aoVivo(b.closest('[data-ao-vivo]'));
  });

  /* ---------------------------------------------------------------- edição ao vivo de uma cena */
  function editores() {
    var cenas = json('ms-dados-cenas'), modelos = json('ms-dados-modelos') || [], papeis = json('ms-dados-papeis') || {};
    var caixa = d.getElementById('ms-trabalho');
    if (!cenas || !caixa) return;
    var porId = {};
    modelos.forEach(function (m) { porId[m.id] = m; });
    var contato = {};  // WhatsApp e Instagram da chamada final, para quando uma cena vira "chamada"
    cenas.forEach(function (c) { if (c.papel === 'cta') { contato.numero = c.props.numero; contato.instagram = c.props.instagram; } });
    var barra = caixa.querySelector('[data-rerender]'), aprovar = caixa.querySelector('[data-aprovar]');

    function campos(papel) { return (papeis[papel] || {}).campos || {}; }

    function converter(props, de, para) {  // troca de papel: reaproveita os textos na ordem em que aparecem
      var textos = [];
      Object.keys(campos(de)).forEach(function (k) {
        if (!ehTexto(de, k) || (de === 'cta' && (k === 'numero' || k === 'instagram'))) return;
        [].concat(props[k] == null ? [] : props[k]).forEach(function (v) { if (String(v).trim()) textos.push(String(v).trim()); });
      });
      var novo = {}, alvo = campos(para);
      Object.keys(alvo).forEach(function (k) {
        var lim = alvo[k];
        if (k === 'icone') novo.icone = props.icone || 'estrela';
        else if (OCULTOS[k]) { if (props[k] != null) novo[k] = props[k]; }
        else if (para === 'cta' && (k === 'numero' || k === 'instagram')) novo[k] = props[k] || contato[k] || '';
        else if (k === 'numero' && para === 'preco') return;
        else if (Array.isArray(lim)) novo[k] = textos.splice(0, lim[0]).map(function (t) { return t.slice(0, lim[1]); });
        else novo[k] = (textos.shift() || '').slice(0, lim);
      });
      if (para === 'preco') novo.numero = digitos(novo.valor);
      return novo;
    }

    cenas.forEach(function (c) {
      var card = caixa.querySelector('[data-cena="' + (window.CSS && CSS.escape ? CSS.escape(c.id) : c.id) + '"]');
      var ed = card && card.querySelector('[data-editor]');
      if (!ed || card.__editor) return;
      card.__editor = true;
      var frame = card.querySelector('iframe'), base = frame ? frame.getAttribute('src') : '';
      var lugar = ed.querySelector('[data-campos]'), msg = ed.querySelector('[data-msg]'), botao = ed.querySelector('[data-salvar]');
      var estado = { modelo: c.modelo, papel: c.papel || (porId[c.modelo] || {}).papel, props: Object.assign({}, c.props) };
      var espera = null;

      function rotulo(texto, controle) { return el('label', { 'class': 'ms-campo' }, [el('span', {}, texto), controle]); }
      function entrada(k, valor, max) {
        var i = el('input', { type: 'text', 'data-k': k, maxlength: max, value: valor });
        i.addEventListener('input', mudou);
        return i;
      }
      function desenhar() {
        lugar.textContent = '';
        var sel = el('select', { 'aria-label': 'Modelo visual da cena' });
        Object.keys(papeis).forEach(function (p) {
          var ms = modelos.filter(function (m) { return m.papel === p; });
          if (!ms.length) return;
          var g = el('optgroup', { label: papeis[p].nome });
          ms.forEach(function (m) { g.appendChild(el('option', { value: m.id, selected: m.id === estado.modelo }, m.nome + (m.origem === 'ia' ? ' · IA' : ''))); });
          sel.appendChild(g);
        });
        sel.addEventListener('change', function () { trocar(sel.value); });
        lugar.appendChild(rotulo('Modelo', sel));
        var cs = campos(estado.papel);
        Object.keys(cs).forEach(function (k) {
          var lim = cs[k];
          if (!ehTexto(estado.papel, k) && k !== 'icone') return;
          if (k === 'icone') {
            var s = el('select', { 'data-k': k });
            ICONES.forEach(function (ic) { s.appendChild(el('option', { value: ic[0], selected: ic[0] === estado.props.icone }, ic[1])); });
            s.addEventListener('change', mudou);
            lugar.appendChild(rotulo(ROTULOS.icone, s));
          } else if (Array.isArray(lim)) {
            var vals = [].concat(estado.props[k] == null ? [] : estado.props[k]);
            var grupo = el('fieldset', { 'class': 'ms-campo ms-ed-lista' }, el('legend', {}, (ROTULOS[k] || k) + ' (até ' + lim[0] + ')'));
            for (var n = 0; n < lim[0]; n++) grupo.appendChild(entrada(k, vals[n] || '', lim[1]));
            lugar.appendChild(grupo);
          } else {
            lugar.appendChild(rotulo(ROTULOS[k] || k, entrada(k, estado.props[k] == null ? '' : String(estado.props[k]), lim)));
          }
        });
      }
      function ler() {
        var p = {}, cs = campos(estado.papel);
        Object.keys(cs).forEach(function (k) {
          var xs = lugar.querySelectorAll('[data-k="' + k + '"]');
          if (Array.isArray(cs[k])) p[k] = [].map.call(xs, function (x) { return x.value.trim(); }).filter(Boolean);
          else if (xs.length) p[k] = xs[0].value.trim();
          else if (estado.props[k] != null) p[k] = estado.props[k];
        });
        if (estado.papel === 'preco') p.numero = digitos(p.valor);
        estado.props = p;
      }
      function sujo() {
        card.classList.add('sujo');
        card.classList.remove('salvo');
        msg.textContent = 'Alterações ainda não salvas.';
      }
      function mudou() {
        ler();
        sujo();
        clearTimeout(espera);
        espera = setTimeout(function () { if (frame) falar(frame, { acao: 'props', props: estado.props }); }, 140);
      }
      function trocar(id) {
        var m = porId[id];
        if (!m) return;
        ler();
        if (m.papel !== estado.papel) estado.props = converter(estado.props, estado.papel, m.papel);
        estado.modelo = id;
        estado.papel = m.papel;
        desenhar();
        sujo();
        if (frame) frame.src = base + '&modelo=' + encodeURIComponent(id) + '&props=' + encodeURIComponent(JSON.stringify(estado.props));
      }
      botao.addEventListener('click', function () {
        ler();
        botao.disabled = true;
        msg.textContent = 'Salvando…';
        fetch(caixa.getAttribute('data-salvar'), {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf() },
          body: JSON.stringify({ cena: c.id, modelo: estado.modelo, props: estado.props })
        }).then(function (r) {
          return r.json().catch(function () { return {}; }).then(function (j) {
            if (!r.ok) throw new Error(j.erro || 'Não deu para salvar (' + r.status + ').');
          });
        }).then(function () {
          card.classList.remove('sujo');
          card.classList.add('salvo');
          msg.textContent = 'Salvo. Renderize de novo para o vídeo ficar igual à prévia.';
          if (barra) barra.hidden = false;
          if (aprovar) aprovar.hidden = true;
        }).catch(function (e) {
          msg.textContent = e.message || 'Não deu para salvar.';
        }).then(function () { botao.disabled = false; });
      });
      desenhar();
    });
  }

  /* ---------------------------------------------------------------- liga tudo (e de novo quando o HTMX troca um pedaço da tela) */
  function iniciar() {
    d.querySelectorAll('iframe[sandbox]').forEach(observar);
    d.querySelectorAll('[data-ao-vivo]').forEach(function (t) { if (!t.querySelector('img, iframe')) observar(t); });
    editores();
  }
  iniciar();
  d.body.addEventListener('htmx:afterSettle', iniciar);
})();
