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
        } else if (action === 'advice') { build.pairs = data.pairs || []; if (build.wantAdvice) showAdvice(build.pairs); else if (phase === 'building') paintBuild(); build.wantAdvice = false; }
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
        if (next.piles) {
            (next.piles.piles || []).forEach(D.remember);
            D.remember((next.piles.cards || []).concat((next.piles.cells || []).filter(Boolean)));
            Object.keys(next.piles.taken).forEach(at => D.remember(next.piles.taken[at]));
        }
        if (next.pack) D.remember(next.pack.cards);
        const now = next.event.status;
        const live = now === 'drafting' || now === 'building';
        const name = live && next.me && next.me.left ? 'left' : !next.me && now !== 'finished' && now !== 'cancelled' && now !== 'waiting' ? 'watch'
            : now === 'playing' || now === 'finished' || now === 'cancelled' ? 'after' : now === 'drafting' && next.piles ? 'piles' : now;
        if (name !== phase) enter(name, prev);
        ({ waiting: drawWaiting, drafting: drawDrafting, piles: drawPiles, building: drawBuilding, watch: drawWatch, left: drawLeft, after: drawAfter })[name](prev);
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
        if (phase !== 'drafting' && phase !== 'piles' && phase !== 'building') return;
        state.seats.forEach(seat => {
            const old = prev.seats.find(s => s.player_id === seat.player_id);
            if (!old || seat.is_bot || (state.me && seat.position === state.me.position)) return;
            if (seat.left && !old.left) UI.toast(seat.nickname + ' saiu do draft.', 'info', 4500);
            else if (old.left && !seat.left) UI.toast(seat.nickname + ' voltou ao draft.', 'ok', 3500);
        });
    }

    function drawPaused() {
        let box = root.querySelector('.d-paused');
        const by = (phase === 'drafting' || phase === 'piles' || phase === 'building') && state.event.paused_by;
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
        const full = name === 'drafting' || name === 'piles' || name === 'building';
        document.body.classList.toggle('draft-full', full);
        root.className = 'd-room is-' + name + (name === 'piles' ? ' is-drafting' : '');
        root.innerHTML = SKELETON[name];
        window.scrollTo(0, 0);
            }

    const me = () => state.me && state.seats.find(seat => seat.position === state.me.position);
    /* Draft de Commander: deck de 60 com comandante, e no fim uma mesa so */
    /* O jeito desta mesa, num nome so */
    const way = () => { const e = state.event, c = e.config || {}; return e.mode === 'sealed' ? (c.commander ? 'cmdsealed' : c.halves ? 'halves' : c.league ? 'league' : c.same ? 'mirror' : 'sealed') : e.mode !== 'draft' ? e.mode : c.commander ? 'commander' : c.burn ? 'burn' : c.double ? 'double' : 'draft'; };
    const isCmd = () => !!(state.event.config || {}).commander;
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
    SKELETON.waiting = '<main class="page dw"><a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a>' +
        '<section class="panel dw-hero"><div class="dw-art" data-r="art"></div><div class="dw-what" data-r="what"></div><div class="dw-go" data-r="action"></div></section>' +
        '<ol class="dw-steps" data-r="steps"></ol><div data-r="surprises"></div>' +
        '<div class="dw-cols"><section class="panel dw-people"><div data-r="count"></div><ul class="dw-seats" data-r="seats"></ul><div data-r="invite"></div></section>' +
        '<aside class="dw-side"><div data-r="settings"></div><div class="dw-foot" data-r="foot"></div></aside></div></main>';

    function part(name) { return $('[data-r="' + name + '"]'); }

    const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
    const minutes = seconds => Math.round(seconds / 60) + ' minutos';
    const LEVEL_NAMES = { noob: 'Iniciante', medio: 'Médio', bom: 'Bom', hard: 'Difícil' };

    /* Com quem o draft comeca, se comecar agora */
    function lineup(people, bots) {
        const others = people - 1, who = [];
        if (others) who.push(plural(others, 'pessoa', 'pessoas'));
        if (bots) who.push(plural(bots, 'bot', 'bots'));
        return 'Começa com você' + (who.length > 1 ? ', ' + who.join(' e ') : who.length ? ' e ' + who[0] : '') + '.';
    }

    /* Um ajuste do anfitriao: botoes lado a lado. data-set vai como esta para o servidor */
    function choice(title, key, value, options) {
        return '<div class="dw-set"><h3 id="dw-' + key + '">' + title + '</h3><div class="d-seg" role="group" aria-labelledby="dw-' + key + '">' + options.map(o =>
            '<button type="button" data-set="' + key + '" data-value="' + o[0] + '" aria-pressed="' + (o[0] === value) + '">' + o[1] + '</button>').join('') + '</div></div>';
    }

    function drawWaiting(prev) {
        const e = state.event, mine = state.me, host = state.seats.find(s => s.is_host), sealed = e.mode === 'sealed';
        const people = state.seats.length, empty = Math.max(0, e.seats - people), bots = e.fill_bots ? empty : 0;
        const enough = people + bots >= 2;

        put(part('art'), e.art ? '<img src="' + esc(e.art) + '" alt="" onerror="this.remove()">' : icon(D.KIND_ICONS[e.kind] || 'cards-three'));
        put(part('what'), '<p class="d-kind">' + icon(D.KIND_ICONS[e.kind] || 'cards-three') + '<span>' + esc(e.kind_label || 'Draft') + '</span>' + (e.test ? '<span class="chip chip-kind">' + icon('flask') + ' Teste</span>' : '') + '</p><h1>' + esc(e.label || e.name) + '</h1>' +
            (e.extras && e.extras.length ? '<p class="dw-name">' + esc(e.extras.join('. ')) + '.</p>' : '') + (e.label && e.label !== e.name ? '<p class="dw-name">' + esc(e.name) + '</p>' : ''));

        let action;
        if (!mine) {
            action = empty ? '<button class="btn btn-primary btn-lg btn-block" data-do="join">' + icon('armchair') + ' Sentar à mesa</button><p>' + (host ? nick(host) + ' está chamando. ' : '') + (empty === 1 ? 'Falta 1 lugar.' : 'Há ' + empty + ' lugares livres.') + '</p>'
                : '<p class="dw-wait">' + icon('users-three') + '<span><b>Mesa cheia</b>Todos os lugares já foram ocupados.</span></p>';
        } else if (mine.is_host) {
            action = '<button class="btn btn-primary btn-lg btn-block" data-do="start"' + (enough ? '' : ' disabled') + '>' + icon('play') + (sealed ? ' Abrir os pacotes' : ' Começar o draft') + '</button>' +
                '<p>' + (enough ? lineup(people, bots) : 'Falta gente: chame alguém ou ligue os bots.') + '</p>';
        } else {
            action = '<p class="dw-wait">' + icon('hourglass') + '<span><b>Você está na mesa</b>' + nick(host) + ' começa quando todos chegarem.</span></p>';
        }
        put(part('action'), action);

        const cfg = e.config || {}, kind = way(), turns = TURNS[kind], duel = kind === 'piles' || kind === 'winston', steps = [
            turns ? ['Disputar', turns + ', ' + (e.pick_seconds ? 'até ' + (e.pick_seconds >= 120 ? minutes(e.pick_seconds) : e.pick_seconds + ' segundos') + ' por vez' : 'sem pressa')] : kind === 'halves' ? ['Escolher', 'duas de quatro metades prontas, só suas'] : sealed ? ['Abrir', cfg.same ? e.packs + ' pacotes, iguais para todos' : plural(e.packs, 'pacote só seu', 'pacotes só seus')] : ['Escolher', e.packs + ' pacotes, ' + (cfg.double ? 'duas cartas por vez, ' : cfg.burn ? 'leva uma e queima outra, ' : '') + (e.pick_seconds ? 'até ' + (e.pick_seconds >= 120 ? minutes(e.pick_seconds) : e.pick_seconds + ' segundos') + ' por carta' : 'sem pressa')],
            ['Montar', (kind === 'halves' ? 'o deck já vem montado, ' : cfg.commander ? 'deck de 60 com o comandante, ' : 'deck de 40 cartas, ') + (e.build_seconds ? 'em até ' + minutes(e.build_seconds) : 'sem limite de tempo')],
            cfg.commander ? ['Jogar', 'todos na mesma mesa, com 40 de vida'] : duel ? ['Jogar', 'um contra o outro, ' + (e.best_of === 1 ? 'uma partida' : 'melhor de ' + e.best_of)] : ['Jogar', 'torneio, ' + (e.best_of === 1 ? 'uma partida' : 'melhor de ' + e.best_of) + ' por rodada' + (cfg.rounds === 'all' ? ', todos contra todos' : cfg.rounds === 'one' ? ', uma rodada só' : '') + (cfg.league ? '. Quem perde uma partida abre mais um pacote' : '')],
        ];
        put(part('steps'), steps.map((s, i) => '<li><i>' + (i + 1) + '</i><span><b>' + s[0] + '</b>' + s[1] + '</span></li>').join(''));

        const maybe = e.surprises || [], chance = cfg.chance || 25;
        put(part('surprises'), maybe.length ? '<section class="panel dw-maybe"><h2>Surpresas ligadas</h2><p class="muted">' + (chance >= 100 ? 'Nesta mesa todas acontecem.' : 'Cada uma tem ' + chance + '% de chance' + (maybe.length > 2 ? ', e saem no máximo duas' : '') + '. Só se descobre na hora.') + '</p><ul>' +
            maybe.map(s => '<li>' + icon(s.icon) + '<span><b>' + esc(s.label) + '</b><small>' + esc(s.when) + '</small>' + esc(s.text) + '</span></li>').join('') + '</ul></section>' : '');

        put(part('count'), '<div class="dw-head"><h2>Na mesa <span class="num">' + people + ' de ' + e.seats + '</span></h2>' + (mine && mine.is_host && empty ?
            '<label class="switch"><input type="checkbox" data-bots' + (e.fill_bots ? ' checked' : '') + '><span class="switch-track"></span><span class="switch-text">Completar com bots</span></label>' : '') + '</div>');

        // Os lugares sao sorteados no comeco: aqui so importa quem veio, na ordem em que chegou
        const known = prev && prev.event.status === 'waiting' ? new Set(prev.seats.map(s => s.player_id)) : null;
        const order = state.seats.slice().sort((a, b) => b.is_host - a.is_host || a.position - b.position);
        let seats = order.map(seat => {
            const self = mine && seat.position === mine.position;
            return '<li class="dw-seat' + (self ? ' is-me' : '') + (seat.online ? '' : ' is-off') + '" data-player="' + esc(seat.player_id) + '">' + UI.avatar(seat, 'md') + '<span><b>' + nick(seat) + '</b><small>' +
                (self ? 'Você' + (seat.is_host ? ', anfitrião' : '') : (seat.is_host ? 'Anfitrião, ' : '') + (seat.online ? 'na sala' : 'fora da tela')) + '</small></span>' + (seat.is_host ? icon('crown-simple', 'd-brass') : '') + '</li>';
        }).join('');
        for (let i = 0; i < empty; i++) seats += '<li class="dw-seat is-empty"><span class="avatar avatar-empty">' + icon(e.fill_bots ? 'robot' : 'user-plus') + '</span><span><b>' + (e.fill_bots ? 'Livre ou bot' : 'Lugar livre') + '</b><small>' +
            (e.fill_bots ? 'Bot ' + (LEVELS[e.bot_level] || 'bom') + ' se ninguém sentar' : 'Esperando alguém') + '</small></span></li>';
        if (put(part('seats'), seats) && known) root.querySelectorAll('.dw-seat[data-player]').forEach(el => el.classList.toggle('is-new', !known.has(el.dataset.player)));

        put(part('invite'), empty ? '<div class="dw-invite d-link"><label for="dw-link">Chame a turma com o link</label><input id="dw-link" class="input" readonly value="' + esc(location.origin + location.pathname) + '">' +
            '<button class="btn" data-do="copy">' + icon('copy') + ' Copiar</button>' + (navigator.share && D.touch.matches ? '<button class="btn" data-do="share">' + icon('share-network') + ' Enviar</button>' : '') + '</div>' : '');

        const focus = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.set ? document.activeElement.dataset : null;
        const changed = put(part('settings'), mine && mine.is_host ? '<section class="panel dw-sets"><h2>Ajustes</h2>' +
            (duel ? '' : '<div class="dw-set"><h3>Lugares</h3><div class="dw-step"><button type="button" class="btn btn-icon btn-sm" data-set="seats" data-value="' + (e.seats - 1) + '" data-side="less" aria-label="Um lugar a menos"' + (e.seats <= Math.max(2, people) ? ' disabled' : '') + '>' + icon('minus') + '</button><b class="num" aria-live="polite">' + e.seats +
            '</b><button type="button" class="btn btn-icon btn-sm" data-set="seats" data-value="' + (e.seats + 1) + '" data-side="more" aria-label="Um lugar a mais"' + (e.seats >= (kind === 'grid' || kind === 'open' ? 4 : cfg.commander ? 6 : 8) ? ' disabled' : '') + '>' + icon('plus') + '</button></div></div>') +
            (bots ? choice('Nível dos bots', 'bot_level', e.bot_level, Object.keys(LEVEL_NAMES).map(k => [k, LEVEL_NAMES[k]])) : '') +
            (sealed ? choice('Tempo para montar', 'build_seconds', e.build_seconds, [[900, '15 min'], [1500, '25 min'], [2400, '40 min'], [0, 'Livre']])
                : choice(turns ? 'Tempo por vez' : 'Tempo por carta', 'pick_seconds', e.pick_seconds, [[30, '30 s'], [60, '1 min'], [120, '2 min'], [0, 'Livre']])) +
            (cfg.commander ? '' : choice('Cada confronto', 'best_of', e.best_of, [[1, 'Uma partida'], [3, 'Melhor de 3']])) +
            choice('Histórico', 'test', e.test ? 1 : 0, [[0, 'Guardar'], [1, 'Só teste']]) + '</section>' : '');
        if (changed && focus) { const again = root.querySelector('[data-set="' + focus.set + '"]' + (focus.side ? '[data-side="' + focus.side + '"]' : '[aria-pressed="true"]')); if (again) again.focus({ preventScroll: true }); }

        // Sozinho, levantar da mesa ja cancela o draft: fica um botao so
        put(part('foot'), '<button type="button" class="btn btn-ghost btn-sm" data-do="help">' + icon('question') + (sealed ? ' Como funciona o selado' : ' Como funciona um draft') + '</button>' +
            (mine && people > 1 ? '<button type="button" class="btn btn-quiet btn-sm" data-do="leave">' + icon('sign-out') + ' Sair da mesa</button>' : '') +
            (mine && mine.is_host ? '<button type="button" class="btn btn-quiet btn-sm" data-do="cancel">' + icon('x-circle') + ' Cancelar o draft</button>' : ''));
    }

    /* ==================== Escolhas ==================== */
    SKELETON.drafting = '<header class="dh"><a class="btn btn-quiet btn-icon" href="/draft/" aria-label="Sair da tela (o draft continua)" title="Sair da tela (o draft continua)">' + icon('arrow-left') + '</a>' +
        '<div class="dh-title" data-r="title"></div><div class="dh-ring" data-r="ring"></div><div class="dh-clock" data-r="clock" hidden></div><div class="dh-gap" data-r="gap" hidden></div>' +
        '<button type="button" class="btn btn-icon dh-filter" data-do="filters" aria-label="Filtros" title="Destacar cartas por cor, raridade, tipo, tribo ou habilidade">' + icon('funnel') + '</button><button type="button" class="btn dh-pool" data-do="sheet" data-r="poolbtn"></button><button type="button" class="btn btn-quiet btn-icon dh-menu" data-do="menu" aria-label="Opções do draft" title="Opções do draft">' + icon('dots-three-vertical') + '</button></header>' +
        '<div class="d-bar"><i data-r="bar"></i></div><div class="df-pop" data-r="filters" hidden></div>' +
        '<main class="d-main"><section class="d-pack" data-r="pack" aria-label="Pacote"></section><footer class="d-confirm" data-r="confirm"></footer></main>' +
        '<aside class="d-pool" data-r="pool" aria-label="Cartas que você já escolheu"></aside><div class="d-scrim" data-do="sheet-close"></div><div class="sr-only" aria-live="polite" data-r="live"></div>';

    function drawDrafting(prev) {
        const e = state.event, pack = state.pack, burn = way() === 'burn', two = burn || (e.config || {}).double;
        root.classList.toggle('is-burn', !!(pack && pack.burn && pack.cards.length > 1));
        put(part('title'), '<b>Pacote ' + (pack ? pack.number : state.round || 1) + ' de ' + e.packs + '</b><small>' + (pack ? (two ? '' : 'Escolha ') + pack.pick + ' de ' + pack.total + (two && pack.cards.length > 1 ? (burn ? (pack.burn ? ', queime uma' : ', leve uma') : pack.pick % 2 ? ', leve duas' : ', leve mais uma') : '') : 'Esperando pacote') + (pack && pack.golden ? ' <em class="d-golden">' + icon('star') + ' Dourado</em>' : pack && pack.blind ? ' <em class="d-golden">' + icon('eye-closed') + ' Às cegas</em>' : '') + '</small>');
        drawRing();
        drawPool();
        drawFilters();
        noticeAuto(prev);

        const key = pack ? pack.number + '-' + pack.pick : '';
        if (sent && key !== sent.key) clearSent();
        if (wanted && key !== wanted.key) wanted = null;
        if (key !== packKey || !part('pack')._drawn) {
            packKey = key;
            part('pack')._drawn = true;
            if (pack && pack.golden) once1('dourado', 'Pacote dourado! Este só tem raras e míticas.');
            if (pack && pack.blind) once1('cegas' + pack.number, 'Rodada às cegas: você só vê a cor e o custo. A carta aparece depois de escolhida.');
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

    /* Aviso que aparece uma vez so por draft, mesmo recarregando a pagina */
    function once1(key, text) { if (load('aviso:' + key, 0)) return; save('aviso:' + key, 1); UI.toast(text, 'info', 6000); }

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

    const hiddenName = card => 'Carta virada, ' + (D.colorsOf(card).map(c => NAMES[c].toLowerCase()).join(' e ') || 'sem cor') + (card.mana_cost ? ', custo ' + (card.cmc || 0) : ', sem custo');
    let dealTimer = 0;
    function drawCards(pack, dealing) {
        const list = pack.blind ? pack.cards.slice() : pack.cards.slice().sort(D.byRarity);
        const last = list.length - 1;
        const host = part('pack');
        put(host, '<div class="d-grid ' + (dealing ? 'is-dealing' : 'is-in') + (pack.golden ? ' is-golden' : '') + '" role="listbox" aria-label="Cartas do pacote" style="--n:' + list.length + '">' + list.map((card, i) => {
            const rare = card.rarity === 'rare' || card.rarity === 'mythic';
            // A rara ocupa o primeiro lugar e vira por ultimo; as outras viram de tras para a frente
            const wait = rare && i < 3 ? last * 55 + 420 + i * 260 : (last - i) * 55;
            return '<button type="button" class="dc ' + (rare ? 'is-rare' : '') + '" role="option" aria-selected="false"' + (card.blind ? '' : ' data-card="' + esc(card.token) + '"') + ' data-pick="' + esc(card.token) + '" aria-label="' + (card.blind ? hiddenName(card) : esc(card.name) + ', ' + (D.RARITY[card.rarity] || '')) + '"' +
                (dealing ? ' style="--wait:' + wait + 'ms"' : '') + '>' + D.face(card) + (dealing ? '<span class="dc-back">' + icon('cards-three') + '</span>' : '') +
                (card.back_image ? '<span class="dc-two" title="Tem verso">' + icon('arrows-clockwise') + '</span>' : '') + '</button>';
        }).join('') + '</div>' + (pack.gone && pack.gone.length ? '<p class="d-wheel">' + icon('arrows-clockwise') + '<span>Este pacote já passou por você. Desde então levaram: ' + esc(pack.gone.map(name => name.split(' // ')[0]).join(', ')) + '.</span></p>' : ''));
        host.scrollTop = 0;
        fit();
        markSelected();
        dim();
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
        const grid = $('.d-grid'), host = part('pack') || part('piles');
        if (!grid) return;
        const n = grid.children.length, small = window.innerWidth <= 760;
        const gap = small ? 10 : 14, W = host.clientWidth - (small ? 24 : 40), H = host.clientHeight - (small ? 24 : 32) - (part('piles') ? [...host.children].reduce((sum, el) => sum + (el === grid ? 0 : el.offsetHeight + 14), 0) : 0);
        if (small) { const cols = Math.min(wide, n); grid.style.cssText = '--n:' + n + ';--cols:' + cols + ';--cw:' + Math.min(cols === 1 ? Math.max(200, Math.min(300, H / 1.394)) : 230, Math.floor((W - gap * (cols - 1)) / cols)) + 'px;--gap:' + gap + 'px'; return; }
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
    function askTips() { if (state.pack && !opening && !state.pack.blind) send({ type: 'hint' }); }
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
        const lamp = '<button type="button" class="btn btn-icon d-lamp" data-do="tips" aria-pressed="' + !!tipsOn + '" aria-label="Dica do servidor" title="' + (tipsOn ? 'Esconder as dicas' : 'Mostrar dicas') + '">' + icon('lightbulb') + '</button>' +
            '<button type="button" class="btn btn-icon dh-filter is-low" data-do="filters" aria-label="Filtros" aria-expanded="' + filtersOpen + '" aria-pressed="' + (filtering() > 0) + '">' + icon('funnel') + (filtering() ? '<span class="num">' + filtering() + '</span>' : '') + '</button>';
        const back = state.pack.back && state.pack.pick <= state.seats.length ? '<small class="d-comeback">Este pacote volta para você com ' + state.pack.back + (state.pack.back === 1 ? ' carta.' : ' cartas.') + '</small>' : '';
        put(bar, size + lamp + (card && card.blind
            ? '<p class="d-chosen is-blind">' + icon('eye-closed') + '<span><b>Carta virada</b><small>' + (UI.mana(card.mana_cost) || 'Sem custo') + '</small></span></p>' +
              '<button type="button" class="btn btn-primary btn-lg" data-do="pick"' + (sent ? ' disabled' : '') + '>' + icon(sent ? 'circle-notch' : 'check', sent ? 'icon-spin' : '') + (sent ? ' Escolhendo' : ' Escolher') + '</button>'
            : card
            ? '<button type="button" class="d-chosen" data-do="look" aria-label="Ver ' + esc(card.name) + ' grande">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="">' : '') + '<span><b>' + esc(D.short(card)) + '</b><small>' + (said ? esc(said.why) : UI.mana(card.mana_cost) || esc(card.type_line)) + '</small></span>' + icon('magnifying-glass-plus') + '</button>' +
              '<button type="button" class="btn btn-primary btn-lg" data-do="pick"' + (sent ? ' disabled' : '') + '>' + icon(sent ? 'circle-notch' : burning() ? 'flame' : 'check', sent ? 'icon-spin' : '') + (sent ? (burning() ? ' Queimando' : ' Escolhendo') : burning() ? ' Queimar' : ' Escolher') + '</button>'
            : state.me && state.me.auto ? '<p class="d-tip"><b>O servidor está escolhendo por você.</b> Marque uma carta para voltar.</p>'
            : said ? '<p class="d-tip"><b>Sugestão: ' + (burning() ? 'queimar ' : '') + esc(D.short(D.cards.get(best) || {})) + '.</b> <span>' + esc(said.why.charAt(0).toUpperCase() + said.why.slice(1)) + '.</span></p>'
            : burning() ? '<p class="d-tip"><b>Agora queime uma.</b> <span>Ela sai do jogo: tire a que mais ajudaria o vizinho.</span></p>'
            : state.pack.blind ? '<p class="d-tip"><b>Às cegas.</b> Escolha pela cor e pelo custo.</p>'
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
        if (phase === 'piles' && state.piles) markPile();
    }
    const burning = () => !!(state.pack && state.pack.burn && state.pack.cards.length > 1);

    /* ---------- Filtros na escolha: nada some do pacote, o que nao passa fica apagado ---------- */
    let filtersOpen = false;
    const filtering = () => build.colors.length + D.facetCount(build.facets);
    const passesPick = card => inColors(card) && D.passes(card, build.facets);
    function drawFilters() {
        const box = part('filters'), n = filtering();
        root.querySelectorAll('.dh-filter').forEach(el => {
            put(el, icon('funnel') + (n ? '<span class="num">' + n + '</span>' : ''));
            el.setAttribute('aria-pressed', !!n);
            el.setAttribute('aria-expanded', filtersOpen);
        });
        box.hidden = !filtersOpen;
        if (!filtersOpen) return;
        const list = (state.pack && !opening ? state.pack.cards : []).concat(state.pool);
        put(box, '<div class="df-head"><h3>Destacar cartas</h3>' + (n ? '<button type="button" class="btn btn-quiet btn-sm" data-do="unfilter">' + icon('x') + ' Limpar</button>' : '') + '<button type="button" class="btn btn-quiet btn-icon btn-sm" data-do="filters" aria-label="Fechar">' + icon('x') + '</button></div><p class="df-note">Só destaca: as outras ficam apagadas, e você ainda pode levar qualquer uma. Vale até você limpar.</p>' +
            '<div class="df-row"><h4>Cores que uso</h4><div class="df-chips">' + D.COLORS.map(c => '<button type="button" class="df-chip" data-color="' + c + '" aria-label="' + NAMES[c] + '" aria-pressed="' + (build.colors.indexOf(c) !== -1) + '">' + UI.mana('{' + c + '}') + '</button>').join('') + '</div></div>' + D.facetPanel(list, build.facets, state.tribes));
    }
    function dim() {
        const on = filtering() > 0;
        root.querySelectorAll('[data-pick]').forEach(el => { const card = D.cards.get(el.dataset.pick); el.classList.toggle('is-dim', on && !!card && !passesPick(card)); });
    }
    function refilter() { if (phase === 'drafting') { drawFilters(); dim(); } else paintBuild(); }

    /* ---------- Pilha ja escolhida ---------- */
    function row(card, extra) {
        return '<div class="d-row ' + (card.auto ? 'is-auto' : '') + '" data-card="' + esc(card.token) + '" data-look="' + esc(card.token) + '" tabindex="0" role="button" aria-label="' + esc(card.name) + '">' +
            '<span class="d-row-art">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="" loading="lazy">' : '') + '</span>' +
            '<span class="d-row-name">' + esc(D.short(card)) + '</span>' + (card.auto ? '<span class="d-row-auto" title="Escolhida pelo tempo">' + icon('timer') + '</span>' : '') +
            '<span class="d-row-cost">' + UI.mana(String(card.mana_cost || '').split('//')[0]) + '</span>' + (extra || '') + '</div>';
    }
    function drawPool() {
        const rivals = phase === 'piles' && OPEN_HANDS.indexOf(state.piles.kind) !== -1 && state.me ? state.seats.filter(seat => seat.position !== state.me.position) : [], theirs = rivals.find(seat => seat.position === watching), pool = theirs ? state.piles.taken[theirs.position] : state.pool, c = D.counts(pool);
        put(part('poolbtn'), icon('stack') + ' <span class="num">' + state.pool.length + '</span>');
        part('poolbtn').setAttribute('aria-label', 'Ver as ' + state.pool.length + ' cartas que você já escolheu');
        const groups = poolBy === 'order' ? [{ key: 'o', name: 'Da última para a primeira', cards: pool.slice().reverse() }] : D.group(pool, poolBy).filter(g => g.cards.length);
        const scroll = part('pool').querySelector('.d-pool-list'), top = scroll ? scroll.scrollTop : 0;
        const changed = put(part('pool'), '<div class="d-pool-head"><div class="d-pool-kind">' + D.kindLine(state.event) + '</div><div class="row row-between"><h2>' + (theirs ? 'Cartas de ' + nick(theirs) : phase === 'piles' ? 'Suas cartas' : 'Sua pilha') + ' <span class="num dim">' + pool.length + '</span></h2>' +
            '<button type="button" class="btn btn-quiet btn-icon btn-sm d-sheet-x" data-do="sheet-close" aria-label="Fechar">' + icon('x') + '</button></div>' +
            (rivals.length ? '<div class="d-seg d-hands" role="group" aria-label="De quem"><button type="button" data-hand="" aria-pressed="' + !theirs + '">Suas</button>' + rivals.map(seat => '<button type="button" data-hand="' + seat.position + '" aria-pressed="' + (theirs === seat) + '">' + (rivals.length > 1 ? '' : 'De ') + nick(seat) + '</button>').join('') + '</div>' : '') +
            D.colorBar(pool) + D.curve(pool) + D.split(c, c.lands) +
            '<div class="d-seg" role="group" aria-label="Agrupar por">' + [['cost', 'Custo'], ['color', 'Cor'], ['order', 'Ordem']].map(o => '<button type="button" data-poolby="' + o[0] + '" aria-pressed="' + (poolBy === o[0]) + '">' + o[1] + '</button>').join('') + '</div></div>' +
            '<div class="d-pool-list">' + (pool.length ? groups.map(g => '<h3>' + esc(g.name) + ' <span class="num">' + g.cards.length + '</span></h3>' + g.cards.map(card => row(card)).join('')).join('')
                : '<p class="d-pool-empty">' + (theirs ? 'Ainda não levou nenhuma.' : 'As cartas que você escolher aparecem aqui.') + '</p>') + '</div>');
        if (changed && top) part('pool').querySelector('.d-pool-list').scrollTop = top;
    }
    function closeSheet() { root.classList.remove('is-sheet'); }

    /* ==================== Mesa aberta: um por vez. Pilhas abertas, Winston, grade e pacote aberto ==================== */
    const TURNS = { piles: '3 pilhas abertas', winston: '3 pilhas viradas', grid: 'uma linha ou coluna por vez', open: 'um pacote aberto para todos' };
    let chosen = -1, watching = null, pilesAt = '';
    const OPEN_HANDS = ['piles', 'grid', 'open'];      // jeitos em que todos veem o que cada um levou
    const rivalOf = () => state.me && state.seats.find(seat => seat.position !== state.me.position);
    const myTurn = () => !!state.piles && !!state.me && state.piles.turn === state.me.position;
    SKELETON.piles = '<header class="dh"><a class="btn btn-quiet btn-icon" href="/draft/" aria-label="Sair da tela (o draft continua)" title="Sair da tela (o draft continua)">' + icon('arrow-left') + '</a>' +
        '<div class="dh-title" data-r="title"></div><div class="dh-ring" data-r="ring"></div><div class="dh-clock" data-r="clock" hidden></div><div class="dh-gap" data-r="gap" hidden></div>' +
        '<button type="button" class="btn dh-pool" data-do="sheet" data-r="poolbtn"></button><button type="button" class="btn btn-quiet btn-icon dh-menu" data-do="menu" aria-label="Opções do draft" title="Opções do draft">' + icon('dots-three-vertical') + '</button></header>' +
        '<div class="d-bar"><i data-r="bar"></i></div>' +
        '<main class="d-main"><p class="dp-last" data-r="last"></p><section class="dp-table" data-r="piles" aria-label="Pilhas"></section><footer class="d-confirm" data-r="confirm"></footer></main>' +
        '<aside class="d-pool" data-r="pool" aria-label="Cartas que cada um já levou"></aside><div class="d-scrim" data-do="sheet-close"></div><div class="sr-only" aria-live="polite" data-r="live"></div>';

    function drawPiles(prev) {
        const p = state.piles, key = String(p.number), rival = rivalOf(), turn = state.seats.find(seat => seat.position === p.turn), mine = myTurn();
        noticeAuto(prev);
        if (key !== pilesAt) { pilesAt = key; chosen = -1; if (sent) clearSent(); D.hidePreview(); part('live').textContent = mine ? 'Sua vez.' : 'Vez de ' + turn.nickname + '.'; }
        put(part('title'), '<b>' + (mine ? 'Sua vez' : 'Vez de ' + nick(turn)) + '</b><small>' + (p.kind === 'grid' ? 'Grade ' + p.grid + ' de ' + p.grids : p.kind === 'open' ? 'Pacote ' + p.pack + ' de ' + p.packs : p.left ? plural(p.left, 'carta no monte', 'cartas no monte') : 'O monte acabou') + '</small>');
        put(part('ring'), state.seats.map(seat => '<span class="dh-seat ' + (seat.position === (state.me || {}).position ? 'is-me ' : '') + (seat.position === p.turn ? '' : 'is-idle ') + (!seat.is_bot && !seat.online ? 'is-off' : '') + '" title="' + nick(seat) + ': ' + plural(seat.picks, 'carta', 'cartas') + '">' +
            UI.avatar(seat, 'sm') + '<i class="num">' + seat.picks + '</i><small>' + (seat.position === (state.me || {}).position ? 'Você' : nick(seat)) + '</small></span>').join(''));
        if (p.kind !== 'piles') { drawBoard(prev); return; }
        const last = p.last, who = last && state.seats.find(seat => seat.position === last.seat);
        put(part('last'), last ? '<b>' + (who === me() ? 'Você levou' : nick(who) + ' levou') + '</b> ' + esc(last.names.map(name => name.split(' // ')[0]).join(', ')) + '. ' + (p.left ? 'Cada pilha ganhou uma carta.' : '') : '<b>Leve uma pilha inteira.</b> As outras ganham mais uma carta e ficam para ' + nick(rival) + '.');
        const before = prev && prev.piles ? new Set([].concat(...prev.piles.piles).map(card => card.token)) : null;
        const fresh = put(part('piles'), p.piles.map((pile, i) => '<div class="dp-col' + (pile.length ? '' : ' is-empty') + '" data-pile="' + i + '"><h3><span>Pilha ' + (i + 1) + '</span><span class="num">' + (pile.length ? plural(pile.length, 'carta', 'cartas') : 'vazia') + '</span></h3><div class="dp-pile">' +
            pile.map((card, n) => '<button type="button" class="dc' + (before && !before.has(card.token) ? ' is-new' : '') + '" style="--at:' + n + '" data-card="' + esc(card.token) + '" aria-label="' + esc(card.name) + ', pilha ' + (i + 1) + '">' + D.face(card) + '</button>').join('') + '</div></div>').join(''));
        if (fresh) fitPiles();
        markPile();
        drawPool();
    }
    /* Cartas em cascata: o nome de todas a vista, e a de cima inteira */
    function fitPiles() {
        const host = part('piles');
        if (!host || !state.piles) return;
        if (state.piles.kind !== 'piles') { fitBoard(); return; }
        const small = window.innerWidth <= 760, most = Math.max(1, ...state.piles.piles.map(pile => pile.length));
        const colW = (host.clientWidth - (small ? 76 : 186)) / 3, H = host.clientHeight - (small ? 64 : 78);
        const strip = small ? 22 : 34;
        const w = Math.max(small ? 78 : 120, Math.min(250, colW, (H - strip * (most - 1)) / 1.394));
        const step = most > 1 ? Math.max(strip, Math.min(w * .42, (H - w * 1.394) / (most - 1))) : 0;
        host.style.setProperty('--cw', Math.floor(w) + 'px');
        host.style.setProperty('--step', Math.floor(step) + 'px');
        host.style.setProperty('--ch', Math.ceil(w * 1.394 + step * (most - 1)) + 'px');
    }
    function markPile() {
        if (state.piles.kind !== 'piles') { markBoard(); return; }
        const p = state.piles, mine = myTurn(), pile = chosen >= 0 ? p.piles[chosen] : null, turn = state.seats.find(seat => seat.position === p.turn);
        root.querySelectorAll('[data-pile]').forEach(el => el.classList.toggle('is-on', Number(el.dataset.pile) === chosen));
        part('piles').classList.toggle('is-mine', mine);
        part('piles').classList.toggle('is-gone', !!sent);
        put(part('confirm'), waitingTurn('As pilhas que sobrarem crescem para você.')
            || (pile && pile.length ? '<p class="d-tip"><b>Pilha ' + (chosen + 1) + ':</b> <span>' + esc(pile.map(D.short).join(', ')) + '</span></p><button type="button" class="btn btn-primary btn-lg" data-do="take"' + (sent ? ' disabled' : '') + '>' + icon(sent ? 'circle-notch' : 'check', sent ? 'icon-spin' : '') + (pile.length === 1 ? ' Levar 1 carta' : ' Levar ' + pile.length + ' cartas') + '</button>'
            : '<p class="d-tip"><b>Sua vez.</b> <span>Toque na pilha que você quer levar.</span></p>'));
    }
    /* A barra de baixo quando nao e a minha vez (ou o servidor esta escolhendo por mim) */
    function waitingTurn(note) {
        const turn = state.seats.find(seat => seat.position === state.piles.turn), mine = myTurn();
        const host = state.me && state.me.is_host, real = turn && !turn.is_bot && !mine;
        if (state.me && state.me.auto) return '<p class="d-tip"><b>O servidor está escolhendo por você.</b></p><button type="button" class="btn btn-primary btn-lg" data-do="wake">' + icon('hand-pointing') + ' Voltar a escolher</button>';
        return mine ? '' : '<p class="d-tip"><b>Vez de ' + nick(turn) + '.</b> <span>' + (real && !turn.online ? 'Sem conexão agora.' : note) + '</span></p>' + (real && turn.online ? '<button type="button" class="btn" data-nudge="' + turn.position + '">' + icon('bell') + ' Chamar</button>' : '') + (real && host && !turn.away && (!state.event.pick_seconds || !turn.online) ? '<button type="button" class="btn" data-push="' + turn.position + '" title="O servidor escolhe por esta pessoa até ela voltar">' + icon('fast-forward') + ' Pôr no automático</button>' : '');
    }

    /* ---------- Winston, grade e pacote aberto ---------- */
    const short = name => name.split(' // ')[0];
    const LINES = [[0, 1, 2], [3, 4, 5], [6, 7, 8], [0, 3, 6], [1, 4, 7], [2, 5, 8]];
    const lineName = i => i < 3 ? 'linha ' + (i + 1) : 'coluna ' + (i - 2);
    const lineCards = i => LINES[i].map(spot => state.piles.cells[spot]).filter(Boolean);
    function lastMove(p) {
        const last = p.last;
        if (!last) return { winston: '<b>Olhe a primeira pilha.</b> Leve, ou deixe crescer e olhe a seguinte.', grid: '<b>Leve uma linha ou uma coluna inteira.</b> Depois outra pessoa leva mais uma, e a grade troca.', open: '<b>O pacote é de todos.</b> Cada um leva uma carta, em ida e volta.' }[p.kind];
        const seat = state.seats.find(s => s.position === last.seat), own = seat === me(), names = esc(last.names.map(short).join(', '));
        const did = (mine, theirs) => '<b>' + (own ? 'Você ' + mine : nick(seat) + ' ' + theirs) + '</b> ';
        if (p.kind === 'open') return did('levou', 'levou') + names + '.';
        if (p.kind === 'grid') return did('levou', 'levou') + 'a ' + lineName(last.line) + ': ' + names + '.';
        if (last.left != null) return did('deixou', 'deixou') + 'a pilha ' + (last.left + 1) + '.';
        if (last.pile < 0) { const got = own && state.pool.length ? state.pool[state.pool.length - 1] : null; return did('pegou', 'pegou') + 'a carta de cima do monte' + (got ? ': ' + esc(D.short(got)) : ', sem ver') + '.'; }
        return did('levou', 'levou') + 'a pilha ' + (last.pile + 1) + ', com ' + plural(last.count, 'carta', 'cartas') + '.';
    }
    function drawBoard(prev) {
        const p = state.piles, mine = myTurn(), turn = state.seats.find(seat => seat.position === p.turn), host = part('piles');
        host.className = 'dt-table is-' + p.kind;
        put(part('last'), lastMove(p));
        const old = prev && prev.piles ? new Set((prev.piles.cards || []).concat((prev.piles.cells || []).filter(Boolean)).map(card => card.token)) : null;
        const isNew = card => old && !old.has(card.token) ? ' is-new' : '';
        let html;
        if (p.kind === 'grid') {
            const handle = i => { const on = p.options.indexOf(i) !== -1; return '<button type="button" class="dt-line' + (i < 3 ? ' is-row' : '') + '" data-line="' + i + '"' + (on && mine ? '' : ' disabled') + ' aria-label="Marcar a ' + lineName(i) + '">' + icon(i < 3 ? 'arrow-right' : 'arrow-down') + '</button>'; };
            html = '<div class="dt-grid"><span class="dt-corner"></span>' + [3, 4, 5].map(handle).join('') + p.cells.map((card, i) => (i % 3 ? '' : handle(i / 3)) + (card
                ? '<button type="button" class="dc' + isNew(card) + '" data-cell="' + i + '" data-card="' + esc(card.token) + '" aria-label="' + esc(card.name) + '">' + D.face(card) + '</button>' : '<span class="dt-hole"></span>')).join('') + '</div>';
        } else if (p.kind === 'open') {
            const order = p.cards.map((card, i) => ({ card: card, at: i })).sort((a, b) => D.byRarity(a.card, b.card));
            html = '<ol class="dt-next" aria-label="Ordem das próximas escolhas">' + p.next.map((at, i) => { const seat = state.seats.find(s => s.position === at); return '<li' + (i ? '' : ' class="is-now"') + ' title="' + nick(seat) + '">' + UI.avatar(seat, 'sm') + '</li>'; }).join('') + '</ol>' +
                '<div class="d-grid is-in" style="--n:' + order.length + '">' + order.map(o => '<button type="button" class="dc' + (o.card.rarity === 'rare' || o.card.rarity === 'mythic' ? ' is-rare' : '') + '" data-spot="' + o.at + '" data-card="' + esc(o.card.token) + '" aria-label="' + esc(o.card.name) + '">' + D.face(o.card) + '</button>').join('') + '</div>';
        } else {
            html = '<div class="dt-backs">' + p.sizes.map((n, i) => '<div class="dt-back' + (i === p.look ? ' is-look' : '') + (n ? '' : ' is-empty') + '"><span>' + icon(i === p.look ? 'eye' : 'cards-three') + '<b class="num">' + n + '</b></span><small>Pilha ' + (i + 1) + '</small></div>').join('') +
                '<div class="dt-back is-stack"><span>' + icon('stack') + '<b class="num">' + p.left + '</b></span><small>Monte</small></div></div>' +
                (mine ? '<div class="d-grid is-in" style="--n:' + p.cards.length + '">' + p.cards.map(card => '<button type="button" class="dc" data-look="' + esc(card.token) + '" data-card="' + esc(card.token) + '" aria-label="' + esc(card.name) + '">' + D.face(card) + '</button>').join('') + '</div>'
                    : '<div class="dt-wait">' + UI.avatar(turn, 'lg') + '<h2>' + nick(turn) + ' está olhando a pilha ' + (p.look + 1) + '</h2><p class="muted">Você só vê quantas cartas há em cada pilha. As que ficarem crescem para você.</p></div>');
        }
        put(host, html);
        fitBoard();
        markBoard();
        drawPool();
    }
    function fitBoard() {
        const host = part('piles'), p = state.piles, small = window.innerWidth <= 760;
        if (p.kind === 'grid') {
            const side = small ? 34 : 44, gap = small ? 8 : 12, W = host.clientWidth - (small ? 16 : 48) - side - gap * 3, H = host.clientHeight - (small ? 16 : 28) - side - gap * 3;
            const w = Math.min(W / 3, 250, small ? 999 : Math.max(124, H / 3 / 1.394));
            host.style.setProperty('--cw', Math.floor(w) + 'px'); host.style.setProperty('--side', side + 'px'); host.style.setProperty('--gap', gap + 'px');
            return;
        }
        fit();
    }
    function markBoard() {
        const p = state.piles, mine = myTurn(), host = part('piles'), on = chosen < 0 ? [] : p.kind === 'grid' ? LINES[chosen] : [chosen];
        part('confirm').classList.toggle('is-two', p.kind === 'winston' && mine && !!p.can_pass);
        host.classList.toggle('is-mine', mine);
        host.classList.toggle('is-gone', !!sent);
        host.classList.toggle('has-on', on.length > 0);
        host.querySelectorAll('[data-cell],[data-spot]').forEach(el => el.classList.toggle('is-on', on.indexOf(Number(el.dataset.cell || el.dataset.spot)) !== -1));
        host.querySelectorAll('[data-line]').forEach(el => el.setAttribute('aria-pressed', Number(el.dataset.line) === chosen));
        const go = (index, text, name, main) => '<button type="button" class="btn btn-lg' + (main ? ' btn-primary' : '') + '" data-take="' + index + '"' + (sent ? ' disabled' : '') + '>' + icon(sent && sent.index === index ? 'circle-notch' : name, sent && sent.index === index ? 'icon-spin' : '') + ' ' + text + '</button>';
        const wait = waitingTurn({ winston: 'As pilhas que ficarem crescem para você.', grid: p.first ? 'Depois dessa escolha vem mais uma na mesma grade.' : 'Depois dessa escolha a grade troca.', open: 'As cartas que sobrarem seguem na mesa.' }[p.kind]);
        let html;
        if (p.kind === 'winston') html = '<p class="d-tip"><b>Pilha ' + (p.look + 1) + '.</b> <span>' + (p.blind ? 'É a última: deixando, você leva a carta de cima do monte, sem ver.' : p.can_pass ? 'Se deixar, ela ganha uma carta e você olha a próxima.' : 'É a única que sobrou.') + '</span></p>' +
            (p.can_pass ? go(1, p.blind ? 'Pegar do monte' : 'Deixar', p.blind ? 'stack' : 'arrow-right') : '') + go(0, p.cards.length === 1 ? 'Levar 1 carta' : 'Levar ' + p.cards.length + ' cartas', 'check', true);
        else if (p.kind === 'grid') html = chosen < 0 ? '<p class="d-tip"><b>Sua vez.</b> <span>Toque numa seta para marcar a linha ou a coluna.</span></p>'
            : '<p class="d-tip"><b>' + lineName(chosen).replace(/^./, c => c.toUpperCase()) + ':</b> <span>' + esc(lineCards(chosen).map(D.short).join(', ')) + '</span></p>' + go(chosen, 'Levar ' + plural(lineCards(chosen).length, 'carta', 'cartas'), 'check', true);
        else {
            const card = chosen >= 0 && p.cards[chosen];
            html = card ? '<button type="button" class="d-chosen" data-look="' + esc(card.token) + '" aria-label="Ver ' + esc(card.name) + ' grande">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="">' : '') + '<span><b>' + esc(D.short(card)) + '</b><small>' + (UI.mana(card.mana_cost) || esc(card.type_line)) + '</small></span>' + icon('magnifying-glass-plus') + '</button>' + go(chosen, 'Levar', 'check', true)
                : '<p class="d-tip"><b>Sua vez.</b> <span>Toque na carta que você quer levar.</span></p>';
        }
        put(part('confirm'), wait || html);
    }
    function canTake(index) {
        const p = state.piles;
        return p.kind === 'piles' ? !!(p.piles[index] && p.piles[index].length) : p.kind === 'winston' ? index === 0 || index === 1 && p.can_pass : p.kind === 'grid' ? p.options.indexOf(index) !== -1 : !!p.cards[index];
    }
    function take(index) {
        if (!myTurn() || sent || !canTake(index)) return;
        if (state.piles.kind !== 'winston') chosen = index;
        sent = { key: pilesAt, index: index, timer: setTimeout(() => { clearSent(); fetchState(); if (phase === 'piles') markPile(); }, 6000) };
        markPile();
        send({ type: 'take', pile: index, number: state.piles.number });
    }

    /* ---------- Relogio ---------- */
    function tick() {
        if (!state) return;
        const clock = $('[data-r="clock"]'), bar = $('[data-r="bar"]');
        if (state.event.paused_by) { if (clock) clock.hidden = true; return; }
        root.querySelectorAll('[data-until]').forEach(el => {
            const until = Number(el.dataset.until), rest = until ? Math.max(0, Math.ceil((until - Date.now() - skew) / 1000)) : 0;
            el.textContent = !until ? '' : rest >= 60 ? Math.floor(rest / 60) + ':' + String(rest % 60).padStart(2, '0') : rest + ' s';
        });
        if (!clock) return;
        const turn = phase === 'piles' && myTurn() ? state.piles : null, deadline = phase === 'building' ? state.build_deadline : turn ? turn.deadline : state.pack && state.pack.deadline;
        const gap = $('[data-r="gap"]');
        if (gap) gap.hidden = !!deadline;
        if (!deadline) { clock.hidden = true; if (bar) bar.style.transform = 'scaleX(0)'; return; }
        const left = Math.max(0, deadline - (Date.now() + skew)), seconds = Math.ceil(left / 1000);
        clock.hidden = false;
        const text = seconds >= 60 ? Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0') : String(seconds);
        put(clock, icon('timer') + '<b class="num">' + text + '</b>');
        clock.classList.toggle('is-low', seconds <= (phase === 'building' ? 60 : 10));
        if (phase === 'building' && !(me() && me().deck_ready)) [300, 60].forEach(mark => {
            if (seconds > mark || seconds < mark - 5 || build.warned === mark) return;
            build.warned = mark;
            UI.toast((mark === 60 ? 'Falta 1 minuto' : 'Faltam 5 minutos') + ' para montar. Se o tempo acabar, o servidor fecha o deck.', 'info', 6000);
        });
        const whole = turn ? turn.seconds : state.pack && state.pack.seconds;
        if (bar && phase !== 'building' && whole) bar.style.transform = 'scaleX(' + Math.min(1, left / 1000 / whole).toFixed(4) + ')';
        if (seconds === 0 && Date.now() - (tick.asked || 0) > 3000) { tick.asked = Date.now(); if (tick.zero) fetchState(); tick.zero = true; }
        if (seconds > 0) tick.zero = false;
    }
    setInterval(tick, 250);

    /* ==================== Montar o deck ==================== */
    const build = { main: [], leader: '', basics: zero(), dirty: false, timer: 0, inflight: '', undo: [], loaded: false, tab: 'main', colors: [], kinds: [], facets: {}, more: false, find: '', pairs: null, asked: false,
        autoLands: load('terrenos', null), full: pref('inteiras', false), warned: 0 };
    function zero() { return { W: 0, U: 0, B: 0, R: 0, G: 0 }; }
    const snap = () => JSON.stringify({ main: build.main.slice().sort(), basics: build.basics, leader: build.leader });
    const snapOf = value => JSON.stringify({ main: (value.main || []).slice().sort(), basics: Object.assign(zero(), value.basics), leader: value.commander || '' });
    const leaderCard = () => (isCmd() && build.leader && D.cards.get(build.leader)) || null;
    const legal = card => { const head = leaderCard(); return !head || String(card.identity || '').split('').every(c => head.identity.indexOf(c) !== -1); };
    const basicsTotal = () => D.COLORS.reduce((sum, c) => sum + build.basics[c], 0);
    const mainCards = () => { const on = new Set(build.main); return state.pool.filter(card => on.has(card.token)); };
    /* Tamanho do deck, terrenos e o que costuma funcionar em cada um */
    const RULES = { 40: { spells: 23, lands: 17, creatures: [14, 18], cheap: 5, removal: 2 }, 60: { spells: 35, lands: 24, creatures: [20, 28], cheap: 8, removal: 3 } };
    const min = () => isCmd() ? 60 : 40, rule = () => RULES[min()];

    SKELETON.building = '<header class="dh"><a class="btn btn-quiet btn-icon" href="/draft/" aria-label="Sair da tela (o deck fica guardado)" title="Sair da tela (o deck fica guardado)">' + icon('arrow-left') + '</a>' +
        '<div class="dh-title" data-r="title"></div><div class="dh-tools" data-r="tools"></div><div class="dh-clock" data-r="clock" hidden></div><button type="button" class="btn btn-quiet btn-icon dh-menu" data-do="menu" aria-label="Opções do draft" title="Opções do draft">' + icon('dots-three-vertical') + '</button></header>' +
        '<div class="db-tabs" role="tablist" data-r="tabs"></div>' +
        '<main class="db-main"><section class="db-zone" data-zone="main" aria-label="No deck"><div class="db-zone-head" data-r="mainhead"></div><div class="db-body" data-r="main"></div></section>' +
        '<section class="db-zone" data-zone="side" aria-label="Fora do deck"><div class="db-zone-head" data-r="sidehead"></div><div class="db-filter"><div class="db-chips" data-r="chips"></div>' +
        '<label class="input-icon">' + icon('magnifying-glass') + '<input type="search" class="input" data-find placeholder="Nome ou tipo" aria-label="Buscar nas suas cartas"></label></div><div class="df-inline" data-r="facets" hidden></div><div class="db-body" data-r="side"></div></section></main>' +
        '<aside class="db-side" data-r="panel"></aside><footer class="db-ready" data-r="ready"></footer>';

    function drawBuilding(prev) {
        const server = state.build;
        if (!build.loaded) {
            build.loaded = true;
            build.undo = load('undo', []);
            const draft = load('build', null);     // rascunho que nao chegou ao servidor
            if (draft) { build.main = draft.main; build.leader = draft.leader || ''; build.basics = Object.assign(zero(), draft.basics); build.dirty = true; clean(); pushBuild(true); }
            else if (server) adopt(server);
            // Terrenos sozinhos ate a pessoa mexer neles
            if (build.autoLands === null) build.autoLands = !basicsTotal();
        } else if (server) {
            if (snapOf(server) === snap()) saved();
            else if (!build.dirty) { adopt(server); if (build.auto && server.auto) { const kind = build.auto; build.auto = false; build.tab = 'main'; UI.toast(kind === 'complete' ? 'Deck completo, com as suas cartas dentro. Confira o que entrou.' : 'Deck montado. Se não gostar, toque em Desfazer.', 'ok'); } }
        }
        paintBuild(prev);
        drawHalves();
        drawGift();
        drawSwap();
        if (state.golden_pack) once1('dourado', state.event.config.same ? 'O pacote ' + state.golden_pack + ' de vocês era o dourado: só raras e míticas.' : 'Um dos seus pacotes era o dourado: o de número ' + state.golden_pack + ' veio só com raras e míticas.');
    }
    function adopt(server) { build.main = (server.main || []).slice(); build.leader = server.commander || ''; build.basics = Object.assign(zero(), server.basics); clean(); }
    /* Presente de grego: a carta recebida nao sai do deck */
    const gifted = () => (state.gift && state.gift.done && state.gift.token) || '';
    function clean() { const pool = new Set(state.pool.map(card => card.token)); if (!pool.has(build.leader)) build.leader = ''; build.main = build.main.filter((token, i, all) => pool.has(token) && token !== build.leader && all.indexOf(token) === i); if (gifted() && build.main.indexOf(gifted()) === -1) build.main.push(gifted()); }
    function saved() { build.dirty = false; build.inflight = ''; save('build', null); }

    function change(edit, keep) {
        if (me() && me().deck_ready) return;
        if (!keep) { build.undo.push({ main: build.main.slice(), basics: { ...build.basics }, leader: build.leader }); if (build.undo.length > 40) build.undo.shift(); save('undo', build.undo); }
        edit();
        if (build.autoLands && !keep) build.basics = autoBasics();
        build.dirty = true;
        save('build', { main: build.main, basics: build.basics, leader: build.leader });
        paintBuild();
        clearTimeout(build.timer);
        build.timer = setTimeout(pushBuild, 450);
    }
    /* 17 terrenos ao todo, 24 no Commander (ou o que o deck pronto ja usa), repartidos pelas cores das cartas */
    function autoBasics() {
        const main = mainCards(), own = main.filter(D.isLand).length, now = basicsTotal() + own;
        const usual = rule().lands, head = leaderCard();
        const need = Math.max(0, (Math.abs(now - usual) <= 1 ? now : usual) - own), out = D.suggestBasics(main, main.length + need);
        // So cartas sem cor ate aqui: valem as cores marcadas no filtro
        if (head) { const own2 = head.identity.split(''), lost = D.COLORS.filter(c => own2.indexOf(c) === -1).reduce((sum, c) => { const n = out[c]; out[c] = 0; return sum + n; }, 0); out[own2[0]] += lost; if (main.length && !D.COLORS.some(c => out[c])) own2.forEach((c, i) => { out[c] = Math.floor(need / own2.length) + (i < need % own2.length ? 1 : 0); }); }
        else if (main.length && !D.COLORS.some(c => out[c])) build.colors.forEach((c, i) => { out[c] = Math.floor(need / build.colors.length) + (i < need % build.colors.length ? 1 : 0); });
        return out;
    }
    function pushBuild(force) {
        clearTimeout(build.timer);
        if (!build.dirty || !state || state.event.status !== 'building') return;
        const now = snap();
        if (build.inflight === now && force !== true) return;
        build.inflight = now;
        send({ type: 'build', main: build.main, basics: build.basics, ...(isCmd() ? { commander: build.leader } : {}) });
        // Sem confirmacao, manda de novo
        build.timer = setTimeout(() => { build.inflight = ''; pushBuild(true); }, 5000);
    }

    const plain = text => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const KINDS = { creature: ['Criaturas', card => D.isCreature(card)], spell: ['Mágicas', card => !D.isCreature(card) && !D.isLand(card)], removal: ['Remoção', card => card.role === 'removal'] };
    // Terreno passa se ajuda alguma cor marcada (ou se nao gera cor nenhuma)
    const inColors = card => !build.colors.length || (D.isLand(card) ? !card.makes || build.colors.some(c => card.makes.indexOf(c) !== -1) : D.castable(card, build.colors));
    const fits = card => legal(card) && inColors(card) && D.passes(card, build.facets) && (!build.kinds.length || build.kinds.some(k => KINDS[k][1](card))) && plain(card.name + ' ' + card.type_line).indexOf(plain(build.find).trim()) !== -1;
    /* As mais fortes da pilha, pela conta do servidor: so aparecem com as dicas ligadas */
    function strong() {
        if (!tipsOn) return new Set();
        const list = state.pool.filter(card => !D.isLand(card)).sort((a, b) => (b.score || 0) - (a.score || 0));
        return new Set(list.slice(0, Math.max(6, Math.round(list.length / 6))).map(card => card.token));
    }

    function stack(cards, where, stars) {
        const locked = me() && me().deck_ready, groups = D.group(cards, buildBy).filter(g => g.cards.length || (buildBy === 'cost' && !build.full));
        return groups.map(g => '<div class="db-col ' + (g.cards.length ? '' : 'is-empty') + '"><h3>' + esc(g.name) + ' <span class="num">' + (g.cards.length || '') + '</span></h3><div class="db-pile">' +
            g.cards.map(card => '<div class="db-card dc" tabindex="0" role="button" ' + (locked ? '' : 'draggable="true" ') + 'data-card="' + esc(card.token) + '" data-move="' + esc(card.token) + '" aria-label="' + esc(card.name) + (where === 'main' ? ', tirar do deck' : ', pôr no deck') + '">' + D.face(card) +
                (stars.has(card.token) ? '<span class="db-star" title="Uma das mais fortes da sua pilha">' + icon('star') + '</span>' : '') + (card.token === gifted() ? '<span class="db-locked" title="Presente de ' + esc(state.gift.from) + ': não sai do deck">' + icon('lock') + '</span>' : '') + '</div>').join('') + '</div></div>').join('');
    }
    function rows(cards, where, stars) {
        return D.group(cards, buildBy).filter(g => g.cards.length).map(g => '<h3>' + esc(g.name) + ' <span class="num">' + g.cards.length + '</span></h3>' + g.cards.map(card =>
            row(card, (stars.has(card.token) ? '<span class="db-star" title="Uma das mais fortes da sua pilha">' + icon('star') + '</span>' : '') +
                (card.token === gifted() ? '<span class="db-locked">' + icon('lock') + '</span>' : '') + '<button type="button" class="btn btn-icon btn-sm" data-move="' + esc(card.token) + '" aria-label="' + (where === 'main' ? 'Tirar do deck' : 'Pôr no deck') + '">' + icon(where === 'main' ? 'minus' : 'plus') + '</button>')).join('')).join('');
    }

    /* Deck vazio: por onde comecar. As combinacoes vem do servidor, com esta pilha */
    /* Commander: antes de tudo, quem comanda. As cores dele decidem o que cabe */
    const leaderList = () => state.pool.filter(card => card.leader).map(card => ({ card: card, fit: state.pool.filter(other => other !== card && !D.isLand(other) && String(other.identity || '').split('').every(c => card.identity.indexOf(c) !== -1)).length })).sort((a, b) => b.fit + (b.card.score || 0) / 3 - 12 * Math.max(0, b.card.identity.length - 2) - (a.fit + (a.card.score || 0) / 3 - 12 * Math.max(0, a.card.identity.length - 2)));
    function leaderCards(attr, on) {
        return '<div class="dl-grid">' + leaderList().map(item => '<button type="button" class="dl' + (item.card.token === on ? ' is-on' : '') + '" ' + attr + '="' + esc(item.card.token) + '"><span class="dc" data-card="' + esc(item.card.token) + '">' + D.face(item.card) + '</span><b>' + esc(D.short(item.card)) + '</b><small>' + UI.pips(item.card.identity) + ' ' + plural(item.fit, 'carta cabe', 'cartas cabem') + '</small></button>').join('') + '</div>';
    }
    function pickLeader() {
        D.dialog('Trocar de comandante', '<p class="muted m0">As cartas que não couberem nas cores do novo comandante voltam para a sua pilha.</p>' + leaderCards('data-act="lead" data-token', build.leader), { lead: button => setLeader(button.dataset.token) }, 'is-wide');
    }
    function setLeader(token) {
        const card = D.cards.get(token);
        if (!card || !card.leader) return;
        change(() => {
            build.leader = token;
            build.main = build.main.filter(t => t !== token && legal(D.cards.get(t) || {}));
            D.COLORS.forEach(c => { if (card.identity.indexOf(c) === -1) build.basics[c] = 0; });
            build.colors = [];
        });
        build.tab = 'side';
        paintBuild();
    }
    function firstSteps() {
        if (isCmd() && !leaderCard()) return '<div class="db-start"><h3>Quem vai comandar?</h3><p>Toque numa lenda da sua pilha. O deck só pode ter cartas das cores dela, então veja também quantas das suas cartas cabem: de 30 para cima dá um bom deck.</p>' + leaderCards('data-lead', '') + '</div>';
        if (isCmd()) return '<div class="db-start"><h3>Agora o deck de ' + esc(D.short(leaderCard())) + '</h3><p>Ao lado estão só as cartas que cabem nas cores dele. Escolha umas 35: os terrenos entram sozinhos. Se preferir, o servidor completa por você.</p><div class="row"><button type="button" class="btn btn-lg" data-do="complete">' + icon('magic-wand') + ' Montar com este comandante</button></div></div>';
        if (!build.pairs) return '<div class="db-start"><p class="db-empty">Vendo quais cores rendem mais com as suas cartas.</p></div>';
        const gift = gifted() && D.cards.get(gifted());
        return '<div class="db-start">' + (gift ? '<div class="db-gift" data-card="' + esc(gift.token) + '">' + (gift.image ? '<img src="' + esc(UI.art(gift.image)) + '" alt="">' : '') + '<p><b>Presente de ' + esc(state.gift.from) + ': ' + esc(D.short(gift)) + '</b>Essa carta já está no deck e não pode sair.</p></div>' : '') + '<h3>Comece pelas cores</h3><p>Estas são as combinações mais fortes da sua pilha. Veja as cartas e escolha você, ou deixe o servidor montar. Tudo pode ser desfeito.</p><div class="db-pairs">' + build.pairs.map(p =>
            '<article class="db-pair"><div class="db-pair-art">' + p.best.map(token => { const card = D.cards.get(token); return card ? '<span data-card="' + esc(token) + '">' + (card.image ? '<img src="' + esc(UI.art(card.image)) + '" alt="">' : '') + '<small>' + esc(D.short(card)) + '</small></span>' : ''; }).join('') + '</div>' +
            '<h4>' + p.colors.split('').map(c => UI.mana('{' + c + '}', 'mana-lg')).join('') + ' ' + p.colors.split('').map(c => NAMES[c]).join(' e ') + (p.first ? '<em>Sugestão</em>' : '') + '</h4>' +
            '<p>' + (p.missing ? (p.missing === 1 ? 'Falta 1 carta' : 'Faltam ' + p.missing + ' cartas') + ' para fechar o deck' : p.playables + ' cartas para escolher') + '. No deck: ' + plural(p.creatures, 'criatura', 'criaturas') + ' e ' + plural(p.removal, 'remoção', 'remoções') + '.</p>' +
            '<div class="row"><button type="button" class="btn btn-sm grow" data-see="' + p.colors + '">Ver as cartas</button><button type="button" class="btn btn-sm grow" data-use="' + p.colors + '">Montar assim</button></div></article>').join('') + '</div></div>';
    }

    /* Como o deck esta: o que ja ha contra o que costuma funcionar em 40 cartas */
    function checkup(main, lands, done) {
        const r = rule();
        const c = D.counts(main), spells = main.filter(card => !D.isLand(card)), have = D.COLORS.filter(x => build.basics[x]);
        main.filter(D.isLand).forEach(card => String(card.makes || '').split('').forEach(x => { if (have.indexOf(x) === -1 && D.COLORS.indexOf(x) !== -1) have.push(x); }));
        const cheap = spells.filter(card => (card.cmc || 0) <= 2).length, removal = spells.filter(card => card.role === 'removal').length, lost = have.length ? spells.filter(card => !D.castable(card, have)).length : 0;
        const line = (name, value, ok, note) => '<li class="' + (ok ? 'is-ok' : done ? 'is-off' : '') + '">' + icon(ok ? 'check-circle' : done ? 'warning-circle' : 'circle') + '<span>' + name + '<small>' + note + '</small></span><b class="num">' + value + '</b></li>';
        return '<ul class="db-check">' +
            line('Criaturas', c.creatures, c.creatures >= r.creatures[0] && c.creatures <= r.creatures[1], 'o comum é de ' + r.creatures[0] + ' a ' + r.creatures[1]) +
            line('Custo até 2', cheap, cheap >= r.cheap, 'pelo menos ' + r.cheap + ', para não ficar parado') +
            line('Remoção', removal, removal >= r.removal, 'tira criatura do caminho') +
            line('Terrenos', c.lands + lands, Math.abs(c.lands + lands - r.lands) <= 1, 'o comum é ' + r.lands) +
            (lost ? line('Sem mana para jogar', lost, false, 'o deck não tem terreno dessa cor') : '') + '</ul>';
    }

    /* ---------- Movimento: a carta voa de um lado para o outro e as vizinhas se ajeitam ---------- */
    function places() {
        const out = new Map();
        if (!D.calm.matches) root.querySelectorAll('.db-body [data-move].db-card').forEach(el => { const r = el.getBoundingClientRect(); if (r.width) out.set(el.dataset.move, { x: r.left, y: r.top, w: r.width, zone: el.closest('.db-zone').dataset.zone }); });
        return out;
    }
    function glide(old) {
        if (!old.size) return;
        const ease = 'cubic-bezier(.2, .8, .2, 1)', spots = [];
        root.querySelectorAll('.db-body .db-card').forEach(el => { const r = el.getBoundingClientRect(); if (r.width) spots.push({ el: el, r: r, was: old.get(el.dataset.move), zone: el.closest('.db-zone').dataset.zone }); });
        let flying = 0;
        spots.forEach(s => {
            if (!s.was) { s.el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: 160 }); return; }
            const dx = s.was.x - s.r.left, dy = s.was.y - s.r.top;
            if (s.was.zone === s.zone) {
                if (Math.abs(dx) + Math.abs(dy) > 1) s.el.animate([{ transform: 'translate(' + dx + 'px,' + dy + 'px)' }, { transform: 'none' }], { duration: 220, easing: ease });
                return;
            }
            // Atravessa a tela por cima de tudo: as duas areas rolam e cortariam a carta no caminho
            const wait = Math.min(flying++, 30) * 16, ghost = s.el.cloneNode(true);
            ghost.removeAttribute('data-card'); ghost.removeAttribute('data-move'); ghost.className = 'dc db-ghost'; ghost.setAttribute('aria-hidden', 'true'); ghost.tabIndex = -1;
            ghost.style.cssText = 'left:' + s.r.left + 'px;top:' + s.r.top + 'px;width:' + s.r.width + 'px';
            root.appendChild(ghost);
            s.el.animate([{ opacity: 0 }, { opacity: 0 }], { duration: 300 + wait });
            const run = ghost.animate([{ transform: 'translate(' + dx + 'px,' + dy + 'px) scale(' + (s.was.w / s.r.width).toFixed(3) + ')' }, { transform: 'translate(' + dx * .4 + 'px,' + (dy * .4 - 18) + 'px) scale(1.06)', offset: .55 }, { transform: 'none' }], { duration: 300, delay: wait, easing: ease, fill: 'backwards' });
            run.onfinish = run.oncancel = () => ghost.remove();
        });
    }

    function paintBuild() {
        if (phase !== 'building') return;
        const small = window.innerWidth <= 760;
        const MIN = min(), CMD = isCmd(), head = leaderCard();
        const main = mainCards(), on = new Set(build.main.concat(head ? [build.leader] : [])), side = state.pool.filter(card => !on.has(card.token));
        const lands = basicsTotal(), total = main.length + lands + (head ? 1 : 0), missing = MIN - total, mine = me(), ready = !!(mine && mine.deck_ready);
        const bare = !main.some(card => card.token !== gifted());
        if (bare && !CMD && !build.asked && !ready) { build.asked = true; send({ type: 'advice' }); }
        const stars = strong(), shown = side.filter(fits), old = places();
        root.classList.toggle('is-ready', ready);
        root.classList.toggle('is-bare', bare);
        root.dataset.tab = build.tab;

        put(part('title'), '<b>Monte o seu deck</b><small>' + (build.dirty ? 'Guardando' : 'Guardado') + '</small>');
        const press = (act, name, text, on_, title) => '<button type="button" class="btn btn-sm d-lamp" data-do="' + act + '" aria-pressed="' + on_ + '" title="' + title + '">' + icon(name) + '<span class="wide"> ' + text + '</span></button>';
        put(part('tools'), '<div class="d-seg" role="group" aria-label="Agrupar por">' + Object.keys(D.GROUPS).map(key => '<button type="button" data-buildby="' + key + '" aria-pressed="' + (buildBy === key) + '">' + D.GROUPS[key].label + '</button>').join('') + '</div>' +
            (small ? '' : press('full', 'grid-four', 'Cartas inteiras', build.full, 'Mostrar cada carta inteira, sem empilhar')) +
            press('stars', 'lightbulb', 'Dicas', tipsOn, 'Marca as cartas mais fortes da sua pilha. É uma conta com o texto e o custo da carta, não estatística de partidas') +
            '<button type="button" class="btn btn-sm" data-do="undo" title="Desfazer a última mudança (Ctrl+Z)"' + (build.undo.length && !ready ? '' : ' disabled') + '>' + icon('arrow-counter-clockwise') + '<span class="wide"> Desfazer</span></button>' +
            (state.halves && !ready ? '<button type="button" class="btn btn-sm" data-do="halves-open">' + icon('swap') + ' Trocar as metades</button>' : '') +
            '<button type="button" class="btn btn-sm db-auto" data-do="auto"' + (ready ? ' disabled' : '') + '>' + icon('magic-wand') + ' Montar para mim</button>');
        const banned = head ? side.filter(card => !legal(card)).length : 0;
        put(part('tabs'), [['main', 'Deck', total], ['side', 'Sua pilha', side.length - banned], ['info', 'Terrenos', null]].map(t => '<button type="button" role="tab" data-tab="' + t[0] + '" aria-selected="' + (build.tab === t[0]) + '">' + t[1] + (t[2] == null ? '' : ' <span class="num">' + t[2] + '</span>') + '</button>').join(''));

        put(part('mainhead'), '<h2>No deck <span class="num">' + total + '</span></h2>' + (head ? '<span class="db-head" data-card="' + esc(head.token) + '">' + icon('crown-simple') + esc(D.short(head)) + '</span>' : '') + (lands ? '<span class="db-lands">' + D.COLORS.filter(c => build.basics[c]).map(c => '<span title="' + D.BASICS[c] + '"><b class="num">' + build.basics[c] + '</b>' + UI.mana('{' + c + '}') + '</span>').join('') + '</span>' : '') +
            (!bare && !ready ? '<button type="button" class="btn btn-quiet btn-sm" data-do="empty">' + icon('broom') + ' Esvaziar</button>' : ''));
        const hidden = side.length - shown.length - banned;
        put(part('sidehead'), '<h2>Sua pilha <span class="num">' + (side.length - banned) + '</span></h2>' + (banned ? '<span class="db-hidden">' + plural(banned, 'carta fora', 'cartas fora') + ' das cores do comandante</span>' : '') + (hidden ? '<span class="db-hidden">' + plural(hidden, 'escondida', 'escondidas') + ' pelo filtro <button type="button" class="btn btn-quiet btn-sm" data-do="unfilter">' + icon('x') + ' Limpar</button></span>' : ''));
        put(part('chips'), D.COLORS.filter(c => !head || head.identity.indexOf(c) !== -1).map(c => '<button type="button" class="db-chip" data-color="' + c + '" aria-pressed="' + (build.colors.indexOf(c) !== -1) + '" title="Mostrar só o que dá para jogar com as cores marcadas" aria-label="' + NAMES[c] + '">' + UI.mana('{' + c + '}') + '<span class="num">' + side.filter(card => legal(card) && !D.isLand(card) && D.colorsOf(card).indexOf(c) !== -1).length + '</span></button>').join('') + '<span class="db-chips-gap"></span>' +
            Object.keys(KINDS).map(k => '<button type="button" class="db-chip" data-kind="' + k + '" aria-pressed="' + (build.kinds.indexOf(k) !== -1) + '">' + KINDS[k][0] + '</button>').join('') +
            '<button type="button" class="db-chip db-more" data-do="more" aria-expanded="' + build.more + '" aria-pressed="' + !!D.facetCount(build.facets) + '">' + icon('funnel') + ' Mais filtros' + (D.facetCount(build.facets) ? '<span class="num">' + D.facetCount(build.facets) + '</span>' : '') + '</button>');
        part('facets').hidden = !build.more;
        if (build.more) put(part('facets'), D.facetPanel(side, build.facets, state.tribes));

        let changed = false;
        const zone = (name, list, empty) => {
            const host = part(name), at = [host.scrollLeft, host.scrollTop], groups = D.group(list, buildBy).filter(g => g.cards.length).length;
            host.className = 'db-body ' + (!list.length ? 'is-empty' : small ? 'is-rows' : build.full ? 'is-full' : '');
            host.style.setProperty('--n', buildBy === 'cost' ? 7 : Math.max(1, groups));
            if (put(host, list.length ? (small ? rows(list, name, stars) : stack(list, name, stars)) : empty)) { changed = true; host.scrollLeft = at[0]; host.scrollTop = at[1]; }
        };
        zone('main', bare && !ready ? [] : main, ready ? '' : firstSteps());
        zone('side', shown, '<p class="db-empty">' + (side.length > banned ? 'Nenhuma carta da pilha passa por esse filtro.' : banned ? 'Tudo o que cabe nas cores do comandante já está no deck.' : 'Todas as cartas estão no deck.') + '</p>');
        if (changed) {
            if (build.follow) { const el = root.querySelector('.db-body [data-move="' + CSS.escape(build.follow) + '"]'); if (el && el.getBoundingClientRect().width && !small) el.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
            glide(old);
        }
        build.follow = '';

        const count = part('panel').querySelector('.db-count b'), before = count ? count.textContent : '', bars = [...part('panel').querySelectorAll('.d-curve i')].map(el => el.style.height);
        const auto = build.autoLands, status = CMD && !head ? 'Comece pelo comandante.' : !main.length ? 'Escolha ' + rule().spells + ' cartas. ' + (auto ? 'Os ' + rule().lands + ' terrenos entram sozinhos.' : 'Os outros ' + rule().lands + ' são terrenos.') : missing > 0 ? (missing === 1 ? 'Falta 1' : 'Faltam ' + missing) : total > MIN ? plural(total - MIN, 'a mais', 'a mais') + '. Dá para jogar, mas com ' + MIN + ' as boas aparecem mais.' : 'No ponto';
        put(part('panel'), '<div class="db-count ' + (total === MIN ? 'is-ok' : '') + '"><b class="num">' + total + '</b><span>de ' + MIN + ' cartas<small>' + status + '</small></span><i class="db-meter"><u style="width:' + Math.min(100, total / MIN * 100) + '%"></u></i></div>' +
            (CMD ? '<div class="db-block"><div class="db-block-head"><h3>Comandante</h3>' + (head && !ready && leaderList().length > 1 ? '<button type="button" class="btn btn-sm" data-do="leader">' + icon('swap') + ' Trocar</button>' : '') + '</div>' + (head ? '<div class="db-gift dl-now" data-card="' + esc(head.token) + '" data-look="' + esc(head.token) + '" role="button" tabindex="0">' + (head.image ? '<img src="' + esc(UI.art(head.image)) + '" alt="">' : '') + '<p><b>' + esc(D.short(head)) + '</b>' + UI.pips(head.identity) + '</p></div>' : '<p class="small muted m0">Toque numa lenda da sua pilha para ela comandar.</p>') + '</div>' : '') +
            '<div class="db-block">' + D.curve(main) + (main.length ? checkup(main, lands, missing <= 0) : '') + '</div>' +
            '<div class="db-block"><div class="db-block-head"><h3>Terrenos básicos</h3><label class="switch"><input type="checkbox" data-autolands' + (auto ? ' checked' : '') + (ready ? ' disabled' : '') + '><span class="switch-track"></span><span class="switch-text">Automático</span></label></div>' +
            '<div class="db-basics">' + D.COLORS.filter(c => !head || head.identity.indexOf(c) !== -1).map(color => '<div class="db-basic' + (build.basics[color] ? ' is-on' : '') + '" title="' + D.BASICS[color] + '"><button type="button" class="btn btn-icon btn-sm" data-basic="' + color + '" data-by="1" aria-label="Mais ' + D.BASICS[color] + '"' + (ready ? ' disabled' : '') + '>' + icon('plus') + '</button><span>' + UI.mana('{' + color + '}', 'mana-lg') + '<b class="num">' + build.basics[color] + '</b></span><button type="button" class="btn btn-icon btn-sm" data-basic="' + color + '" data-by="-1" aria-label="Menos ' + D.BASICS[color] + '"' + (build.basics[color] && !ready ? '' : ' disabled') + '>' + icon('minus') + '</button></div>').join('') + '</div>' +
            '<p class="small muted m0">' + (auto ? 'Acompanham as cores das cartas que você põe. Mexer aqui desliga o automático.' : 'Você está escolhendo na mão.') + '</p></div>' +
            '<div class="db-block"><h3>Na mesa</h3><div class="db-people">' + state.seats.map(seat => '<span class="db-who ' + (seat.deck_ready ? 'is-done' : '') + '" title="' + (seat === mine ? 'Você' : nick(seat)) + ': ' + (seat.deck_ready ? 'pronto' : 'montando') + '">' + UI.avatar(seat, 'sm') + icon(seat.deck_ready ? 'check-circle' : 'hourglass') + '</span>').join('') +
            '</div><p class="small muted m0">' + (() => { const slow = state.seats.filter(seat => !seat.deck_ready && seat !== mine); return slow.length ? 'Ainda montando: ' + slow.map(nick).join(', ') + '.' : 'Todos os outros já estão prontos.'; })() + '</p></div>');
        if (!D.calm.matches) {
            const now = part('panel').querySelector('.db-count b');
            if (before && now.textContent !== before) now.animate([{ transform: 'scale(1.22)' }, { transform: 'none' }], { duration: 220, easing: 'ease-out' });
            part('panel').querySelectorAll('.d-curve i').forEach((el, i) => { if (bars[i] && bars[i] !== el.style.height) el.animate([{ height: bars[i] }, { height: el.style.height }], { duration: 240, easing: 'ease-out' }); });
        }

        const slow = state.seats.filter(seat => !seat.deck_ready);
        put(part('ready'), ready
            ? '<div class="db-wait">' + icon('check-circle') + '<span><b>Seu deck está pronto.</b><small>' + (slow.length ? 'Falta: ' + slow.map(nick).join(', ') + '.' : esc(state.event.note || (CMD ? 'Preparando a mesa.' : 'Preparando o torneio.'))) + '</small></span></div><button type="button" class="btn" data-do="unready">' + icon('pencil-simple') + ' Voltar a mexer</button>'
            : (missing > 0 && (main.length || head) ? '<button type="button" class="btn btn-block" data-do="complete">' + icon('magic-wand') + ' Completar com as melhores</button>' : '') +
                '<button type="button" class="btn btn-primary btn-lg btn-block" data-do="ready"' + (missing > 0 || CMD && !head ? ' disabled' : '') + '>' + icon('check') + (CMD && !head ? ' Falta o comandante' : missing > 0 ? (missing === 1 ? ' Falta 1 carta' : ' Faltam ' + missing + ' cartas') : ' Pronto para jogar') + '</button>');
    }

    /* Uma etapa que cobre a montagem inteira: escolher o presente, ou ver quem trocou de deck */
    function stage(name, html) {
        let box = root.querySelector('.d-stage[data-stage="' + name + '"]');
        if (!html) { if (box) box.remove(); return false; }
        if (!box) { box = document.createElement('div'); box.className = 'd-stage'; box.dataset.stage = name; root.appendChild(box); }
        const top = box.scrollTop, fresh = put(box, html);
        box.scrollTop = top;
        return fresh;
    }
    const countdown = until => until ? '<p class="d-stage-clock">' + icon('timer') + ' <b class="num" data-until="' + until + '"></b></p>' : '';
    const bigCard = (card, attrs, extra) => '<button type="button" class="dc" data-card="' + esc(card.token) + '" ' + attrs + ' aria-label="' + esc(card.name) + '">' + D.face(card) + (extra || '') + '</button>';

    /* Duas metades: quatro meios decks prontos na mesa, e a pessoa junta dois. Da para voltar aqui ate ficar pronto */
    function drawHalves() {
        const h = state.halves, done = h && h.chosen.length, ready = me() && me().deck_ready;
        if (!h || ready || state.swap || (done && !build.halvesOpen)) { stage('halves', ''); return; }
        if (!build.halves) build.halves = h.chosen.slice();
        const picked = build.halves, name = n => esc(h.offers[n - 1].label);
        stage('halves', '<div class="d-stage-in">' + countdown(state.build_deadline) + '<h1>Escolha duas metades</h1><p>Cada metade tem 12 cartas de uma cor. As duas juntas, com 16 terrenos, já são um deck pronto.</p>' +
            h.offers.map((half, i) => {
                const n = i + 1, cards = state.pool.filter(card => card.pack_number === n).sort(D.byCost), on = picked.indexOf(n) !== -1, creatures = cards.filter(D.isCreature).length;
                return '<section class="dh-half' + (on ? ' is-on' : '') + '"><header>' + UI.mana('{' + half.color + '}', 'mana-lg') + '<span><h2>' + esc(half.label) + '</h2><small>' + NAMES[half.color] + '. ' + plural(creatures, 'criatura', 'criaturas') + ' e ' + plural(cards.length - creatures, 'mágica', 'mágicas') + '.</small></span>' +
                    '<button type="button" class="btn" data-half="' + n + '" aria-pressed="' + on + '">' + icon(on ? 'check' : 'plus') + (on ? ' Escolhida' : ' Escolher') + '</button></header><div class="d-stage-grid">' + cards.map(card => bigCard(card, 'data-look="' + esc(card.token) + '"')).join('') + '</div></section>';
            }).join('') + '</div><footer class="d-stage-foot"><span>' + (picked.length === 2 ? '<b>' + name(picked[0]) + '</b> com <b>' + name(picked[1]) + '</b>.' : picked.length ? '<b>' + name(picked[0]) + '</b>. Falta mais uma.' : 'Nenhuma escolhida ainda.') + '</span>' +
            (done ? '<button type="button" class="btn btn-lg" data-do="halves-close">Voltar ao deck</button>' : '') + '<button type="button" class="btn btn-primary btn-lg" data-do="halves"' + (picked.length === 2 ? '' : ' disabled') + '>' + icon('arrows-merge') + ' Juntar as duas</button></footer>');
    }

    function drawGift() {
        const g = state.gift, old = build.giftOpen;
        build.giftOpen = !!(g && !g.done);
        if (!g || g.done) {
            stage('gift', '');
            const card = g && g.token && D.cards.get(g.token);
            if (card && old) UI.toast(g.from + ' deu ' + D.short(card) + ' a você. Ela já está no deck e não pode sair.', 'info', 7000);
            return;
        }
        if (g.given) {
            const card = D.cards.get(g.given);
            stage('gift', '<div class="d-stage-in is-short">' + countdown(g.until) + '<h1>Presente escolhido</h1>' + (card ? '<div class="d-stage-one">' + bigCard(card, 'tabindex="-1"') + '</div>' : '') +
                '<p>' + esc(g.to) + ' vai ter de usar essa carta. Falta escolher: ' + esc(g.waiting.join(', ')) + '.</p></div>');
            return;
        }
        if (!state.pool.some(card => card.token === build.gift)) build.gift = '';
        const list = state.pool.filter(card => !D.isLand(card)).sort((a, b) => (a.score || 0) - (b.score || 0)), chosen = build.gift && D.cards.get(build.gift);
        stage('gift', '<div class="d-stage-in">' + countdown(g.until) + '<h1>Presente de grego</h1><p>Escolha uma carta da sua pilha para ' + esc(g.to) + ', que terá de usá-la no deck. Ela sai da sua pilha. ' + esc(g.from) + ' está escolhendo uma para você.</p>' +
            '<div class="d-stage-grid">' + list.map(card => bigCard(card, 'data-gift="' + esc(card.token) + '" aria-pressed="' + (card.token === build.gift) + '"')).join('') + '</div></div>' +
            '<footer class="d-stage-foot"><span>' + (chosen ? '<b>' + esc(D.short(chosen)) + '</b> vai para ' + esc(g.to) + '. Não dá para voltar atrás.' : 'As mais fracas estão no começo.') + '</span><button type="button" class="btn btn-primary btn-lg" data-do="give"' + (chosen ? '' : ' disabled') + '>' + icon('bomb') + ' Dar de presente</button></footer>');
    }

    function drawSwap() {
        const s = state.swap;
        if (!s) { stage('swap', ''); return; }
        const a = state.seats.find(seat => seat.position === s.a), b = state.seats.find(seat => seat.position === s.b);
        const other = s.mine ? (state.me.position === s.a ? b : a) : null, deck = s.deck;
        if (deck) D.remember(deck.cards);
        const cards = deck ? D.group(deck.cards, 'cost').reduce((all, group) => all.concat(group.cards), []) : [];
        stage('swap', '<div class="d-stage-in' + (deck ? '' : ' is-short') + '">' + countdown(s.until) + '<h1>Troca surpresa de deck</h1>' +
            '<div class="d-stage-pair"><span>' + UI.avatar(a, 'lg') + '<b>' + (other === b ? 'Você' : nick(a)) + '</b></span>' + icon('swap') + '<span>' + UI.avatar(b, 'lg') + '<b>' + (other === a ? 'Você' : nick(b)) + '</b></span></div>' +
            (other ? '<p>O sorteio pegou você. Você joga ' + (isCmd() ? 'a partida' : 'o torneio inteiro') + ' com o deck de ' + nick(other) + ', e ' + nick(other) + ' joga com o seu. Este é o seu deck agora:</p>' : '<p>O sorteio pegou os dois, que jogam com o deck do outro. O seu continua com você. Eles têm até 2 minutos para conhecer o deck novo.</p>') +
            (deck ? '<p class="d-stage-lands">' + D.COLORS.filter(c => deck.basics[c]).map(c => '<span><b class="num">' + deck.basics[c] + '</b> ' + UI.mana('{' + c + '}', 'mana-lg') + '</span>').join('') + '</p><div class="d-stage-grid">' + cards.map(card => bigCard(card, 'data-look="' + esc(card.token) + '"')).join('') + '</div>' : '') + '</div>' +
            (other ? '<footer class="d-stage-foot"><span>' + (s.ok ? 'Esperando ' + nick(other) + '.' : (isCmd() ? 'A partida' : 'O torneio') + ' começa quando os dois estiverem prontos.') + '</span>' + (s.ok ? '' : '<button type="button" class="btn btn-primary btn-lg" data-do="swap-ok">' + icon('check') + ' Já vi, vamos jogar</button>') + '</footer>' : ''));
    }

    function move(token, to) {
        if (token === build.leader) return;
        const inMain = build.main.indexOf(token) !== -1;
        const target = to || (inMain ? 'side' : 'main');
        if ((target === 'main') === inMain) return;
        if (inMain && token === gifted()) { UI.toast('Presente de ' + state.gift.from + ': essa carta fica no deck.', 'info', 3500); return; }
        D.settle();
        build.follow = token;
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
            '<div class="notice">' + icon('eye') + '<span>' + (building ? 'As cartas já foram escolhidas e cada um monta o seu deck. ' : state.piles || e.mode !== 'draft' && e.mode !== 'sealed' ? 'As cartas estão na mesa e cada um joga na sua vez. ' : 'Pacote ' + state.round + ' de ' + e.packs + '. ') + 'Quando ' + (isCmd() ? 'a partida' : 'o torneio') + ' começar, dá para assistir daqui. As cartas de cada um aparecem no fim.</span></div>' +
            (building || !total ? '' : '<div class="d-progress" role="img" aria-label="' + Math.round(done / all * 100) + ' por cento das escolhas feitas"><i style="width:' + Math.round(done / all * 100) + '%"></i></div>') +
            seatList(seat => building ? (seat.deck_ready ? 'Deck pronto' : 'Montando o deck') : (total ? seat.picks + ' de ' + total : seat.picks) + (seat.picks === 1 ? ' carta' : ' cartas') + (seat.queue || !total ? '' : ', esperando pacote')));
    }
    function drawLeft() {
        const building = state.event.status === 'building';
        put(part('body'), '<a class="d-back" href="/draft/">' + icon('arrow-left') + ' Drafts</a><h1>' + esc(state.event.name) + '</h1><p class="d-kind">' + D.kindLine(state.event) + '</p>' +
            '<div class="panel d-after">' + icon('door-open') + '<h2>Você saiu deste draft</h2><p class="muted">' + (building ? 'O servidor montou um deck com as cartas que você pegou.' : 'O servidor está escolhendo cartas por você.') +
            ' Dá para voltar até ' + (isCmd() ? 'a partida' : 'o torneio') + ' começar. Se não voltar, um bot joga no seu lugar.</p><div class="row row-wrap d-after-go"><button type="button" class="btn btn-primary btn-lg" data-do="join">' + icon('sign-in') + ' Voltar ao draft</button></div></div>');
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
        put(part('body'), back + '<h1>' + esc(e.name) + '</h1><p class="d-kind">' + D.kindLine(e) + '</p><div class="panel d-after">' + icon(isCmd() ? 'crown-simple' : 'trophy') + '<h2>' + (over ? (isCmd() ? 'Partida encerrada' : 'Torneio encerrado') : 'Decks prontos. Hora de jogar!') + '</h2><p class="muted">' +
            (over ? 'As escolhas e os decks de todos já estão abertos.' : isCmd() ? 'Todos na mesma mesa, com 40 de vida. Vence quem sobrar.' : e.mode === 'piles' || e.mode === 'winston' ? 'Agora é um contra o outro, com 20 de vida.' : way() === 'league' ? 'Cada partida perdida abre mais um pacote para você, e o deck pode mudar entre um jogo e outro.' : 'A cada rodada você enfrenta alguém com pontuação parecida com a sua. Ninguém é eliminado.') + '</p><div class="row row-wrap d-after-go">' +
            (e.tournament_url ? '<a class="btn btn-lg ' + (over ? '' : 'btn-primary') + '" href="' + esc(e.tournament_url) + '">' + icon('sword') + (over ? (isCmd() ? ' Resumo da partida' : ' Classificação') : isCmd() ? ' Ir para a mesa' : ' Ir para o torneio') + '</a>' : over ? '' : '<span class="muted">' + icon('circle-notch', 'icon-spin') + (isCmd() ? ' Preparando a mesa' : ' Preparando a primeira rodada') + '</span>') +
            (over ? '<a class="btn btn-lg btn-primary" href="/draft/' + ID + '/historico/">' + icon('scroll') + ' Ver as escolhas e os decks</a>' + again : '') + '</div></div>');
        // Quem estava montando vai direto; quem abriu a pagina depois escolhe
        if (!over && e.tournament_url && prev && prev.event.status === 'building') leaving = 1;
        if (leaving === 1 && e.tournament_url && !over) { leaving = 2; UI.toast(isCmd() ? 'Todos prontos. Indo para a mesa.' : 'Todos prontos. Indo para o torneio.', 'ok'); setTimeout(() => { location.href = e.tournament_url; }, 1800); }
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
            line('leave', 'sign-out', 'Sair do draft', 'O servidor termina por você. Dá para voltar até ' + (isCmd() ? 'a partida' : 'o torneio') + ' começar.') +
            (host ? line('cancel', 'x-circle', 'Cancelar o draft', 'Acaba para todos e as escolhas se perdem.') : '') + '</div>', {
            pause: () => send({ type: 'pause', value: true }),
            nudge: button => send({ type: 'nudge', position: Number(button.dataset.seat) }),
            push: button => send({ type: 'push', position: Number(button.dataset.seat) }),
            help: showHelp,
            home: () => { location.href = '/draft/'; },
            leave: () => UI.confirm({ title: 'Sair do draft', text: 'O servidor passa a escolher por você. Se você não voltar até ' + (isCmd() ? 'a partida' : 'o torneio') + ', um bot joga com as suas cartas.', ok: 'Sair do draft', cancel: 'Ficar', danger: true }).then(yes => { if (yes) send({ type: 'leave' }); }),
            cancel: () => ACTIONS.cancel(),
        });
    }

    const LAST = ['Depois, cada um monta 40 cartas', 'com terrenos básicos grátis, e vocês jogam com 20 de vida.'];
    const GUIDES = {
        winston: ['Como funciona o Winston', ['Três pilhas viradas.', 'Cada uma começa com uma carta. O resto fica num monte.'],
            ['Na sua vez, olhe a primeira.', 'Leve a pilha inteira, ou deixe: ela ganha uma carta do monte e você olha a segunda. Depois, a terceira.'],
            ['Deixou as três?', 'Você leva a carta de cima do monte, sem ver.'],
            ['Só você sabe o que viu.', 'O outro vê quantas cartas há em cada pilha e qual você levou, mas não quais são.'], LAST],
        grid: ['Como funciona a grade', ['Nove cartas abertas,', 'em três linhas e três colunas.'],
            ['Leve uma linha ou uma coluna inteira.', 'São três cartas de uma vez. A pessoa seguinte leva outra linha ou coluna do que ficou.'],
            ['Aí a grade troca.', 'O que sobrou sai do jogo, entram nove cartas novas e muda quem escolhe primeiro.'],
            ['Tudo é aberto.', 'Veja as cores do outro ao lado: às vezes vale quebrar a linha que ele quer.'], LAST],
        open: ['Como funciona a mesa aberta', ['Um pacote por vez, aberto para todos.', 'Cada um leva uma carta, em ordem.'],
            ['A ordem vai e volta.', 'Quem escolhe por último leva duas seguidas. A cada pacote, começa outra pessoa.'],
            ['Todos veem tudo.', 'Dá para saber as cores de cada um e tirar a carta que alguém está esperando.'], LAST],
        burn: ['Como funciona o draft com carta queimada', ['Leve uma e queime outra.', 'A cada pacote que chega, uma carta vai para a sua pilha e outra sai do jogo. Depois o resto passa.'],
            ['A queimada ninguém mais usa.', 'Tire a carta forte que não serve para você e serviria para o vizinho.'],
            ['Os pacotes acabam na metade do tempo.', 'Por isso são mais pacotes por pessoa do que no draft comum.'], LAST],
        league: ['Como funciona a liga', ['Os pacotes são só seus.', 'Abra, escolha duas cores e monte 40 cartas, como em todo selado.'],
            ['Perdeu uma partida? Abra mais um pacote.', 'As cartas novas vão para a sua reserva, e você pode mexer no deck antes do próximo jogo.'],
            ['O deck fica como você deixar.', 'As trocas valem até o fim do torneio.'],
            ['Quem perde chega mais forte.', 'A liga fica mais equilibrada a cada rodada.']],
        halves: ['Como funciona o selado de duas metades', ['Você recebe quatro metades.', 'Cada uma tem 12 cartas de uma cor só, com um tema.'],
            ['Junte duas.', 'Com 16 terrenos, o deck de 40 cartas já está pronto.'],
            ['Pode mexer, se quiser.', 'As outras duas metades ficam na sua pilha para trocar cartas.'], ['Depois vem o torneio.', 'Um contra um, com 20 de vida.']],
        cmdsealed: ['Como funciona o selado de Commander', ['Os pacotes são só seus.', 'Cada um tem três lendas que podem comandar e duas cartas de mana.'],
            ['Escolha o comandante.', 'As cores dele decidem o que cabe no deck. A tela conta quantas das suas cartas cabem com cada um.'],
            ['Monte 60 cartas.', 'O comandante, umas 35 cartas e 24 terrenos. Carta repetida pode.'],
            ['Joguem todos na mesma mesa.', '40 de vida, 21 de dano de comandante, vence quem sobrar.']],
    };
    function showHelp() {
        const e = state.event, people = state.seats.length > 1 ? Math.max(state.seats.length, e.fill_bots && phase === 'waiting' ? e.seats : 0) : e.seats;
        const sealed = e.mode === 'sealed', guide = GUIDES[way()];
        if (guide) { D.dialog(guide[0], '<ol class="d-help">' + guide.slice(1).map(line => '<li><b>' + line[0] + '</b> ' + line[1] + '</li>').join('') + '</ol>', {}); return; }
        if (e.mode === 'piles') {
            D.dialog('Como funciona o draft para dois', '<ol class="d-help"><li><b>Três pilhas abertas.</b> Elas começam com uma carta cada. O resto fica fechado num monte de ' + e.packs * 30 + ' cartas, mais ou menos.</li>' +
                '<li><b>Na sua vez, leve uma pilha inteira.</b> Depois disso cada pilha ganha uma carta do monte: a que você levou recomeça com uma, e as outras duas crescem para o outro.</li>' +
                '<li><b>O jogo é a tentação.</b> Levar agora a carta boa sozinha, ou deixar a pilha engordar e torcer para o outro não pegar?</li>' +
                '<li><b>Tudo é aberto.</b> Você vê o que o outro já levou. Se ele está de vermelho, a carta vermelha boa não volta.</li>' +
                '<li><b>Depois, cada um monta 40 cartas</b> com terrenos básicos grátis, e vocês jogam um contra o outro, com 20 de vida.</li></ol>', {});
            return;
        }
        if (isCmd()) {
            D.dialog('Como funciona o draft de Commander', '<ol class="d-help"><li><b>Leve duas cartas e passe o resto.</b> São ' + e.packs + ' pacotes por pessoa. Cada um tem três lendas que podem comandar e duas cartas de mana.</li>' +
                '<li><b>Pegue lendas cedo.</b> O comandante decide as cores do deck. Com duas ou três opções na pilha, você muda de ideia sem perder o draft.</li>' +
                '<li><b>Depois siga as cores dele.</b> Carta fora da identidade de cor do comandante não entra no deck.</li>' +
                '<li><b>Monte 60 cartas.</b> O comandante, umas 35 cartas e 24 terrenos. Terreno básico é grátis, e carta repetida pode.</li>' +
                '<li><b>Joguem todos na mesma mesa.</b> Commander normal: 40 de vida, 21 de dano de comandante, vence quem sobrar.</li></ol>', {});
            return;
        }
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
        build.undo.push({ main: build.main.slice(), basics: { ...build.basics }, leader: build.leader });
        save('undo', build.undo);
        // O deck que vem do servidor passa a valer: nada pendente daqui pode sobrescrever
        clearTimeout(build.timer);
        build.dirty = false; build.inflight = ''; save('build', null);
        build.auto = true;
        send({ type: 'auto_build', colors: colors, ...(isCmd() ? { commander: build.leader } : {}) });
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
        share: () => navigator.share({ title: state.event.name, text: 'Vem jogar: ' + state.event.name, url: location.origin + location.pathname }).catch(() => { /* fechou sem enviar */ }),
        open: openPack,
        pick: () => pick(selected),
        look: () => look(selected),
        cols: () => { if (window.innerWidth <= 760) { wide = wide === 1 ? 3 : wide - 1; save('packCols', wide); } else { cardSize = (cardSize + 1) % 3; setPref('tamanho', cardSize); } fit(); },
        tips: () => { tipsOn = !tipsOn; setPref('dica', tipsOn); if (tipsOn && !tips) askTips(); markTips(); drawConfirm(); },
        sheet: () => root.classList.toggle('is-sheet'),
        'sheet-close': closeSheet,
        undo: () => { const last = build.undo.pop(); if (!last) return; save('undo', build.undo); change(() => { build.main = last.main; build.leader = last.leader || ''; build.basics = Object.assign(zero(), last.basics); clean(); }, true); },
        take: () => take(chosen),
        wake: () => guard('wake', () => send({ type: 'wake' })),
        halves: () => guard('halves', () => {
            if (build.halves.length !== 2) return;
            // O deck que vem do servidor passa a valer, por cima do que estava aqui
            clearTimeout(build.timer); build.dirty = false; build.inflight = ''; save('build', null);
            build.halvesOpen = false; build.tab = 'main';
            send({ type: 'halves', chosen: build.halves.slice().sort() });
        }),
        'halves-open': () => { build.halvesOpen = true; build.halves = null; drawHalves(); },
        'halves-close': () => { build.halvesOpen = false; drawHalves(); },
        leader: pickLeader,
        auto: () => guard('auto', () => {
            if (isCmd()) { useAuto(''); return; } build.wantAdvice = true; send({ type: 'advice' }); }),
        complete: () => guard('complete', () => {
            build.undo.push({ main: build.main.slice(), basics: { ...build.basics }, leader: build.leader }); save('undo', build.undo);
            if (build.dirty) { build.inflight = ''; pushBuild(true); }      // o servidor completa em cima do que esta na tela
            clearTimeout(build.timer);
            build.dirty = false; build.inflight = ''; save('build', null);
            build.auto = 'complete';
            send({ type: 'complete' });
        }),
        empty: () => change(() => { setAutoLands(true); if (!build.main.length) build.leader = ''; build.main = []; build.basics = zero(); clean(); }),
        give: () => guard('give', () => { if (build.gift) send({ type: 'gift', token: build.gift }); }),
        'swap-ok': () => guard('swap-ok', () => send({ type: 'swap_seen' })),
        full: () => { build.full = !build.full; setPref('inteiras', build.full); paintBuild(); },
        stars: () => { tipsOn = !tipsOn; setPref('dica', tipsOn); paintBuild(); },
        unfilter: () => { build.colors = []; build.kinds = []; build.facets = {}; build.find = ''; if ($('[data-find]')) $('[data-find]').value = ''; refilter(); },
        more: () => { build.more = !build.more; paintBuild(); },
        filters: () => { filtersOpen = !filtersOpen; drawFilters(); },
        ready: () => guard('ready', () => { if (build.dirty) { build.inflight = ''; pushBuild(true); } send({ type: 'ready', ready: true }); }),
        unready: () => guard('unready', () => send({ type: 'ready', ready: false })),
    };

    function look(token) {
        const card = D.cards.get(token);
        if (!card || card.blind) return;
        const actions = [];
        if (phase === 'drafting' && state.pack && state.pack.cards.some(c => c.token === token)) actions.push({ label: burning() ? 'Queimar' : 'Escolher', icon: burning() ? 'flame' : 'check', primary: true, run: () => pick(token) });
        if (phase === 'piles' && myTurn() && !sent && state.piles.kind === 'grid') {
            const spot = state.piles.cells.findIndex(c => c && c.token === token);
            if (spot !== -1) [Math.floor(spot / 3), 3 + spot % 3].forEach(line => actions.push({ label: 'Marcar a ' + lineName(line), icon: line < 3 ? 'arrow-right' : 'arrow-down', run: () => { chosen = line; markBoard(); } }));
        }
        if (phase === 'piles' && myTurn() && !sent && state.piles.kind === 'open') { const at = state.piles.cards.findIndex(c => c.token === token); if (at !== -1) actions.push({ label: 'Levar', icon: 'check', primary: true, run: () => take(at) }); }
        if (phase === 'building' && !(me() && me().deck_ready) && !(state.gift && !state.gift.done) && !root.querySelector('.d-stage[data-stage="halves"]')) { const inMain = build.main.indexOf(token) !== -1; if (token === build.leader || !legal(card)) { D.zoom(card, isCmd() && card.leader && token !== build.leader ? [{ label: 'Pôr no comando', icon: 'crown-simple', primary: true, run: () => setLeader(token) }] : []); return; } if (isCmd() && card.leader && !inMain) actions.push({ label: 'Pôr no comando', icon: 'crown-simple', run: () => setLeader(token) }); actions.push({ label: inMain ? 'Tirar do deck' : 'Pôr no deck', icon: inMain ? 'minus' : 'plus', primary: true, run: () => move(token) }); }
        D.zoom(card, actions);
    }

    root.addEventListener('click', event => {
        const el = event.target.closest('[data-do],[data-set],[data-nudge],[data-push],[data-pick],[data-move],[data-look],[data-poolby],[data-buildby],[data-tab],[data-basic],[data-color],[data-kind],[data-see],[data-use],[data-facet],[data-gift],[data-lead],[data-pile],[data-line],[data-spot],[data-cell],[data-take],[data-hand],[data-half]');
        if (endDeal()) return;                       // clicar durante a revelacao so apressa a revelacao
        if (!el || el.disabled) return;
        const d = el.dataset;
        if (d.do) ACTIONS[d.do]();
        else if (d.lead) setLeader(d.lead);
        else if (d.take) take(Number(d.take));
        else if (d.half) { const n = Number(d.half), at = build.halves.indexOf(n); if (at !== -1) build.halves.splice(at, 1); else { if (build.halves.length === 2) build.halves.shift(); build.halves.push(n); } drawHalves(); }
        else if (d.hand != null) { watching = d.hand === '' ? null : Number(d.hand); drawPool(); }
        else if (d.line) { if (myTurn() && !sent) { chosen = Number(d.line); markBoard(); } }
        else if (d.cell) look(d.card);
        else if (d.spot) { if (!myTurn() || sent || (D.touch.matches && Number(d.spot) === chosen)) look(d.card); else { chosen = Number(d.spot); markBoard(); } }
        else if (d.pile) {
            if (!myTurn() || sent) { const card = event.target.closest('[data-card]'); if (card) look(card.dataset.card); return; }
            const at = Number(d.pile), card = event.target.closest('[data-card]');
            if (chosen === at && card && D.touch.matches) { look(card.dataset.card); return; }
            if (state.piles.piles[at].length) { chosen = at; markPile(); }
        }
        else if (d.gift) { build.gift = d.gift; drawGift(); }
        else if (d.set) { if (el.getAttribute('aria-pressed') !== 'true') send({ type: 'configure', [d.set]: d.set === 'bot_level' ? d.value : Number(d.value) }); }
        else if (d.nudge) send({ type: 'nudge', position: Number(d.nudge) });
        else if (d.push) send({ type: 'push', position: Number(d.push) });
        else if (d.pick) { if (D.touch.matches && selected === d.pick) look(d.pick); else select(d.pick); }
        else if (d.move) move(d.move);
        else if (d.poolby) { poolBy = d.poolby; save('poolBy', poolBy); drawPool(); }
        else if (d.buildby) { buildBy = d.buildby; save('buildBy', buildBy); paintBuild(); }
        else if (d.tab) { build.tab = d.tab; paintBuild(); }
        else if (d.color || d.kind) { const list = d.color ? build.colors : build.kinds, value = d.color || d.kind, at = list.indexOf(value); if (at === -1) list.push(value); else list.splice(at, 1); refilter(); }
        else if (d.facet) { const list = build.facets[d.facet] || (build.facets[d.facet] = []), at = list.indexOf(d.value); if (at === -1) list.push(d.value); else list.splice(at, 1); refilter(); }
        else if (d.see) { build.colors = d.see.split(''); build.kinds = []; build.facets = {}; build.tab = 'side'; part('side').scrollTop = 0; paintBuild(); }
        else if (d.use) useAuto(d.use);
        else if (d.basic) change(() => { setAutoLands(false); build.basics[d.basic] = Math.max(0, Math.min(40, build.basics[d.basic] + Number(d.by))); });
        else if (d.look) look(d.look);
    });
    root.addEventListener('dblclick', event => {
        const pile = event.target.closest('[data-pile]');
        if (pile && !D.touch.matches && Number(pile.dataset.pile) === chosen) { take(chosen); return; }
        const spot = event.target.closest('[data-spot]');
        if (spot && !D.touch.matches && Number(spot.dataset.spot) === chosen) { take(chosen); return; }
        const el = event.target.closest('[data-pick]');
        if (!el || D.touch.matches || $('.d-grid.is-dealing')) return;
        // As duas metades do clique duplo precisam ter caido na mesma carta
        if (el.dataset.pick === selected) pick(el.dataset.pick);
    });
    function setAutoLands(value) { build.autoLands = value; save('terrenos', value); }
    root.addEventListener('change', event => {
        if (event.target.matches('[data-bots]')) send({ type: 'fill_bots', value: event.target.checked });
        if (event.target.matches('[data-autolands]')) { setAutoLands(event.target.checked); if (build.autoLands) change(() => { /* so refaz os terrenos */ }); else paintBuild(); }
    });
    root.addEventListener('input', event => { if (event.target.matches('[data-find]')) { build.find = event.target.value; paintBuild(); } });
    root.addEventListener('focusin', event => { if (event.target.matches('.d-link input')) event.target.select(); });
    document.addEventListener('keydown', event => {
        if (document.querySelector('.modal.is-open')) return;
        const el = event.target;
        if (phase === 'building' && !/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)) {
            if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') { event.preventDefault(); if (!(me() && me().deck_ready)) ACTIONS.undo(); return; }
            if (event.key === '/') { event.preventDefault(); $('[data-find]').focus(); return; }
        }
        if (event.key === 'Escape') { closeSheet(); endDeal(); if (filtersOpen && phase === 'drafting') { filtersOpen = false; drawFilters(); } return; }
        if (event.key !== 'Enter' && event.key !== ' ') return;
        if (el.dataset && (el.dataset.move || el.dataset.look) && el.tagName === 'DIV') { event.preventDefault(); if (el.dataset.move) move(el.dataset.move); else look(el.dataset.look); return; }
        if (phase !== 'drafting' || event.key !== 'Enter') return;
        if (endDeal()) { event.preventDefault(); return; }
        if (opening && !(el.dataset && el.dataset.do)) { event.preventDefault(); openPack(); }
        else if (selected && el.dataset && el.dataset.pick === selected) { event.preventDefault(); pick(selected); }
        else if (selected && el === document.body) { event.preventDefault(); pick(selected); }
    });

    let resizeTimer = 0;
    window.addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { if (phase === 'drafting') fit(); else if (phase === 'piles') fitPiles(); else if (phase === 'building') paintBuild(); }, 80); });
    window.addEventListener('pagehide', () => {
        if (!build.dirty || !state || state.event.status !== 'building') return;
        if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: 'build', main: build.main, basics: build.basics, ...(isCmd() ? { commander: build.leader } : {}) }));
    });

    if (boot.state) receive(boot.state);
    connect();
    fetchState();
})();
