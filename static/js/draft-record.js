/* DRAFT-TELA: pagina guardada do draft: as escolhas de cada um, de qual pacote saiu cada carta, e os decks. */
(function () {
    'use strict';
    const D = window.Draft, esc = D.esc, icon = D.icon, put = D.put;
    const root = document.getElementById('draft-record');
    const record = JSON.parse(document.getElementById('draft-data').textContent);
    // Torneio em andamento: so o proprio lugar tem o que mostrar
    const seats = record.seats.filter(seat => record.open !== false || seat.position === record.mine).sort((a, b) => (a.place || 99) - (b.place || 99) || a.position - b.position);
    const pod = !!(record.event.config || {}).commander, shared = ['piles', 'winston', 'grid', 'open'].indexOf(record.event.mode) !== -1, piles = shared, end = pod ? 'a partida' : 'o torneio';
    const title = n => n === 91 ? 'Comandante sorteado' : n === 90 ? 'Presente' : n > 100 ? 'Pacote da derrota ' + (n - 100) : halves ? 'Metade ' + n : piles ? 'Vez ' + n : 'Pacote ' + n;
    const burn = !!(record.event.config || {}).burn;
    const halves = !!(record.event.config || {}).halves;
    const sealed = record.event.mode === 'sealed', faces = record.faces || {};
    let at = Math.max(0, seats.findIndex(seat => seat.position === record.mine)), view = sealed || /ver=deck/.test(location.search) ? 'deck' : 'picks';
    seats.forEach(seat => { D.remember(seat.picks); if (seat.deck) { D.remember(seat.deck.main); D.remember(seat.deck.side); if (seat.deck.commander) D.remember([seat.deck.commander]); } });

    const place = seat => seat.place && pod ? (seat.place === 1 ? 'Venceu' : '') : seat.place ? seat.place + 'º lugar' : '';
    const score = seat => seat.wins == null ? '' : ', ' + seat.wins + (seat.wins === 1 ? ' vitória' : ' vitórias') + (seat.losses ? ' e ' + seat.losses + (seat.losses === 1 ? ' derrota' : ' derrotas') : '');

    /* O pacote inteiro como a pessoa viu, com a escolha marcada; as setas passam para a escolha seguinte */
    function look(token) {
        const card = D.cards.get(token);
        if (!card) return;
        const list = (seats[at].picks || []).slice().sort((a, b) => a.pack_number - b.pack_number || a.pick_number - b.pick_number);
        const spot = list.findIndex(item => item.token === token);
        if (view !== 'picks' || spot < 0 || (card.seen || []).length < 2) { D.zoom(card, []); return; }
        const go = by => () => look(list[spot + by].token);
        const box = D.dialog(title(card.pack_number) + (piles ? '' : ', escolha ' + (burn ? (card.pick_number + 1) / 2 : card.pick_number)), '<p class="muted m0"><b class="dr-took">' + esc(D.short(card)) + '</b>' + (card.auto ? ' foi pelo tempo.' : ' foi a escolha.') + (piles ? ({ piles: ' Estas eram as cartas nas três pilhas.', winston: ' Esta era a pilha.', grid: ' Estas eram as cartas da grade.', open: ' Estas eram as cartas na mesa.' })[record.event.mode] : ' O resto seguiu para o próximo lugar.') + '</p><div class="dr-seen">' +
            card.seen.map(id => { const f = faces[id] || ['', '']; return '<button type="button" class="dc' + (String(id) === String(card.id) ? ' is-took' : '') + '" data-face="' + esc(id) + '" aria-label="' + esc(f[0]) + '">' + D.face({ name: f[0], type_line: '', image: f[1] }) + '</button>'; }).join('') +
            '</div><div class="row row-between" style="margin-top:16px"><button type="button" class="btn" data-act="prev"' + (spot > 0 ? '' : ' disabled') + '>' + icon('arrow-left') + ' Anterior</button><button type="button" class="btn" data-act="next"' + (spot < list.length - 1 ? '' : ' disabled') + '>Próxima ' + icon('arrow-right') + '</button></div>',
            { prev: go(-1), next: go(1) }, 'is-wide');
        box.body.addEventListener('click', event => {
            const el = event.target.closest('[data-face]');
            if (el) { const f = faces[el.dataset.face]; D.zoom({ name: f[0], type_line: '', image: f[1] }, []); }
        });
        box.el.addEventListener('keydown', event => {
            const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
            if (step && list[spot + step]) { event.preventDefault(); look(list[spot + step].token); }
        });
    }

    function picks(seat) {
        if (!seat.picks || !seat.picks.length) return '<div class="empty">' + icon('eye-slash') + '<h3>As escolhas de ' + esc(seat.nickname) + ' aparecem quando ' + end + ' acabar</h3></div>';
        const single = record.event.mode === 'open' ? 'Uma por vez, na ordem' : '';      // mesa aberta: uma carta por vez, tudo numa lista so
        const numbers = single ? [0] : [...new Set(seat.picks.map(card => card.pack_number))].sort((a, b) => a - b);
        return numbers.map(n => {
            const list = seat.picks.filter(card => single || card.pack_number === n).sort((a, b) => a.pack_number - b.pack_number || a.pick_number - b.pick_number);
            return '<section class="dr-pack"><h3>' + (single || title(n)) + '</h3><div class="dr-cards">' + list.map(card =>
                '<figure><button type="button" class="dc" data-card="' + esc(card.token) + '" aria-label="' + esc(card.name) + '">' + D.face(card).replace('<img ', '<img loading="lazy" ') + '</button><figcaption>' + (sealed || (piles && !single) || n === 91 ? '' : '<span class="num">' + (single ? list.indexOf(card) + 1 : burn ? (card.pick_number + 1) / 2 : card.pick_number) + 'ª</span>') +
                (card.auto ? '<span title="O tempo acabou e a carta foi escolhida sozinha">' + icon('timer') + ' pelo tempo</span>' : card.from ? '<span class="truncate">de ' + esc(card.from) + '</span>' : '') + '</figcaption></figure>').join('') + '</div></section>';
        }).join('');
    }
    function lines(list) {
        // Copias iguais numa linha so
        const seen = new Map();
        list.forEach(card => { const key = String(card.id || card.name); if (seen.has(key)) seen.get(key).qty++; else seen.set(key, { card: card, qty: 1 }); });
        return [...seen.values()].map(({ card, qty }) => '<div class="d-row" data-card="' + esc(card.token) + '" tabindex="0" role="button"><span class="d-row-art">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="" loading="lazy">' : '') +
            '</span><span class="d-row-name">' + (qty > 1 ? qty + 'x ' : '') + esc(D.short(card)) + '</span><span class="d-row-cost">' + UI.mana(String(card.mana_cost || '').split('//')[0]) + '</span></div>').join('');
    }
    function deck(seat) {
        if (!seat.deck) return '<div class="empty">' + icon('eye-slash') + '<h3>O deck de ' + esc(seat.nickname) + ' aparece quando ' + end + ' acabar</h3></div>';
        const main = seat.deck.main || [], side = seat.deck.side || [], basics = seat.deck.basics || {}, c = D.counts(main);
        const lands = D.COLORS.reduce((sum, color) => sum + (basics[color] || 0), 0);
        return '<div class="dr-deck"><div><h3>Deck, ' + (main.length + lands + (seat.deck.commander ? 1 : 0)) + ' cartas</h3><div class="dr-list">' + (seat.deck.commander ? '<section><h4>Comandante</h4>' + lines([seat.deck.commander]) + '</section>' : '') + D.group(main, 'type').filter(g => g.cards.length).map(g => '<section><h4>' + g.name + ' ' + g.cards.length + '</h4>' + lines(g.cards) + '</section>').join('') +
            (lands ? '<section><h4>Básicos ' + lands + '</h4><p>' + D.COLORS.filter(color => basics[color]).map(color => basics[color] + ' ' + UI.mana('{' + color + '}')).join(' &nbsp; ') + '</p></section>' : '') + '</div></div>' +
            '<aside class="stack">' + D.curve(main) + D.split(c, c.lands + lands) +
            (side.length ? '<details><summary><b>Ficaram fora: ' + side.length + '</b></summary><br>' + lines(side.slice().sort(D.byCost)) + '</details>' : '') + '</aside></div>';
    }
    function paint() {
        if (!seats.length) { put(root, '<div class="empty panel">' + icon('eye-slash') + '<h3>As escolhas e os decks aparecem quando ' + end + ' acabar</h3></div>'); return; }
        const seat = seats[at];
        put(root, (seats.length < 2 ? '' : '<div class="dr-who" role="group" aria-label="Jogador">' + seats.map((s, i) => '<button type="button" data-seat="' + i + '" class="' + (s.place === 1 ? 'is-first' : '') + '" aria-pressed="' + (i === at) + '">' + UI.avatar(s, 'sm') + '<span><b>' + esc(s.nickname) + '</b><small>' + (place(s) || (s.instead_of ? 'no lugar de ' + esc(s.instead_of) : '')) + '</small></span></button>').join('') + '</div>') +
            '<div class="row row-between row-wrap" style="margin-bottom:20px"><div><h2>' + esc(seat.nickname) + '</h2><span class="muted">' + place(seat) + score(seat) + (seat.instead_of ? (place(seat) ? '. ' : '') + 'Jogou no lugar de ' + esc(seat.instead_of) + ', que saiu do draft.' : '') + '</span></div><div class="d-seg"><button type="button" data-view="picks" aria-pressed="' + (view === 'picks') + '">' + (sealed ? 'Pacotes' : 'Escolhas') + '</button><button type="button" data-view="deck" aria-pressed="' + (view === 'deck') + '">Deck</button></div></div>' +
            (view === 'picks' ? picks(seat) : deck(seat)));
    }
    root.addEventListener('click', event => {
        const el = event.target.closest('[data-seat],[data-view],[data-card]');
        if (!el) return;
        if (el.dataset.seat) { at = Number(el.dataset.seat); paint(); }
        else if (el.dataset.view) { view = el.dataset.view; paint(); }
        else look(el.dataset.card);
    });
    root.addEventListener('keydown', event => { const el = event.target; if (event.key === 'Enter' && el.dataset.card && el.tagName === 'DIV') look(el.dataset.card); });
    paint();
})();
