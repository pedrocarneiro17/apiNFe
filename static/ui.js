/* Componentes de interface no padrão do sistema:
   1) seletor (select) com lista própria, busca quando a lista é longa e teclado;
   2) olho para mostrar/ocultar em campos de senha.
   O <select> original continua na página (escondido, com o mesmo id/name/valor): todo o código que lê
   `.value`, dispara `change` ou preenche as opções continua funcionando sem alteração. */
(function () {
  'use strict';

  var valorDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
  var indiceDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'selectedIndex');
  var abertoAtual = null;

  function el(tag, cls, html) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html != null) e.innerHTML = html;
    return e;
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function norm(s) {
    return String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
  }

  /* ---------------- Seletor ---------------- */
  function melhorarSelect(sel) {
    if (sel.dataset.cs || sel.multiple || sel.size > 1) return;
    sel.dataset.cs = '1';

    var wrap = el('div', 'cs' + (sel.closest('.pilula') ? ' cs-pilula' : ''));
    var btn = el('button', 'cs-btn', '<span class="cs-rotulo"></span><i class="ti ti-chevron-down" aria-hidden="true"></i>');
    btn.type = 'button';
    btn.setAttribute('aria-haspopup', 'listbox');
    btn.setAttribute('aria-expanded', 'false');
    var painel = el('div', 'cs-painel');
    painel.hidden = true;
    var busca = el('input', 'cs-busca');
    busca.type = 'text';
    busca.placeholder = 'Buscar…';
    busca.autocomplete = 'off';
    busca.setAttribute('aria-label', 'Buscar na lista');
    var lista = el('ul', 'cs-lista');
    lista.setAttribute('role', 'listbox');
    painel.appendChild(busca);
    painel.appendChild(lista);

    sel.parentNode.insertBefore(wrap, sel);
    wrap.appendChild(btn);       // o botão vem antes do select: é ele que recebe o clique do <label>
    wrap.appendChild(painel);
    wrap.appendChild(sel);
    sel.classList.add('cs-nativo');
    sel.tabIndex = -1;
    sel.setAttribute('aria-hidden', 'true');

    var ativo = -1;

    function itensVisiveis() {
      return Array.prototype.filter.call(lista.children, function (li) { return !li.hidden && li.getAttribute('aria-disabled') !== 'true'; });
    }
    function marcarAtivo(li) {
      Array.prototype.forEach.call(lista.children, function (x) { x.classList.remove('ativo'); });
      if (li) { li.classList.add('ativo'); li.scrollIntoView({ block: 'nearest' }); }
    }
    function rotulo() {
      var o = sel.options[indiceDesc.get.call(sel)];
      var t = o ? o.text : '';
      btn.querySelector('.cs-rotulo').textContent = t;
      btn.classList.toggle('cs-vazio-sel', !o || o.value === '');
    }
    function reconstruir() {
      var atual = valorDesc.get.call(sel);
      lista.innerHTML = '';
      Array.prototype.forEach.call(sel.options, function (o, i) {
        var li = el('li', 'cs-item');
        li.setAttribute('role', 'option');
        li.dataset.i = i;
        li.setAttribute('aria-selected', o.value === atual ? 'true' : 'false');
        if (o.disabled) li.setAttribute('aria-disabled', 'true');
        li.innerHTML = '<span class="cs-texto">' + esc(o.text) + '</span>' + (o.value === atual ? '<i class="ti ti-check" aria-hidden="true"></i>' : '');
        lista.appendChild(li);
      });
      busca.style.display = sel.options.length > 7 ? '' : 'none';
      rotulo();
      btn.disabled = sel.disabled;
    }
    function filtrar() {
      var q = norm(busca.value);
      var algum = false;
      Array.prototype.forEach.call(lista.children, function (li) {
        if (li.classList.contains('cs-vazio')) return;
        var ok = !q || norm(li.textContent).indexOf(q) !== -1;
        li.hidden = !ok;
        if (ok) algum = true;
      });
      var vazio = lista.querySelector('.cs-vazio');
      if (!algum && !vazio) lista.appendChild(el('li', 'cs-vazio', 'Nada encontrado'));
      if (algum && vazio) vazio.remove();
      marcarAtivo(itensVisiveis()[0] || null);
    }
    function abrir() {
      if (btn.disabled) return;
      if (abertoAtual && abertoAtual !== fechar) abertoAtual();
      reconstruir();
      busca.value = '';
      filtrar();
      painel.hidden = false;
      btn.setAttribute('aria-expanded', 'true');
      var r = btn.getBoundingClientRect();
      wrap.classList.toggle('cs-acima', r.bottom + 300 > window.innerHeight && r.top > 320);
      var sel_li = lista.querySelector('[aria-selected="true"]');
      marcarAtivo(sel_li && !sel_li.hidden ? sel_li : itensVisiveis()[0] || null);
      if (busca.style.display !== 'none') busca.focus();
      abertoAtual = fechar;
    }
    function fechar() {
      painel.hidden = true;
      btn.setAttribute('aria-expanded', 'false');
      if (abertoAtual === fechar) abertoAtual = null;
    }
    function escolher(li) {
      if (!li || li.getAttribute('aria-disabled') === 'true') return;
      var i = parseInt(li.dataset.i, 10);
      var mudou = indiceDesc.get.call(sel) !== i;
      indiceDesc.set.call(sel, i);
      rotulo();
      fechar();
      btn.focus();
      if (mudou) {
        sel.dispatchEvent(new Event('input', { bubbles: true }));
        sel.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }

    btn.addEventListener('click', function () { painel.hidden ? abrir() : fechar(); });
    lista.addEventListener('mousedown', function (e) { e.preventDefault(); });
    /* o painel fica dentro do <label> da pílula: sem isto o clique num item "reativaria" o botão e reabriria a lista */
    painel.addEventListener('click', function (e) { e.preventDefault(); });
    lista.addEventListener('click', function (e) { escolher(e.target.closest('.cs-item')); });
    lista.addEventListener('mousemove', function (e) {
      var li = e.target.closest('.cs-item');
      if (li && li.getAttribute('aria-disabled') !== 'true') marcarAtivo(li);
    });
    busca.addEventListener('input', filtrar);

    function teclado(e) {
      var vis = itensVisiveis();
      var pos = vis.indexOf(lista.querySelector('.ativo'));
      if (e.key === 'ArrowDown') { e.preventDefault(); marcarAtivo(vis[Math.min(vis.length - 1, pos + 1)]); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); marcarAtivo(vis[Math.max(0, pos - 1)]); }
      else if (e.key === 'Enter') { e.preventDefault(); escolher(lista.querySelector('.ativo')); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); fechar(); btn.focus(); }
      else if (e.key === 'Tab') { fechar(); }
    }
    busca.addEventListener('keydown', teclado);
    btn.addEventListener('keydown', function (e) {
      if (painel.hidden) {
        if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === ' ') { e.preventDefault(); abrir(); }
      } else {
        teclado(e);
        if (e.key === ' ' && busca.style.display === 'none') { e.preventDefault(); escolher(lista.querySelector('.ativo')); }
      }
    });

    /* o código da página altera o select por .value / selectedIndex / innerHTML / disabled: acompanha tudo */
    Object.defineProperty(sel, 'value', {
      configurable: true,
      get: function () { return valorDesc.get.call(sel); },
      set: function (v) { valorDesc.set.call(sel, v); rotulo(); }
    });
    Object.defineProperty(sel, 'selectedIndex', {
      configurable: true,
      get: function () { return indiceDesc.get.call(sel); },
      set: function (v) { indiceDesc.set.call(sel, v); rotulo(); }
    });
    sel.addEventListener('change', rotulo);
    new MutationObserver(function () { reconstruir(); }).observe(sel, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled'] });
    if (sel.form) sel.form.addEventListener('reset', function () { setTimeout(reconstruir, 0); });

    reconstruir();
  }

  /* ---------------- Senha com olho ---------------- */
  function melhorarSenha(inp) {
    if (inp.dataset.pw) return;
    inp.dataset.pw = '1';
    var wrap = el('div', 'pw');
    inp.parentNode.insertBefore(wrap, inp);
    wrap.appendChild(inp);
    var b = el('button', 'pw-olho', '<i class="ti ti-eye" aria-hidden="true"></i>');
    b.type = 'button';
    b.setAttribute('aria-label', 'Mostrar senha');
    b.addEventListener('click', function () {
      var ver = inp.type === 'password';
      inp.type = ver ? 'text' : 'password';
      b.setAttribute('aria-label', ver ? 'Ocultar senha' : 'Mostrar senha');
      b.firstChild.className = 'ti ' + (ver ? 'ti-eye-off' : 'ti-eye');
      inp.focus();
    });
    wrap.appendChild(b);
  }


  /* ---------------- Calendário (campos de data e de mês) ---------------- */
  var inputValorDesc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
  var MESES = ['Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho', 'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'];
  var DIAS_SEM = ['D', 'S', 'T', 'Q', 'Q', 'S', 'S'];
  function dois(n) { return (n < 10 ? '0' : '') + n; }
  function parseValor(v) {
    var m = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(v || '');
    return m ? { y: +m[1], m: +m[2] - 1, d: m[3] ? +m[3] : 1 } : null;
  }

  function melhorarData(inp) {
    if (inp.dataset.cs) return;
    inp.dataset.cs = '1';
    var mensal = inp.type === 'month';
    var pilula = !!inp.closest('.pilula');
    var textoVazio = inp.dataset.vazio || (mensal ? 'Todas' : 'Qualquer data');

    var wrap = el('div', 'cs dp' + (pilula ? ' cs-pilula' : ''));
    var btn = el('button', 'cs-btn', '<i class="ti ti-calendar" aria-hidden="true"></i><span class="cs-rotulo"></span><i class="ti ti-chevron-down" aria-hidden="true"></i>');
    btn.type = 'button';
    btn.setAttribute('aria-haspopup', 'dialog');
    btn.setAttribute('aria-expanded', 'false');
    var painel = el('div', 'cs-painel dp-painel');
    painel.hidden = true;
    painel.setAttribute('role', 'dialog');
    painel.setAttribute('aria-label', mensal ? 'Escolher mês' : 'Escolher data');

    inp.parentNode.insertBefore(wrap, inp);
    wrap.appendChild(btn);
    wrap.appendChild(painel);
    wrap.appendChild(inp);
    inp.classList.add('cs-nativo');
    inp.tabIndex = -1;
    inp.setAttribute('aria-hidden', 'true');

    var hoje = new Date();
    var vista = { y: hoje.getFullYear(), m: hoje.getMonth() };
    var modo = mensal ? 'meses' : 'dias';

    function valorAtual() { return inputValorDesc.get.call(inp); }
    function rotulo() {
      var v = parseValor(valorAtual());
      var t = v ? (mensal ? MESES[v.m].slice(0, 3) + '/' + v.y : dois(v.d) + '/' + dois(v.m + 1) + '/' + v.y) : textoVazio;
      btn.querySelector('.cs-rotulo').textContent = t;
      btn.classList.toggle('cs-vazio-sel', !v);
      btn.disabled = inp.disabled;
    }
    function fora(y, m, d) {
      var iso = y + '-' + dois(m + 1) + (mensal ? '' : '-' + dois(d));
      if (inp.min && iso < inp.min.slice(0, mensal ? 7 : 10)) return true;
      if (inp.max && iso > inp.max.slice(0, mensal ? 7 : 10)) return true;
      return false;
    }
    function definir(valor) {
      var mudou = valorAtual() !== valor;
      inputValorDesc.set.call(inp, valor);
      rotulo();
      fechar();
      btn.focus();
      if (mudou) {
        inp.dispatchEvent(new Event('input', { bubbles: true }));
        inp.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }

    function desenhar() {
      var v = parseValor(valorAtual());
      var html = '<div class="dp-cab">' +
        '<button type="button" class="dp-nav" data-nav="-1" aria-label="' + (modo === 'meses' ? 'Ano anterior' : 'Mês anterior') + '"><i class="ti ti-chevron-left"></i></button>' +
        '<button type="button" class="dp-titulo" data-alt="1">' + (modo === 'meses' ? vista.y : MESES[vista.m] + ' de ' + vista.y) + '</button>' +
        '<button type="button" class="dp-nav" data-nav="1" aria-label="' + (modo === 'meses' ? 'Próximo ano' : 'Próximo mês') + '"><i class="ti ti-chevron-right"></i></button></div>';
      if (modo === 'meses') {
        html += '<div class="dp-meses">';
        for (var i = 0; i < 12; i++) {
          var sel = v && v.y === vista.y && v.m === i;
          var atual = hoje.getFullYear() === vista.y && hoje.getMonth() === i;
          html += '<button type="button" class="dp-mes' + (sel ? ' sel' : '') + (atual ? ' hoje' : '') + '" data-mes="' + i + '"' + (fora(vista.y, i, 1) ? ' disabled' : '') + '>' + MESES[i].slice(0, 3) + '</button>';
        }
        html += '</div>';
      } else {
        html += '<div class="dp-semana">' + DIAS_SEM.map(function (d) { return '<span>' + d + '</span>'; }).join('') + '</div><div class="dp-dias">';
        var primeiro = new Date(vista.y, vista.m, 1).getDay();
        var total = new Date(vista.y, vista.m + 1, 0).getDate();
        var totalAnt = new Date(vista.y, vista.m, 0).getDate();
        for (var c = 0; c < 42; c++) {
          var dia = c - primeiro + 1, y = vista.y, m = vista.m, extra = '';
          if (dia < 1) { dia = totalAnt + dia; m = vista.m - 1; extra = ' fora-mes'; }
          else if (dia > total) { dia = dia - total; m = vista.m + 1; extra = ' fora-mes'; }
          if (m < 0) { m = 11; y--; } else if (m > 11) { m = 0; y++; }
          var s1 = v && v.y === y && v.m === m && v.d === dia;
          var h1 = hoje.getFullYear() === y && hoje.getMonth() === m && hoje.getDate() === dia;
          html += '<button type="button" class="dp-dia' + extra + (s1 ? ' sel' : '') + (h1 ? ' hoje' : '') + '" data-d="' + y + '-' + dois(m + 1) + '-' + dois(dia) + '"' + (fora(y, m, dia) ? ' disabled' : '') + '>' + dia + '</button>';
        }
        html += '</div>';
      }
      html += '<div class="dp-rodape"><button type="button" class="dp-acao" data-limpar="1">Limpar</button>' +
        '<button type="button" class="dp-acao" data-hoje="1">' + (mensal ? 'Este mês' : 'Hoje') + '</button></div>';
      painel.innerHTML = html;
    }

    function abrir() {
      if (btn.disabled) return;
      if (abertoAtual && abertoAtual !== fechar) abertoAtual();
      var v = parseValor(valorAtual());
      if (v) vista = { y: v.y, m: v.m };
      else vista = { y: hoje.getFullYear(), m: hoje.getMonth() };
      modo = mensal ? 'meses' : 'dias';
      desenhar();
      painel.hidden = false;
      btn.setAttribute('aria-expanded', 'true');
      var r = btn.getBoundingClientRect();
      wrap.classList.toggle('cs-acima', r.bottom + 380 > window.innerHeight && r.top > 400);
      abertoAtual = fechar;
    }
    function fechar() {
      painel.hidden = true;
      btn.setAttribute('aria-expanded', 'false');
      if (abertoAtual === fechar) abertoAtual = null;
    }

    btn.addEventListener('click', function () { painel.hidden ? abrir() : fechar(); });
    painel.addEventListener('mousedown', function (e) { e.preventDefault(); });
    painel.addEventListener('click', function (e) {
      e.preventDefault();
      var t = e.target.closest('button');
      if (!t || t.disabled) return;
      if (t.dataset.nav) {
        var n = +t.dataset.nav;
        if (modo === 'meses') vista.y += n;
        else { vista.m += n; if (vista.m < 0) { vista.m = 11; vista.y--; } else if (vista.m > 11) { vista.m = 0; vista.y++; } }
        desenhar();
      } else if (t.dataset.alt) {
        if (!mensal) { modo = modo === 'dias' ? 'meses' : 'dias'; desenhar(); }
      } else if (t.dataset.mes != null) {
        if (mensal) definir(vista.y + '-' + dois(+t.dataset.mes + 1));
        else { vista.m = +t.dataset.mes; modo = 'dias'; desenhar(); }
      } else if (t.dataset.d) {
        definir(t.dataset.d);
      } else if (t.dataset.limpar) {
        definir('');
      } else if (t.dataset.hoje) {
        definir(hoje.getFullYear() + '-' + dois(hoje.getMonth() + 1) + (mensal ? '' : '-' + dois(hoje.getDate())));
      }
    });
    btn.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && !painel.hidden) { e.stopPropagation(); fechar(); }
    });

    Object.defineProperty(inp, 'value', {
      configurable: true,
      get: function () { return inputValorDesc.get.call(inp); },
      set: function (v) { inputValorDesc.set.call(inp, v); rotulo(); }
    });
    new MutationObserver(rotulo).observe(inp, { attributes: true, attributeFilter: ['disabled'] });
    if (inp.form) inp.form.addEventListener('reset', function () { setTimeout(rotulo, 0); });
    rotulo();
  }

  function varrer(raiz) {
    raiz = raiz || document;
    Array.prototype.forEach.call(raiz.querySelectorAll('select'), melhorarSelect);
    Array.prototype.forEach.call(raiz.querySelectorAll('input[type="password"]'), melhorarSenha);
    Array.prototype.forEach.call(raiz.querySelectorAll('input[type="date"], input[type="month"]'), melhorarData);
  }

  document.addEventListener('mousedown', function (e) {
    if (abertoAtual && !e.target.closest('.cs')) abertoAtual();
  });
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && abertoAtual) abertoAtual(); });

  function iniciar() {
    varrer(document);
    new MutationObserver(function (ms) {
      ms.forEach(function (m) {
        Array.prototype.forEach.call(m.addedNodes, function (n) {
          if (n.nodeType === 1 && n.querySelector) {
            if (n.tagName === 'SELECT') melhorarSelect(n);
            if (n.tagName === 'INPUT' && (n.type === 'date' || n.type === 'month')) melhorarData(n);
            varrer(n);
          }
        });
      });
    }).observe(document.body, { childList: true, subtree: true });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', iniciar);
  else iniciar();
})();
