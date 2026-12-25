/* DRAFT-TELA: a sala do draft, do convite ao deck pronto. Tudo e desenhado a partir do estado que o
   servidor manda (draft.service.state_for); aqui so vive o que e da tela: selecao, ordem e rascunho do deck. */
(function () {
    'use strict';

    const D = window.Draft, esc = D.esc, icon = D.icon, put = D.put;
    const root = document.getElementById('draft');
    const boot = JSON.parse(document.getElementById('draft-boot').textContent);
    const ID = boot.id, KEY = 'draft:' + ID + ':';
    const $ = selector => root.querySelector(selector);

    let state = null, phase = '', skew = 0;
    let selected = null;          // token da carta marcada no pacote
    let packKey = '';             // pacote na tela ("numero-escolha")
    let sent = null;              // escolha enviada e ainda nao confirmada
    let opening = null;           // pacote fechado esperando ser aberto (numero)
    let poolBy = load('poolBy', 'cost'), buildBy = load('buildBy', 'cost');
    let wide = load('packCols', 2);
    let seenAuto = null;          // ultima escolha automatica ja avisada

    function load(key, fallback) { try { const v = JSON.parse(localStorage.getItem(KEY + key)); return v == null ? fallback : v; } catch (e) { return fallback; } }
    function save(key, value) { try { value == null ? localStorage.removeItem(KEY + key) : localStorage.setItem(KEY + key, JSON.stringify(value)); } catch (e) { /* sem espaco */ } }

    /* ==================== Conexao ==================== */
    let ws = null, tries = 0, retry = 0, lastHeard = 0, online = false, polling = 0, downSince = 0, gone = false;

    function connect() {
        clearTimeout(retry);
        if (gone || (ws && ws.readyState < 2)) return;
        const socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/draft/' + ID + '/');
        ws = socket;
        lastHeard = Date.now();
        socket.onopen = () => { if (ws === socket) { tries = 0; lastHeard = Date.now(); } };
        socket.onmessage = event => {
            if (ws !== socket) return;
            lastHeard = Date.now();
            let data;
            try { data = JSON.parse(event.data); } catch (e) { return; }
            if (data.type === 'state') { setOnline(true); receive(data.state); }
            else if (data.type === 'error') refused(data);
        };
        socket.onclose = () => {
            if (ws !== socket) return;
            ws = null;
            setOnline(false);
            retry = setTimeout(connect, Math.min(8000, 500 * Math.pow(1.7, tries++)) + Math.random() * 400);
        };
    }

    function setOnline(value) {
        if (value === online) return;
        const back = value && downSince;
        online = value;
        if (value) {
            clearInterval(polling); polling = 0;
            if (back && Date.now() - downSince > 1500) UI.toast('Conexão de volta. Está tudo como você deixou.', 'ok');
            downSince = 0;
            if (build.dirty) pushBuild(true);
        } else {
            downSince = Date.now();
            // Sem WebSocket (rede que bloqueia, servidor reiniciando) o estado vem por pedido comum
            if (!polling) polling = setInterval(fetchState, 4000);
        }
        setTimeout(paintNet, value ? 0 : 1200);
    }

    function paintNet() {
        const bar = document.getElementById('draft-net');
        const down = !online && !gone;
        bar.hidden = !down;
        if (down) bar.innerHTML = icon('wifi-slash') + '<span><b>Sem conexão.</b> Tentando voltar sozinho. O que você já escolheu está guardado.</span>';
    }

    setInterval(() => {
        if (!ws || ws.readyState !== 1) return;
        if (Date.now() - lastHeard > 40000) { ws.close(); return; }
        ws.send(JSON.stringify({ type: 'ping' }));
    }, 15000);
    function wake() { if (document.visibilityState === 'hidden') return; if (!ws) { tries = 0; connect(); } else if (Date.now() - lastHeard > 20000) fetchState(); }
    window.addEventListener('online', wake);
    window.addEventListener('focus', wake);
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('offline', () => { if (ws) ws.close(); });

    function fetchState() {
        return fetch('/draft/api/' + ID + '/state/', { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(r => {
            if (r.status === 404) { gone = true; showGone(); return null; }
            return r.ok ? r.json() : null;
        }).then(data => { if (data) receive(data.state || data); }).catch(() => { /* sem rede: a proxima tentativa resolve */ });
    }

    let httpLine = Promise.resolve();
    function send(message) {
        if (ws && ws.readyState === 1) { ws.send(JSON.stringify(message)); return; }
        // Um de cada vez: guardar o deck tem de chegar antes de dizer pronto
        httpLine = httpLine.then(() => fetch('/draft/api/' + ID + '/action/', {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
            body: JSON.stringify(message),
        }).then(r => r.json()).then(data => {
            if (data.state) receive(data.state);
            if (data.ok === false || data.error) refused({ message: data.error || data.message, code: data.code });
        }).catch(() => {
            if (message.type === 'select' || message.type === 'build') return;     // vai de novo sozinho
            refused({ message: 'Sem conexão agora. Tente de novo em instantes.' });
        }));
    }

    function refused(data) {
        if (data.code === 'gone') { gone = true; showGone(); return; }
        if (data.code === 'login') { gone = true; UI.toast('Sua sessão expirou. Entre de novo para continuar.', 'error', 4000); setTimeout(() => location.reload(), 1800); return; }
        const wasPick = !!sent;
        clearSent();
        build.inflight = ''; build.auto = false;
        if (data.message && !(wasPick && data.code === 'stale')) UI.toast(data.message, 'error', 4500);
        fetchState();
    }

    /* ==================== Estado ==================== */
    function receive(next) {
        if (!next || !next.event) return;
        if (state && next.version != null && state.version != null && next.version < state.version) return;
        const prev = state;
        state = next;
        skew = (next.now || Date.now()) - Date.now();
        D.cards.clear();
        D.remember(next.pool);
        if (next.pack) D.remember(next.pack.cards);
        const now = next.event.status;
        const name = !next.me && now !== 'finished' && now !== 'cancelled' && now !== 'waiting' ? 'watch'
            : now === 'playing' || now === 'finished' || now === 'cancelled' ? 'after' : now;
        if (name !== phase) enter(name, prev);
        ({ waiting: drawWaiting, drafting: drawDrafting, building: drawBuilding, watch: drawWatch, after: drawAfter })[name](prev);
        tick();
    }

    function enter(name, prev) {
        D.hidePreview();
        closeSheet();
        phase = name;
        packKey = ''; selected = null; opening = null; clearSent();
        const full = name === 'drafting' || name === 'building';
        document.body.classList.toggle('draft-full', full);
        root.className = 'd-room is-' + name;
        root.innerHTML = SKELETON[name];
        window.scrollTo(0, 0);
        if (prev && name === 'building') UI.toast('Pacotes abertos! Agora monte o seu deck.', 'ok');
    }

    const me = () => state.me && state.seats.find(seat => seat.position === state.me.position);
    const nick = seat => esc(seat ? seat.nickname : '');
    const seatAt = position => state.seats.find(seat => seat.position === (position + state.seats.length) % state.seats.length);
    // Passar para a esquerda e passar para o lugar seguinte (sentido horario, visto de cima)
    const step = () => state.direction === 'right' ? -1 : 1;

    const TIMES = { 0: 'Sem limite de tempo' };
    const timeText = seconds => TIMES[seconds] || ('Até ' + (seconds >= 120 && seconds % 60 === 0 ? seconds / 60 + ' minutos' : seconds + ' segundos') + ' por escolha');

    /* O pacote fechado: bloco chapado com a arte do tipo, a tarja e o numero */
    function wrapper(event, number, extra) {
        return '<div class="dpack ' + (extra || '') + '"><div class="dpack-top"></div><div class="dpack-body">' +
            (event.art ? '<img src="' + esc(event.art) + '" alt="" onerror="this.remove()">' : '<span class="dpack-mark">' + icon(D.KIND_ICONS[event.kind] || 'cards-three') + '</span>') +
            '<div class="dpack-label"><small>' + esc(event.kind_label || 'Draft') + '</small><b>' + esc(event.label || event.name) + '</b></div></div>' +
            '<div class="dpack-foot">' + (number ? 'Pacote ' + number + ' de ' + event.packs : event.packs + ' pacotes') + '</div></div>';
    }

    /* ==================== Sala de espera ==================== */
    const SKELETON = {};
    SKELETON.waiting = '<main class="page"><div class="page-head"><div data-r="head"></div></div>' +
        '<div class="dw"><div class="dw-table" data-r="table"></div><aside class="stack dw-side"><div data-r="action"></div><div data-r="invite"></div><div data-r="rules"></div></aside></div></main>';

    function part(name) { return $('[data-r="' + name + '"]'); }

    function drawWaiting() {
        const e = state.event, mine = state.me, host = state.seats.find(s => s.is_host);
        const people = state.seats.length, empty = Math.max(0, e.seats - people);
        put(part('head'), '<a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a><h1>' + esc(e.name) + '</h1><p class="d-kind">' + D.kindLine(e) + '</p>');

        let seats = '';
        const offset = mine ? mine.position : 0;
        for (let i = 0; i < e.seats; i++) {
            // Quem esta olhando fica embaixo; os lugares seguem em sentido horario
            const angle = Math.PI / 2 + (i - offset) * 2 * Math.PI / e.seats;
            const x = 50 + 40 * Math.cos(angle), y = 50 + 38 * Math.sin(angle);
            const seat = state.seats.find(s => s.position === i);
            seats += '<div class="dw-seat ' + (seat ? '' : 'is-empty') + (seat && mine && seat.position === mine.position ? ' is-me' : '') + '" style="left:' + x.toFixed(2) + '%;top:' + y.toFixed(2) + '%">' +
                (seat ? UI.avatar(seat, 'lg') + '<b>' + nick(seat) + '</b><small>' + (seat.is_bot ? icon('robot') + ' Bot' : seat.is_host ? icon('crown-simple') + ' Criou' : seat.online ? '<i class="dot dot-on"></i> Aqui' : '<i class="dot"></i> Fora') + '</small>'
                    : '<span class="avatar avatar-lg avatar-empty">' + icon(e.fill_bots ? 'robot' : 'plus') + '</span><b>' + (e.fill_bots ? 'Livre' : 'Livre') + '</b><small>' + (e.fill_bots ? 'ou um bot' : 'chame alguém') + '</small>') + '</div>';
        }
        put(part('table'), '<div class="dw-oval"></div><div class="dw-center">' + wrapper(e, 0) + '</div>' + seats);

        let action;
        if (!mine) {
            action = '<div class="panel stack"><h2>' + (empty ? 'Tem lugar para você' : 'Mesa cheia') + '</h2><p class="muted m0">' + (empty ? 'Sente-se para abrir os pacotes junto com ' + (host ? nick(host) : 'o grupo') + '.' : 'Todos os lugares já foram ocupados.') + '</p>' +
                (empty ? '<button class="btn btn-primary btn-lg btn-block" data-do="join">' + icon('armchair') + ' Sentar à mesa</button>' : '') + '</div>';
        } else if (mine.is_host) {
            const enough = people >= 2 || e.fill_bots;
            action = '<div class="panel stack"><button class="btn btn-primary btn-lg btn-block" data-do="start"' + (enough ? '' : ' disabled') + '>' + icon('play') + ' Começar o draft</button>' +
                (empty ? '<label class="switch"><input type="checkbox" data-bots' + (e.fill_bots ? ' checked' : '') + '><span class="switch-track"></span><span class="switch-text">Completar com bots<small>' +
                    (e.fill_bots ? empty + (empty === 1 ? ' lugar vira bot' : ' lugares viram bots') + ' ao começar' : 'Só quem está sentado joga') + '</small></span></label>' : '') +
                (enough ? '' : '<p class="small muted m0">Precisa de pelo menos duas pessoas, ou ligue os bots.</p>') +
                '<button class="btn btn-quiet btn-sm" data-do="cancel">Cancelar o draft</button></div>';
        } else {
            action = '<div class="panel stack"><div class="row">' + icon('hourglass', 'icon-lg d-brass') + '<div><b>Você está sentado</b><div class="small muted">' + nick(host) + ' começa quando todos chegarem.</div></div></div>' +
                '<button class="btn btn-quiet btn-sm" data-do="leave">Levantar da mesa</button></div>';
        }
        put(part('action'), action);

        put(part('invite'), empty ? '<div class="panel stack"><h3>' + icon('link', 'd-brass') + ' Chamar pelo link</h3><div class="row d-link"><input class="input" readonly value="' + esc(location.origin + location.pathname) + '" aria-label="Link do draft"><button class="btn btn-icon" data-do="copy" aria-label="Copiar link" title="Copiar link">' + icon('copy') + '</button></div></div>' : '');
        put(part('rules'), '<div class="panel"><ul class="d-facts">' +
            '<li>' + icon('cards-three') + e.packs + ' pacotes para cada um</li>' +
            '<li>' + icon('timer') + timeText(e.pick_seconds) + '</li>' +
            '<li>' + icon('trophy') + 'Torneio suíço, melhor de ' + e.best_of + '</li></ul></div>');
    }

    /* ==================== Escolhas ==================== */
    SKELETON.drafting = '<header class="dh"><a class="btn btn-quiet btn-icon" href="/draft/" aria-label="Sair da tela (o draft continua)" title="Sair da tela (o draft continua)">' + icon('arrow-left') + '</a>' +
        '<div class="dh-title" data-r="title"></div><div class="dh-ring" data-r="ring"></div><div class="dh-clock" data-r="clock" hidden></div><div class="dh-gap" data-r="gap" hidden></div>' +
        '<button type="button" class="btn dh-pool" data-do="sheet" data-r="poolbtn"></button></header>' +
        '<div class="d-bar"><i data-r="bar"></i></div>' +
        '<main class="d-main"><section class="d-pack" data-r="pack" aria-label="Pacote"></section><footer class="d-confirm" data-r="confirm"></footer></main>' +
        '<aside class="d-pool" data-r="pool" aria-label="Cartas que você já escolheu"></aside><div class="d-scrim" data-do="sheet-close"></div><div class="sr-only" aria-live="polite" data-r="live"></div>';

    function drawDrafting(prev) {
        const e = state.event, pack = state.pack;
        const number = pack ? pack.number : (state.pack_number || Math.min(e.packs, 1 + Math.floor(state.pool.length / 15)));
        put(part('title'), '<b>' + (pack ? 'Pacote ' + number + ' de ' + e.packs : esc(e.name)) + '</b><small>' + (pack ? 'Escolha ' + pack.pick + ' de ' + pack.total : 'Esperando pacote') + '</small>');
        drawRing();
        drawPool();
        noticeAuto(prev);

        const key = pack ? pack.number + '-' + pack.pick : '';
        if (sent && key !== sent.key) clearSent();
        if (key !== packKey || !part('pack')._drawn) {
            packKey = key;
            part('pack')._drawn = true;
            D.hidePreview();
            selected = pack && pack.selected && pack.cards.some(c => c.token === pack.selected) ? pack.selected : null;
            if (!pack) drawIdle();
            else if (pack.pick === 1 && load('opened', 0) < pack.number) drawClosed(pack);
            else { opening = null; drawCards(pack, false); }
            if (pack) part('live').textContent = 'Pacote ' + pack.number + ', escolha ' + pack.pick + ', ' + pack.cards.length + ' cartas';
        } else if (!pack) drawIdle();
        else if (!opening && pack.selected && !selected && pack.cards.some(c => c.token === pack.selected)) { selected = pack.selected; markSelected(); }
        drawConfirm();
    }

    function noticeAuto(prev) {
        const autos = state.pool.filter(card => card.auto);
        const last = autos.length ? autos[autos.length - 1] : null;
        const id = last ? last.token : '';
        if (seenAuto === null || !prev) { seenAuto = id; return; }
        if (id && id !== seenAuto) UI.toast('O tempo acabou: ' + D.short(last) + ' foi para a sua pilha.', 'info', 4500);
        seenAuto = id;
    }

    /* Quem esta sentado, com os pacotes na fila de cada um. O lugar para onde eu passo fica do lado para onde a seta aponta. */
    function drawRing() {
        const seats = state.seats.slice().sort((a, b) => b.position - a.position);
        const at = seats.findIndex(seat => state.me && seat.position === state.me.position);
        const middle = Math.floor(seats.length / 2);
        const line = at < 0 ? seats : seats.map((_, i) => seats[(i + at - middle + seats.length * 2) % seats.length]);
        const arrow = '<span class="dh-dir" title="Os pacotes passam para a ' + (state.direction === 'right' ? 'direita' : 'esquerda') + '">' + icon(state.direction === 'right' ? 'caret-double-right' : 'caret-double-left') + '</span>';
        put(part('ring'), arrow + line.map(seat => {
            const mine = state.me && seat.position === state.me.position;
            const waiting = seat.queue ? seat.queue + (seat.queue === 1 ? ' pacote na fila' : ' pacotes na fila') : 'esperando pacote';
            return '<span class="dh-seat ' + (mine ? 'is-me ' : '') + (seat.queue ? '' : 'is-idle ') + (!seat.is_bot && !seat.online ? 'is-off' : '') + '" title="' + nick(seat) + ': ' + waiting + '">' +
                UI.avatar(seat, 'sm') + '<i class="num">' + (seat.queue || 0) + '</i><small>' + (mine ? 'Você' : nick(seat)) + '</small></span>';
        }).join('') + arrow);
    }

    function drawIdle() {
        opening = null;
        const from = state.me && seatAt(state.me.position - step());
        const done = state.pool.length && state.pool.length >= (state.picks_total || 1e9);
        const busy = state.seats.filter(seat => seat.queue);
        put(part('pack'), '<div class="d-idle"><div class="d-idle-pack">' + icon('cards-three') + '</div><h2>' +
            (done ? 'Suas escolhas acabaram' : busy.length && from && from.queue ? 'Esperando ' + nick(from) + ' passar o pacote' : 'Esperando o próximo pacote') + '</h2><p class="muted">' +
            (done ? 'Assim que todos terminarem, começa a montagem do deck.' : busy.length ? 'Ainda escolhendo: ' + busy.map(nick).join(', ') + '.' : 'Já vem.') + '</p></div>');
        put(part('confirm'), '');
    }

    /* ---------- Abrir o pacote ---------- */
    let openTimer = 0;
    function drawClosed(pack) {
        opening = pack.number;
        put(part('pack'), '');
        put(part('pack'), '<button type="button" class="d-closed" data-do="open">' + wrapper(state.event, pack.number) + '<span class="btn btn-primary btn-lg">' + icon('sparkle') + ' Abrir o pacote</span></button>');
        put(part('confirm'), '');
        clearTimeout(openTimer);
        // Com o relogio correndo, quem se distraiu nao perde a escolha com o pacote ainda fechado
        if (pack.deadline) openTimer = setTimeout(openPack, 7000);
        // Imagens ja a caminho, para a revelacao nao mostrar carta em branco
        pack.cards.forEach(card => { if (card.image) new Image().src = card.image; });
    }

    function openPack() {
        clearTimeout(openTimer);
        if (!opening || !state.pack || state.pack.number !== opening) return;
        const number = opening;
        save('opened', number);
        const wrap = $('.d-closed');
        if (!wrap || wrap.classList.contains('is-torn')) return;
        const reveal = () => { if (opening !== number || !state.pack) return; opening = null; drawCards(state.pack, !D.calm.matches); drawConfirm(); };
        if (D.calm.matches) { reveal(); return; }
        wrap.classList.add('is-torn');
        setTimeout(reveal, 380);
    }

    let dealTimer = 0;
    function drawCards(pack, dealing) {
        const list = pack.cards.slice().sort(D.byRarity);
        const last = list.length - 1;
        const host = part('pack');
        put(host, '<div class="d-grid ' + (dealing ? 'is-dealing' : 'is-in') + '" role="listbox" aria-label="Cartas do pacote" style="--n:' + list.length + '">' + list.map((card, i) => {
            const rare = card.rarity === 'rare' || card.rarity === 'mythic';
            // A rara ocupa o primeiro lugar e vira por ultimo; as outras viram de tras para a frente
            const wait = rare && i < 3 ? last * 55 + 420 + i * 260 : (last - i) * 55;
            return '<button type="button" class="dc ' + (rare ? 'is-rare' : '') + '" role="option" aria-selected="false" data-card="' + esc(card.token) + '" data-pick="' + esc(card.token) + '" aria-label="' + esc(card.name) + ', ' + (D.RARITY[card.rarity] || '') + '"' +
                (dealing ? ' style="--wait:' + wait + 'ms"' : '') + '>' + D.face(card) + (dealing ? '<span class="dc-back">' + icon('cards-three') + '</span>' : '') +
                (card.back_image ? '<span class="dc-two" title="Tem verso">' + icon('arrows-clockwise') + '</span>' : '') + '</button>';
        }).join('') + '</div>');
        host.scrollTop = 0;
        fit();
        markSelected();
        clearTimeout(dealTimer);
        if (dealing) dealTimer = setTimeout(endDeal, last * 55 + 420 + 520 + 700);
    }
    function endDeal() {
        clearTimeout(dealTimer);
        const grid = $('.d-grid.is-dealing');
        if (!grid) return false;
        grid.classList.remove('is-dealing');
        grid.querySelectorAll('.dc-back').forEach(el => el.remove());
        return true;
    }

    /* A maior carta que cabe sem rolagem; abaixo do tamanho legivel, rola */
    function fit() {
        const grid = $('.d-grid'), host = part('pack');
        if (!grid) return;
        const n = grid.children.length, small = window.innerWidth <= 760;
        const gap = small ? 10 : 14, W = host.clientWidth - (small ? 24 : 40), H = host.clientHeight - (small ? 24 : 32);
        if (small) { const cols = Math.min(wide, n); grid.style.cssText = '--n:' + n + ';--cols:' + cols + ';--cw:' + Math.min(230, Math.floor((W - gap * (cols - 1)) / cols)) + 'px;--gap:' + gap + 'px'; return; }
        const min = 158, fair = 190, max = 270;
        let best = { w: 0, cols: 1 };
        for (let cols = 1; cols <= n; cols++) {
            const rows = Math.ceil(n / cols);
            const w = Math.min(max, (W - gap * (cols - 1)) / cols, ((H - gap * (rows - 1)) / rows) / 1.394);
            if (w > best.w + .5) best = { w: w, cols: cols };
        }
        if (best.w < min) { best.cols = Math.max(1, Math.round((W + gap) / (fair + gap))); best.w = Math.min(max, (W - gap * (best.cols - 1)) / best.cols); }
        grid.style.cssText = '--n:' + n + ';--cols:' + best.cols + ';--cw:' + Math.floor(best.w) + 'px;--gap:' + gap + 'px';
    }

    function markSelected() {
        root.querySelectorAll('[data-pick]').forEach(el => {
            const on = el.dataset.pick === selected;
            el.classList.toggle('is-on', on);
            el.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        const grid = $('.d-grid');
        if (grid) grid.classList.toggle('has-on', !!selected);
    }

    function drawConfirm() {
        const bar = part('confirm');
        if (!state.pack || opening) { put(bar, ''); return; }
        const card = selected && D.cards.get(selected);
        const mobile = '<button type="button" class="btn btn-icon d-cols" data-do="cols" aria-label="Mudar o tamanho das cartas" title="Mudar o tamanho das cartas">' + icon(wide === 2 ? 'magnifying-glass-minus' : 'magnifying-glass-plus') + '</button>';
        put(bar, card
            ? '<button type="button" class="d-chosen" data-do="look" aria-label="Ver ' + esc(card.name) + ' grande">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="">' : '') + '<span><b>' + esc(D.short(card)) + '</b><small>' + (UI.mana(card.mana_cost) || esc(card.type_line)) + '</small></span>' + icon('magnifying-glass-plus') + '</button>' +
              '<button type="button" class="btn btn-primary btn-lg" data-do="pick"' + (sent ? ' disabled' : '') + '>' + icon(sent ? 'circle-notch' : 'check', sent ? 'icon-spin' : '') + (sent ? ' Escolhendo' : ' Escolher') + '</button>'
            : mobile + (state.me && state.me.auto ? '<p class="d-tip"><b>Você ficou longe e o tempo está escolhendo por você.</b> Marque uma carta para voltar.</p>' : '<p class="d-tip"><span class="for-mouse">Clique para marcar, clique duplo para escolher. Passe o mouse para ver grande.</span><span class="for-touch">Toque na carta que você quer levar.</span></p>'));
    }

    function select(token) {
        if (sent || !state.pack || selected === token) return;
        selected = token;
        markSelected();
        drawConfirm();
        send({ type: 'select', token: token, pack: state.pack.number, pick: state.pack.pick });
    }

    function pick(token) {
        const pack = state.pack;
        if (!pack || sent || !token || !pack.cards.some(card => card.token === token)) return;
        selected = token;
        markSelected();
        sent = { key: pack.number + '-' + pack.pick, token: token, timer: setTimeout(() => { clearSent(); fetchState(); drawConfirm(); }, 6000) };
        const grid = $('.d-grid');
        if (grid) grid.classList.add('is-gone');
        D.hidePreview();
        drawConfirm();
        send({ type: 'pick', token: token, pack: pack.number, pick: pack.pick });
    }
    function clearSent() {
        if (!sent) return;
        clearTimeout(sent.timer);
        sent = null;
        const grid = $('.d-grid.is-gone');
        if (grid) grid.classList.remove('is-gone');
    }

    /* ---------- Pilha ja escolhida ---------- */
    function row(card, extra) {
        return '<div class="d-row ' + (card.auto ? 'is-auto' : '') + '" data-card="' + esc(card.token) + '" data-look="' + esc(card.token) + '" tabindex="0" role="button" aria-label="' + esc(card.name) + '">' +
            '<span class="d-row-art">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="" loading="lazy">' : '') + '</span>' +
            '<span class="d-row-name">' + esc(D.short(card)) + '</span>' + (card.auto ? '<span class="d-row-auto" title="Escolhida pelo tempo">' + icon('timer') + '</span>' : '') +
            '<span class="d-row-cost">' + UI.mana(String(card.mana_cost || '').split('//')[0]) + '</span>' + (extra || '') + '</div>';
    }
    function drawPool() {
        const pool = state.pool, c = D.counts(pool);
        put(part('poolbtn'), icon('stack') + ' <span class="num">' + pool.length + '</span>');
        part('poolbtn').setAttribute('aria-label', 'Ver as ' + pool.length + ' cartas que você já escolheu');
        const groups = poolBy === 'order' ? [{ key: 'o', name: 'Da última para a primeira', cards: pool.slice().reverse() }] : D.group(pool, poolBy).filter(g => g.cards.length);
        const scroll = part('pool').querySelector('.d-pool-list'), top = scroll ? scroll.scrollTop : 0;
        const changed = put(part('pool'), '<div class="d-pool-head"><div class="d-pool-kind">' + D.kindLine(state.event) + '</div><div class="row row-between"><h2>Sua pilha <span class="num dim">' + pool.length + '</span></h2>' +
            '<button type="button" class="btn btn-quiet btn-icon btn-sm d-sheet-x" data-do="sheet-close" aria-label="Fechar">' + icon('x') + '</button></div>' +
            D.curve(pool) + '<p class="d-split"><span><b class="num">' + c.creatures + '</b> criaturas</span><span><b class="num">' + c.spells + '</b> mágicas</span><span><b class="num">' + c.lands + '</b> terrenos</span></p>' +
            '<div class="d-seg" role="group" aria-label="Agrupar por">' + [['cost', 'Custo'], ['color', 'Cor'], ['order', 'Ordem']].map(o => '<button type="button" data-poolby="' + o[0] + '" aria-pressed="' + (poolBy === o[0]) + '">' + o[1] + '</button>').join('') + '</div></div>' +
            '<div class="d-pool-list">' + (pool.length ? groups.map(g => '<h3>' + esc(g.name) + ' <span class="num">' + g.cards.length + '</span></h3>' + g.cards.map(card => row(card)).join('')).join('')
                : '<p class="d-pool-empty">As cartas que você escolher aparecem aqui.</p>') + '</div>');
        if (changed && top) part('pool').querySelector('.d-pool-list').scrollTop = top;
    }
    function closeSheet() { root.classList.remove('is-sheet'); }

    /* ---------- Relogio ---------- */
    function tick() {
        if (!state) return;
        const clock = $('[data-r="clock"]'), bar = $('[data-r="bar"]');
        if (!clock) return;
        const deadline = phase === 'building' ? state.build_deadline : state.pack && state.pack.deadline;
        const gap = $('[data-r="gap"]');
        if (gap) gap.hidden = !!deadline;
        if (!deadline) { clock.hidden = true; if (bar) bar.style.transform = 'scaleX(0)'; return; }
        const left = Math.max(0, deadline - (Date.now() + skew)), seconds = Math.ceil(left / 1000);
        clock.hidden = false;
        const text = seconds >= 60 ? Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0') : String(seconds);
        put(clock, icon('timer') + '<b class="num">' + text + '</b>');
        clock.classList.toggle('is-low', seconds <= 10);
        if (bar && phase === 'drafting' && state.pack.seconds) bar.style.transform = 'scaleX(' + Math.min(1, left / 1000 / state.pack.seconds).toFixed(4) + ')';
        if (seconds === 0 && Date.now() - (tick.asked || 0) > 3000) { tick.asked = Date.now(); if (tick.zero) fetchState(); tick.zero = true; }
        if (seconds > 0) tick.zero = false;
    }
    setInterval(tick, 250);

    /* ==================== Montar o deck ==================== */
    const build = { main: [], basics: zero(), dirty: false, timer: 0, inflight: '', undo: [], loaded: false, tab: 'main' };
    function zero() { return { W: 0, U: 0, B: 0, R: 0, G: 0 }; }
    const snap = () => JSON.stringify({ main: build.main.slice().sort(), basics: build.basics });
    const snapOf = value => JSON.stringify({ main: (value.main || []).slice().sort(), basics: Object.assign(zero(), value.basics) });
    const basicsTotal = () => D.COLORS.reduce((sum, c) => sum + build.basics[c], 0);
    const mainCards = () => { const on = new Set(build.main); return state.pool.filter(card => on.has(card.token)); };
    const MIN = 40;

    SKELETON.building = '<header class="dh"><a class="btn btn-quiet btn-icon" href="/draft/" aria-label="Sair da tela (o deck fica guardado)" title="Sair da tela (o deck fica guardado)">' + icon('arrow-left') + '</a>' +
        '<div class="dh-title" data-r="title"></div><div class="dh-tools" data-r="tools"></div><div class="dh-clock" data-r="clock" hidden></div></header>' +
        '<div class="db-tabs" role="tablist" data-r="tabs"></div>' +
        '<main class="db-main"><section class="db-zone" data-zone="main" data-r="main" aria-label="No deck"></section><section class="db-zone" data-zone="side" data-r="side" aria-label="Fora do deck"></section></main>' +
        '<aside class="db-side" data-r="panel"></aside><footer class="db-ready" data-r="ready"></footer>';

    function drawBuilding(prev) {
        const server = state.build;
        if (!build.loaded) {
            build.loaded = true;
            build.undo = load('undo', []);
            const draft = load('build', null);     // rascunho que nao chegou ao servidor
            if (draft) { build.main = draft.main; build.basics = Object.assign(zero(), draft.basics); build.dirty = true; clean(); pushBuild(true); }
            else if (server) adopt(server);
            // Primeira vez: nada escolhido ainda, tudo na parte de baixo
            if (window.innerWidth <= 760 && !build.main.length) build.tab = 'side';
        } else if (server) {
            if (snapOf(server) === snap()) saved();
            else if (!build.dirty) { adopt(server); if (build.auto && server.auto) { build.auto = false; UI.toast('Deck montado. Se não gostar, é só desfazer.', 'ok'); } }
        }
        paintBuild(prev);
    }
    function adopt(server) { build.main = (server.main || []).slice(); build.basics = Object.assign(zero(), server.basics); clean(); }
    function clean() { const pool = new Set(state.pool.map(card => card.token)); build.main = build.main.filter((token, i, all) => pool.has(token) && all.indexOf(token) === i); }
    function saved() { build.dirty = false; build.inflight = ''; save('build', null); }

    function change(edit, keep) {
        if (me() && me().deck_ready) return;
        if (!keep) { build.undo.push({ main: build.main.slice(), basics: { ...build.basics } }); if (build.undo.length > 40) build.undo.shift(); save('undo', build.undo); }
        edit();
        build.dirty = true;
        save('build', { main: build.main, basics: build.basics });
        paintBuild();
        clearTimeout(build.timer);
        build.timer = setTimeout(pushBuild, 450);
    }
    function pushBuild(force) {
        clearTimeout(build.timer);
        if (!build.dirty || !state || state.event.status !== 'building') return;
        const now = snap();
        if (build.inflight === now && force !== true) return;
        build.inflight = now;
        send({ type: 'build', main: build.main, basics: build.basics });
        // Sem confirmacao, manda de novo
        build.timer = setTimeout(() => { build.inflight = ''; pushBuild(true); }, 5000);
    }

    function stack(cards, where) {
        const locked = me() && me().deck_ready;
        return D.group(cards, buildBy).map(g => '<div class="db-col ' + (g.cards.length ? '' : 'is-empty') + '"><h3>' + esc(g.name) + ' <span class="num">' + (g.cards.length || '') + '</span></h3><div class="db-pile">' +
            g.cards.map(card => '<div class="db-card dc" tabindex="0" role="button" ' + (locked ? '' : 'draggable="true" ') + 'data-card="' + esc(card.token) + '" data-move="' + esc(card.token) + '" aria-label="' + esc(card.name) + (where === 'main' ? ', tirar do deck' : ', pôr no deck') + '">' + D.face(card) + '</div>').join('') + '</div></div>').join('');
    }
    function rows(cards, where) {
        return D.group(cards, buildBy).filter(g => g.cards.length).map(g => '<h3>' + esc(g.name) + ' <span class="num">' + g.cards.length + '</span></h3>' + g.cards.map(card =>
            row(card, '<button type="button" class="btn btn-icon btn-sm" data-move="' + esc(card.token) + '" aria-label="' + (where === 'main' ? 'Tirar do deck' : 'Pôr no deck') + '">' + icon(where === 'main' ? 'minus' : 'plus') + '</button>')).join('')).join('');
    }

    function paintBuild() {
        if (phase !== 'building') return;
        const small = window.innerWidth <= 760;
        const server = state.build, main = mainCards(), on = new Set(build.main), side = state.pool.filter(card => !on.has(card.token));
        const lands = basicsTotal(), total = main.length + lands, missing = MIN - total, mine = me(), ready = !!(mine && mine.deck_ready);
        root.classList.toggle('is-ready', ready);
        root.dataset.tab = build.tab;

        put(part('title'), '<b>Monte o seu deck</b><small>' + (build.dirty ? 'Guardando' : 'Guardado') + '</small>');
        put(part('tools'), '<div class="d-seg" role="group" aria-label="Agrupar por">' + Object.keys(D.GROUPS).map(key => '<button type="button" data-buildby="' + key + '" aria-pressed="' + (buildBy === key) + '">' + D.GROUPS[key].label + '</button>').join('') + '</div>' +
            '<button type="button" class="btn btn-sm" data-do="undo" title="Desfazer a última mudança"' + (build.undo.length && !ready ? '' : ' disabled') + '>' + icon('arrow-counter-clockwise') + '<span class="wide"> Desfazer</span></button>' +
            '<button type="button" class="btn btn-sm" data-do="auto"' + (ready ? ' disabled' : '') + '>' + icon('magic-wand') + ' Montar para mim</button>');
        put(part('tabs'), [['main', 'Deck', total], ['side', 'Fora', side.length], ['info', 'Terrenos e curva', null]].map(t => '<button type="button" role="tab" data-tab="' + t[0] + '" aria-selected="' + (build.tab === t[0]) + '">' + t[1] + (t[2] == null ? '' : ' <span class="num">' + t[2] + '</span>') + '</button>').join(''));

        const zone = (name, title, list, empty) => {
            const host = part(name), body = host.querySelector('.db-body'), at = body ? [body.scrollLeft, body.scrollTop] : null;
            const changed = put(host, '<div class="db-zone-head"><h2>' + title + '</h2>' + (name === 'main' && lands ? '<span class="db-lands">' + D.COLORS.filter(c => build.basics[c]).map(c => '<span><b class="num">' + build.basics[c] + '</b>' + UI.mana('{' + c + '}') + '</span>').join('') + '</span>' : '') + '</div>' +
                '<div class="db-body ' + (small ? 'is-rows' : '') + '">' + (list.length ? (small ? rows(list, name) : stack(list, name)) : '<p class="db-empty">' + empty + '</p>') + '</div>');
            if (changed && at) { const b = host.querySelector('.db-body'); b.scrollLeft = at[0]; b.scrollTop = at[1]; }
        };
        zone('main', 'No deck <span class="num">' + total + '/' + MIN + '</span>', main, small ? 'Nada aqui ainda. Em "Fora", toque no + das cartas que você quer jogar.' : 'Clique nas cartas de baixo ou arraste para cá. Se preferir, use "Montar para mim".');
        zone('side', 'Fora do deck <span class="num">' + side.length + '</span>', side, 'Todas as cartas estão no deck.');

        const c = D.counts(main), sugg = D.suggestBasics(main, MIN), need = Math.max(0, MIN - main.length);
        const same = D.COLORS.every(color => sugg[color] === build.basics[color]);
        const suggestion = D.COLORS.filter(color => sugg[color]).map(color => sugg[color] + ' ' + UI.mana('{' + color + '}')).join(' ');
        put(part('panel'), '<div class="db-count ' + (missing > 0 ? '' : 'is-ok') + '"><b class="num">' + total + '</b><span>de 40 cartas<small>' + (missing > 0 ? (missing === 1 ? 'Falta 1' : 'Faltam ' + missing) : total > MIN ? 'Dá para jogar. Com 40, as boas aparecem mais.' : 'No ponto') + '</small></span></div>' +
            '<div class="db-block">' + D.curve(main) + '<p class="d-split"><span><b class="num">' + c.creatures + '</b> criaturas</span><span><b class="num">' + c.spells + '</b> mágicas</span><span><b class="num">' + (c.lands + lands) + '</b> terrenos</span></p></div>' +
            '<div class="db-block"><h3>Terrenos básicos</h3><div class="db-basics">' + D.COLORS.map(color => '<div class="db-basic"><span>' + UI.mana('{' + color + '}', 'mana-lg') + D.BASICS[color] + '</span><button type="button" class="btn btn-icon btn-sm" data-basic="' + color + '" data-by="-1" aria-label="Menos ' + D.BASICS[color] + '"' + (build.basics[color] && !ready ? '' : ' disabled') + '>' + icon('minus') + '</button><b class="num">' + build.basics[color] + '</b><button type="button" class="btn btn-icon btn-sm" data-basic="' + color + '" data-by="1" aria-label="Mais ' + D.BASICS[color] + '"' + (ready ? ' disabled' : '') + '>' + icon('plus') + '</button></div>').join('') + '</div>' +
            (suggestion && !ready && !(total === MIN && server && server.auto && !build.dirty) ? (same ? '<p class="small muted m0">Do jeito que as suas cores pedem.</p>' : '<button type="button" class="btn btn-sm btn-block" data-do="basics">Completar com ' + suggestion + '</button>' + (need > 19 ? '<p class="small muted m0">São muitos terrenos: o comum é 17. Ponha mais mágicas.</p>' : need < 15 && need > 0 ? '<p class="small muted m0">São poucos terrenos: o comum é 17. Tire algumas mágicas.</p>' : '')) : '') + '</div>' +
            '<div class="db-block"><h3>Na mesa</h3><div class="db-people">' + state.seats.map(seat => '<div>' + UI.avatar(seat, 'xs') + '<span>' + (seat === mine ? 'Você' : nick(seat)) + '</span>' + (seat.deck_ready ? '<em class="is-done">' + icon('check-circle') + ' Pronto</em>' : '<em>Montando</em>') + '</div>').join('') + '</div></div>');

        const slow = state.seats.filter(seat => !seat.deck_ready);
        put(part('ready'), ready
            ? '<div class="db-wait">' + icon('check-circle') + '<span><b>Seu deck está pronto.</b><small>' + (slow.length ? 'Falta: ' + slow.map(nick).join(', ') + '.' : esc(state.event.note || 'Preparando o torneio.')) + '</small></span></div><button type="button" class="btn" data-do="unready">' + icon('pencil-simple') + ' Voltar a mexer</button>'
            : '<button type="button" class="btn btn-primary btn-lg btn-block" data-do="ready"' + (missing > 0 ? ' disabled' : '') + '>' + icon('check') + (missing > 0 ? ' Faltam ' + missing + ' cartas' : ' Pronto para jogar') + '</button>');
    }

    function move(token, to) {
        const inMain = build.main.indexOf(token) !== -1;
        const target = to || (inMain ? 'side' : 'main');
        if ((target === 'main') === inMain) return;
        D.hidePreview();
        change(() => { if (inMain) build.main = build.main.filter(t => t !== token); else build.main.push(token); });
    }

    let dragging = null;
    root.addEventListener('dragstart', event => {
        const el = event.target.closest('.db-card');
        if (!el) return;
        dragging = el.dataset.move;
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain', dragging);
        el.classList.add('is-dragged');
        root.classList.add('is-dragging');
    });
    root.addEventListener('dragover', event => {
        const zone = dragging && event.target.closest('.db-zone');
        root.querySelectorAll('.db-zone').forEach(z => z.classList.toggle('is-over', z === zone));
        if (zone) { event.preventDefault(); event.dataTransfer.dropEffect = 'move'; }
    });
    root.addEventListener('drop', event => {
        const zone = dragging && event.target.closest('.db-zone');
        if (!zone) return;
        event.preventDefault();
        const token = dragging;
        endDrag();
        move(token, zone.dataset.zone);
    });
    function endDrag() { dragging = null; root.classList.remove('is-dragging'); root.querySelectorAll('.is-over, .is-dragged').forEach(el => el.classList.remove('is-over', 'is-dragged')); }
    root.addEventListener('dragend', endDrag);

    /* ==================== Quem so olha, e depois do draft ==================== */
    SKELETON.watch = SKELETON.after = '<main class="page page-narrow" data-r="body"></main>';

    function seatList(detail) {
        return '<div class="panel panel-flush"><div class="list">' + state.seats.map(seat => '<div class="list-item">' + UI.avatar(seat, 'sm') + '<b class="grow">' + nick(seat) + '</b><span class="small muted">' + detail(seat) + '</span></div>').join('') + '</div></div>';
    }
    function drawWatch() {
        const building = state.event.status === 'building';
        put(part('body'), '<a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a><h1>' + esc(state.event.name) + '</h1><p class="d-kind">' + D.kindLine(state.event) + '</p>' +
            '<div class="notice">' + icon('eye') + '<span>Este draft já começou. Você acompanha o andamento; as cartas de cada um aparecem quando o torneio acabar.</span></div><br>' +
            seatList(seat => building ? (seat.deck_ready ? 'Deck pronto' : 'Montando o deck') : seat.picks + ' cartas escolhidas'));
    }

    let leaving = 0;
    function drawAfter(prev) {
        const e = state.event, status = e.status;
        const back = '<a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a>';
        if (status === 'cancelled') {
            put(part('body'), back + '<div class="empty panel">' + icon('x-circle') + '<h3>Este draft foi cancelado</h3>' + (e.note ? '<p>' + esc(e.note) + '</p>' : '') + '<a class="btn btn-primary" href="/draft/">Abrir outro draft</a></div>');
            return;
        }
        const over = status === 'finished';
        put(part('body'), back + '<h1>' + esc(e.name) + '</h1><p class="d-kind">' + D.kindLine(e) + '</p><div class="panel d-after">' + icon('trophy') + '<h2>' + (over ? 'Torneio encerrado' : 'Decks prontos. Hora de jogar!') + '</h2><p class="muted">' +
            (over ? 'As escolhas e os decks de todos já estão abertos.' : 'A cada rodada você enfrenta alguém com pontuação parecida com a sua. Ninguém é eliminado.') + '</p><div class="row row-wrap d-after-go">' +
            (e.tournament_url ? '<a class="btn btn-lg ' + (over ? '' : 'btn-primary') + '" href="' + esc(e.tournament_url) + '">' + icon('sword') + (over ? ' Classificação' : ' Ir para o torneio') + '</a>' : over ? '' : '<span class="muted">' + icon('circle-notch', 'icon-spin') + ' Preparando a primeira rodada</span>') +
            (over ? '<a class="btn btn-lg btn-primary" href="/draft/' + ID + '/historico/">' + icon('scroll') + ' Ver as escolhas e os decks</a>' : '') + '</div></div>');
        // Quem estava montando vai direto; quem abriu a pagina depois escolhe
        if (!over && e.tournament_url && prev && prev.event.status === 'building') leaving = 1;
        if (leaving === 1 && e.tournament_url && !over) { leaving = 2; UI.toast('Todos prontos. Indo para o torneio.', 'ok'); setTimeout(() => { location.href = e.tournament_url; }, 1800); }
    }

    function showGone() {
        document.body.classList.remove('draft-full');
        root.className = 'd-room';
        root.innerHTML = '<main class="page page-narrow"><div class="empty panel">' + icon('x-circle') + '<h3>Este draft não existe mais</h3><a class="btn btn-primary" href="/draft/">Ver os drafts</a></div></main>';
        paintNet();
    }

    /* ==================== Toques e cliques ==================== */
    const once = {};
    function guard(name, run) { if (once[name] && Date.now() - once[name] < 1200) return; once[name] = Date.now(); run(); }

    const ACTIONS = {
        join: () => guard('join', () => send({ type: 'join' })),
        leave: () => guard('leave', () => send({ type: 'leave' })),
        start: () => guard('start', () => send({ type: 'start' })),
        cancel: () => UI.confirm({ title: 'Cancelar o draft', text: 'A mesa se desfaz para todos.', ok: 'Cancelar o draft', cancel: 'Voltar', danger: true }).then(yes => { if (yes) send({ type: 'cancel' }); }),
        copy: () => {
            const url = location.origin + location.pathname, field = $('.d-link input');
            const ok = () => UI.toast('Link copiado.', 'ok');
            const old = () => { field.select(); try { document.execCommand('copy'); ok(); } catch (e) { UI.toast('Selecione o link e copie.', 'info'); } };
            if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(url).then(ok, old); else old();
        },
        open: openPack,
        pick: () => pick(selected),
        look: () => look(selected),
        cols: () => { wide = wide === 2 ? 3 : 2; save('packCols', wide); fit(); drawConfirm(); },
        sheet: () => root.classList.toggle('is-sheet'),
        'sheet-close': closeSheet,
        undo: () => { const last = build.undo.pop(); if (!last) return; save('undo', build.undo); change(() => { build.main = last.main; build.basics = Object.assign(zero(), last.basics); clean(); }, true); },
        basics: () => change(() => { build.basics = D.suggestBasics(mainCards(), MIN); }),
        auto: () => guard('auto', () => {
            build.undo.push({ main: build.main.slice(), basics: { ...build.basics } });
            save('undo', build.undo);
            // O deck que vem do servidor passa a valer: nada pendente daqui pode sobrescrever
            clearTimeout(build.timer);
            build.dirty = false; build.inflight = ''; save('build', null);
            build.auto = true;
            send({ type: 'auto_build' });
        }),
        ready: () => guard('ready', () => { if (build.dirty) { build.inflight = ''; pushBuild(true); } send({ type: 'ready', ready: true }); }),
        unready: () => guard('unready', () => send({ type: 'ready', ready: false })),
    };

    function look(token) {
        const card = D.cards.get(token);
        if (!card) return;
        const actions = [];
        if (phase === 'drafting' && state.pack && state.pack.cards.some(c => c.token === token)) actions.push({ label: 'Escolher', icon: 'check', primary: true, run: () => pick(token) });
        if (phase === 'building' && !(me() && me().deck_ready)) { const inMain = build.main.indexOf(token) !== -1; actions.push({ label: inMain ? 'Tirar do deck' : 'Pôr no deck', icon: inMain ? 'minus' : 'plus', primary: true, run: () => move(token) }); }
        D.zoom(card, actions);
    }

    root.addEventListener('click', event => {
        const el = event.target.closest('[data-do],[data-pick],[data-move],[data-look],[data-poolby],[data-buildby],[data-tab],[data-basic]');
        if (endDeal()) return;                       // clicar durante a revelacao so apressa a revelacao
        if (!el || el.disabled) return;
        const d = el.dataset;
        if (d.do) ACTIONS[d.do]();
        else if (d.pick) { if (D.touch.matches && selected === d.pick) look(d.pick); else select(d.pick); }
        else if (d.move) move(d.move);
        else if (d.poolby) { poolBy = d.poolby; save('poolBy', poolBy); drawPool(); }
        else if (d.buildby) { buildBy = d.buildby; save('buildBy', buildBy); paintBuild(); }
        else if (d.tab) { build.tab = d.tab; paintBuild(); }
        else if (d.basic) change(() => { build.basics[d.basic] = Math.max(0, Math.min(40, build.basics[d.basic] + Number(d.by))); });
        else if (d.look) look(d.look);
    });
    root.addEventListener('dblclick', event => {
        const el = event.target.closest('[data-pick]');
        if (!el || D.touch.matches || $('.d-grid.is-dealing')) return;
        // As duas metades do clique duplo precisam ter caido na mesma carta
        if (el.dataset.pick === selected) pick(el.dataset.pick);
    });
    root.addEventListener('change', event => { if (event.target.matches('[data-bots]')) send({ type: 'fill_bots', value: event.target.checked }); });
    root.addEventListener('focusin', event => { if (event.target.matches('.d-link input')) event.target.select(); });
    document.addEventListener('keydown', event => {
        if (document.querySelector('.modal.is-open')) return;
        const el = event.target;
        if (event.key === 'Escape') { closeSheet(); endDeal(); return; }
        if (event.key !== 'Enter' && event.key !== ' ') return;
        if (el.dataset && (el.dataset.move || el.dataset.look) && el.tagName === 'DIV') { event.preventDefault(); if (el.dataset.move) move(el.dataset.move); else look(el.dataset.look); return; }
        if (phase !== 'drafting' || event.key !== 'Enter') return;
        if (endDeal()) { event.preventDefault(); return; }
        if (opening && !(el.dataset && el.dataset.do)) { event.preventDefault(); openPack(); }
        else if (selected && el.dataset && el.dataset.pick === selected) { event.preventDefault(); pick(selected); }
        else if (selected && el === document.body) { event.preventDefault(); pick(selected); }
    });

    let resizeTimer = 0;
    window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { if (phase === 'drafting') fit(); else if (phase === 'building') paintBuild(); }, 80); });
    window.addEventListener('pagehide', () => {
        if (!build.dirty || !state || state.event.status !== 'building') return;
        if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'build', main: build.main, basics: build.basics }));
    });

    if (boot.state) receive(boot.state);
    connect();
    fetchState();
})();
