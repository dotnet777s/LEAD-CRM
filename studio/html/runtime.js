/* Motor de vídeo em HTML do Studio (TopCar).
 *
 * O tempo é controlado de fora: nada se mexe sozinho. Quem desenha cada quadro é Motor.seek(t).
 *  - No servidor (Playwright): o Python chama seek(t) quadro a quadro e fotografa a página com fundo transparente;
 *    o FFmpeg põe essa camada por cima do take filmado (que nunca é alterado).
 *  - Na prévia (navegador): o mesmo seek roda com o relógio da tela, com play, barra de tempo e guias do Instagram.
 *
 * Um modelo é: Motor.modelo("id", function (raiz, p, M) { ...monta o DOM e agenda as animações... })
 *   M.de(el, {y: 80, opacidade: 0}, ini, dur, curva)   entra a partir desse estado até o natural
 *   M.para(el, {escala: 1.1}, ini, dur, curva)          vai do estado atual até esse
 *   propriedades: x, y, escala, escalaX, escalaY, rot (graus), opacidade, blur (px), cT/cR/cB/cL (recorte em %)
 *   curvas: linear, saida, saida4, entrada, suave, volta, mola, quique
 *   M.revelar(el, ini, dur, lado)  M.contar(el, valor, ini, dur, prefixo)  M.tracar(svgPath, ini, dur)
 *   M.caber(el, max, min, linhas)  M.icone(nome)  M.h(tag, attrs, ...filhos)  M.quadro(fn(t) -> chave)
 *   @keyframes do CSS também valem: são pausadas e posicionadas no instante t (determinístico).
 * Proibido nos modelos: transition, setTimeout/setInterval, requestAnimationFrame, Date/performance, rede.
 */
(function () {
  "use strict";
  var W = 1080, H = 1920, ZONA = { topo: 250, base: 360, lado: 40 };
  var CURVAS = {
    linear: function (x) { return x; },
    saida: function (x) { return 1 - Math.pow(1 - x, 3); },
    saida4: function (x) { return 1 - Math.pow(1 - x, 4); },
    entrada: function (x) { return x * x * x; },
    suave: function (x) { return x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2; },
    volta: function (x) { var c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(x - 1, 3) + c1 * Math.pow(x - 1, 2); },
    mola: function (x) { return x <= 0 ? 0 : x >= 1 ? 1 : Math.pow(2, -10 * x) * Math.sin((x * 10 - 0.75) * (2 * Math.PI) / 3) + 1; },
    quique: function (x) {
      var n = 7.5625, d = 2.75;
      if (x < 1 / d) return n * x * x;
      if (x < 2 / d) { x -= 1.5 / d; return n * x * x + 0.75; }
      if (x < 2.5 / d) { x -= 2.25 / d; return n * x * x + 0.9375; }
      x -= 2.625 / d; return n * x * x + 0.984375;
    }
  };
  var PADRAO = { x: 0, y: 0, escala: 1, escalaX: 1, escalaY: 1, rot: 0, opacidade: 1, blur: 0, cT: 0, cR: 0, cB: 0, cL: 0 };
  var modelos = {};
  var E = { elementos: [], ganchos: [], legenda: null, props: {}, config: {}, t: 0, fim: 0, raiz: null, tocando: false };

  function lim(v, a, b) { return v < a ? a : v > b ? b : v; }
  function curva(c) { return typeof c === "function" ? c : (CURVAS[c] || CURVAS.saida); }
  function lista(el) {
    if (!el) return [];
    if (typeof el === "string") return Array.prototype.slice.call(E.raiz.querySelectorAll(el));
    if (el.nodeType) return [el];
    return Array.prototype.slice.call(el);
  }
  function dados(el) {
    if (!el.__m) { el.__m = { tweens: [], usados: {}, fim: {} }; E.elementos.push(el); }
    return el.__m;
  }
  function antes(m, k) { return k in m.fim ? m.fim[k] : PADRAO[k]; }

  function registrar(el, de, para, ini, dur, c) {
    var m = dados(el);
    var tw = { de: de, para: para, ini: +ini || 0, dur: Math.max(+dur || 0, 0.001), curva: curva(c) };
    Object.keys(de).forEach(function (k) { m.usados[k] = true; });
    m.tweens.push(tw);
    m.ordem = null;
    E.fim = Math.max(E.fim, tw.ini + tw.dur);
  }

  /* entra a partir de `props` e chega ao estado natural (ou ao que estava antes) */
  function de(alvo, props, ini, dur, c, intervalo) {
    lista(alvo).forEach(function (el, i) {
      var m = dados(el), d = {}, p = {};
      Object.keys(props).forEach(function (k) { if (k in PADRAO) { d[k] = +props[k]; p[k] = antes(m, k); } });
      registrar(el, d, p, (+ini || 0) + i * (+intervalo || 0), dur, c);
    });
  }
  /* vai do estado atual até `props` */
  function para(alvo, props, ini, dur, c, intervalo) {
    lista(alvo).forEach(function (el, i) {
      var m = dados(el), d = {}, p = {};
      Object.keys(props).forEach(function (k) { if (k in PADRAO) { d[k] = antes(m, k); p[k] = +props[k]; m.fim[k] = +props[k]; } });
      registrar(el, d, p, (+ini || 0) + i * (+intervalo || 0), dur, c);
    });
  }
  function revelar(alvo, ini, dur, lado, c, intervalo) {
    var k = { esquerda: "cR", direita: "cL", baixo: "cT", cima: "cB" }[lado || "esquerda"] || "cR";
    var props = {}; props[k] = 100;
    de(alvo, props, ini, dur, c || "saida4", intervalo);
  }

  function aplicar(el, s, u) {
    function g(k) { return k in s ? s[k] : PADRAO[k]; }
    if (u.x || u.y) el.style.translate = g("x").toFixed(2) + "px " + g("y").toFixed(2) + "px";
    if (u.rot) el.style.rotate = g("rot").toFixed(3) + "deg";
    if (u.escala || u.escalaX || u.escalaY) el.style.scale = (g("escala") * g("escalaX")).toFixed(4) + " " + (g("escala") * g("escalaY")).toFixed(4);
    if (u.opacidade) el.style.opacity = lim(g("opacidade"), 0, 1).toFixed(3);
    if (u.blur) el.style.filter = g("blur") > 0.05 ? "blur(" + g("blur").toFixed(2) + "px)" : "none";
    if (u.cT || u.cR || u.cB || u.cL) {
      el.style.clipPath = "inset(" + [g("cT"), g("cR"), g("cB"), g("cL")].map(function (v) { return lim(v, 0, 100).toFixed(2) + "%"; }).join(" ") + ")";
    }
  }

  function seek(t) {
    t = Math.max(0, +t || 0);
    E.t = t;
    var partes = [];
    for (var i = 0; i < E.elementos.length; i++) {
      var el = E.elementos[i], m = el.__m, s = {}, def = {};
      if (!m.ordem) m.ordem = m.tweens.slice().sort(function (a, b) { return a.ini - b.ini; });
      for (var j = 0; j < m.ordem.length; j++) {
        var tw = m.ordem[j];
        for (var k in tw.de) {
          if (t < tw.ini) {
            if (!def[k]) { s[k] = tw.de[k]; def[k] = true; }
          } else {
            var q = tw.curva(lim((t - tw.ini) / tw.dur, 0, 1));
            s[k] = tw.de[k] + (tw.para[k] - tw.de[k]) * q;
            def[k] = true;
          }
        }
      }
      aplicar(el, s, m.usados);
      var ch = "";
      for (var k2 in s) ch += k2 + Math.round(s[k2] * 100) + ",";
      partes.push(ch);
    }
    for (var g = 0; g < E.ganchos.length; g++) {
      var r = E.ganchos[g](t);
      partes.push(r === undefined ? t.toFixed(3) : String(r));
    }
    if (document.getAnimations) {
      document.getAnimations().forEach(function (a) {
        try {
          a.pause();
          a.currentTime = t * 1000;
          var ct = a.effect ? a.effect.getComputedTiming() : {};
          partes.push((ct.progress == null ? "n" : ct.progress.toFixed(3)) + "/" + (ct.currentIteration == null ? "n" : ct.currentIteration));
        } catch (e) { partes.push(t.toFixed(3)); }
      });
    }
    partes.push(seekLegenda(t));
    return partes.join("|");
  }

  /* ---------------------------------------------------------------- legenda palavra por palavra (sincronizada com a voz) */
  function montarLegenda(palavras, opc) {
    var caixa = document.getElementById("m-legenda");
    caixa.innerHTML = "";
    E.legenda = null;
    if (!palavras || !palavras.length) return;
    opc = opc || {};
    var maxPal = opc.palavras || 4, maxCar = opc.letras || 26, grupos = [], atual = [];
    palavras.forEach(function (w) {
      var ultimo = atual[atual.length - 1];
      var texto = atual.map(function (x) { return x[0]; }).join(" ");
      if (atual.length && (atual.length >= maxPal || (texto + " " + w[0]).length > maxCar || w[1] - ultimo[2] > 0.35 || /[.!?…]$/.test(ultimo[0]))) {
        grupos.push(atual);
        atual = [];
      }
      atual.push(w);
    });
    if (atual.length) grupos.push(atual);
    grupos.forEach(function (g) {
      var d = document.createElement("div");
      d.className = "m-leg-grupo";
      g.forEach(function (w) {
        var s = document.createElement("span");
        s.className = "m-leg-p";
        s.textContent = String(w[0]).replace(/[.,;:]+$/, "");
        d.appendChild(s);
        d.appendChild(document.createTextNode(" "));
      });
      caixa.appendChild(d);
    });
    E.legenda = { grupos: grupos, els: caixa.children };
  }

  function seekLegenda(t) {
    var L = E.legenda;
    if (!L) return "";
    var ativo = -1;
    for (var i = 0; i < L.grupos.length; i++) {
      var g = L.grupos[i], ini = g[0][1] - 0.04;
      var fim = i + 1 < L.grupos.length ? L.grupos[i + 1][0][1] - 0.04 : g[g.length - 1][2] + 0.45;
      if (t >= ini && t < fim) { ativo = i; break; }
    }
    var chave = "L" + ativo;
    for (var j = 0; j < L.els.length; j++) L.els[j].style.display = j === ativo ? "" : "none";
    if (ativo >= 0) {
      var gr = L.grupos[ativo], el = L.els[ativo], w = -1;
      for (var k = 0; k < gr.length; k++) if (gr[k][1] <= t) w = k;
      var spans = el.querySelectorAll(".m-leg-p");
      var p = w >= 0 ? lim((t - gr[w][1]) / 0.14, 0, 1) : 0;
      var e = lim((t - gr[0][1] + 0.04) / 0.12, 0, 1);
      for (var s = 0; s < spans.length; s++) {
        spans[s].className = "m-leg-p" + (s === w ? " on" : s < w ? " dito" : "");
        spans[s].style.scale = s === w ? (1 + 0.14 * (1 - CURVAS.saida(p))).toFixed(3) : "1";
      }
      el.style.opacity = e.toFixed(2);
      el.style.translate = "0 " + (18 * (1 - CURVAS.saida(e))).toFixed(1) + "px";
      chave += ":" + w + ":" + p.toFixed(2) + ":" + e.toFixed(2);
    }
    return chave;
  }

  /* ---------------------------------------------------------------- utilidades para os modelos */
  function h(tag, attrs) {
    var el = document.createElement(tag);
    attrs = attrs || {};
    Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v == null || v === false) return;
      if (k === "html") el.innerHTML = v;
      else if (k === "class") el.className = v;
      else if (k === "style" && typeof v === "object") Object.keys(v).forEach(function (s) { el.style.setProperty(s, v[s]); });
      else el.setAttribute(k, v === true ? "" : v);
    });
    for (var i = 2; i < arguments.length; i++) {
      var f = arguments[i];
      if (f == null || f === false) continue;
      (Array.isArray(f) ? f : [f]).forEach(function (x) { el.appendChild(x.nodeType ? x : document.createTextNode(String(x))); });
    }
    return el;
  }

  function caber(el, max, min, linhas) {
    var tam = max;
    el.style.fontSize = tam + "px";
    function passa() {
      if (el.scrollWidth > el.clientWidth + 1) return true;
      if (linhas) {
        var lh = parseFloat(getComputedStyle(el).lineHeight) || tam * 1.1;
        return el.scrollHeight > lh * linhas + 2;
      }
      return false;
    }
    while (tam > min && passa()) {
      tam -= 2;
      el.style.fontSize = tam + "px";
    }
    el.setAttribute("data-caber", "");
    return tam;
  }

  function contar(el, valor, ini, dur, prefixo, c) {
    valor = Math.round(+valor || 0);
    var f = curva(c || "saida4");
    E.ganchos.push(function (t) {
      var q = f(lim((t - ini) / Math.max(dur, 0.001), 0, 1));
      var txt = (prefixo || "") + Math.round(valor * q).toLocaleString("pt-BR");
      el.textContent = txt;
      return txt;
    });
  }

  function tracar(alvo, ini, dur, c, intervalo) {
    var f = curva(c || "suave");
    lista(alvo).forEach(function (el, i) {
      var tam = el.getTotalLength ? el.getTotalLength() : 1000;
      var comeco = (+ini || 0) + i * (+intervalo || 0);
      el.style.strokeDasharray = tam.toFixed(1);
      E.ganchos.push(function (t) {
        var q = f(lim((t - comeco) / Math.max(dur, 0.001), 0, 1));
        el.style.strokeDashoffset = (tam * (1 - q)).toFixed(1);
        return q.toFixed(3);
      });
    });
  }

  var ICONES = {
    tela: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M9 20h6M12 16v4"/>',
    camera: '<path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
    radar: '<path d="M12 20v-3"/><path d="M7.8 15.2a6 6 0 0 1 8.4 0"/><path d="M4.9 12.3a10 10 0 0 1 14.2 0"/><circle cx="12" cy="20" r="1"/>',
    floco: '<path d="M12 2v20M3.3 7l17.4 10M3.3 17L20.7 7"/><path d="M9 4l3 2 3-2M9 20l3-2 3 2"/>',
    banco: '<path d="M7 3h5l-1 10H6z"/><path d="M6 13h9l2 5H8z"/><path d="M8 18v3M15 18v3"/>',
    roda: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/><path d="M12 3v6.5M12 14.5V21M3 12h6.5M14.5 12H21"/>',
    velocimetro: '<path d="M4 17a8 8 0 1 1 16 0"/><path d="M12 17l4-5"/><circle cx="12" cy="17" r="1.2"/>',
    cambio: '<circle cx="6" cy="5" r="1.6"/><circle cx="12" cy="5" r="1.6"/><circle cx="18" cy="5" r="1.6"/><circle cx="6" cy="19" r="1.6"/><circle cx="12" cy="19" r="1.6"/><path d="M6 7v10M12 7v10M18 7v5H6"/>',
    escudo: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>',
    lupa: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21"/><path d="M8 10.5l2 2 3.5-4"/>',
    chave: '<path d="M14.5 6.5a4 4 0 0 0-5.2 5.2L3 18v3h3l6.3-6.3a4 4 0 0 0 5.2-5.2l-2.5 2.5-2.5-.5-.5-2.5z"/>',
    dinheiro: '<rect x="2.5" y="6" width="19" height="12" rx="2"/><circle cx="12" cy="12" r="2.8"/><path d="M6 9.5v5M18 9.5v5"/>',
    cartao: '<rect x="2.5" y="5" width="19" height="14" rx="2"/><path d="M2.5 9.5h19M6 15h4"/>',
    troca: '<path d="M4 8h13l-3-3M20 16H7l3 3"/>',
    conversa: '<path d="M4 18.5l1.3-3.8A8 8 0 1 1 8.8 18z"/><path d="M9.2 8.8c.3 2.6 2.4 4.8 5 5.4l1-1.2 1.8.8-.5 1.7c-4.2.2-8-3.6-7.9-7.9l1.7-.5.8 1.8z"/>',
    estrela: '<path d="M12 3l2.8 5.8 6.2.9-4.5 4.4 1 6.2L12 17.4l-5.5 2.9 1-6.2L3 9.7l6.2-.9z"/>',
    check: '<path d="M4.5 12.5l4.5 4.5L19.5 6.5"/>',
    seta: '<path d="M12 4v15M5.5 12.5L12 19l6.5-6.5"/>',
    pino: '<path d="M12 21s-6.5-6-6.5-11a6.5 6.5 0 0 1 13 0c0 5-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.3"/>',
    chama: '<path d="M12 3c1 3.5 5 5.5 5 10a5 5 0 0 1-10 0c0-2.5 1.5-4 2.5-5 0 2 1 3 2 3 0-3-1-5.5.5-8z"/>'
  };
  function icone(nome, classe) {
    return '<svg class="m-icone ' + (classe || "") + '" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' + (ICONES[nome] || ICONES.estrela) + "</svg>";
  }

  var M = {
    W: W, H: H, ZONA: ZONA, curvas: CURVAS,
    de: de, para: para, revelar: revelar, contar: contar, tracar: tracar, caber: caber, icone: icone, h: h,
    quadro: function (fn) { E.ganchos.push(fn); },
    lista: lista
  };

  /* ---------------------------------------------------------------- medidas: o Revisor confere se tudo cabe nas zonas seguras */
  function caixas() {
    var saida = [];
    var palco = document.getElementById("m-palco").getBoundingClientRect();
    var esc = palco.width / W || 1;
    function rel(r) { return { x: (r.left - palco.left) / esc, y: (r.top - palco.top) / esc, w: r.width / esc, h: r.height / esc }; }
    var andar = document.createTreeWalker(E.raiz, NodeFilter.SHOW_TEXT, null);
    var no;
    while ((no = andar.nextNode())) {
      if (!no.textContent.trim()) continue;
      var pai = no.parentElement;
      if (pai.closest("[data-livre]")) continue;
      var st = getComputedStyle(pai);
      if (st.visibility === "hidden" || st.display === "none" || +st.opacity === 0) continue;
      var r = document.createRange();
      r.selectNodeContents(no);
      var b = r.getBoundingClientRect();
      if (b.width < 1 || b.height < 1) continue;
      saida.push(Object.assign({ texto: no.textContent.trim().slice(0, 40), tipo: "texto" }, rel(b)));
    }
    E.raiz.querySelectorAll("[data-caixa]").forEach(function (el) {
      var b = el.getBoundingClientRect();
      if (b.width >= 1) saida.push(Object.assign({ texto: el.getAttribute("data-caixa") || el.tagName.toLowerCase(), tipo: "caixa" }, rel(b)));
    });
    E.raiz.querySelectorAll("[data-caber]").forEach(function (el) {
      if (el.scrollWidth > el.clientWidth + 2) saida.push(Object.assign({ texto: (el.textContent || "").trim().slice(0, 40), tipo: "estourou" }, rel(el.getBoundingClientRect())));
    });
    return saida;
  }

  function problemas(lista_) {
    var p = [];
    lista_.forEach(function (c) {
      var x2 = c.x + c.w, y2 = c.y + c.h;
      if (c.tipo === "estourou") p.push("O texto \"" + c.texto + "\" não coube na largura.");
      else if (c.y < ZONA.topo - 2) p.push("\"" + c.texto + "\" entra no topo que o Instagram cobre.");
      else if (y2 > H - ZONA.base + 2) p.push("\"" + c.texto + "\" entra na base que o Instagram cobre.");
      else if (c.x < ZONA.lado - 2 || x2 > W - ZONA.lado + 2) p.push("\"" + c.texto + "\" encosta na borda da tela.");
    });
    return p.filter(function (x, i) { return p.indexOf(x) === i; });
  }

  /* ---------------------------------------------------------------- montagem */
  function limpar() {
    E.elementos.forEach(function (el) { delete el.__m; });
    E.elementos = [];
    E.ganchos = [];
    E.fim = 0;
    E.raiz.innerHTML = "";
  }

  function aplicarMarca(p) {
    var r = document.documentElement.style;
    r.setProperty("--cor", p.cor || "#7DC242");
    r.setProperty("--cor2", p.cor2 || p.cor || "#7DC242");
    r.setProperty("--escuro", p.escuro || "#0E0F10");
    r.setProperty("--claro", p.claro || "#FFFFFF");
  }

  function montar() {
    limpar();
    // iframe da prévia que carregou fora da tela ainda não tem tamanho: tudo mede 0 e o M.caber "acha" que o texto coube.
    // Fica marcado para medir de novo assim que o palco ganhar layout (ver conferir()).
    E.semLayout = !document.getElementById("m-palco").clientWidth;
    var cfg = E.config, p = E.props, fn = modelos[cfg.modelo];
    aplicarMarca(p);
    document.body.setAttribute("data-legenda", cfg.legenda || "baixo");
    var marca = document.getElementById("m-marca");
    marca.innerHTML = "";
    if (cfg.marcaDagua && p.logo) marca.appendChild(h("img", { src: p.logo, alt: "" }));
    if (!fn) throw new Error("Modelo não encontrado: " + cfg.modelo);
    M.dur = +cfg.dur || 3;
    M.props = p;
    fn(E.raiz, p, M);
    montarLegenda(cfg.palavras, cfg.legendaOpcoes);
    E.fim = Math.max(E.fim, M.dur);
  }

  function fontes() {
    if (!document.fonts || !document.fonts.load) return Promise.resolve();
    return Promise.all([
      document.fonts.load('700 100px "Barlow Condensed"'),
      document.fonts.load('600 100px "Barlow Condensed"')
    ]).then(function () { return document.fonts.ready; }).catch(function () {});
  }

  function imagens() {
    var imgs = Array.prototype.slice.call(document.images);
    return Promise.all(imgs.map(function (i) { return i.complete ? 0 : new Promise(function (ok) { i.onload = i.onerror = ok; }); }));
  }

  function avisar(evento, extra) {
    if (E.config.modo !== "previa" || window.parent === window) return;
    var msg = Object.assign({ origem: "motor", evento: evento }, extra || {});
    try { window.parent.postMessage(msg, "*"); } catch (e) { /* sem pai */ }
  }

  function relatorio() {
    var t = E.t;
    seek(Math.max(E.fim, M.dur) + 0.5);
    var c = caixas();
    seek(t);
    return { dur: M.dur, fim: E.fim, problemas: problemas(c) };
  }

  /* ---------------------------------------------------------------- prévia ao vivo (só no navegador) */
  var relogio = { base: 0, t0: 0, laco: 0 };
  function tocar(de_) {
    E.tocando = true;
    relogio.base = performance.now();
    relogio.t0 = de_ == null ? E.t : de_;
    botao();
    var meu = ++relogio.laco;  // um laço de animação por vez (tocar de novo substitui o anterior)
    requestAnimationFrame(function passo() {
      if (!E.tocando || meu !== relogio.laco) return;
      var total = Math.max(M.dur, 0.5);
      var t = relogio.t0 + (performance.now() - relogio.base) / 1000;
      if (t >= total) { t = 0; relogio.base = performance.now(); relogio.t0 = 0; }
      seek(t);
      var barra = document.getElementById("m-tempo");
      if (barra) barra.value = String(Math.round((t / total) * 1000));
      requestAnimationFrame(passo);
    });
  }
  function pausar() { E.tocando = false; botao(); }
  function remontar() {  // monta de novo no mesmo instante (fonte que chegou depois, palco que ganhou tamanho)
    try { var t = E.t; montar(); seek(t); avisar("pronto", relatorio()); } catch (err) { avisar("erro", { erro: String(err.message || err) }); }
  }
  function conferir() {
    if (E.semLayout && document.getElementById("m-palco").clientWidth) remontar();
  }
  function botao() {
    var b = document.getElementById("m-play");
    if (b) b.textContent = E.tocando ? "❚❚" : "▶";
  }
  function controles() {
    var c = h("div", { id: "m-ctrl" },
      h("button", { id: "m-play", type: "button", title: "Tocar/pausar" }, "▶"),
      h("input", { id: "m-tempo", type: "range", min: "0", max: "1000", value: "0", "aria-label": "Tempo" }),
      h("button", { id: "m-zonas", type: "button", title: "Mostrar as áreas que o Instagram cobre" }, "▦"));
    document.body.appendChild(c);
    document.getElementById("m-play").addEventListener("click", function () { if (E.tocando) pausar(); else tocar(); });
    document.getElementById("m-tempo").addEventListener("input", function (e) { pausar(); seek((+e.target.value / 1000) * Math.max(M.dur, 0.5)); });
    document.getElementById("m-zonas").addEventListener("click", function () { document.body.classList.toggle("com-guias"); });
    function escala() {
      var esc = Math.min(window.innerWidth / W, window.innerHeight / H);
      document.documentElement.style.setProperty("--esc", esc.toFixed(5));
    }
    window.addEventListener("resize", function () { escala(); conferir(); });
    escala();
    conferir();
    if (window.ResizeObserver) new ResizeObserver(conferir).observe(document.getElementById("m-palco"));
    if (document.fonts && document.fonts.addEventListener) {
      // com várias prévias abrindo juntas a fonte pode chegar depois da medição: remonta para os textos caberem de novo
      document.fonts.addEventListener("loadingdone", remontar);
    }
    window.addEventListener("message", function (e) {
      var d = e.data || {};
      if (d.destino !== "motor") return;
      if (d.acao === "props" && d.props) {
        E.props = Object.assign({}, E.props, d.props);
        try { montar(); seek(0); avisar("pronto", relatorio()); tocar(0); } catch (err) { avisar("erro", { erro: String(err.message || err) }); }
      } else if (d.acao === "tocar") tocar(0);
      else if (d.acao === "pausar") pausar();
      else if (d.acao === "ir") { pausar(); seek(+d.t || 0); }
      else if (d.acao === "guias") document.body.classList.toggle("com-guias", !!d.ligar);
    });
  }

  var Motor = {
    pronto: false,
    erro: "",
    modelo: function (id, fn) { modelos[id] = fn; },
    seek: seek,
    caixas: caixas,
    relatorio: relatorio,
    iniciar: function (props, config) {
      E.props = props || {};
      E.config = config || {};
      E.raiz = document.getElementById("m-raiz");
      document.body.classList.add(E.config.modo === "previa" ? "modo-previa" : "modo-render");
      if (E.config.guias) document.body.classList.add("com-guias");
      return fontes().then(function () {
        montar();
        return imagens();
      }).then(function () {
        seek(+E.config.t || 0);
        Motor.pronto = true;
        if (E.config.modo === "previa") {
          controles();
          avisar("pronto", relatorio());
          if (E.config.tocar !== false) tocar(0);
        }
      }).catch(function (err) {
        Motor.erro = String((err && err.message) || err);
        Motor.pronto = true;
        avisar("erro", { erro: Motor.erro });
      });
    }
  };
  window.Motor = Motor;
})();
