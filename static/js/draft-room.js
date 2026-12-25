/* DRAFT-TELA: a sala do draft, do convite ao deck pronto. Tudo e desenhado a partir do estado que o
   servidor manda (draft.service.state_for); aqui so vive o que e da tela: selecao, ordem e rascunho do deck. */
(function () {
    'use strict';

    const D = window.Draft, esc = D.esc, icon = D.icon, put = D.put;
    const root = document.getElementById('draft');
    const boot = JSON.parse(document.getElementById('draft-boot').textContent);
    const ID = boot.id;
    // Por jogador: dois perfis no mesmo navegador nao podem herdar o rascunho um do outro
    const KEY = 'draft:' + ID + ':' + (boot.player || '') + ':';
    const $ = selector => root.querySelector(selector);

    let state = null, phase = '', skew = 0;
    let selected = null;          // token da carta marcada no pacote
    let packKey = '';             // pacote na tela ("numero-escolha")
    let wanted = null;            // escolha confirmada pela pessoa: se a rede cair no envio, vai de novo na volta
    let sent = null;              // escolha enviada e ainda nao confirmada
    let opening = null;           // pacote fechado esperando ser aberto (numero)
    let poolBy = load('poolBy', 'cost'), buildBy = load('buildBy', 'cost');
    let wide = load('packCols', 2);
    let tips = null;              // dica pedida para o pacote da tela: { key, cards: { token: motivo } }
    let tipsOn = pref('dica', false), cardSize = pref('tamanho', 0);
    let titleTimer = 0;
    let seenAuto = null;          // ultima escolha automatica ja avisada

    function load(key, fallback) { try { const v = JSON.parse(localStorage.getItem(KEY + key)); return v == null ? fallback : v; } catch (e) { return fallback; } }
    function save(key, value) { try { value == null ? localStorage.removeItem(KEY + key) : localStorage.setItem(KEY + key, JSON.stringify(value)); } catch (e) { /* sem espaco */ } }

    // Gosto da pessoa, que vale para todos os drafts
    function pref(key, fallback) { try { const v = JSON.parse(localStorage.getItem('draft:gosto:' + key)); return v == null ? fallback : v; } catch (e) { return fallback; } }
    function setPref(key, value) { try { localStorage.setItem('draft:gosto:' + key, JSON.stringify(value)); } catch (e) { /* sem espaco */ } }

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
            else if (data.type === 'answer') answered(data.action, data.data);
            else if (data.type === 'nudge') nudged(data.from);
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
            if (wanted) { wanted.again = true; clearSent(); }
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
        return fetch('/draft/api/' + ID + '/state/' + (online ? '' : '?vivo=1'), { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(r => {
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
            if (data.ok !== false && data.data) answered(message.type, data.data);
            if (data.ok === false || data.error) refused({ message: data.error || data.message, code: data.code });
        }).catch(() => {
            if (message.type === 'select' || message.type === 'build') return;     // vai de novo sozinho
            refused({ message: message.type === 'pick' ? 'Sem conexão. Sua escolha vai sozinha quando ela voltar.' : 'Sem conexão agora. Tente de novo em instantes.' });
        }));
    }

    function refused(data) {
        if (data.code === 'gone') { gone = true; showGone(); return; }
        if (data.code === 'login') { gone = true; UI.toast('Sua sessão expirou. Entre de novo para continuar.', 'error', 4000); setTimeout(() => location.reload(), 1800); return; }
        const wasPick = !!sent;
        if (data.code) wanted = null;      // o servidor respondeu que nao; sem codigo foi so a rede
        if (data.action === 'hint' || data.action === 'advice') { if (data.code !== 'phase') UI.toast(data.message, 'error', 4000); return; }
        if (data.code === 'wait' || data.code === 'away') { UI.toast(data.message, 'info', 4000); return; }
        clearSent();
        build.inflight = ''; build.auto = false;
        if (data.message && !(wasPick && data.code === 'stale')) UI.toast(data.message, 'error', 4500);
        fetchState();
    }

    /* Resposta so para esta tela: dica do pacote, comparacao de cores, mesa nova */
    function answered(action, data) {
        if (action === 'hint' && state && state.pack && data.pack === state.pack.number && data.pick === state.pack.pick) {
            tips = { key: packKey, cards: {} };
            data.cards.forEach((item, i) => { tips.cards[item.token] = { why: item.why, rank: i + 1 }; });
            markTips();
            drawConfirm();
        } else if (action === 'advice') showAdvice(data.pairs || []);
        else if (action === 'again') location.href = '/draft/' + data.id + '/';
        else if (action === 'nudge') UI.toast('Chamamos ' + data.nickname + '.', 'ok');
    }

    /* Alguem da mesa esta esperando por mim */
    function nudged(from) {
        UI.toast(from + ' está esperando por você.', 'info', 6000);
        if (navigator.vibrate) navigator.vibrate([120, 80, 120]);
        const own = document.title;
        let on = false, left = 12;
        clearInterval(titleTimer);
        titleTimer = setInterval(() => {
            on = !on; left--;
            document.title = on && left > 0 ? 'Sua vez no draft' : own;
            if (left <= 0) clearInterval(titleTimer);
        }, 900);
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
        const live = now === 'drafting' || now === 'building';
        const name = live && next.me && next.me.left ? 'left' : !next.me && now !== 'finished' && now !== 'cancelled' && now !== 'waiting' ? 'watch'
            : now === 'playing' || now === 'finished' || now === 'cancelled' ? 'after' : now;
        if (name !== phase) enter(name, prev);
        ({ waiting: drawWaiting, drafting: drawDrafting, building: drawBuilding, watch: drawWatch, left: drawLeft, after: drawAfter })[name](prev);
        if (prev) news(prev);
        drawPaused();
        tick();
        if (wanted && wanted.again && phase === 'drafting') pick(wanted.token);      // a rede caiu no envio
    }

    /* O que mudou na mesa e ninguem veria: quem comanda, quem saiu, quem voltou */
    function news(prev) {
        const host = state.seats.find(seat => seat.is_host), before = prev.seats.find(seat => seat.is_host);
        if (host && before && host.player_id !== before.player_id && phase !== 'after')
            UI.toast(state.me && state.me.is_host ? 'Agora você é o anfitrião da mesa.' : host.nickname + ' agora é o anfitrião da mesa.', 'info', 4500);
        if (phase !== 'drafting' && phase !== 'building') return;
        state.seats.forEach(seat => {
            const old = prev.seats.find(s => s.player_id === seat.player_id);
            if (!old || seat.is_bot || (state.me && seat.position === state.me.position)) return;
            if (seat.left && !old.left) UI.toast(seat.nickname + ' saiu do draft.', 'info', 4500);
            else if (old.left && !seat.left) UI.toast(seat.nickname + ' voltou ao draft.', 'ok', 3500);
        });
    }

    function drawPaused() {
        let box = root.querySelector('.d-paused');
        const by = (phase === 'drafting' || phase === 'building') && state.event.paused_by;
        root.classList.toggle('is-paused', !!by);
        if (!by) { if (box) box.remove(); return; }
        if (!box) { box = document.createElement('div'); box.className = 'd-paused'; root.appendChild(box); }
        put(box, '<div class="panel stack">' + icon('pause') + '<h2>Draft em pausa</h2><p class="muted m0">' + esc(by) + ' pausou. Nenhum tempo está correndo.</p><button type="button" class="btn btn-primary btn-lg" data-do="unpause">' + icon('play') + ' Continuar</button></div>');
    }

    function enter(name, prev) {
        D.hidePreview();
        D.closeZoom();
        D.closeDialog();
        closeSheet();
        phase = name;
        packKey = ''; selected = null; opening = null; clearSent();
        const full = name === 'drafting' || name === 'building';
        document.body.classList.toggle('draft-full', full);
        root.className = 'd-room is-' + name;
        root.innerHTML = SKELETON[name];
        window.scrollTo(0, 0);
            }

    const me = () => state.me && state.seats.find(seat => seat.position === state.me.position);
    const nick = seat => esc(seat ? seat.nickname : '');
    const seatAt = position => state.seats.find(seat => seat.position === (position + state.seats.length) % state.seats.length);
    // Passar para a esquerda e passar para o lugar seguinte (sentido horario, visto de cima)
    const step = () => state.direction === 'right' ? -1 : 1;

    const LEVELS = { noob: 'iniciante', medio: 'médio', bom: 'bom', hard: 'difícil' };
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
                (seat ? UI.avatar(seat, 'lg') + '<b>' + nick(seat) + '</b><small>' + (seat.is_bot ? icon('robot') + ' Bot' : seat.is_host ? icon('crown-simple') + ' Anfitrião' : seat.online ? '<i class="dot dot-on"></i> Aqui' : '<i class="dot"></i> Fora') + '</small>'
                    : '<span class="avatar avatar-lg avatar-empty">' + icon(e.fill_bots ? 'robot' : 'plus') + '</span><b>' + 'Livre' + '</b><small>' + (e.fill_bots ? 'ou um bot' : 'chame alguém') + '</small>') + '</div>';
        }
        put(part('table'), '<div class="dw-oval"></div><div class="dw-center">' + wrapper(e, 0) + '</div>' + seats);

        let action;
        if (!mine) {
            action = '<div class="panel stack"><h2>' + (empty ? 'Tem lugar para você' : 'Mesa cheia') + '</h2><p class="muted m0">' + (empty ? 'Sente-se para abrir os pacotes junto com ' + (host ? nick(host) : 'o grupo') + '.' : 'Todos os lugares já foram ocupados.') + '</p>' +
                (empty ? '<button class="btn btn-primary btn-lg btn-block" data-do="join">' + icon('armchair') + ' Sentar à mesa</button>' : '') + '</div>';
        } else if (mine.is_host) {
            const enough = people >= 2 || e.fill_bots;
            action = '<div class="panel stack"><button class="btn btn-primary btn-lg btn-block" data-do="start"' + (enough ? '' : ' disabled') + '>' + icon('play') + (e.mode === 'sealed' ? ' Abrir os pacotes' : ' Começar o draft') + '</button>' +
                (empty ? '<label class="switch"><input type="checkbox" data-bots' + (e.fill_bots ? ' checked' : '') + '><span class="switch-track"></span><span class="switch-text">Completar com bots<small>' +
                    (e.fill_bots ? empty + (empty === 1 ? ' lugar vira bot' : ' lugares viram bots') + ' ao começar' : 'Só quem está sentado joga') + '</small></span></label>' : '') +
                (enough ? '' : '<p class="small muted m0">Precisa de pelo menos duas pessoas, ou ligue os bots.</p>') +
                '<div class="row"><button class="btn btn-quiet btn-sm grow" data-do="leave">Levantar da mesa</button><button class="btn btn-quiet btn-sm grow" data-do="cancel">Cancelar o draft</button></div></div>';
        } else {
            action = '<div class="panel stack"><div class="row">' + icon('hourglass', 'icon-lg d-brass') + '<div><b>Você está sentado</b><div class="small muted">' + nick(host) + ' começa quando todos chegarem.</div></div></div>' +
                '<button class="btn btn-quiet btn-sm" data-do="leave">Levantar da mesa</button></div>';
        }
        put(part('action'), action);

        put(part('invite'), empty ? '<div class="panel stack"><h3>' + icon('link', 'd-brass') + ' Chamar pelo link</h3><div class="row d-link"><input class="input" readonly value="' + esc(location.origin + location.pathname) + '" aria-label="Link do draft"><button class="btn btn-icon" data-do="copy" aria-label="Copiar link" title="Copiar link">' + icon('copy') + '</button></div></div>' : '');
        put(part('rules'), '<div class="panel"><ul class="d-facts">' +
            '<li>' + icon('cards-three') + (e.mode === 'sealed' ? 'Selado: ' + e.packs + ' pacotes só seus' : e.packs + ' pacotes para cada um') + '</li>' +
            '<li>' + icon('timer') + (e.mode === 'sealed' ? (e.build_seconds ? Math.round(e.build_seconds / 60) + ' minutos para montar' : 'Sem limite para montar') : timeText(e.pick_seconds)) + '</li>' +
            '<li>' + icon('trophy') + (e.best_of === 1 ? 'Torneio com uma partida por rodada' : 'Torneio com melhor de ' + e.best_of + ' por rodada') + '</li>' +
            (e.fill_bots && empty ? '<li>' + icon('robot') + 'Bots de nível ' + (LEVELS[e.bot_level] || 'bom') + '</li>' : '') + '</ul>' +
            '<button type="button" class="btn btn-sm btn-block" data-do="help" style="margin-top:14px">' + icon('question') + (e.mode === 'sealed' ? ' Como funciona o selado' : ' Como funciona um draft') + '</button></div>');
    }

    /* ==================== Escolhas ==================== */
    SKELETON.drafting = '<header class="dh"><a class="btn btn-quiet btn-icon" href="/draft/" aria-label="Sair da tela (o draft continua)" title="Sair da tela (o draft continua)">' + icon('arrow-left') + '</a>' +
        '<div class="dh-title" data-r="title"></div><div class="dh-ring" data-r="ring"></div><div class="dh-clock" data-r="clock" hidden></div><div class="dh-gap" data-r="gap" hidden></div>' +
        '<button type="button" class="btn dh-pool" data-do="sheet" data-r="poolbtn"></button><button type="button" class="btn btn-quiet btn-icon dh-menu" data-do="menu" aria-label="Opções do draft" title="Opções do draft">' + icon('dots-three-vertical') + '</button></header>' +
        '<div class="d-bar"><i data-r="bar"></i></div>' +
        '<main class="d-main"><section class="d-pack" data-r="pack" aria-label="Pacote"></section><footer class="d-confirm" data-r="confirm"></footer></main>' +
        '<aside class="d-pool" data-r="pool" aria-label="Cartas que você já escolheu"></aside><div class="d-scrim" data-do="sheet-close"></div><div class="sr-only" aria-live="polite" data-r="live"></div>';

    function drawDrafting(prev) {
        const e = state.event, pack = state.pack;
        put(part('title'), '<b>Pacote ' + (pack ? pack.number : state.round || 1) + ' de ' + e.packs + '</b><small>' + (pack ? 'Escolha ' + pack.pick + ' de ' + pack.total : 'Esperando pacote') + '</small>');
        drawRing();
        drawPool();
        noticeAuto(prev);

        const key = pack ? pack.number + '-' + pack.pick : '';
        if (sent && key !== sent.key) clearSent();
        if (wanted && key !== wanted.key) wanted = null;
        if (key !== packKey || !part('pack')._drawn) {
            packKey = key;
            part('pack')._drawn = true;
            tips = null;
            D.settle();
            D.closeZoom();            // a carta aberta era do pacote que ja passou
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
        if (id && id !== seenAuto && (prev.me && prev.me.left)) {
            const fresh = autos.length - Math.max(0, autos.findIndex(card => card.token === seenAuto) + 1);
            UI.toast(fresh === 1 ? 'Enquanto você esteve fora o servidor escolheu 1 carta.' : 'Enquanto você esteve fora o servidor escolheu ' + fresh + ' cartas.', 'info', 4500);
        } else if (id && id !== seenAuto) UI.toast(state.me && state.me.auto ? 'Escolha automática: ' + D.short(last) + '. Marque uma carta para voltar a escolher.' : 'O tempo acabou: ' + D.short(last) + ' foi para a sua pilha.', 'info', 4500);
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
            const gone = seat.left ? ', saiu (escolha automática)' : seat.away && !seat.is_bot ? ', no automático' : !seat.is_bot && !seat.online ? ', sem conexão' : '';
            return '<span class="dh-seat ' + (mine ? 'is-me ' : '') + (seat.queue ? '' : 'is-idle ') + (!seat.is_bot && !seat.online ? 'is-off' : '') + '" title="' + nick(seat) + ': ' + waiting + gone + '">' +
                UI.avatar(seat, 'sm') + '<i class="num">' + (seat.queue || 0) + '</i><small>' + (mine ? 'Você' : nick(seat)) + '</small></span>';
        }).join('') + arrow);
    }

    function drawIdle() {
        opening = null;
        // O pacote mais perto de chegar: subindo pelos vizinhos ate quem tem algum na mao
        let from = null;
        for (let i = 1; state.me && i < state.seats.length && !(from && from.queue); i++) from = seatAt(state.me.position - step() * i);
        const done = state.pool.length && state.pool.length >= (state.picks_total || 1e9);
        const busy = state.seats.filter(seat => seat.queue && !(state.me && seat.position === state.me.position));
        const next = !done && from && from.queue ? from : null;
        const host = state.me && state.me.is_host, free = !state.event.pick_seconds;
        put(part('pack'), '<div class="d-idle"><div class="d-idle-pack">' + (next ? UI.avatar(next, 'lg') : icon('cards-three')) + '</div><h2>' +
            (done ? 'Suas escolhas acabaram' : next ? 'O próximo pacote está com ' + nick(next) : 'Esperando o próximo pacote') + '</h2><p class="muted">' +
            (done ? 'Assim que todos terminarem, começa a montagem do deck.' : next ? (seatAt(state.me.position - step()) === next ? 'Assim que ' + nick(next) + ' escolher, ele vem para você.' : 'Depois de ' + nick(next) + ', ele segue de mão em mão até você.') : 'Já vem.') + '</p>' +
            (busy.length ? '<div class="d-holding"><h3>Quem está escolhendo</h3>' + busy.map(seat => '<div>' + UI.avatar(seat, 'sm') + '<span><b>' + nick(seat) + '</b><small>' +
                (seat.left ? 'Saiu, o servidor escolhe' : seat.away ? 'No automático' : !seat.is_bot && !seat.online ? 'Sem conexão agora' : seat.queue === 1 ? '1 pacote na mão' : seat.queue + ' pacotes esperando') + '</small></span>' +
                '<b class="num d-left" data-until="' + (seat.deadline || 0) + '"></b>' +
                (seat.is_bot || seat.away ? '' : (seat.online ? '<button type="button" class="btn btn-sm" data-nudge="' + seat.position + '">' + icon('bell') + ' Chamar</button>' : '') +
                    (host && (free || !seat.online) ? '<button type="button" class="btn btn-sm" data-push="' + seat.position + '" title="O servidor escolhe por esta pessoa até ela voltar">' + icon('fast-forward') + ' Pôr no automático</button>' : '')) + '</div>').join('') + '</div>' : '') +
            (state.pool.length ? '<button type="button" class="btn btn-sm d-pool-open" data-do="sheet">' + icon('stack') + ' Ver a sua pilha</button>' : '') + '</div>');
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
        }).join('') + '</div>' + (pack.gone && pack.gone.length ? '<p class="d-wheel">' + icon('arrows-clockwise') + '<span>Este pacote já passou por você. Desde então levaram: ' + esc(pack.gone.map(name => name.split(' // ')[0]).join(', ')) + '.</span></p>' : ''));
        host.scrollTop = 0;
        fit();
        markSelected();
        if (tipsOn) askTips();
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
        if (small) { const cols = Math.min(wide, n); grid.style.cssText = '--n:' + n + ';--cols:' + cols + ';--cw:' + Math.min(cols === 1 ? 300 : 230, Math.floor((W - gap * (cols - 1)) / cols)) + 'px;--gap:' + gap + 'px'; return; }
        const min = 158, fair = 190, max = 270;
        if (cardSize) {              // tamanho pedido pela pessoa: rola se precisar
            const w = [0, 230, 290][cardSize], cols = Math.max(1, Math.min(n, Math.floor((W + gap) / (w + gap))));
            grid.style.cssText = '--n:' + n + ';--cols:' + cols + ';--cw:' + Math.floor(Math.min(w * 1.12, (W - gap * (cols - 1)) / cols)) + 'px;--gap:' + gap + 'px';
            return;
        }
        let best = { w: 0, cols: 1 };
        for (let cols = 1; cols <= n; cols++) {
            const rows = Math.ceil(n / cols);
            const w = Math.min(max, (W - gap * (cols - 1)) / cols, ((H - gap * (rows - 1)) / rows) / 1.394);
            if (w > best.w + .5) best = { w: w, cols: cols };
        }
        if (best.w < min) { best.cols = Math.max(1, Math.round((W + gap) / (fair + gap))); best.w = Math.min(max, (W - gap * (best.cols - 1)) / best.cols); }
        grid.style.cssText = '--n:' + n + ';--cols:' + best.cols + ';--cw:' + Math.floor(best.w) + 'px;--gap:' + gap + 'px';
    }

    /* Dica: as tres cartas que o servidor pegaria, com o motivo escrito */
    function askTips() { if (state.pack && !opening) send({ type: 'hint' }); }
    function markTips() {
        root.querySelectorAll('[data-pick]').forEach(el => {
            const tip = tipsOn && tips && tips.cards[el.dataset.pick];
            let mark = el.querySelector('.dc-tip');
            if (!tip) { if (mark) mark.remove(); return; }
            if (!mark) { mark = document.createElement('span'); mark.className = 'dc-tip'; el.appendChild(mark); }
            mark.innerHTML = icon('lightbulb') + tip.rank;
            mark.title = tip.why;
        });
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
        const tip = tipsOn && tips && tips.key === packKey ? tips.cards : null;
        const best = tip && Object.keys(tip).find(token => tip[token].rank === 1), said = tip && (selected ? tip[selected] : tip[best]);
        const size = '<button type="button" class="btn btn-icon d-cols" data-do="cols" aria-label="Mudar o tamanho das cartas" title="Mudar o tamanho das cartas">' + icon('magnifying-glass-plus') + '</button>';
        const lamp = '<button type="button" class="btn btn-icon d-lamp" data-do="tips" aria-pressed="' + !!tipsOn + '" aria-label="Dica do servidor" title="' + (tipsOn ? 'Esconder as dicas' : 'Mostrar dicas') + '">' + icon('lightbulb') + '</button>';
        const back = state.pack.back && state.pack.pick <= state.seats.length ? '<small class="d-comeback">Este pacote volta para você com ' + state.pack.back + (state.pack.back === 1 ? ' carta.' : ' cartas.') + '</small>' : '';
        put(bar, size + lamp + (card
            ? '<button type="button" class="d-chosen" data-do="look" aria-label="Ver ' + esc(card.name) + ' grande">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="">' : '') + '<span><b>' + esc(D.short(card)) + '</b><small>' + (said ? esc(said.why) : UI.mana(card.mana_cost) || esc(card.type_line)) + '</small></span>' + icon('magnifying-glass-plus') + '</button>' +
              '<button type="button" class="btn btn-primary btn-lg" data-do="pick"' + (sent ? ' disabled' : '') + '>' + icon(sent ? 'circle-notch' : 'check', sent ? 'icon-spin' : '') + (sent ? ' Escolhendo' : ' Escolher') + '</button>'
            : state.me && state.me.auto ? '<p class="d-tip"><b>O servidor está escolhendo por você.</b> Marque uma carta para voltar.</p>'
            : said ? '<p class="d-tip"><b>Sugestão: ' + esc(D.short(D.cards.get(best) || {})) + '.</b> <span>' + esc(said.why.charAt(0).toUpperCase() + said.why.slice(1)) + '.</span></p>'
            : '<p class="d-tip"><span class="for-mouse">Clique para marcar, clique duplo para escolher.</span><span class="for-touch">Toque na carta que você quer levar.</span>' + back + '</p>'));
    }

    function select(token) {
        if (sent || !state.pack || selected === token) return;
        wanted = null;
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
        wanted = { key: pack.number + '-' + pack.pick, token: token };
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
            D.colorBar(pool) + D.curve(pool) + D.split(c, c.lands) +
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
        if (state.event.paused_by) { if (clock) clock.hidden = true; return; }
        root.querySelectorAll('[data-until]').forEach(el => {
            const until = Number(el.dataset.until), rest = until ? Math.max(0, Math.ceil((until - Date.now() - skew) / 1000)) : 0;
            el.textContent = until ? rest + ' s' : '';
        });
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
        '<div class="dh-title" data-r="title"></div><div class="dh-tools" data-r="tools"></div><div class="dh-clock" data-r="clock" hidden></div><button type="button" class="btn btn-quiet btn-icon dh-menu" data-do="menu" aria-label="Opções do draft" title="Opções do draft">' + icon('dots-three-vertical') + '</button></header>' +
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
            else if (!build.dirty) { adopt(server); if (build.auto && server.auto) { build.auto = false; build.tab = 'main'; UI.toast('Deck montado. Se não gostar, toque em Desfazer.', 'ok'); } }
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
            '<div class="db-block">' + D.curve(main) + D.split(c, c.lands + lands) + '</div>' +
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
    SKELETON.watch = SKELETON.left = SKELETON.after = '<main class="page page-narrow" data-r="body"></main>';

    function seatList(detail) {
        return '<div class="panel panel-flush"><div class="list">' + state.seats.map(seat => '<div class="list-item">' + UI.avatar(seat, 'sm') + '<b class="grow">' + nick(seat) + '</b><span class="small muted">' + detail(seat) + '</span></div>').join('') + '</div></div>';
    }
    function drawWatch() {
        const e = state.event, building = e.status === 'building', total = state.picks_total || 0;
        const done = state.seats.reduce((sum, seat) => sum + seat.picks, 0), all = total * state.seats.length || 1;
        put(part('body'), '<a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a><h1>' + esc(e.name) + '</h1><p class="d-kind">' + D.kindLine(e) + '</p>' +
            '<div class="notice">' + icon('eye') + '<span>' + (building ? 'As cartas já foram escolhidas e cada um monta o seu deck. ' : 'Pacote ' + state.round + ' de ' + e.packs + '. ') + 'Quando o torneio começar, dá para assistir às partidas daqui. As cartas de cada um aparecem no fim.</span></div>' +
            (building ? '' : '<div class="d-progress" role="img" aria-label="' + Math.round(done / all * 100) + ' por cento das escolhas feitas"><i style="width:' + Math.round(done / all * 100) + '%"></i></div>') +
            seatList(seat => building ? (seat.deck_ready ? 'Deck pronto' : 'Montando o deck') : seat.picks + ' de ' + total + (seat.picks === 1 ? ' carta' : ' cartas') + (seat.queue ? '' : ', esperando pacote')));
    }
    function drawLeft() {
        const building = state.event.status === 'building';
        put(part('body'), '<a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a><h1>' + esc(state.event.name) + '</h1><p class="d-kind">' + D.kindLine(state.event) + '</p>' +
            '<div class="panel d-after">' + icon('door-open') + '<h2>Você saiu deste draft</h2><p class="muted">' + (building ? 'O servidor montou um deck com as cartas que você pegou.' : 'O servidor está escolhendo cartas por você.') +
            ' Dá para voltar até o torneio começar. Se não voltar, um bot joga no seu lugar.</p><div class="row row-wrap d-after-go"><button type="button" class="btn btn-primary btn-lg" data-do="join">' + icon('sign-in') + ' Voltar ao draft</button></div></div>');
    }

    let leaving = 0;
    function drawAfter(prev) {
        const e = state.event, status = e.status;
        const back = '<a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a>';
        if (status === 'cancelled') {
            put(part('body'), back + '<div class="empty panel">' + icon('x-circle') + '<h3>Este draft foi cancelado</h3>' + (e.note ? '<p>' + esc(e.note) + '</p>' : '') + '<div class="row row-wrap" style="justify-content:center">' + (state.me ? '<button type="button" class="btn" data-do="again">' + icon('arrows-clockwise') + (state.next ? ' Entrar no draft de ' + esc(state.next.host) : ' Tentar de novo com o mesmo grupo') + '</button>' : '') + '<a class="btn btn-primary" href="/draft/">Abrir outro draft</a></div></div>');
            return;
        }
        const over = status === 'finished';
        const again = state.me ? '<button type="button" class="btn btn-lg" data-do="again">' + icon('arrows-clockwise') + (state.next ? ' Entrar no draft de ' + esc(state.next.host) : ' De novo com o mesmo grupo') + '</button>' : '';
        put(part('body'), back + '<h1>' + esc(e.name) + '</h1><p class="d-kind">' + D.kindLine(e) + '</p><div class="panel d-after">' + icon('trophy') + '<h2>' + (over ? 'Torneio encerrado' : 'Decks prontos. Hora de jogar!') + '</h2><p class="muted">' +
            (over ? 'As escolhas e os decks de todos já estão abertos.' : 'A cada rodada você enfrenta alguém com pontuação parecida com a sua. Ninguém é eliminado.') + '</p><div class="row row-wrap d-after-go">' +
            (e.tournament_url ? '<a class="btn btn-lg ' + (over ? '' : 'btn-primary') + '" href="' + esc(e.tournament_url) + '">' + icon('sword') + (over ? ' Classificação' : ' Ir para o torneio') + '</a>' : over ? '' : '<span class="muted">' + icon('circle-notch', 'icon-spin') + ' Preparando a primeira rodada</span>') +
            (over ? '<a class="btn btn-lg btn-primary" href="/draft/' + ID + '/historico/">' + icon('scroll') + ' Ver as escolhas e os decks</a>' + again : '') + '</div></div>');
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

    function openMenu() {
        const e = state.event, host = state.me && state.me.is_host, building = e.status === 'building';
        const line = (act, name, title, text, extra) => '<button type="button" class="d-menu-item" data-act="' + act + '"' + (extra || '') + '>' + icon(name) + '<span><b>' + title + '</b><small>' + text + '</small></span></button>';
        const others = state.seats.filter(seat => !seat.is_bot && seat.position !== state.me.position && !seat.left && !seat.away && (building ? !seat.deck_ready : seat.queue));
        const timed = building ? e.build_seconds : e.pick_seconds;
        D.dialog('Opções do draft', '<div class="d-menu">' +
            line('pause', 'pause', 'Pausar para todos', 'Ninguém perde tempo. Qualquer pessoa da mesa pode continuar.') +
            others.map(seat => (seat.online ? line('nudge', 'bell', 'Chamar ' + nick(seat), 'Toca um aviso na tela dessa pessoa.', ' data-seat="' + seat.position + '"') : '') +
                (host && (!timed || !seat.online) ? line('push', 'fast-forward', building ? 'Fechar o deck de ' + nick(seat) : 'Pôr ' + nick(seat) + ' no automático', building ? 'O servidor completa com o que a pessoa já separou.' : 'O servidor escolhe até a pessoa voltar.', ' data-seat="' + seat.position + '"') : '')).join('') +
            line('help', 'question', 'Como funciona', 'As regras do draft em um minuto.') +
            line('home', 'arrow-left', 'Ir para outra tela', building ? 'O seu deck fica guardado e o lugar continua seu.' : 'O draft continua. Se o seu tempo acabar, o servidor escolhe por você.') +
            line('leave', 'sign-out', 'Sair do draft', 'O servidor termina por você. Dá para voltar até o torneio começar.') +
            (host ? line('cancel', 'x-circle', 'Cancelar o draft', 'Acaba para todos e as escolhas se perdem.') : '') + '</div>', {
            pause: () => send({ type: 'pause', value: true }),
            nudge: button => send({ type: 'nudge', position: Number(button.dataset.seat) }),
            push: button => send({ type: 'push', position: Number(button.dataset.seat) }),
            help: showHelp,
            home: () => { location.href = '/draft/'; },
            leave: () => UI.confirm({ title: 'Sair do draft', text: 'O servidor passa a escolher por você. Se você não voltar até o torneio, um bot joga com as suas cartas.', ok: 'Sair do draft', cancel: 'Ficar', danger: true }).then(yes => { if (yes) send({ type: 'leave' }); }),
            cancel: () => ACTIONS.cancel(),
        });
    }

    function showHelp() {
        const e = state.event, people = state.seats.length > 1 ? Math.max(state.seats.length, e.fill_bots && phase === 'waiting' ? e.seats : 0) : e.seats;
        const sealed = e.mode === 'sealed';
        D.dialog(sealed ? 'Como funciona o selado' : 'Como funciona um draft', '<ol class="d-help">' + (sealed ?
            '<li><b>Os pacotes são só seus.</b> Você recebe ' + e.packs + ' pacotes de uma vez, e ninguém passa carta para ninguém.</li>' +
            '<li><b>Escolha duas cores.</b> Veja em quais cores estão as suas cartas mais fortes e quais têm criaturas suficientes. Se ficar em dúvida, "Montar para mim" compara as combinações.</li>' :
            '<li><b>Escolha uma e passe o resto.</b> Cada um abre um pacote, leva uma carta e passa as outras para o vizinho. Ao mesmo tempo, recebe o pacote do outro lado. Isso segue até as cartas acabarem, com ' + e.packs + ' pacotes por pessoa.</li>' +
            '<li><b>Fique em duas cores.</b> Nas primeiras escolhas leve as cartas mais fortes. Depois, prefira as cores que mais chegam para você.</li>') +
            '<li><b>' + (sealed ? 'Conte as criaturas.' : 'Pegue criaturas.') + '</b> O deck tem 40 cartas: perto de 17 terrenos, 15 criaturas e 8 mágicas. Mágica que tira criatura do caminho vale muito.</li>' +
            '<li><b>Terreno básico é grátis.</b> Você coloca quantos quiser na montagem, então não precisa pegar no pacote.</li>' +
            '<li><b>Depois vem o torneio.</b> Um contra um, com 20 de vida. ' + (people > 2 ? 'Ninguém é eliminado: a cada rodada você enfrenta outra pessoa.' : 'Com duas pessoas, é um confronto direto.') + '</li></ol>' +
            (sealed ? '' : '<p class="small muted m0">O botão com a lâmpada mostra o que o servidor levaria. É uma conta com o texto e o custo da carta, não estatística de partidas.</p>'), {});
    }

    const NAMES = { W: 'Branco', U: 'Azul', B: 'Preto', R: 'Vermelho', G: 'Verde' };
    /* Montar para mim: compara os pares de cores da pilha antes de decidir */
    function showAdvice(pairs) {
        if (!pairs.length || phase !== 'building') return;
        D.dialog('Montar o deck para mim', '<p class="muted m0">Estas são as combinações que rendem os melhores decks com as suas cartas. O que você já separou pode ser desfeito depois.</p><div class="d-pairs">' + pairs.map(p =>
            '<button type="button" class="d-pair" data-act="use" data-colors="' + p.colors + '"><span class="d-pair-head">' + p.colors.split('').map(c => UI.mana('{' + c + '}', 'mana-lg')).join('') + '<b>' + p.colors.split('').map(c => NAMES[c]).join(' e ') + '</b>' + (p.first ? '<em>Sugestão</em>' : '') + '</span>' +
            '<small>' + p.creatures + (p.creatures === 1 ? ' criatura, ' : ' criaturas, ') + p.removal + (p.removal === 1 ? ' remoção' : ' remoções') + (p.missing ? '. ' + (p.missing === 1 ? 'Falta 1 carta' : 'Faltam ' + p.missing + ' cartas') + ' para fechar o deck' : ', ' + p.playables + ' cartas para escolher') + '</small>' +
            '<span class="d-pair-best">' + p.best.map(token => { const card = D.cards.get(token); return card ? '<span>' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="">' : '') + esc(D.short(card)) + '</span>' : ''; }).join('') + '</span></button>').join('') + '</div>', {
            use: button => useAuto(button.dataset.colors),
        });
    }
    function useAuto(colors) {
        build.undo.push({ main: build.main.slice(), basics: { ...build.basics } });
        save('undo', build.undo);
        // O deck que vem do servidor passa a valer: nada pendente daqui pode sobrescrever
        clearTimeout(build.timer);
        build.dirty = false; build.inflight = ''; save('build', null);
        build.auto = true;
        send({ type: 'auto_build', colors: colors });
    }

    const ACTIONS = {
        menu: openMenu,
        help: showHelp,
        unpause: () => guard('unpause', () => send({ type: 'pause', value: false })),
        again: () => guard('again', () => send({ type: 'again' })),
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
        cols: () => { if (window.innerWidth <= 760) { wide = wide === 1 ? 3 : wide - 1; save('packCols', wide); } else { cardSize = (cardSize + 1) % 3; setPref('tamanho', cardSize); } fit(); },
        tips: () => { tipsOn = !tipsOn; setPref('dica', tipsOn); if (tipsOn && !tips) askTips(); markTips(); drawConfirm(); },
        sheet: () => root.classList.toggle('is-sheet'),
        'sheet-close': closeSheet,
        undo: () => { const last = build.undo.pop(); if (!last) return; save('undo', build.undo); change(() => { build.main = last.main; build.basics = Object.assign(zero(), last.basics); clean(); }, true); },
        basics: () => change(() => { build.basics = D.suggestBasics(mainCards(), MIN); }),
        auto: () => guard('auto', () => send({ type: 'advice' })),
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
        const el = event.target.closest('[data-do],[data-nudge],[data-push],[data-pick],[data-move],[data-look],[data-poolby],[data-buildby],[data-tab],[data-basic]');
        if (endDeal()) return;                       // clicar durante a revelacao so apressa a revelacao
        if (!el || el.disabled) return;
        const d = el.dataset;
        if (d.do) ACTIONS[d.do]();
        else if (d.nudge) send({ type: 'nudge', position: Number(d.nudge) });
        else if (d.push) send({ type: 'push', position: Number(d.push) });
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
