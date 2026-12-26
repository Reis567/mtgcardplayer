/* TREINO: a pagina que monta a mesa de treino (treino/views.py). O painel dentro da mesa e treino-mesa.js. */
(function () {
    'use strict';
    const root = document.getElementById('training');
    if (!root) return;
    const data = JSON.parse(document.getElementById('trData').textContent), esc = UI.escapeHtml, icon = UI.icon;
    const setup = data.setup, cards = data.cards;      // cards: id -> {id, name, image, type}
    const $ = name => root.querySelector('[data-r="' + name + '"]');
    const ZONES = {
        me: [['hand', 'Na mão'], ['field', 'No campo'], ['grave', 'No cemitério'], ['exile', 'No exílio'], ['top', 'No topo do deck, na ordem'], ['mix', 'Embaralhadas no deck']],
        them: [['field', 'No campo'], ['hand', 'Na mão'], ['grave', 'No cemitério']],
    };
    const TITLES = { hand: 'na mão', field: 'no campo', grave: 'no cemitério', exile: 'no exílio', top: 'no topo do deck', mix: 'para embaralhar no deck' };
    let library = null, made = null, dialog = null, busy = false;

    function post(url, payload) {
        return fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' }, body: JSON.stringify(payload || {}) })
            .then(answer => answer.json().catch(() => ({})).then(made => { if (!answer.ok) throw new Error(made.error || 'Não deu certo. Tente de novo.'); return made; }));
    }
    const count = side => ZONES[side].reduce((sum, zone) => sum + setup[side][zone[0]].length, 0);
    const chip = (side, zone, id, i) => {
        const card = cards[id] || { name: 'Carta' };
        return '<button type="button" class="tr-card" data-off="' + side + ',' + zone + ',' + i + '" title="Tirar ' + esc(card.name) + '" aria-label="Tirar ' + esc(card.name) + '">' + (card.image ? '<img src="' + esc(card.image) + '" alt="" loading="lazy">' : '<span>' + esc(card.name) + '</span>') + '<i>' + icon('x') + '</i></button>';
    };

    function paint() {
        const bot = setup.foe === 'bot';
        root.querySelectorAll('input[name="foe"]').forEach(el => { el.checked = el.value === setup.foe; });
        root.querySelectorAll('input[name="level"]').forEach(el => { el.checked = el.value === setup.level; });
        root.querySelectorAll('input[name="first"]').forEach(el => { el.checked = el.value === setup.first; });
        root.querySelectorAll('input[name="custom"]').forEach(el => { el.checked = (el.value === '1') === setup.custom; });
        $('bot').hidden = !bot;
        $('custom').hidden = !setup.custom;
        $('lands').textContent = setup.lands;
        $('foename').textContent = bot ? 'O bot' : 'Boneco';
        document.getElementById('trFill').checked = setup.fill;
        ['me', 'them'].forEach(side => {
            const life = root.querySelector('[data-life="' + side + '"]');
            if (document.activeElement !== life) life.value = setup[side].life;
            $(side).innerHTML = ZONES[side].filter(zone => side === 'me' || bot || zone[0] !== 'hand').map(zone =>
                '<div class="tr-zone"><span>' + zone[1] + '</span><div class="tr-cards">' + setup[side][zone[0]].map((id, i) => chip(side, zone[0], id, i)).join('') +
                '<button type="button" class="tr-plus" data-open="' + side + ',' + zone[0] + '" aria-label="Pôr carta ' + TITLES[zone[0]] + '">' + icon('plus') + '</button></div></div>').join('');
        });
        const deck = document.getElementById('trDeck');
        const total = count('me') + (bot || setup.them.field.length || setup.them.grave.length ? count('them') : 0);
        $('summary').innerHTML = '<b>' + esc(deck.options[deck.selectedIndex].text) + '</b> contra ' + (bot ? 'um bot' : 'o boneco') + ', ' +
            (!setup.custom ? 'do começo.' : 'de uma situação com ' + (total === 1 ? '1 carta escolhida' : total + ' cartas escolhidas') + (setup.lands ? ' e ' + setup.lands + (setup.lands === 1 ? ' terreno' : ' terrenos') + ' na mesa' : '') + '.');
        document.getElementById('trSave').hidden = !setup.custom;
    }

    /* ---- escolher cartas */
    function loadLibrary() {
        library = null;
        const asked = setup.deck;
        return fetch('/treino/api/deck/?deck=' + encodeURIComponent(asked), { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(a => a.json()).then(made => {
            if (asked !== setup.deck) return;
            library = made.cards || [];
            if (dialog) dialog.rows();
        }).catch(() => { library = []; });
    }
    function loadMade() {
        fetch('/treino/cartas/lista/', { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(a => a.json()).then(answer => { made = answer.cards || []; if (dialog) dialog.rows(); }).catch(() => { made = []; if (dialog) dialog.rows(); });
    }
    function openPicker(side, zone) {
        if (dialog) dialog.close();
        const el = document.createElement('div'), before = document.activeElement;
        let from = side === 'me' ? 'deck' : 'any', found = [], timer = 0, turn = 0;
        el.className = 'modal is-open';
        el.setAttribute('role', 'dialog');
        el.setAttribute('aria-modal', 'true');
        el.setAttribute('aria-label', 'Escolher cartas');
        el.innerHTML = '<div class="modal-box modal-wide tr-pick"><div class="modal-head"><h3>' + (side === 'me' ? 'Suas cartas ' : 'Cartas do adversário ') + TITLES[zone] + '</h3><button type="button" class="btn btn-quiet btn-icon btn-sm" data-close aria-label="Fechar">' + icon('x') + '</button></div>' +
            '<div class="modal-body"><div class="tr-pick-top"><div class="seg" role="group"><label><input type="radio" name="trFrom" value="deck"><span>Do seu deck</span></label><label><input type="radio" name="trFrom" value="any"><span>Qualquer carta</span></label><label><input type="radio" name="trFrom" value="made"><span>Criadas</span></label></div><input class="input" type="search" autocomplete="off" aria-label="Buscar carta"></div>' +
            '<div class="tr-found" aria-live="polite"></div></div><div class="modal-foot"><span class="grow muted" data-n></span><button type="button" class="btn btn-primary" data-close>Pronto</button></div></div>';
        const input = el.querySelector('input[type="search"]'), list = el.querySelector('.tr-found');
        function rows() {
            const text = input.value.trim().toLowerCase(), chosen = setup[side][zone];
            input.placeholder = from !== 'any' ? 'Filtrar por nome ou tipo' : 'Nome da carta, em inglês ou português';
            el.querySelector('[data-n]').textContent = chosen.length ? (chosen.length === 1 ? '1 carta ' : chosen.length + ' cartas ') + TITLES[zone] : 'Toque na carta para pôr. Toque de novo para pôr outra cópia.';
            if (from === 'deck' && library === null) { list.innerHTML = '<p class="muted">Carregando o deck...</p>'; return; }
            if (from === 'made' && made === null) { list.innerHTML = '<p class="muted">Carregando...</p>'; return; }
            const shown = from !== 'any' ? (from === 'deck' ? library : made).filter(card => !text || (card.name + ' ' + card.type).toLowerCase().indexOf(text) !== -1) : found;
            list.innerHTML = shown.map(card => {
                const n = chosen.filter(id => id === card.id).length;
                return '<button type="button" class="tr-card" data-id="' + card.id + '" aria-label="Pôr ' + esc(card.name) + '">' + (card.image ? '<img src="' + esc(card.image) + '" alt="" loading="lazy">' : '<span>' + esc(card.name) + '</span>') + (n ? '<em class="num">' + n + '</em>' : '') + '</button>';
            }).join('') || '<p class="muted">' + (from === 'any' && text.length < 2 ? 'Procure qualquer carta, mesmo que ela não esteja no deck.' : from === 'made' && !text ? 'Ninguém do grupo criou uma carta ainda. Faça a primeira em Criar cartas, no menu Decks.' : 'Nenhuma carta com esse nome.') + '</p>';
        }
        function search() {
            clearTimeout(timer);
            if (from !== 'any') return rows();
            const mine = ++turn, text = input.value.trim();
            if (text.length < 2) { found = []; return rows(); }
            timer = setTimeout(() => fetch('/cards/api/autocomplete/?q=' + encodeURIComponent(text), { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(a => a.json()).then(made => {
                if (mine !== turn) return;
                found = made.results.map(card => ({ id: card.id, name: card.name, image: (card.image_small || '').replace('/small/', '/normal/'), type: card.type_line || '' }));
                rows();
            }).catch(() => { if (mine === turn) list.innerHTML = '<p class="muted">A busca falhou. Tente de novo.</p>'; }), 220);
        }
        function close() { document.removeEventListener('keydown', key); el.remove(); dialog = null; if (before && document.contains(before)) before.focus({ preventScroll: true }); }
        function key(event) { if (event.key === 'Escape') close(); }
        el.addEventListener('click', event => {
            if (event.target === el || event.target.closest('[data-close]')) return close();
            const button = event.target.closest('[data-id]');
            if (!button) return;
            if (count(side) >= data.most) { UI.toast('No máximo ' + data.most + ' cartas de cada lado.', 'error'); return; }
            const id = Number(button.dataset.id), top = list.scrollTop;
            cards[id] = (from === 'deck' ? library : from === 'made' ? made : found).find(card => card.id === id);
            setup[side][zone].push(id);
            rows();
            list.scrollTop = top;
            paint();
        });
        el.addEventListener('change', event => { if (event.target.name === 'trFrom') { from = event.target.value; input.value = ''; found = []; if (from === 'made' && !made) loadMade(); rows(); input.focus(); } });
        input.addEventListener('input', search);
        document.addEventListener('keydown', key);
        document.body.appendChild(el);
        el.querySelector('[value="' + from + '"]').checked = true;
        dialog = { rows: rows, close: close };
        rows();
        if (window.matchMedia('(hover: hover)').matches) input.focus();
    }

    function go(run) {
        if (busy) return;
        busy = true;
        root.classList.add('is-busy');
        run().then(made => { location.href = made.url; }).catch(error => { busy = false; root.classList.remove('is-busy'); UI.toast(error.message, 'error'); });
    }
    function askName(done) {
        const el = document.createElement('form');
        el.className = 'modal is-open';
        el.innerHTML = '<div class="modal-box"><div class="modal-head"><h3>Guardar esta situação</h3></div><div class="modal-body"><label class="label" for="trName">Nome</label><input class="input" id="trName" maxlength="60" required placeholder="Ex.: turno 5 com o motor montado"></div><div class="modal-foot"><button type="button" class="btn btn-ghost" data-close>Cancelar</button><button class="btn btn-primary">Guardar</button></div></div>';
        el.addEventListener('click', event => { if (event.target === el || event.target.closest('[data-close]')) el.remove(); });
        el.addEventListener('submit', event => { event.preventDefault(); const name = el.querySelector('input').value.trim(); if (name) { el.remove(); done(name); } });
        document.body.appendChild(el);
        el.querySelector('input').value = data.name || '';
        el.querySelector('input').focus();
    }

    root.addEventListener('click', event => {
        const el = event.target.closest('button');
        if (!el) return;
        const d = el.dataset;
        if (d.open) openPicker(...d.open.split(','));
        else if (d.off) { const at = d.off.split(','); setup[at[0]][at[1]].splice(Number(at[2]), 1); paint(); }
        else if (d.add) { setup.lands = Math.max(0, Math.min(data.max_lands, setup.lands + Number(d.add.split(',')[1]))); paint(); }
        else if (el.id === 'trStart' || 'start' in d) go(() => post('/treino/comecar/', { setup: setup }));
        else if (el.id === 'trSave') askName(name => post('/treino/situacoes/', { name: name, setup: setup }).then(made => {
            const row = document.createElement('li');
            row.dataset.id = made.id;
            row.innerHTML = '<button type="button" class="tr-play" data-play title="Jogar esta situação">' + icon('play') + '<span><b>' + esc(made.name) + '</b><small>' + esc(made.note) + '</small></span></button><button type="button" class="btn btn-quiet btn-icon btn-sm" data-drop aria-label="Apagar ' + esc(made.name) + '">' + icon('trash') + '</button>';
            $('saved').prepend(row);
            $('none').hidden = true;
            UI.toast('Situação guardada.', 'ok');
        }).catch(error => UI.toast(error.message, 'error')));
        else if ('play' in d) go(() => post('/treino/situacoes/' + el.closest('li').dataset.id + '/jogar/'));
        else if ('drop' in d) {
            const row = el.closest('li');
            UI.confirm({ title: 'Apagar esta situação?', text: row.querySelector('b').textContent, ok: 'Apagar', danger: true }).then(sure => {
                if (sure) post('/treino/situacoes/' + row.dataset.id + '/apagar/').then(() => { row.remove(); $('none').hidden = !!$('saved').children.length; }).catch(error => UI.toast(error.message, 'error'));
            });
        }
    });
    root.addEventListener('change', event => {
        const el = event.target;
        if (el.id === 'trDeck') { setup.deck = el.value; loadLibrary(); }
        else if (el.id === 'trFoeDeck') setup.foe_deck = el.value;
        else if (el.id === 'trFill') setup.fill = el.checked;
        else if (el.dataset.life) setup[el.dataset.life].life = Math.max(1, Math.min(999, Number(el.value) || 40));
        else if (el.name === 'custom') setup.custom = el.value === '1';
        else if (el.name) setup[el.name] = el.value;
        paint();
    });
    document.getElementById('trFoeDeck').value = setup.foe_deck || '';
    if (document.getElementById('trFoeDeck').selectedIndex < 0) { setup.foe_deck = ''; document.getElementById('trFoeDeck').value = ''; }
    paint();
    loadLibrary();
})();
