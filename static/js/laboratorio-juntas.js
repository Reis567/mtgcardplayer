/* LABORATORIO: em que turno sai. Escolhe as cartas e desenha a resposta de laboratorio/juntas.py. */
(function () {
    'use strict';
    const root = document.getElementById('juntas');
    if (!root) return;
    const $ = id => document.getElementById(id), esc = UI.escapeHtml, icon = UI.icon, MOST = 4;
    let library = [], chosen = [], turn = 0, timer = 0;
    const get = url => fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(a => { if (!a.ok) throw new Error('falhou'); return a.json(); });
    const pct = value => (value >= 10 || value === 0 ? Math.round(value) : String(value).replace('.', ',')) + '%';
    const list = names => names.length < 2 ? names.join('') : names.slice(0, -1).join(', ') + ' e ' + names[names.length - 1];

    function rows() {
        const text = $('jtFind').value.trim().toLowerCase(), on = chosen.map(card => card.id);
        $('jtCards').innerHTML = library.filter(card => !text || (card.name + ' ' + card.type).toLowerCase().indexOf(text) !== -1).map(card =>
            '<button type="button" data-id="' + card.id + '" aria-pressed="' + (on.indexOf(card.id) !== -1) + '"' + (on.indexOf(card.id) !== -1 ? ' class="is-on"' : '') + '><span>' + esc(card.name) + '</span><small>' + esc(card.type.split(' // ')[0].split(' — ')[0]) + '</small></button>').join('') || '<p>Nenhuma carta com esse nome.</p>';
        $('jtChosen').innerHTML = chosen.map(card => '<span class="lb-chip">' + (card.image ? '<img src="' + esc(card.image) + '" alt="">' : '') + '<span>' + esc(card.name) + '</span><button type="button" data-off="' + card.id + '" aria-label="Tirar ' + esc(card.name) + '">' + icon('x') + '</button></span>').join('');
    }
    function load(keep) {
        const deck = $('jtDeck').value;
        chosen = [];
        $('jtCards').innerHTML = '<p>Carregando o deck...</p>';
        get(root.dataset.deckapi + '?deck=' + deck).then(made => {
            if (deck !== $('jtDeck').value) return;
            library = made.cards.filter(card => !/^basic /i.test(card.type));
            chosen = (keep || []).map(id => library.find(card => card.id === id)).filter(Boolean).slice(0, MOST);
            rows(); ask();
        }).catch(() => { $('jtCards').innerHTML = '<p>Não deu para abrir o deck. Recarregue a página.</p>'; });
    }
    function ask() {
        clearTimeout(timer);
        const mine = ++turn, out = $('jtOut'), deck = $('jtDeck').value;
        history.replaceState(null, '', '?deck=' + deck + (chosen.length ? '&cartas=' + chosen.map(card => card.id).join(',') : ''));
        if (!chosen.length) { out.innerHTML = '<div class="empty">' + icon('cards') + '<p>Escolha a primeira carta na lista.</p></div>'; return; }
        out.style.opacity = .55;
        timer = setTimeout(() => get(root.dataset.api + '?deck=' + deck + '&cards=' + chosen.map(card => card.id).join(',') + '&extra=' + root.querySelector('[name="extra"]:checked').value).then(made => {
            if (mine !== turn) return;
            out.style.opacity = '';
            draw(made);
        }).catch(() => { if (mine === turn) { out.style.opacity = ''; out.innerHTML = '<div class="empty">' + icon('warning-circle') + '<p>A conta falhou. Tente de novo.</p></div>'; } }), 200);
    }
    function draw(made) {
        const one = made.cards.length === 1, when = t => t === 0 ? 'já na mão inicial' : 'até o turno ' + t, last = made.line[made.turns];
        const say = made.half === null ? 'Em mais da metade das partidas, ' + (one ? 'ela não aparece' : 'elas não se juntam') + ' até o turno ' + made.turns + '.' : 'Em metade das partidas, ' + (one ? 'ela aparece ' : 'elas estão todas na mão ') + when(made.half) + '.';
        const helped = made.tutors.length, gain = made.line[8] - made.alone[8];
        const tips = [];
        if (helped) tips.push('<p><b>' + (helped === 1 ? '1 tutor conta' : helped + ' tutores contam') + ':</b> ' + esc(list(made.tutors.slice(0, 12).map(row => row.name))) + (helped > 12 ? ' e mais ' + (helped - 12) : '') + '. No turno 8 ' + (helped === 1 ? 'ele soma ' : 'eles somam ') + pct(Math.max(0, gain)) .replace('%', '') + ' pontos.</p>');
        else tips.push('<p>Nenhum tutor do deck busca ' + (one ? 'esta carta.' : 'estas cartas.') + '</p>');
        if (made.more) tips.push('<p><b>Com mais um tutor</b> de custo 2 que busque qualquer carta, a chance até o turno 8 vai de ' + pct(made.line[8]) + ' para ' + pct(Math.max(made.line[8], made.more[8])) + '.</p>');
        $('jtOut').innerHTML = '<p class="jt-big">' + say + '</p><p class="muted" style="margin: 0">' + (made.most === null ? 'Até o turno ' + made.turns + ', isso acontece em ' + pct(last) + ' das partidas.' : 'Em 80% das partidas, ' + when(made.most) + '.') + '</p>' +
            '<div class="jt-bars" role="img" aria-label="Chance por turno: ' + made.line.map((value, i) => (i ? 'turno ' + i : 'mão inicial') + ' ' + pct(value)).join(', ') + '">' + made.line.map((value, i) =>
                '<div class="jt-bar" title="' + (i ? 'Turno ' + i : 'Mão inicial') + ': ' + pct(value) + (helped ? ', sem tutores ' + pct(made.alone[i]) : '') + '"><b class="num">' + pct(value).replace('%', '') + '</b><i style="height:' + value * .8 + '%">' + (helped && value ? '<u style="height:' + Math.min(100, made.alone[i] / value * 100) + '%"></u>' : '') + '</i><small>' + (i || 'Mão') + '</small></div>').join('') + '</div>' +
            '<p class="jt-key"><span>Chance, em %, de ter ' + (one ? 'a carta' : 'todas') + ' até cada turno</span>' + (helped ? '<span><i class="is-alone"></i>Só comprando</span><span><i></i>Com os tutores</span>' : '') + '</p><div class="jt-tips">' + tips.join('') + '</div>';
    }
    root.addEventListener('click', event => {
        const el = event.target.closest('button');
        if (!el) return;
        const id = Number(el.dataset.id || el.dataset.off), at = chosen.findIndex(card => card.id === id);
        if (at !== -1) chosen.splice(at, 1);
        else if (chosen.length >= MOST) { UI.toast('No máximo quatro cartas.', 'error'); return; }
        else chosen.push(library.find(card => card.id === id));
        const top = $('jtCards').scrollTop;
        rows(); $('jtCards').scrollTop = top;
        ask();
    });
    $('jtFind').addEventListener('input', rows);
    root.addEventListener('change', event => { if (event.target.id === 'jtDeck') load(); else if (event.target.name === 'extra') ask(); });
    load((new URLSearchParams(location.search).get('cartas') || '').split(',').map(Number));
})();
