/* New XMage - replay da partida, jogada a jogada (game/templates/game/game_replay.html).

   Os dados vem prontos do servidor (game/replay.py e game/replay_steps.py): a mesa do fim de
   cada turno e, para cada linha do registro, a lista de mudancas pequenas (ops) que ela faz
   na mesa. Aqui a mesa e desenhada com as cartas, as ops sao aplicadas uma jogada por vez e
   cada mudanca vira movimento: a carta voa de uma zona para a outra, a vida sobe ou desce
   com o numero ao lado, o eliminado leva o carimbo.

   Posicao no replay: (t, s) = turno t (indice em TURNS) depois das s primeiras jogadas dele.
   s = total de jogadas do turno e o fim do turno, e ali a mesa e o retrato gravado. */
(function () {
    'use strict';
    var dataNode = document.getElementById('replayData');
    if (!dataNode || !window.UI) return;
    var DATA = JSON.parse(dataNode.textContent);
    var CFG = window.REPLAY_CFG || {};
    var TURNS = DATA.turns || [], CARDS = DATA.cards || {};
    var esc = UI.escapeHtml, icon = UI.icon;
    var PLAYERS = {}, SEATS = [];
    (DATA.players || []).forEach(function (p) { PLAYERS[p.seat] = p; SEATS.push(p.seat); });
    if (!TURNS.length) return;

    var ZONES = ['bf', 'gy', 'ex', 'cmd'];
    var ROWS = [['c', 'Criaturas'], ['e', 'Outras'], ['l', 'Terrenos']];
    var MARKS = { red: 'vermelho', blue: 'azul', green: 'verde', yellow: 'amarelo', purple: 'roxo' };
    var MARK_DOTS = { red: '#ff6f5c', blue: '#5aa9ff', green: '#34d6a4', yellow: '#ffc83d', purple: '#b79bff' };
    var NAMED = { energy: 'energia', experience: 'experiência', rad: 'radiação', storm: 'storm', tickets: 'ingressos', other: 'outro' };
    var ZONE_NAMES = { gy: 'Cemitério', ex: 'Exílio' };
    var MARK_ICONS = { out: 'skull', win: 'trophy', end: 'stop', back: 'heart', turn: 'hourglass', start: 'flag-banner' };
    var KIND_ICONS = {
        draw: 'hand', cast: 'crown', play: 'cards', move: 'arrows-left-right', back: 'arrow-bend-up-left', die: 'skull',
        discard: 'trash', exile: 'prohibit', bounce: 'arrow-bend-up-left', tuck: 'stack', tocmd: 'crown-simple', cmd: 'sword',
        life: 'heart', poison: 'drop', counter: 'plus-circle', mark: 'circle', undo: 'arrow-counter-clockwise',
        flip: 'arrows-clockwise', facedown: 'eye-slash', title: 'crown-simple', attach: 'link', note: 'note', daynight: 'sun',
        mana: 'lightning', respond: 'hand-palm', shuffle: 'shuffle', tap: 'arrow-clockwise', untap: 'arrow-counter-clockwise',
        phase: 'path', turn: 'hourglass', token: 'hexagon', concede: 'flag', attack: 'sword', dice: 'dice-five', reveal: 'eye',
        look: 'eyes', pay: 'coins', first: 'dice-five', start: 'flag-banner', end: 'stop', win: 'trophy', mill: 'stack',
        gone: 'x-circle', other: 'cards'
    };
    var MOMENTS = { out: ['skull', 'Eliminação'], back: ['heart', 'Voltou ao jogo'], win: ['trophy', 'Fim da partida'],
                    cast: ['crown', 'Comandante'], hit: ['lightning', 'Golpe grande'] };
    // Quanto tempo cada tipo de jogada fica na tela, em 1x (ms). Jogadas iguais em seguida passam mais rapido.
    var PACE = { draw: 700, tap: 520, untap: 520, mana: 520, phase: 620, turn: 1300, life: 1300, cmd: 1600, poison: 1300,
                 cast: 1600, play: 1100, back: 1100, die: 1200, exile: 1200, discard: 1000, mill: 1000, token: 1050,
                 counter: 800, mark: 800, bounce: 1000, tuck: 900, tocmd: 1100, undo: 1100, attack: 1200, concede: 2400 };
    var PACE_DEFAULT = 1000, PACE_RUN = 330, PACE_OUT = 2500, PACE_BACK = 1800, RUN_GAP_MS = 2500;
    var BIG_HIT = 10, GHOST_W = 80, GHOST_H = 112;

    var $ = function (id) { return document.getElementById(id); };
    var root = $('replay'), stage = $('rpStage'), main = $('rpMain'), board = $('rpBoard');
    var playsList = $('rpPlays'), strip = $('rpStrip'), marksLane = $('rpMarks'), fxLayer = $('rpFx');
    var zoom = $('rpZoom'), shade = $('rpShade'), endBox = $('rpEnd'), seatsBar = $('rpSeats');
    var narrow = window.matchMedia('(max-width: 860px)');
    var reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
    var touch = window.matchMedia('(hover: none), (pointer: coarse)').matches;
    var canFly = typeof Element !== 'undefined' && typeof Element.prototype.animate === 'function';

    var cur = { t: 0, s: 0 };
    var view = null;            // a mesa na posicao atual (null: o turno nao tem mesa gravada)
    var playing = false, timer = null, factor = 1;
    var shownSeat = null, following = true;       // celular: um jogador por vez
    var openZone = null;                          // { seat, zone } do cemiterio ou exilio aberto
    var seatObjs = {}, els = {}, groups = {}, used = {}, usedGroups = {};
    var boardKey = null, playsKey = null, needFit = true;
    var anims = [], laters = [], bubbles = {};
    var urlTimer = null, chartGeo = null, bases = {};

    /* ---------------- Ajuda ---------------- */
    function color(seat) {
        var p = PLAYERS[seat];
        return p && /^#[0-9a-fA-F]{6}$/.test(p.avatar_color || '') ? p.avatar_color : '#c9a24b';
    }
    function nick(seat) { return PLAYERS[seat] ? PLAYERS[seat].nickname : 'Jogador'; }
    function safeUrl(url) { return /^(https:\/\/|\/)[^\s"'<>]*$/.test(url || '') ? url : ''; }
    function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }
    function clock(ms) {
        var d = new Date(ms);
        return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
    }
    function span(ms) {
        var minutes = Math.round(ms / 60000);
        if (ms < 60000) return Math.max(0, Math.round(ms / 1000)) + ' s';
        if (minutes < 60) return minutes + ' min';
        return Math.floor(minutes / 60) + ' h ' + ('0' + (minutes % 60)).slice(-2);
    }
    function clamp(value, low, high) { return Math.max(low, Math.min(high, value)); }
    function clone(value) { return value === undefined ? null : JSON.parse(JSON.stringify(value)); }
    // O registro escreve "40 -> 35": na tela vai a seta
    function pretty(text) { return esc(text).replace(/ -&gt; /g, ' \u2192 '); }
    function setHtml(node, html) { if (node._h !== html) { node.innerHTML = html; node._h = html; } }
    function count(t) { return TURNS[t].plays.length; }
    function lastTurn() { return TURNS.length - 1; }
    function atEnd() { return cur.t === lastTurn() && cur.s === count(cur.t); }
    function dur(ms) { return Math.max(90, ms / factor); }
    function moving() { return canFly && !reduce.matches; }
    function boardVisible() { return !!board && board.offsetParent !== null; }

    /* ---------------- Mesa: estado e ops (o mesmo que game/replay_steps.py faz) ---------------- */
    function cmdSorted(damage) {
        return (damage || []).map(function (item) { return [item[0], item[1], item[2], item[3]]; }).sort(function (a, b) {
            var a1 = a[1] == null ? -1 : a[1], b1 = b[1] == null ? -1 : b[1];
            return (a[0] - b[0]) || (b[3] - a[3]) || (a1 - b1) || ((a[2] || 0) - (b[2] || 0));
        });
    }
    function stateOf(frame) {
        return {
            active: frame.active == null ? null : frame.active, phase: frame.phase || 'main1',
            players: (frame.players || []).map(function (source) {
                var player = clone(source);
                ZONES.forEach(function (zone) { player[zone] = player[zone] || []; });
                return player;
            }),
            attach: clone(frame.attach || {}), notes: clone(frame.notes || {}), titles: clone(frame.titles || {}),
            daynight: frame.daynight || null, cmd: cmdSorted(frame.cmd)
        };
    }
    function playerOf(state, seat) {
        for (var i = 0; i < state.players.length; i++) if (state.players[i].s === seat) return state.players[i];
        return null;
    }
    function applyOp(state, op) {
        var kind = op[0], player, zone, i, order;
        if (kind === 'tbl') { state[op[1]] = clone(op[2]); return; }
        if (kind === 'fx') return;                  // so desenho (ataque declarado): a mesa nao muda
        player = playerOf(state, op[1]);
        if (!player) return;
        if (kind === 'life') player.life = op[2];
        else if (kind === 'pl') {
            if (op[3] == null) delete player[op[2]]; else player[op[2]] = clone(op[3]);
        } else if (kind === 'add') {
            zone = player[op[2]];
            i = (typeof op[4] === 'number' && op[4] >= 0 && op[4] <= zone.length) ? op[4] : zone.length;
            zone.splice(i, 0, clone(op[3]));
        } else if (kind === 'del') {
            player[op[2]] = player[op[2]].filter(function (card) { return card.i !== op[3]; });
        } else if (kind === 'card') {
            zone = player[op[2]];
            for (i = 0; i < zone.length; i++) if (zone[i].i === op[3].i) zone[i] = clone(op[3]);
        } else if (kind === 'ord') {
            order = {};
            op[3].forEach(function (id, index) { order[id] = index; });
            player[op[2]] = player[op[2]].map(function (card, index) { return [card, index]; }).sort(function (a, b) {
                var x = order[a[0].i] == null ? op[3].length : order[a[0].i], y = order[b[0].i] == null ? op[3].length : order[b[0].i];
                return (x - y) || (a[1] - b[1]);
            }).map(function (pair) { return pair[0]; });
        }
    }
    function applyOps(state, ops) { (ops || []).forEach(function (op) { applyOp(state, op); }); }
    function baseOf(t) {
        var turn = TURNS[t], source = turn.start || (t > 0 ? TURNS[t - 1].frame : null);
        return source ? stateOf(source) : null;
    }
    function stateAt(t, s) {
        var turn = TURNS[t], state, i;
        if (!turn.frame) return null;
        if (s >= count(t)) return stateOf(turn.frame);
        state = baseOf(t);
        if (!state) return stateOf(turn.frame);
        for (i = 0; i < s; i++) applyOps(state, turn.plays[i][5]);
        return state;
    }
    function canon(value) {
        if (Array.isArray(value)) return '[' + value.map(canon).join(',') + ']';
        if (value && typeof value === 'object') {
            return '{' + Object.keys(value).sort().map(function (key) { return JSON.stringify(key) + ':' + canon(value[key]); }).join(',') + '}';
        }
        return JSON.stringify(value === undefined ? null : value);
    }
    // Conferencia (roteiro de tela): em cada turno, base + ops de todas as jogadas + acerto = retrato gravado
    function verify() {
        var wrong = [];
        TURNS.forEach(function (turn, t) {
            if (!turn.frame) return;
            var state = baseOf(t);
            if (!state) return;
            turn.plays.forEach(function (play) { applyOps(state, play[5]); });
            applyOps(state, turn.fix);
            if (canon(state) !== canon(stateOf(turn.frame))) wrong.push(turn.n);
        });
        return wrong;
    }
    // Cartas que ja estavam no campo quando o turno comecou (as outras levam a marca de "entrou neste turno")
    function baseIds(t) {
        if (bases.t !== t) {
            var ids = {}, state = baseOf(t);
            (state ? state.players : []).forEach(function (p) { p.bf.forEach(function (card) { ids[card.i] = true; }); });
            bases = { t: t, ids: state ? ids : null };
        }
        return bases.ids;
    }

    /* ---------------- Posicao ---------------- */
    function after(t, s) {
        if (s < count(t)) return { t: t, s: s + 1 };
        if (t >= lastTurn()) return null;
        return { t: t + 1, s: Math.min(1, count(t + 1)) };
    }
    function before(t, s) {
        if (s > 1) return { t: t, s: s - 1 };
        if (t === 0) return s === 1 ? { t: 0, s: 0 } : null;
        return { t: t - 1, s: count(t - 1) };
    }
    function progress() {
        var n = count(cur.t);
        return (cur.t + (n ? cur.s / n : 1)) / TURNS.length;
    }

    /* ---------------- Carta ---------------- */
    function cardInfo(card) {
        if (card.fd) return { name: 'Carta virada para baixo', small: '', large: '', kind: 'back', row: card.r || 'c' };
        if (card.c != null) {
            var c = CARDS[card.c];
            if (!c) return { name: 'Carta', small: '', large: '', kind: 'text', row: card.r || 'e' };
            var back = card.x && c.length > 4;
            return { name: back ? c[4] : c[0], small: safeUrl(back ? c[5] : c[1]), large: safeUrl(back ? c[6] : c[2]),
                     kind: 'card', row: card.r || c[3], copy: !!card.k };
        }
        var t = card.tk || ['Ficha', '', '', '', ''];
        var art = safeUrl(card.a || '');
        var type = String(t[1] || '').toLowerCase();
        return { name: t[0], small: art, large: art, kind: art ? 'card' : 'text', token: true, type: t[1],
                 pt: (t[2] !== '' || t[3] !== '') ? t[2] + '/' + t[3] : '',
                 row: card.r || (type.indexOf('creature') !== -1 ? 'c' : type.indexOf('land') !== -1 ? 'l' : 'e') };
    }
    function counterTotal(card) {
        var total = 0;
        Object.keys(card.n || {}).forEach(function (k) { total += card.n[k]; });
        return total;
    }
    function backHtml() { return '<span class="rp-back">' + icon('eye-slash') + '</span>'; }
    function faceHtml(info, big) {
        if (info.kind === 'back') return backHtml();
        var src = big ? info.large : info.small;
        if (info.kind === 'card' && src) {
            return '<img src="' + esc(src) + '" alt="' + esc(info.name) + '" decoding="async" draggable="false">';
        }
        return '<span class="rp-text"><b>' + esc(info.name) + '</b>' + (big && info.type ? '<em>' + esc(info.type) + '</em>' : '') +
            '<small>' + esc(info.pt || '') + '</small></span>';
    }
    function newCardNode() {
        var el = document.createElement('button');
        el.type = 'button';
        el.className = 'rp-card';
        el.innerHTML = '<span class="rp-face"></span><span class="rp-badges"></span>';
        el._face = el.firstChild;
        el._badges = el.lastChild;
        el._faceSig = el._sig = null;
        return el;
    }
    function fillCard(el, card, extra) {
        var info = cardInfo(card), total = counterTotal(card), note = extra.note || '';
        var faceSig = info.kind + '|' + info.small + '|' + info.name + '|' + (info.pt || '');
        if (el._faceSig !== faceSig) { el._face.innerHTML = faceHtml(info, false); el._faceSig = faceSig; }
        var sig = [card.t ? 1 : 0, extra.isNew ? 1 : 0, card.m ? 1 : 0, total, note, info.copy ? 1 : 0, info.token ? 1 : 0, info.name].join('|');
        if (el._sig !== sig) {
            el._sig = sig;
            el.classList.toggle('is-tapped', !!card.t);
            el.classList.toggle('is-new', !!extra.isNew);
            el.setAttribute('aria-label', info.name + (card.t ? ', virada' : '') + (total ? ', ' + plural(total, 'marcador', 'marcadores') : '') +
                (note ? ', com anotação: ' + note : ''));
            el._badges.innerHTML =
                (card.m ? '<span class="rp-badge rp-badge-c" title="Comandante">' + icon('crown') + '</span>' : '') +
                ((info.token && info.kind === 'card') || info.copy ? '<span class="rp-badge rp-badge-t" title="' + (info.copy ? 'Cópia' : 'Ficha') + '">' + icon(info.copy ? 'copy' : 'hexagon') + '</span>' : '') +
                (total ? '<span class="rp-badge rp-badge-n">' + total + '</span>' : '') +
                (note ? '<span class="rp-badge rp-badge-a" title="Anotação: ' + esc(note) + '">' + icon('note') + '</span>' : '');
        }
        el._rp = { card: card, info: info, extra: extra };
        return el;
    }
    // Carta do campo ou da zona de comando: o mesmo elemento enquanto ela existir, para o movimento ter de onde sair
    function cardEl(card, extra) {
        var el = els[card.i];
        if (!el) {
            el = els[card.i] = newCardNode();
            el.dataset.id = card.i;
        }
        used[card.i] = true;
        return fillCard(el, card, extra);
    }
    function sync(container, nodes) {
        Array.prototype.slice.call(container.children).forEach(function (child) {
            if (nodes.indexOf(child) === -1) container.removeChild(child);
        });
        nodes.forEach(function (node, index) {
            if (container.children[index] !== node) container.insertBefore(node, container.children[index] || null);
        });
    }

    /* ---------------- Um jogador ---------------- */
    function pileHtml(seat, key, label, iconName, opens) {
        var inner = '<span class="rp-thumb">' + icon(iconName) + '</span><span><b>0</b><small>' + label + '</small></span>';
        return opens
            ? '<button type="button" class="rp-pile" data-pile="' + key + '" data-zone="' + seat + ':' + key + '" aria-expanded="false" title="Ver o ' + label.toLowerCase() + ' de ' + esc(nick(seat)) + '">' + inner + '</button>'
            : '<div class="rp-pile" data-pile="' + key + '">' + inner + '</div>';
    }
    function seatObj(seat) {
        if (seatObjs[seat]) return seatObjs[seat];
        var who = PLAYERS[seat] || { nickname: 'Jogador', seat: seat };
        var el = document.createElement('article');
        el.className = 'rp-seat';
        el.dataset.seat = seat;
        el.style.setProperty('--player', color(seat));
        el.setAttribute('aria-label', 'Mesa de ' + who.nickname);
        el.innerHTML =
            '<div class="rp-seat-top">' + UI.avatar(who, 'md') +
                '<div class="rp-who"><b>' + esc(who.nickname) + '</b><small>' + (who.commander ? icon('crown') : '') +
                    '<span>' + esc(who.commander || who.deck || '') + '</span></small></div>' +
                '<div class="rp-chips"></div><div class="rp-tallies"></div>' +
                '<div class="rp-life"><b>40</b><small>vida</small><div class="rp-hits"></div></div>' +
            '</div>' +
            '<div class="rp-body"><div class="rp-rows">' +
                ROWS.map(function (row) {
                    return '<div class="rp-row" data-row="' + row[0] + '"><span class="rp-label">' + row[1] + '</span><span class="rp-count"></span><div class="rp-cards"></div></div>';
                }).join('') + '</div>' +
                '<div class="rp-rail">' +
                    '<div class="rp-pile-cmd" data-pile="cmd" title="Zona de comando"></div>' +
                    pileHtml(seat, 'lib', 'Deck', 'stack', false) + pileHtml(seat, 'hand', 'Mão', 'hand', false) +
                    pileHtml(seat, 'gy', 'Cemitério', 'skull', true) + pileHtml(seat, 'ex', 'Exílio', 'prohibit', true) +
                '</div><div class="rp-zone" hidden></div></div>';
        var o = { seat: seat, el: el, rows: {}, counts: {}, piles: {}, rowSig: {}, load: {}, dims: null, planKey: '', life: null, raf: 0 };
        o.chips = el.querySelector('.rp-chips');
        o.tallies = el.querySelector('.rp-tallies');
        o.lifeBox = el.querySelector('.rp-life');
        o.lifeB = o.lifeBox.querySelector('b');
        o.hits = el.querySelector('.rp-hits');
        o.body = el.querySelector('.rp-body');
        o.zone = el.querySelector('.rp-zone');
        o.cmd = el.querySelector('.rp-pile-cmd');
        ROWS.forEach(function (row) {
            o.rows[row[0]] = el.querySelector('.rp-row[data-row="' + row[0] + '"] .rp-cards');
            o.counts[row[0]] = el.querySelector('.rp-row[data-row="' + row[0] + '"] .rp-count');
        });
        ['lib', 'hand', 'gy', 'ex'].forEach(function (key) {
            var node = el.querySelector('.rp-pile[data-pile="' + key + '"]');
            o.piles[key] = { el: node, thumb: node.querySelector('.rp-thumb'), b: node.querySelector('b'), n: null };
        });
        if (window.ResizeObserver && sizeWatch) sizeWatch.observe(o.body);
        seatObjs[seat] = o;
        return o;
    }
    function isWinner(seat) {
        return DATA.winner === seat && TURNS[cur.t].kind === 'end' && cur.s === count(cur.t);
    }
    function setPile(pile, n, html) {
        if (pile.n !== n) { pile.b.textContent = n; pile.n = n; }
        pile.thumb.classList.toggle('is-empty', !n);
        if (html != null) setHtml(pile.thumb, n ? html : '');
    }
    function drawSeat(o, state, p) {
        var seat = p.s, turn = TURNS[cur.t];
        var ended = turn.kind === 'end' && cur.s === count(cur.t);
        o.el.classList.toggle('is-active', state.active === seat && !ended);
        o.el.classList.toggle('is-out', !p.alive);

        var chips = '';
        if (isWinner(seat)) chips += '<span class="chip chip-brass">' + icon('trophy') + ' Venceu</span>';
        if (!p.alive) chips += '<span class="chip chip-blood">' + icon('skull') + ' Eliminado</span>';
        if (state.titles.monarch === seat) chips += '<span class="chip chip-brass">' + icon('crown') + ' Monarca</span>';
        if (state.titles.initiative === seat) chips += '<span class="chip chip-sky">' + icon('flag-banner') + ' Iniciativa</span>';
        setHtml(o.chips, chips);

        var tallies = '';
        if (p.poison) {
            tallies += '<span class="rp-tally' + (p.poison >= 10 ? ' is-danger' : '') + '" data-tally="poison" title="' +
                plural(p.poison, 'marcador', 'marcadores') + ' de veneno; 10 eliminam">' + icon('drop') + p.poison + '</span>';
        }
        state.cmd.forEach(function (hit) {
            if (hit[0] !== seat) return;
            var source = CARDS[hit[2]], name = source ? source[0] : 'comandante', art = source ? safeUrl(source[1]) : '';
            tallies += '<span class="rp-tally' + (hit[3] >= 21 ? ' is-danger' : '') + '" data-tally="cmd:' + hit[1] + ':' + hit[2] +
                '" style="--player: ' + color(hit[1]) + '" title="Dano de comandante recebido de ' + esc(name) +
                (hit[1] != null ? ' (' + esc(nick(hit[1])) + ')' : '') + '; 21 eliminam">' +
                (art ? '<i style="background-image: url(\'' + esc(art) + '\')"></i>' : icon('sword')) + hit[3] + '</span>';
        });
        Object.keys(p.marks || {}).forEach(function (k) {
            tallies += '<span class="rp-tally" title="Marcador ' + esc(MARKS[k] || k) + '"><span class="rp-dot" style="--dot: ' +
                (MARK_DOTS[k] || 'var(--bone-2)') + '"></span>' + p.marks[k] + '</span>';
        });
        Object.keys(p.named || {}).forEach(function (k) {
            var name = k === 'other' && p.other_name ? p.other_name : (NAMED[k] || k);
            tallies += '<span class="rp-tally" title="Marcadores de ' + esc(name) + '">' + icon('circles-three') + p.named[k] + ' ' + esc(name) + '</span>';
        });
        setHtml(o.tallies, tallies);

        o.life = p.life;
        if (!o.raf) o.lifeB.textContent = p.life;
        o.lifeBox.classList.toggle('is-zero', p.life <= 0);
        o.lifeBox.classList.toggle('is-low', p.life > 0 && p.life <= 10);

        setPile(o.piles.lib, p.lib || 0, null);
        setPile(o.piles.hand, p.hand || 0, null);
        ['gy', 'ex'].forEach(function (zone) {
            var cards = p[zone], top = cards.length ? cards[cards.length - 1] : null;
            setPile(o.piles[zone], cards.length, top ? faceHtml(cardInfo(top), false) : '');
            o.piles[zone].el.setAttribute('aria-expanded', openZone && openZone.seat === seat && openZone.zone === zone ? 'true' : 'false');
        });
        sync(o.cmd, p.cmd.map(function (card) {
            return cardEl(Object.assign({ m: 1 }, card), { zone: 'Zona de comando', seat: seat });
        }));

        // Campo: cada carta com o que esta anexado a ela logo atras
        var attach = state.attach, byId = {}, children = {}, lists = { c: [], e: [], l: [] }, fresh = baseIds(cur.t);
        var load = { c: [0, 0], e: [0, 0], l: [0, 0] }, tally = { c: { n: 0, names: {} }, e: { n: 0, names: {} }, l: { n: 0, names: {} } };
        p.bf.forEach(function (card) { byId[card.i] = card; });
        function hosted(card) {
            var host = attach[card.i];
            return host && byId[host] && host !== card.i && !attach[host];
        }
        p.bf.forEach(function (card) { if (hosted(card)) (children[attach[card.i]] = children[attach[card.i]] || []).push(card); });
        p.bf.forEach(function (card) {
            if (hosted(card)) return;
            var group = [card].concat(children[card.i] || []), hostName = cardInfo(card).name;
            var nodes = group.map(function (item, position) {
                return cardEl(item, { isNew: !!fresh && !fresh[item.i], seat: seat, owner: item.o, note: state.notes[item.i],
                                      on: position ? hostName : '', holds: position ? 0 : group.length - 1 });
            });
            var node = nodes[0], units = 0, rowKey = lists[cardInfo(card).row] ? cardInfo(card).row : 'e';
            group.forEach(function (item, position) {
                var name = cardInfo(item).name;
                units += (item.t ? 1.397 : 1) - (position ? .46 : 0);
                tally[rowKey].n++;
                tally[rowKey].names[name] = (tally[rowKey].names[name] || 0) + 1;
            });
            if (group.length > 1) {
                node = groups[card.i];
                if (!node) {
                    node = groups[card.i] = document.createElement('span');
                    node.className = 'rp-group';
                }
                usedGroups[card.i] = true;
                sync(node, nodes);
            }
            load[rowKey][0]++;
            load[rowKey][1] += units;
            lists[rowKey].push(node);
        });
        ROWS.forEach(function (row) {
            var key = row[0], sig = lists[key].length + ':' + p.bf.map(function (card) { return card.i + (card.t ? 't' : ''); }).join(',');
            sync(o.rows[key], lists[key]);
            if (o.rowSig[key] !== sig) { o.rowSig[key] = sig; o.rows[key]._dirty = true; }
            // Fileira cheia: as cartas se sobrepoem, e este resumo diz quantas sao e quais se repetem
            var names = tally[key].names, twins = Object.keys(names).filter(function (name) { return names[name] > 1; })
                .sort(function (a, b) { return names[b] - names[a] || (a < b ? -1 : 1); });
            var parts = twins.map(function (name) { return names[name] + ' ' + name; });
            setHtml(o.counts[key], tally[key].n ? '<b>' + tally[key].n + '</b>' + (parts.length ? '<span>' + esc(parts.slice(0, 2).join(' · ')) + (parts.length > 2 ? ' …' : '') + '</span>' : '') : '');
            o.counts[key].title = tally[key].n ? plural(tally[key].n, 'carta', 'cartas') + ' em ' + row[1].toLowerCase() + (parts.length ? ': ' + parts.join(', ') : '') : '';
        });
        o.load = load;
        if (!narrow.matches && planKey(sizePlan(o)) !== o.planKey) needFit = true;
        drawZone(o, p);
    }
    function drawZone(o, p) {
        var zone = openZone && openZone.seat === p.s ? openZone.zone : null;
        if (!zone) {
            if (!o.zone.hidden) { o.zone.hidden = true; o.zone.innerHTML = ''; o.zone._sig = null; }
            return;
        }
        var cards = p[zone].slice().reverse(), sig = zone + canon(cards);
        o.zone.hidden = false;
        if (o.zone._sig === sig) return;
        o.zone._sig = sig;
        o.zone.innerHTML = '<div class="rp-zone-head"><span>' + ZONE_NAMES[zone] + ' de ' + esc(nick(p.s)) + '</span><small>' +
            (cards.length ? plural(cards.length, 'carta', 'cartas') + ', a mais recente primeiro' : 'nada aqui') + '</small>' +
            '<button type="button" data-zone-close title="Fechar" aria-label="Fechar">' + icon('x') + '</button></div><div class="rp-cards"></div>';
        var box = o.zone.lastChild;
        cards.forEach(function (card) { box.appendChild(fillCard(newCardNode(), card, { zone: ZONE_NAMES[zone], seat: p.s })); });
    }

    /* ---------------- Mesa ---------------- */
    function emptyHtml(turn) {
        var live = turn.live;
        return '<div class="panel empty">' + icon(live ? 'hourglass' : 'eye-slash') +
            '<h3>' + (live ? 'Turno em andamento' : 'A mesa deste turno não foi gravada') + '</h3>' +
            '<p>' + (live ? 'A mesa deste turno aparece aqui quando ele terminar. As jogadas feitas até agora estão na lista.'
                          : 'As jogadas do turno continuam na lista.') + '</p>' +
            (live ? '<a class="btn btn-primary" href="' + esc(CFG.live || '#') + '">' + icon(CFG.seated ? 'play' : 'eye') +
                (CFG.seated ? ' Voltar para a mesa' : ' Assistir ao vivo') + '</a>' : '') + '</div>';
    }
    function mounted(seat) {
        var o = seatObjs[seat];
        return o && o.el.parentNode === board ? o : null;
    }
    function drawBoard() {
        if (!board) return;
        if (!view) {
            if (boardKey !== 'empty:' + cur.t) {
                boardKey = 'empty:' + cur.t;
                board.classList.add('is-empty');
                board.innerHTML = emptyHtml(TURNS[cur.t]);
            }
            return;
        }
        var seats = view.players.map(function (p) { return p.s; });
        if (seats.indexOf(shownSeat) === -1) shownSeat = seats.indexOf(view.active) !== -1 ? view.active : seats[0];
        var want = narrow.matches ? [shownSeat] : seats;
        var key = 'seats:' + want.join(',');
        if (boardKey !== key) {
            boardKey = key;
            board.classList.remove('is-empty');
            board.innerHTML = '';
            board.dataset.seats = seats.length;
            want.forEach(function (seat) {
                var o = seatObj(seat);
                o.rowSig = {};
                board.appendChild(o.el);
            });
            needFit = true;
        }
        used = {};
        usedGroups = {};
        want.forEach(function (seat) { drawSeat(seatObj(seat), view, playerOf(view, seat)); });
        Object.keys(els).forEach(function (id) {
            if (!used[id]) { if (els[id].parentNode) els[id].parentNode.removeChild(els[id]); delete els[id]; }
        });
        Object.keys(groups).forEach(function (id) {
            if (!usedGroups[id]) { if (groups[id].parentNode) groups[id].parentNode.removeChild(groups[id]); delete groups[id]; }
        });
        if (needFit) fit(); else overlap(false);
    }
    // Tamanho da carta de um jogador. Com as tres fileiras em uso, a altura da fileira manda. Com fileira vazia, ela
    // encolhe para so o nome e as outras crescem: a carta cresce junto, ate onde a fileira mais cheia cabe quase sem
    // sobrepor. O tamanho anda em degraus, para a mesa nao ficar mudando de tamanho a cada carta que entra.
    var SLIM_ROW = 24, CARD_GAP = 5, EASE = .25, SIZE_STEP = 6;
    function sizePlan(o) {
        var d = o.dims;
        if (!d || !d.h) return null;
        var base = clamp(Math.floor((d.h / 3 - 10) / 1.397), 30, 104), used = 0;
        ROWS.forEach(function (row) { if (o.load[row[0]] && o.load[row[0]][0]) used++; });
        if (!used || used === 3) return { cw: base, rows: '' };
        var big = clamp(Math.floor(((d.h - (3 - used) * SLIM_ROW) / used - 10) / 1.397), base, 104), cw = big, room = d.w - 16;
        ROWS.forEach(function (row) {
            var load = o.load[row[0]], n = load ? load[0] : 0;
            if (n) cw = Math.min(cw, (room - (n - 1) * CARD_GAP) / Math.max(.5, load[1] - EASE * (n - 1)));
        });
        if (cw < big) cw = Math.max(base, base + Math.floor((cw - base) / SIZE_STEP) * SIZE_STEP);
        return { cw: cw, rows: ROWS.map(function (row) { return o.load[row[0]][0] ? 'minmax(0, 1fr)' : SLIM_ROW + 'px'; }).join(' ') };
    }
    function planKey(plan) { return plan ? plan.cw + '|' + plan.rows : ''; }
    // No computador a mesa cabe na tela: o tamanho da carta sai da altura da fileira, e a fileira cheia sobrepoe as cartas
    function fit() {
        needFit = false;
        if (!board) return;
        Object.keys(seatObjs).forEach(function (seat) {
            var o = mounted(seat);
            if (!o) return;
            if (narrow.matches) {
                o.el.style.removeProperty('--cw');
                o.el.style.removeProperty('--pw');
                o.el.style.removeProperty('--rows');
                o.dims = null;
                o.planKey = '';
                return;
            }
            var height = o.body.clientHeight;
            if (!height) return;
            o.dims = { h: height, w: o.rows.c.parentNode.clientWidth };
            var plan = sizePlan(o);
            o.planKey = planKey(plan);
            o.el.style.setProperty('--cw', plan.cw + 'px');
            if (plan.rows) o.el.style.setProperty('--rows', plan.rows); else o.el.style.removeProperty('--rows');
            o.el.style.setProperty('--pw', clamp(Math.floor((height - 30) / 5 / 1.397), 13, 30) + 'px');
        });
        overlap(true);
    }
    var LABEL_ROOM = 112;   // largura do nome da fileira ("CRIATURAS") mais a folga
    function overlap(all) {
        var boxes = [];
        Object.keys(seatObjs).forEach(function (seat) {
            var o = mounted(seat);
            if (!o) return;
            ROWS.forEach(function (row) {
                var box = o.rows[row[0]];
                if (all || box._dirty) boxes.push(box);
                box._dirty = false;
            });
        });
        if (!boxes.length) return;
        boxes.forEach(function (box) { box.style.setProperty('--ov', '0px'); });
        if (narrow.matches) { boxes.forEach(function (box) { box.parentNode.classList.remove('is-crowded'); }); return; }
        // Ler tudo, depois escrever tudo: fileira cheia aperta as cartas e esconde o nome dela, que ficaria por baixo
        var crowded = [];
        var plans = boxes.map(function (box, index) {
            var n = box.children.length;
            crowded[index] = n > 0 && box.scrollWidth > box.parentNode.clientWidth - LABEL_ROOM;
            if (n < 2) return 0;
            var over = box.scrollWidth - box.clientWidth;
            return over > 0 ? Math.ceil(over / (n - 1)) + 1 : 0;
        });
        boxes.forEach(function (box, index) {
            if (plans[index]) box.style.setProperty('--ov', plans[index] + 'px');
            box.parentNode.classList.toggle('is-crowded', crowded[index]);
        });
    }
    var fitFrame = 0;
    var sizeWatch = window.ResizeObserver ? new ResizeObserver(function () {
        if (fitFrame) return;
        fitFrame = requestAnimationFrame(function () { fitFrame = 0; if (view) fit(); drawChart(); });
    }) : null;

    /* ---------------- Celular: a faixa de jogadores ---------------- */
    var chipEls = {};
    function buildSeatsBar() {
        if (!seatsBar || !board) return;
        seatsBar.innerHTML = SEATS.map(function (seat) {
            var who = PLAYERS[seat];
            return '<button type="button" class="rp-seat-chip" data-seat="' + seat + '" style="--player: ' + color(seat) + '" aria-pressed="false">' +
                UI.avatar(who, 'xs') + '<span><b></b><small>' + esc(who.nickname) + '</small></span><div class="rp-hits"></div></button>';
        }).join('') + '<button type="button" class="rp-follow" id="rpFollow" aria-pressed="true" title="Acompanhar a jogada: a mesa mostra sozinha quem está jogando" aria-label="Acompanhar a jogada">' + icon('crosshair') + '</button>';
        Array.prototype.forEach.call(seatsBar.querySelectorAll('.rp-seat-chip'), function (chip) {
            chipEls[chip.dataset.seat] = { el: chip, b: chip.querySelector('b'), hits: chip.querySelector('.rp-hits') };
        });
        seatsBar.addEventListener('click', function (event) {
            var chip = event.target.closest('.rp-seat-chip');
            if (chip) {
                finishAll();
                shownSeat = parseInt(chip.dataset.seat, 10);
                following = false;
                renderAll();
                return;
            }
            if (event.target.closest('.rp-follow')) {
                following = !following;
                if (following && view && view.active != null) shownSeat = view.active;
                finishAll();
                renderAll();
            }
        });
    }
    function drawSeatsBar() {
        if (!seatsBar || !board) return;
        seatsBar.classList.toggle('is-off', !view);
        SEATS.forEach(function (seat) {
            var chip = chipEls[seat], p = view ? playerOf(view, seat) : null;
            if (!chip) return;
            chip.el.disabled = !p;
            chip.b.textContent = p ? p.life : '-';
            chip.el.classList.toggle('is-shown', !!p && seat === shownSeat);
            chip.el.classList.toggle('is-turn', !!view && view.active === seat);
            chip.el.classList.toggle('is-out', !!p && !p.alive);
            chip.el.setAttribute('aria-pressed', p && seat === shownSeat ? 'true' : 'false');
            chip.el.title = nick(seat) + (p ? ', ' + p.life + ' de vida' : '');
        });
        var follow = $('rpFollow');
        if (follow) follow.setAttribute('aria-pressed', following ? 'true' : 'false');
    }

    /* ---------------- Jogadas do turno, legenda e onde estamos ---------------- */
    function drawPlays() {
        var turn = TURNS[cur.t], plays = turn.plays;
        if (playsKey !== cur.t) {
            playsKey = cur.t;
            $('rpPlaysTitle').textContent = 'Jogadas do turno ' + turn.n;
            $('rpPlaysCount').textContent = plural(plays.length, 'jogada', 'jogadas');
            $('rpTabCount').textContent = '(' + plays.length + ')';
            playsList.innerHTML = plays.length ? plays.map(function (play, index) {
                var mark = play[3], who = PLAYERS[play[0]];
                var sign = MARK_ICONS[mark]
                    ? '<span class="rp-mark">' + icon(MARK_ICONS[mark]) + '</span>'
                    : (who ? UI.avatar(who, 'xs') : '<span class="rp-mark">' + icon(KIND_ICONS[play[6]] || 'cards') + '</span>');
                return '<li class="rp-play' + (mark ? ' is-' + mark : '') + '" data-step="' + (index + 1) + '" tabindex="0" role="button">' + sign +
                    '<p>' + pretty(play[1]) + '</p><time>' + clock(play[2]) + '</time></li>';
            }).join('') : '<li class="rp-plays-none">Nenhuma jogada registrada neste turno.</li>';
            playsList.scrollTop = 0;
        }
        if (!plays.length) return;
        var now = null;
        Array.prototype.forEach.call(playsList.children, function (item, index) {
            item.classList.toggle('is-now', index === cur.s - 1);
            item.classList.toggle('is-next', index >= cur.s);
            if (index === cur.s - 1) { item.setAttribute('aria-current', 'step'); now = item; } else item.removeAttribute('aria-current');
        });
        if (now && playsList.scrollHeight > playsList.clientHeight + 2) {
            var top = now.offsetTop, bottom = top + now.offsetHeight;
            if (top < playsList.scrollTop + 4) playsList.scrollTop = Math.max(0, top - 40);
            else if (bottom > playsList.scrollTop + playsList.clientHeight - 4) playsList.scrollTop = bottom - playsList.clientHeight + 40;
        } else if (!now) playsList.scrollTop = 0;
    }
    function drawCaption(fresh) {
        var box = $('rpCaption'), turn = TURNS[cur.t], n = count(cur.t), play = cur.s ? turn.plays[cur.s - 1] : null;
        var html, cls = 'rp-caption';
        if (play) {
            var mark = play[3], who = PLAYERS[play[0]];
            html = '<span class="rp-cap-kind">' + icon(MARK_ICONS[mark] || KIND_ICONS[play[6]] || 'cards') + '</span>' +
                (who && mark !== 'turn' ? UI.avatar(who, 'xs') : '') + '<span class="rp-cap-text">' + pretty(play[1]) + '</span>';
            if (mark) cls += ' is-' + mark;
        } else {
            html = '<span class="rp-cap-kind">' + icon(cur.t === 0 ? 'play' : 'hourglass') + '</span><span class="rp-cap-text">' +
                (cur.t === 0 ? 'Começo da partida. Toque em tocar para ver jogada a jogada.' : 'Começo do turno ' + turn.n + '.') + '</span>';
            cls += ' is-idle';
        }
        html += n ? '<span class="rp-cap-step" title="Jogada ' + cur.s + ' de ' + n + ' deste turno">' + cur.s + '/' + n + '</span>' : '';
        box.className = cls;
        box.innerHTML = html;
        if (fresh && play && !reduce.matches) {
            void box.offsetWidth;
            box.classList.add('is-fresh');
        }
    }
    function drawNow() {
        var turn = TURNS[cur.t], n = count(cur.t);
        var active = view && view.active != null ? view.active : turn.active;
        var who = PLAYERS[active];
        var where = turn.kind === 'end' && cur.s === n ? 'fim da partida'
            : turn.live ? 'em andamento'
            : cur.s === n && turn.frame ? 'mesa no fim do turno'
            : cur.s === 0 ? 'começo do turno'
            : 'jogada ' + cur.s + ' de ' + n;
        var dayNight = view ? view.daynight : '';
        setHtml($('rpNow'), (who ? UI.avatar(who, 'sm') : '') +
            '<div class="rp-now-text"><b>Turno ' + turn.n + ' de ' + TURNS.length + '</b>' +
            '<span>' + (who ? 'vez de ' + esc(who.nickname) : 'sem registro de quem jogava') + ' &middot; ' + where + '</span></div>' +
            (dayNight ? '<span class="chip chip-sky" id="rpDayNight" title="Dia ou noite na mesa neste ponto da partida">' +
                icon(dayNight === 'night' ? 'moon' : 'sun') + (dayNight === 'night' ? ' Noite' : ' Dia') + '</span>' : ''));
    }
    function buildStrip() {
        strip.innerHTML = TURNS.map(function (turn, index) {
            var out = turn.plays.some(function (p) { return p[3] === 'out'; });
            var win = turn.plays.some(function (p) { return p[3] === 'win'; });
            var label = 'Turno ' + turn.n + (turn.active != null ? ', de ' + nick(turn.active) : '') +
                (win ? ' (fim da partida)' : out ? ' (alguém foi eliminado)' : '');
            return '<button type="button" class="rp-tick' + (DATA.frames && !turn.frame ? ' no-board' : '') +
                '" style="--player: ' + (turn.active != null ? color(turn.active) : 'var(--bone-3)') +
                '" data-index="' + index + '" title="' + esc(label) + '" aria-label="' + esc(label) + '"><span>' + turn.n + '</span></button>';
        }).join('');
        strip.classList.toggle('is-dense', TURNS.length > (narrow.matches ? 14 : 34));
        var strong = {};
        (DATA.moments || []).forEach(function (moment) { if (moment[2] === 'out' || moment[2] === 'win') strong[moment[0] + ':' + moment[1]] = true; });
        marksLane.innerHTML = (DATA.moments || []).map(function (moment, index) {
            var turn = TURNS[moment[0]];
            if (!turn || (moment[2] === 'hit' && strong[moment[0] + ':' + moment[1]])) return '';   // o golpe que eliminou ja tem o sinal da eliminacao
            var meta = MOMENTS[moment[2]] || ['circle', ''];
            var at = (moment[0] + (moment[1] + 1) / Math.max(1, turn.plays.length)) / TURNS.length;
            var text = moment[2] === 'hit' ? 'Golpe de ' + moment[4] + ' em ' + nick(moment[3]) : moment[4];
            var label = meta[1] + ', turno ' + turn.n + ': ' + text;
            return '<button type="button" class="rp-moment is-' + moment[2] + '" data-moment="' + index + '" style="left: ' + (at * 100).toFixed(3) +
                '%" title="' + esc(label) + '" aria-label="' + esc(label) + '">' + icon(meta[0]) + '</button>';
        }).join('');
    }
    function drawStrip() {
        Array.prototype.forEach.call(strip.children, function (tick, i) {
            tick.classList.toggle('is-now', i === cur.t);
            tick.classList.toggle('is-past', i < cur.t);
            if (i === cur.t) tick.setAttribute('aria-current', 'true'); else tick.removeAttribute('aria-current');
        });
        $('rpFill').firstChild.style.width = (progress() * 100).toFixed(2) + '%';
        var moments = DATA.moments || [];
        Array.prototype.forEach.call(marksLane.children, function (node) {
            var moment = moments[node.dataset.moment];
            node.classList.toggle('is-past', !!moment && (moment[0] < cur.t || (moment[0] === cur.t && moment[1] < cur.s)));
        });
        var first = cur.t === 0 && cur.s === 0, end = atEnd();
        $('rpFirst').disabled = $('rpBack').disabled = first;
        $('rpPrev').disabled = cur.t === 0;
        $('rpLast').disabled = $('rpFwd').disabled = end;
        $('rpNext').disabled = cur.t === lastTurn() && cur.s === count(cur.t);
    }
    function writeUrl(now) {
        clearTimeout(urlTimer);
        var write = function () {
            try {
                var url = new URL(window.location.href);
                url.searchParams.set('t', TURNS[cur.t].n);
                if (cur.s < count(cur.t)) url.searchParams.set('s', cur.s); else url.searchParams.delete('s');
                history.replaceState(null, '', url);
            } catch (e) { /* endereco fica como esta */ }
        };
        if (now) write(); else urlTimer = setTimeout(write, 500);
    }
    function renderAll(fresh) {
        drawBoard();
        drawSeatsBar();
        drawPlays();
        drawNow();
        drawCaption(fresh);
        drawStrip();
        drawCursor();
    }

    /* ---------------- Movimento ---------------- */
    function track(anim, done) {
        var entry = [anim, done];
        anims.push(entry);
        anim.onfinish = function () {
            var index = anims.indexOf(entry);
            if (index !== -1) anims.splice(index, 1);
            if (done) done();
        };
    }
    function later(fn, ms, drop) {
        var entry = { fn: fn, drop: drop, id: 0 };
        entry.id = setTimeout(function () {
            var index = laters.indexOf(entry);
            if (index !== -1) laters.splice(index, 1);
            fn();
        }, ms);
        laters.push(entry);
    }
    // Termina na hora tudo o que esta em movimento: a mesa ja esta no estado final, so some o enfeite
    function finishAll() {
        var running = anims, waiting = laters;
        anims = [];
        laters = [];
        running.forEach(function (entry) {
            entry[0].onfinish = null;
            try { entry[0].cancel(); } catch (e) { /* ja terminou */ }
            if (entry[1]) entry[1]();
        });
        waiting.forEach(function (entry) {
            clearTimeout(entry.id);
            if (!entry.drop) entry.fn();
        });
        Object.keys(seatObjs).forEach(function (seat) {
            var o = seatObjs[seat];
            if (o.raf) { cancelAnimationFrame(o.raf); o.raf = 0; }
            if (o.life != null) o.lifeB.textContent = o.life;
        });
        Object.keys(bubbles).forEach(function (key) { if (bubbles[key].el.parentNode) bubbles[key].el.parentNode.removeChild(bubbles[key].el); });
        bubbles = {};
        if (fxLayer) fxLayer.innerHTML = '';
    }
    function measure() {
        var rects = {};
        Object.keys(els).forEach(function (id) { if (els[id].isConnected) rects[id] = els[id].getBoundingClientRect(); });
        return rects;
    }
    function spotOf(rect, tapped) {
        if (!rect || !rect.width) return null;
        return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2, w: Math.min(rect.width, rect.height), rot: tapped ? 90 : 0 };
    }
    // Onde fica uma zona de um jogador na tela: a pilha dele na mesa ou, no celular, a ficha dele na faixa de jogadores
    function anchor(seat, zone) {
        var o = mounted(seat), node = null;
        if (o) node = zone === 'cmd' ? o.cmd : (o.piles[zone] ? o.piles[zone].thumb : null);
        if (!node && chipEls[seat]) node = chipEls[seat].el.querySelector('.avatar');
        return node ? spotOf(node.getBoundingClientRect(), false) : null;
    }
    function place3(spot, scale) {
        return 'translate(' + (spot.x - GHOST_W / 2).toFixed(1) + 'px,' + (spot.y - GHOST_H / 2).toFixed(1) + 'px) rotate(' + (spot.rot || 0) + 'deg) scale(' + scale.toFixed(3) + ')';
    }
    // Uma copia solta da carta voa de um ponto a outro e some
    function fly(card, from, to, delay) {
        if (!from || !fxLayer) return;
        var ghost = document.createElement('div');
        ghost.className = 'rp-ghost';
        ghost.style.width = GHOST_W + 'px';
        ghost.style.height = GHOST_H + 'px';
        ghost.innerHTML = card ? faceHtml(cardInfo(card), false) : backHtml();
        fxLayer.appendChild(ghost);
        var k0 = from.w / GHOST_W, frames;
        if (to) {
            var k1 = to.w / GHOST_W;
            frames = [{ transform: place3(from, k0), opacity: 1 }, { transform: place3(to, k1), opacity: 1, offset: .82 },
                      { transform: place3(to, k1 * .7), opacity: 0 }];
        } else {
            frames = [{ transform: place3(from, k0), opacity: 1 }, { transform: place3(from, k0 * .55), opacity: 0 }];
        }
        track(ghost.animate(frames, { duration: dur(to ? 520 : 380), delay: delay || 0, easing: 'cubic-bezier(.3,.7,.2,1)', fill: 'both' }),
            function () { if (ghost.parentNode) ghost.parentNode.removeChild(ghost); });
    }
    function lift(el) {
        el.classList.add('is-flying');
        var box = el.closest('.rp-cards'), seat = el.closest('.rp-seat');
        if (box) box.classList.add('has-flight');
        if (seat) seat.classList.add('has-flight');
        return function () {
            el.classList.remove('is-flying');
            if (box && !box.querySelector('.is-flying')) box.classList.remove('has-flight');
            if (seat && !seat.querySelector('.is-flying')) seat.classList.remove('has-flight');
        };
    }
    function restart(node, cls, ms) {
        node.classList.remove(cls);
        void node.offsetWidth;
        node.classList.add(cls);
        later(function () { node.classList.remove(cls); }, ms);
    }
    function bump(pile) { if (pile) restart(pile.el, 'is-bump', dur(480)); }

    // O que a jogada vai mexer, anotado antes de a mesa mudar
    function capture(state, ops) {
        var pre = { p: {}, cmd: clone(state.cmd), cards: {}, piles: {} };
        state.players.forEach(function (p) {
            pre.p[p.s] = { life: p.life, poison: p.poison || 0, alive: p.alive !== false, hand: p.hand || 0, lib: p.lib || 0 };
            pre.piles[p.s] = { gy: p.gy.length, ex: p.ex.length };
        });
        (ops || []).forEach(function (op) {
            if (op[0] !== 'del' && op[0] !== 'card') return;
            var p = playerOf(state, op[1]), id = op[0] === 'del' ? op[3] : op[3].i;
            (p ? p[op[2]] : []).forEach(function (card) { if (card.i === id) pre.cards[id] = card; });
        });
        return pre;
    }
    // A carta que so troca de id ao entrar no campo (o id de fora do campo e da reconstrucao) continua o mesmo elemento
    function rename(ops, first) {
        (ops || []).forEach(function (op) {
            if (op[0] !== 'add' || !op[5] || op[5][0] !== 'was') return;
            var old = op[5][1], id = op[3].i;
            if (!els[old] || els[id]) return;
            els[id] = els[old];
            delete els[old];
            els[id].dataset.id = id;
            if (first && first[old]) { first[id] = first[old]; delete first[old]; }
        });
    }
    var PILES = { gy: 1, ex: 1, hand: 1, lib: 1 };
    function runFx(ops, pre, first, play) {
        var delAt = {}, addAt = {}, wasOf = {}, stagger = 0, flown = {};
        ops.forEach(function (op) {
            if (op[0] === 'del') delAt[op[3]] = op;
            if (op[0] === 'add') { addAt[op[3].i] = op; if (op[5] && op[5][0] === 'was') wasOf[op[5][1]] = op; }
        });
        var step = dur(90);
        ops.forEach(function (op) {
            var id, src, from, to, el, spot, card;
            if (op[0] === 'add') {
                id = op[3].i;
                src = op[5];
                from = null;
                if (src && src[0] === 'was') from = delAt[src[1]] ? { zone: delAt[src[1]][2], seat: delAt[src[1]][1], id: src[1] } : null;
                else if (src) from = { zone: src[0], seat: src[1] };
                else if (delAt[id]) from = { zone: delAt[id][2], seat: delAt[id][1], id: id };
                if (op[2] === 'bf' || op[2] === 'cmd') {
                    el = els[id];
                    if (!el || !el.isConnected) {
                        // o jogador que recebe a carta nao esta na tela (celular): ela voa ate a ficha dele
                        if (from && from.id && first[from.id]) fly(op[3], spotOf(first[from.id], pre.cards[from.id] && pre.cards[from.id].t), anchor(op[1], op[2]), stagger);
                        return;
                    }
                    if (first[id]) return;                 // ja estava na tela: o passo de deslizar cuida dela
                    flown[id] = true;
                    var done = lift(el), rect = el.getBoundingClientRect(), mine = spotOf(rect, false);
                    spot = from && PILES[from.zone] ? anchor(from.seat, from.zone) : from && from.id ? anchor(from.seat, from.zone) : null;
                    if (spot && mine) {
                        track(el.animate([
                            { transform: 'translate(' + (spot.x - mine.x).toFixed(1) + 'px,' + (spot.y - mine.y).toFixed(1) + 'px) scale(' + (spot.w / mine.w).toFixed(3) + ')', opacity: .5 },
                            { opacity: 1, offset: .25 },
                            { transform: 'none', opacity: 1 }], { duration: dur(520), delay: stagger, easing: 'cubic-bezier(.3,.7,.2,1)', fill: 'backwards' }), done);
                    } else if (from && from.zone === 'new') {
                        track(el.animate([{ transform: 'scale(.2)', opacity: 0 }, { transform: 'scale(1.14)', opacity: 1, offset: .7 }, { transform: 'none', opacity: 1 }],
                            { duration: dur(420), delay: stagger, easing: 'ease-out', fill: 'backwards' }), done);
                    } else {
                        track(el.animate([{ opacity: 0 }, { opacity: 1 }], { duration: dur(320), delay: stagger, fill: 'backwards' }), done);
                    }
                    stagger += step;
                } else {
                    // chega ao cemiterio ou ao exilio: voa ate a pilha
                    to = anchor(op[1], op[2]);
                    if (from && from.id && first[from.id]) spot = spotOf(first[from.id], pre.cards[from.id] && pre.cards[from.id].t);
                    else if (from && from.zone !== 'new') spot = anchor(from.seat, from.zone);
                    else spot = null;
                    if (spot && to) { fly(op[3], spot, to, stagger); stagger += step; }
                    if (mounted(op[1])) later(function () { bump(mounted(op[1]) && mounted(op[1]).piles[op[2]]); }, dur(380) + stagger);
                }
            } else if (op[0] === 'del') {
                id = op[3];
                if (addAt[id] || wasOf[id]) return;        // foi para outra zona: a op de chegada desenha o caminho
                card = pre.cards[id];
                to = op[4];
                if (op[2] === 'bf' || op[2] === 'cmd') spot = first[id] ? spotOf(first[id], card && card.t) : null;
                else spot = to ? anchor(op[1], op[2]) : null;
                if (!spot) return;
                if (to && PILES[to[0]]) {
                    fly(card, spot, anchor(to[1], to[0]), stagger);
                    if (mounted(to[1])) later(function () { bump(mounted(to[1]) && mounted(to[1]).piles[to[0]]); }, dur(380) + stagger);
                } else fly(card, spot, null, stagger);
                stagger += step;
            } else if (op[0] === 'card') {
                el = els[op[3].i];
                card = pre.cards[op[3].i];
                if (!el || !el.isConnected || !card) return;
                if (counterTotal(card) !== counterTotal(op[3]) || canon(card.n || {}) !== canon(op[3].n || {})) {
                    restart(el, 'is-pulse', dur(620));
                    restart(el, 'is-bumped', dur(520));
                }
                if (!!card.x !== !!op[3].x || !!card.fd !== !!op[3].fd) {
                    track(el.animate([{ transform: 'scaleX(0)' }, { transform: 'scaleX(1)' }], { duration: dur(300), easing: 'ease-out' }), lift(el));
                }
            }
        });
        // Quem ja estava na tela e mudou de lugar desliza ate o lugar novo
        Object.keys(first).forEach(function (id) {
            var el = els[id];
            if (!el || !el.isConnected || flown[id]) return;
            var rect = el.getBoundingClientRect();
            var dx = first[id].left + first[id].width / 2 - rect.left - rect.width / 2;
            var dy = first[id].top + first[id].height / 2 - rect.top - rect.height / 2;
            var grow = rect.width ? first[id].width / rect.width : 1;
            if (Math.abs(grow - 1) < .03) grow = 1;
            if (Math.abs(dx) < 1.5 && Math.abs(dy) < 1.5 && grow === 1) return;
            var far = Math.abs(dx) + Math.abs(dy) > 60;
            track(el.animate([{ transform: 'translate(' + dx.toFixed(1) + 'px,' + dy.toFixed(1) + 'px)' + (grow !== 1 ? ' scale(' + grow.toFixed(3) + ')' : '') }, { transform: 'none' }],
                { duration: dur(far ? 480 : 260), easing: 'cubic-bezier(.3,.7,.2,1)' }), far ? lift(el) : null);
        });
        // Compra (biblioteca -> mao) e carta devolvida (mao -> biblioteca): voa o verso, a carta nao e de ninguem ver
        view.players.forEach(function (p) {
            var b = pre.p[p.s];
            if (!b) return;
            var hand = (p.hand || 0) - b.hand, lib = (p.lib || 0) - b.lib, i, n;
            ops.forEach(function (op) {
                if (op[0] === 'del' && op[4] && op[4][1] === p.s) { if (op[4][0] === 'hand') hand--; if (op[4][0] === 'lib') lib--; }
                if (op[0] === 'add' && op[5] && op[5][1] === p.s) { if (op[5][0] === 'hand') hand++; if (op[5][0] === 'lib') lib++; }
            });
            var source = lib < 0 && hand > 0 ? 'lib' : hand < 0 && lib > 0 ? 'hand' : null;
            if (!source) return;
            n = Math.min(7, Math.min(Math.abs(lib), Math.abs(hand)));
            var out = anchor(p.s, source), into = anchor(p.s, source === 'lib' ? 'hand' : 'lib');
            for (i = 0; out && into && i < n; i++) fly(null, out, into, i * dur(70));
            if (mounted(p.s)) bump(mounted(p.s).piles[source === 'lib' ? 'hand' : 'lib']);
        });
    }
    // Vida, veneno, dano de comandante e eliminacao: saem da comparacao da mesa de antes com a de agora
    function lifeFx(pre, play) {
        var won = play && play[3] === 'win';
        view.players.forEach(function (p) {
            var b = pre.p[p.s];
            if (!b) return;
            var o = mounted(p.s), delta = p.life - b.life, venom = (p.poison || 0) - b.poison, source = null;
            view.cmd.forEach(function (hit) {
                if (hit[0] !== p.s) return;
                var was = 0;
                pre.cmd.forEach(function (old) { if (old[0] === hit[0] && old[1] === hit[1] && old[2] === hit[2]) was = old[3]; });
                if (hit[3] > was) {
                    source = hit;
                    if (o) { var tally = o.tallies.querySelector('[data-tally="cmd:' + hit[1] + ':' + hit[2] + '"]'); if (tally) restart(tally, 'is-bump', dur(520)); }
                }
            });
            if (delta) {
                var art = source && CARDS[source[2]] ? safeUrl(CARDS[source[2]][1]) : '';
                bubble(p.s, 'life', delta, source ? (art ? '<i style="background-image: url(\'' + esc(art) + '\')"></i>' : icon('sword')) + '<small>comandante</small>' : '');
                if (o) {
                    tween(o, b.life, p.life);
                    restart(o.el, delta < 0 ? 'is-struck' : 'is-healed', dur(560));
                    if (delta < 0 && moving()) {
                        var far = -delta >= BIG_HIT ? 9 : 4;
                        track(o.el.animate([{ transform: 'none' }, { transform: 'translate(' + (-far) + 'px,2px)' }, { transform: 'translate(' + far + 'px,-2px)' },
                            { transform: 'translate(' + (-far / 2) + 'px,1px)' }, { transform: 'none' }], { duration: dur(-delta >= BIG_HIT ? 460 : 300), easing: 'ease-out' }));
                    }
                }
            }
            if (venom) {
                bubble(p.s, 'poison', -venom, icon('drop') + '<small>veneno</small>');
                if (o) { var mark = o.tallies.querySelector('[data-tally="poison"]'); if (mark) restart(mark, 'is-bump', dur(520)); }
            }
            if (b.alive && p.alive === false) stamp(p.s, false);
            else if (!b.alive && p.alive !== false) stamp(p.s, true);
        });
        if (won) later(showEnd, dur(700), true);
    }
    // Ataque declarado: as atacantes dao um bote na direcao de quem e atacado, que leva o sinal de "sob ataque"
    function attackFx(ops, animated) {
        ops.forEach(function (op) {
            if (op[0] !== 'fx' || op[1] !== 'attack') return;
            var target = mounted(op[3]), host = target && boardVisible() ? target.hits : (chipEls[op[3]] && seatsBar && seatsBar.offsetParent !== null ? chipEls[op[3]].hits : null);
            if (host) {
                var flag = document.createElement('span');
                flag.className = 'rp-hit is-aim';
                flag.innerHTML = icon('sword') + '<small>sob ataque de ' + esc(nick(op[2])) + '</small>';
                host.appendChild(flag);
                later(function () { if (flag.parentNode) flag.parentNode.removeChild(flag); }, Math.max(800, dur(1500)));
            }
            if (!animated) return;
            var aim = target ? target.el.getBoundingClientRect() : (chipEls[op[3]] ? chipEls[op[3]].el.getBoundingClientRect() : null);
            (op[4] || []).forEach(function (id, index) {
                var el = els[id];
                if (!el || !el.isConnected) return;
                var box = el.getBoundingClientRect(), dx = 0, dy = -16;
                if (aim && aim.width) {
                    var vx = aim.left + aim.width / 2 - box.left - box.width / 2, vy = aim.top + aim.height / 2 - box.top - box.height / 2;
                    var length = Math.max(1, Math.sqrt(vx * vx + vy * vy)), reach = Math.min(26, length * .5);
                    dx = vx / length * reach;
                    dy = vy / length * reach;
                }
                restart(el, 'is-pulse', dur(620));
                track(el.animate([{ transform: 'none' }, { transform: 'translate(' + dx.toFixed(1) + 'px,' + dy.toFixed(1) + 'px) scale(1.1)', offset: .4 }, { transform: 'none' }],
                    { duration: dur(520), delay: index * dur(70), easing: 'ease-in-out' }), lift(el));
            });
        });
    }
    function tween(o, from, to) {
        if (o.raf) cancelAnimationFrame(o.raf);
        if (!moving() || Math.abs(to - from) < 2) { o.raf = 0; o.lifeB.textContent = to; return; }
        var start = performance.now(), length = dur(Math.min(760, 260 + Math.abs(to - from) * 24));
        o.lifeB.textContent = from;
        var tick = function (now) {
            var k = clamp((now - start) / length, 0, 1);
            o.lifeB.textContent = Math.round(from + (to - from) * k);
            o.raf = k < 1 ? requestAnimationFrame(tick) : 0;
        };
        o.raf = requestAnimationFrame(tick);
    }
    // O numero ao lado da vida. Cliques seguidos no mesmo sentido somam no mesmo numero em vez de empilhar.
    function bubble(seat, type, delta, extra) {
        var o = mounted(seat), host = o && boardVisible() ? o.hits : (chipEls[seat] && seatsBar && seatsBar.offsetParent !== null ? chipEls[seat].hits : null);
        if (!host) return;
        var key = seat + ':' + type, entry = bubbles[key];
        if (entry && (entry.total < 0) === (delta < 0) && entry.el.parentNode === host) {
            entry.total += delta;
            clearTimeout(entry.timer);
        } else {
            if (entry && entry.el.parentNode) entry.el.parentNode.removeChild(entry.el);
            entry = bubbles[key] = { el: document.createElement('span'), total: delta, timer: 0 };
            host.appendChild(entry.el);
            if (moving()) entry.el.animate([{ transform: 'scale(.5)', opacity: 0 }, { transform: 'scale(1.12)', opacity: 1, offset: .6 }, { transform: 'none', opacity: 1 }],
                { duration: dur(300), easing: 'ease-out' });
        }
        var total = entry.total, amount = Math.abs(total);
        entry.el.className = 'rp-hit ' + (total < 0 ? 'is-down' : 'is-up') + (amount >= BIG_HIT && type === 'life' ? ' is-big' : '');
        entry.el.innerHTML = (type === 'poison' ? '+' : total > 0 ? '+' : '&minus;') + amount + (extra || '');
        entry.timer = setTimeout(function () {
            if (bubbles[key] === entry) delete bubbles[key];
            var gone = function () { if (entry.el.parentNode) entry.el.parentNode.removeChild(entry.el); };
            if (moving() && entry.el.isConnected) {
                var fade = entry.el.animate([{ opacity: 1, transform: 'none' }, { opacity: 0, transform: 'translateY(-14px)' }], { duration: dur(340), easing: 'ease-in', fill: 'forwards' });
                fade.onfinish = gone;
                fade.oncancel = gone;
            } else gone();
        }, Math.max(700, dur(1700)));
    }
    function stamp(seat, back) {
        var o = mounted(seat);
        if (!o || !boardVisible()) return;
        var node = document.createElement('div');
        node.className = 'rp-stamp' + (back ? ' is-back' : '');
        node.innerHTML = icon(back ? 'heart' : 'skull') + (back ? 'De volta' : 'Eliminado');
        o.body.appendChild(node);
        var gone = function () { if (node.parentNode) node.parentNode.removeChild(node); };
        if (!moving()) { later(gone, Math.max(900, dur(2400))); return; }
        var at = 'translate(-50%, -50%) rotate(-5deg) ';
        track(node.animate([{ transform: at + 'scale(1.9)', opacity: 0 }, { transform: at + 'scale(1)', opacity: 1, offset: .1 },
            { transform: at + 'scale(1)', opacity: 1, offset: .86 }, { transform: at + 'scale(1)', opacity: 0 }],
            { duration: Math.max(900, dur(2600)), easing: 'ease-out' }), gone);
    }

    /* ---------------- Fim da partida ---------------- */
    function artOf(seat) {
        var who = PLAYERS[seat] || {}, found = '';
        Object.keys(CARDS).forEach(function (id) {
            var card = CARDS[id];
            if (!found && who.commander && (card[0] === who.commander || card[0].split(' // ')[0] === who.commander)) found = safeUrl(card[2] || card[1]);
        });
        return found || safeUrl(who.photo_url || '');
    }
    function showEnd() {
        if (!endBox || DATA.winner == null) return;
        var who = PLAYERS[DATA.winner] || {}, sum = DATA.summary || {}, art = artOf(DATA.winner);
        var outs = (sum.outs || []).map(function (out) {
            return '<li>' + icon('skull') + '<span>' + outText(out) + ' <span class="dim">&middot; turno ' + TURNS[out.t].n + '</span></span></li>';
        }).join('');
        endBox.innerHTML = '<div class="rp-end-card" role="dialog" aria-label="Fim da partida" style="--player: ' + color(DATA.winner) + '">' +
            (art ? '<div class="rp-end-art" style="background-image: url(\'' + esc(art) + '\')"></div>' : '') +
            '<span class="eyebrow">' + icon('trophy') + ' Fim da partida</span>' +
            '<h2>' + esc(who.nickname || 'Jogador') + ' venceu</h2>' +
            (who.commander ? '<p>com ' + esc(who.commander) + '</p>' : '') +
            '<div class="rp-end-stats"><div><b>' + (sum.turns || TURNS.length) + '</b><small>turnos</small></div><div><b>' + span(sum.ms || 0) +
            '</b><small>de jogo</small></div><div><b>' + (sum.plays || 0) + '</b><small>jogadas</small></div></div>' +
            (outs ? '<ul class="rp-end-outs">' + outs + '</ul>' : '') +
            '<div class="rp-end-actions"><button type="button" class="btn btn-primary" data-end="again">' + icon('arrow-counter-clockwise') + ' Ver de novo</button>' +
            '<button type="button" class="btn btn-ghost" data-end="close">' + icon('cards') + ' Ver a mesa final</button></div></div>';
        endBox.hidden = false;
    }
    function hideEnd() { if (endBox && !endBox.hidden) { endBox.hidden = true; endBox.innerHTML = ''; } }
    function outText(out) {
        var target = '<b>' + esc(nick(out.seat)) + '</b>';
        if (out.how === 'concede') return target + ' desistiu';
        if (out.by != null) return '<b>' + esc(nick(out.by)) + '</b> eliminou ' + target + (out.how === 'cmd' ? ' com dano de comandante' : '');
        return target + ' foi eliminado' + (out.how === 'cmd' ? ' por dano de comandante' : '');
    }

    /* ---------------- Andar pelo replay ---------------- */
    // Vai direto a uma posicao, sem movimento
    function place(t, s, keep) {
        if (!keep) stop();
        finishAll();
        hideEnd();
        hideZoom();
        t = clamp(t, 0, lastTurn());
        s = clamp(s, 0, count(t));
        cur = { t: t, s: s };
        view = stateAt(t, s);
        if (view && following && narrow.matches) {
            var active = view.active != null ? view.active : TURNS[t].active;
            if (active != null && playerOf(view, active)) shownSeat = active;
        }
        renderAll(false);
        writeUrl(true);
        preload();
    }
    function go(index, keep) { place(index, count(clamp(index, 0, lastTurn())), keep); }
    function focusSeat(ops) {
        var found = null;
        [function (op) { return op[0] === 'pl' && op[2] === 'alive'; }, function (op) { return op[0] === 'life'; },
         function (op) { return op[0] === 'add' || op[0] === 'del' || op[0] === 'card'; }].forEach(function (test) {
            if (found == null) ops.forEach(function (op) { if (found == null && test(op)) found = op[1]; });
        });
        if (found == null) ops.forEach(function (op) { if (op[0] === 'tbl' && op[1] === 'active' && op[2] != null) found = op[2]; });
        if (found == null) ops.forEach(function (op) { if (op[0] === 'fx' && op[1] === 'attack') found = op[2]; });
        return found;
    }
    // Avanca uma jogada, com o movimento dela. Devolve false quando nao ha mais o que avancar.
    function forward() {
        var next = after(cur.t, cur.s);
        if (!next) return false;
        finishAll();
        hideEnd();
        if (next.t !== cur.t) {
            cur = { t: next.t, s: 0 };
            view = stateAt(next.t, 0);
            if (next.s === 0) { renderAll(false); writeUrl(false); return true; }
            drawBoard();
        }
        var turn = TURNS[next.t], play = turn.plays[next.s - 1], ops = play[5] || [];
        var last = next.s === count(next.t);
        if (view && narrow.matches && following) {
            var seat = focusSeat(ops);
            if (seat != null && seat !== shownSeat && playerOf(view, seat)) { shownSeat = seat; drawBoard(); }
        }
        var animated = !!view && boardVisible() && !document.hidden;
        var pre = view ? capture(view, ops) : null;
        var first = animated && moving() ? measure() : null;
        cur = next;
        if (view) {
            if (last) view = stateOf(turn.frame); else applyOps(view, ops);
            if (first) rename(ops, first);
        }
        renderAll(true);
        if (view && pre) {
            if (first) runFx(ops, pre, first, play);
            lifeFx(pre, play);
            attackFx(ops, !!first);
        } else if (play[3] === 'win') later(showEnd, dur(700), true);
        writeUrl(false);
        preload();
        return true;
    }
    function backward() {
        var prev = before(cur.t, cur.s);
        if (prev) place(prev.t, prev.s);
    }
    function pace() {
        var turn = TURNS[cur.t], play = turn.plays[cur.s - 1], next = turn.plays[cur.s];
        if (!play) return 500 / factor;
        var base = play[3] === 'out' ? PACE_OUT : play[3] === 'back' ? PACE_BACK : (PACE[play[6]] || PACE_DEFAULT);
        if (!play[3] && next && !next[3] && next[6] === play[6] && next[0] === play[0] && Math.abs(next[2] - play[2]) < RUN_GAP_MS) base = Math.min(base, PACE_RUN);
        return Math.max(110, base / factor);
    }
    function tick() {
        clearTimeout(timer);
        if (!playing) return;
        if (!forward() || !after(cur.t, cur.s)) { stop(); return; }
        timer = setTimeout(tick, pace());
    }
    function setPlayButton() {
        var button = $('rpPlay');
        button.innerHTML = icon(playing ? 'pause' : 'play');
        button.title = playing ? 'Pausar (espaço)' : 'Tocar (espaço)';
        button.setAttribute('aria-label', playing ? 'Pausar' : 'Tocar');
        root.classList.toggle('is-playing', playing);
    }
    function play() {
        if (playing) return;
        if (!after(cur.t, cur.s)) {
            if (lastTurn() === 0 && !count(0)) return;
            place(0, 0, true);                    // no fim, tocar recomeca a partida
        }
        playing = true;
        setPlayButton();
        tick();
    }
    function stop() {
        playing = false;
        clearTimeout(timer);
        setPlayButton();
    }
    function setSpeed() {
        var value = parseInt((document.querySelector('input[name="rpSpeed"]:checked') || {}).value, 10) || 6000;
        factor = value <= 1200 ? 4 : value <= 3000 ? 2 : 1;
        root.style.setProperty('--rp-speed', factor);
    }
    // As imagens das proximas jogadas ja vem vindo, para a carta nao voar em branco
    var loaded = {};
    function preload() {
        var turn = TURNS[cur.t], i, want = [];
        for (i = cur.s; i < Math.min(turn.plays.length, cur.s + 6); i++) {
            (turn.plays[i][5] || []).forEach(function (op) {
                if ((op[0] === 'add' || op[0] === 'card') && op[3].c != null && CARDS[op[3].c]) want.push(safeUrl(CARDS[op[3].c][op[3].x && CARDS[op[3].c].length > 4 ? 5 : 1]));
            });
        }
        want.forEach(function (url) {
            if (!url || loaded[url]) return;
            loaded[url] = true;
            var image = new Image();
            image.decoding = 'async';
            image.src = url;
        });
    }

    $('rpFirst').addEventListener('click', function () { place(0, 0); });
    $('rpPrev').addEventListener('click', function () { go(cur.t - 1); });
    $('rpNext').addEventListener('click', function () { go(cur.s < count(cur.t) ? cur.t : cur.t + 1); });
    $('rpLast').addEventListener('click', function () { go(lastTurn()); });
    $('rpBack').addEventListener('click', function () { backward(); });
    $('rpFwd').addEventListener('click', function () { stop(); forward(); });
    $('rpPlay').addEventListener('click', function () { if (playing) stop(); else play(); });
    Array.prototype.forEach.call(document.querySelectorAll('input[name="rpSpeed"]'), function (input) {
        input.addEventListener('change', function () {
            setSpeed();
            if (playing) { clearTimeout(timer); timer = setTimeout(tick, pace()); }
        });
        // Escolhida com o mouse ou o dedo, a velocidade solta o foco: as setas voltam a mudar de turno
        input.addEventListener('click', function (event) { if (event.detail > 0) input.blur(); });
    });

    // A faixa de turnos: clique vai ao fim do turno; arrastar (mouse ou dedo) percorre
    var dragging = false;
    function indexAt(clientX) {
        var box = strip.getBoundingClientRect();
        return clamp(Math.floor((clientX - box.left) / Math.max(box.width, 1) * TURNS.length), 0, lastTurn());
    }
    strip.addEventListener('pointerdown', function (event) {
        if (event.button) return;
        dragging = true;
        try { strip.setPointerCapture(event.pointerId); } catch (e) { /* sem captura, o clique ainda vale */ }
        go(indexAt(event.clientX));
        event.preventDefault();
    });
    strip.addEventListener('pointermove', function (event) {
        if (!dragging) return;
        var index = indexAt(event.clientX);
        if (index !== cur.t) go(index);
    });
    ['pointerup', 'pointercancel'].forEach(function (name) {
        strip.addEventListener(name, function () { dragging = false; });
    });
    strip.addEventListener('keydown', function (event) {
        var mark = event.target.closest('.rp-tick');
        if (mark && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault();
            event.stopPropagation();
            go(parseInt(mark.dataset.index, 10));
        }
    });
    // Um momento da partida: para um passo antes e mostra a jogada acontecendo
    function showMoment(t, s) {
        place(t, s);
        forward();
    }
    marksLane.addEventListener('click', function (event) {
        var node = event.target.closest('.rp-moment'), moment = node ? (DATA.moments || [])[node.dataset.moment] : null;
        if (moment) showMoment(moment[0], moment[1]);
    });
    function pickPlay(event) {
        var item = event.target.closest('.rp-play');
        if (!item) return;
        if (event.type === 'keydown') {
            if (event.key !== 'Enter' && event.key !== ' ') return;
            event.preventDefault();
            event.stopPropagation();
        }
        place(cur.t, parseInt(item.dataset.step, 10));
    }
    playsList.addEventListener('click', pickPlay);
    playsList.addEventListener('keydown', pickPlay);

    document.addEventListener('keydown', function (event) {
        if (event.altKey || event.ctrlKey || event.metaKey) return;
        var tag = (event.target.tagName || '').toLowerCase();
        // Na velocidade (botoes de opcao) as setas trocam a opcao, como em qualquer grupo; os outros atalhos valem
        var speed = tag === 'input' && event.target.name === 'rpSpeed';
        if ((tag === 'input' && !speed) || tag === 'select' || tag === 'textarea') return;
        if (speed && event.key.indexOf('Arrow') === 0) return;
        if (event.key === 'Escape') { hideZoom(); hideEnd(); return; }
        if (event.key === 'ArrowLeft' && event.shiftKey) { backward(); event.preventDefault(); }
        else if (event.key === 'ArrowRight' && event.shiftKey) { stop(); forward(); event.preventDefault(); }
        else if (event.key === 'ArrowLeft') { go(cur.t - 1); event.preventDefault(); }
        else if (event.key === 'ArrowRight') { go(cur.s < count(cur.t) ? cur.t : cur.t + 1); event.preventDefault(); }
        else if (event.key === ',' || event.key === '<') { backward(); event.preventDefault(); }
        else if (event.key === '.' || event.key === '>') { stop(); forward(); event.preventDefault(); }
        else if (event.key === 'Home') { place(0, 0); event.preventDefault(); }
        else if (event.key === 'End') { go(lastTurn()); event.preventDefault(); }
        else if ((event.key === 'f' || event.key === 'F') && !$('rpFull').hidden) { toggleFull(); event.preventDefault(); }
        else if (event.key === ' ' && tag !== 'button' && tag !== 'a' && !event.target.closest('[role="button"]')) { if (playing) stop(); else play(); event.preventDefault(); }
    });

    /* ---------------- Tela cheia ---------------- */
    function fullNow() { return document.fullscreenElement || document.webkitFullscreenElement || null; }
    function toggleFull() {
        try {
            if (fullNow()) (document.exitFullscreen || document.webkitExitFullscreen).call(document);
            else (stage.requestFullscreen || stage.webkitRequestFullscreen).call(stage);
        } catch (e) { /* o navegador nao deixou: fica como esta */ }
    }
    if ((stage.requestFullscreen || stage.webkitRequestFullscreen) && (document.fullscreenEnabled || document.webkitFullscreenEnabled)) {
        $('rpFull').hidden = false;
        $('rpFull').addEventListener('click', toggleFull);
        ['fullscreenchange', 'webkitfullscreenchange'].forEach(function (name) {
            document.addEventListener(name, function () {
                var on = fullNow() === stage, button = $('rpFull');
                button.innerHTML = icon(on ? 'arrows-in' : 'arrows-out');
                button.title = on ? 'Sair da tela cheia (F)' : 'Tela cheia (F)';
                button.setAttribute('aria-label', on ? 'Sair da tela cheia' : 'Tela cheia');
                finishAll();
                needFit = true;
                requestAnimationFrame(function () { if (view) fit(); });
            });
        });
    }

    /* ---------------- Abas (celular) ---------------- */
    Array.prototype.forEach.call(document.querySelectorAll('.rp-tabs .tab'), function (tab) {
        tab.addEventListener('click', function () {
            finishAll();
            main.dataset.tab = tab.dataset.tab;
            Array.prototype.forEach.call(document.querySelectorAll('.rp-tabs .tab'), function (other) {
                other.classList.toggle('is-active', other === tab);
                other.setAttribute('aria-selected', other === tab ? 'true' : 'false');
            });
            if (tab.dataset.tab === 'board' && view) { needFit = true; drawBoard(); }
        });
    });

    /* ---------------- Cemiterio e exilio ---------------- */
    if (board) board.addEventListener('click', function (event) {
        var button = event.target.closest('[data-zone]'), close = event.target.closest('[data-zone-close]');
        if (!button && !close) return;
        if (close) openZone = null;
        else {
            var parts = button.dataset.zone.split(':'), seat = parseInt(parts[0], 10);
            openZone = openZone && openZone.seat === seat && openZone.zone === parts[1] ? null : { seat: seat, zone: parts[1] };
        }
        hideZoom();
        finishAll();
        drawBoard();
        if (button) button.focus({ preventScroll: true });
    });

    /* ---------------- Carta grande ---------------- */
    var zoomCard = null;
    function zoomHtml(entry) {
        var card = entry.card, info = entry.info, extra = entry.extra, lines = [];
        if (card.m) lines.push(['crown', 'Comandante' + (card.cc ? ', já saiu da zona de comando ' + plural(card.cc, 'vez', 'vezes') : '')]);
        if (info.token && !info.copy) lines.push(['hexagon', 'Ficha' + (info.type ? ': ' + info.type : '')]);
        if (info.copy) lines.push(['copy', 'Ficha que é cópia desta carta']);
        if (card.fd) lines.push(['eye-slash', 'Só quem a controla sabe qual é']);
        if (card.t) lines.push(['arrow-clockwise', 'Virada']);
        Object.keys(card.n || {}).forEach(function (k) { lines.push(['circle', card.n[k] + ' de ' + k]); });
        if (extra.on) lines.push(['link', 'Anexada a ' + extra.on]);
        if (extra.holds) lines.push(['link', plural(extra.holds, 'carta anexada', 'cartas anexadas')]);
        if (extra.owner != null) lines.push(['user', 'De ' + nick(extra.owner) + ', controlada por ' + nick(extra.seat)]);
        if (extra.note) lines.push(['note', extra.note]);
        if (extra.isNew) lines.push(['sparkle', 'Entrou no campo neste turno']);
        if (extra.zone) lines.push(['stack', extra.zone + ' de ' + nick(extra.seat)]);
        $('rpZoomArt').innerHTML = faceHtml(info, true);
        $('rpZoomArt').classList.toggle('is-text', info.kind === 'text' || (info.kind === 'card' && !info.large));
        $('rpZoomInfo').innerHTML = '<b>' + esc(info.name) + '</b>' + (lines.length ? '<ul>' + lines.map(function (line) {
            return '<li>' + icon(line[0]) + '<span>' + esc(line[1]) + '</span></li>';
        }).join('') + '</ul>' : '');
        // PASTAS: na folha (toque ou clique) da para guardar a carta
        $('rpZoomSave').innerHTML = zoom.classList.contains('is-sheet') && info.kind === 'card' && !info.token && card.c ? Pastas.button(card.c, 'texto') : '';
    }
    function placeZoom(target) {
        var box = target.getBoundingClientRect(), width = zoom.offsetWidth, height = zoom.offsetHeight, gap = 12;
        var left = box.right + gap;
        if (left + width > window.innerWidth - 8) left = box.left - gap - width;
        if (left < 8) left = Math.max(8, Math.min(window.innerWidth - width - 8, box.left));
        var top = Math.max(8, Math.min(window.innerHeight - height - 8, box.top + box.height / 2 - height / 2));
        zoom.style.left = left + 'px';
        zoom.style.top = top + 'px';
    }
    function showZoom(target, sheet) {
        if (!target._rp) return;
        zoomCard = target;
        zoom.classList.toggle('is-sheet', !!sheet);
        zoomHtml(target._rp);
        zoom.hidden = false;
        shade.hidden = !sheet;
        if (!sheet) placeZoom(target);
    }
    function hideZoom() {
        zoomCard = null;
        zoom.hidden = true;
        shade.hidden = true;
    }
    if (board) {
        board.addEventListener('mouseover', function (event) {
            if (touch) return;
            var card = event.target.closest('.rp-card');
            if (card && card !== zoomCard && (zoom.hidden || !zoom.classList.contains('is-sheet'))) showZoom(card, false);
        });
        board.addEventListener('mouseout', function (event) {
            if (touch) return;
            var card = event.target.closest('.rp-card');
            if (card && !card.contains(event.relatedTarget) && !zoom.classList.contains('is-sheet')) hideZoom();
        });
        board.addEventListener('focusin', function (event) {
            var card = event.target.closest('.rp-card');
            if (card && !touch && card.matches(':focus-visible')) showZoom(card, false);
        });
        board.addEventListener('focusout', function () { if (!touch && !zoom.classList.contains('is-sheet')) hideZoom(); });
        board.addEventListener('click', function (event) {
            var card = event.target.closest('.rp-card');
            if (!card) return;
            stop();
            showZoom(card, true);   // clique ou toque: carta grande no meio, ate fechar
        });
    }
    shade.addEventListener('click', hideZoom);
    $('rpZoomClose').addEventListener('click', hideZoom);
    zoom.addEventListener('click', function (event) { if (zoom.classList.contains('is-sheet') && !event.target.closest('button')) hideZoom(); });
    window.addEventListener('scroll', function () { if (!zoom.hidden && !zoom.classList.contains('is-sheet')) hideZoom(); }, { passive: true });
    if (endBox) endBox.addEventListener('click', function (event) {
        var button = event.target.closest('[data-end]');
        if (button && button.dataset.end === 'again') { hideEnd(); place(0, 0); play(); }
        else if (button || event.target === endBox) hideEnd();
    });

    /* ---------------- Vida ao longo da partida ---------------- */
    function lifeSeries() {
        var life = DATA.life || {}, series = [];
        SEATS.forEach(function (seat) {
            var turns = (life.turns || {})[seat];
            if (!turns) return;
            var start = (life.start || {})[seat];
            series.push({ seat: seat, values: [start == null ? 40 : start].concat(turns) });
        });
        return series;
    }
    // A eliminacao que valeu ate o fim (quem saiu e voltou ao jogo nao conta como eliminado)
    function outAt(seat) {
        var found = null;
        ((DATA.summary || {}).outs || []).forEach(function (out) { if (out.seat === seat) found = out; });
        (DATA.moments || []).forEach(function (moment) {
            if (found && moment[2] === 'back' && moment[3] === seat && (moment[0] > found.t || (moment[0] === found.t && moment[1] > found.s))) found = null;
        });
        return found;
    }
    function drawChart() {
        var host = $('rpChart'), legend = $('rpChartLegend');
        if (!host) return;
        var series = lifeSeries(), T = TURNS.length;
        if (!series.length) {
            host.innerHTML = '<p class="rp-chart-none">Esta partida não tem mudança de vida registrada.</p>';
            legend.innerHTML = '';
            return;
        }
        var W = Math.max(260, host.clientWidth - 20);
        if (chartGeo && chartGeo.W === W) return;
        var wide = W >= 560, H = Math.round(clamp(W * .42, 190, 300));
        var m = { l: 36, r: wide ? 118 : 14, t: 14, b: 30 };
        var low = 0, high = Math.max.apply(null, series.map(function (line) { return line.values[0]; }));   // MESA-LIMITADA: 40 no Commander, 20 no draft
        series.forEach(function (line) { line.values.forEach(function (v) { low = Math.min(low, v); high = Math.max(high, v); }); });
        // Vida muito abaixo de zero (o golpe que mata por 200) nao estica o eixo: a linha para no chao e o numero vai ao lado
        low = Math.max(low, -10);
        var stepY = (high - low) > 120 ? 40 : (high - low) > 60 ? 20 : 10;
        low = Math.floor(low / stepY) * stepY;
        high = Math.ceil(high / stepY) * stepY;
        var floorY = low;
        var pw = W - m.l - m.r, ph = H - m.t - m.b;
        var X = function (i) { return m.l + (T ? i / T : 0) * pw; };
        var Y = function (v) { return m.t + (1 - (v - low) / Math.max(1, high - low)) * ph; };
        var svg = '', v, i;
        for (v = low; v <= high; v += stepY) {
            svg += '<line class="' + (v === 0 ? 'rp-zero' : 'rp-grid') + '" x1="' + m.l + '" x2="' + (m.l + pw) + '" y1="' + Y(v).toFixed(1) + '" y2="' + Y(v).toFixed(1) + '"/>' +
                '<text x="' + (m.l - 8) + '" y="' + (Y(v) + 4).toFixed(1) + '" text-anchor="end">' + v + '</text>';
        }
        var every = Math.max(1, Math.ceil(T / Math.max(2, Math.floor(pw / 38))));
        for (i = 1; i <= T; i++) {
            if (i !== T && (i % every)) continue;
            if (i === T && T % every && (T - Math.floor(T / every) * every) * pw / T < 22) continue;
            svg += '<text x="' + X(i).toFixed(1) + '" y="' + (H - 9) + '" text-anchor="middle">' + TURNS[i - 1].n + '</text>';
        }
        svg += '<text class="rp-ax-title" x="' + m.l + '" y="' + (H - 9) + '" text-anchor="middle">TURNO</text>';
        // quem saiu da partida vai por baixo; quem ficou ate o fim, por cima
        var order = series.slice().sort(function (a, b) { return (outAt(a.seat) ? 0 : 1) - (outAt(b.seat) ? 0 : 1); });
        order.forEach(function (line) {
            var out = outAt(line.seat), stopAt = out ? Math.min(T, out.t + 1) : T;
            var path = line.values.slice(0, stopAt + 1).map(function (value, index) { return (index ? 'L' : 'M') + X(index).toFixed(1) + ' ' + Y(Math.max(value, floorY)).toFixed(1); }).join(' ');
            line.endX = X(stopAt);
            line.endY = Y(Math.max(line.values[stopAt], floorY));
            line.endValue = line.values[stopAt];
            line.below = line.values[stopAt] < floorY;
            svg += '<path class="rp-series" d="' + path + '" stroke="' + color(line.seat) + '"/>';
        });
        order.forEach(function (line) {
            svg += outAt(line.seat)
                ? '<circle class="rp-end-dot rp-skull" cx="' + line.endX.toFixed(1) + '" cy="' + line.endY.toFixed(1) + '" r="5"/>'
                : '<circle class="rp-end-dot" cx="' + line.endX.toFixed(1) + '" cy="' + line.endY.toFixed(1) + '" r="4.5" fill="' + color(line.seat) + '"/>';
        });
        // quem terminou abaixo do chao do grafico: o valor de verdade escrito ao lado do ponto, um embaixo do outro
        var lowY = {};
        order.forEach(function (line) {
            if (!line.below) return;
            var key = Math.round(line.endX), y = lowY[key] = (lowY[key] == null ? line.endY - 9 : lowY[key] - 13);
            svg += '<text class="rp-below" x="' + (line.endX - 9).toFixed(1) + '" y="' + y.toFixed(1) + '" text-anchor="end">' + esc(nick(line.seat).slice(0, 10)) + ' ' + String(line.endValue).replace('-', '\u2212') + '</text>';
        });
        if (wide) {
            // nomes na ponta das linhas, afastados um do outro quando as vidas terminam perto
            var labels = series.filter(function (line) { return !outAt(line.seat); }).sort(function (a, b) { return a.endY - b.endY; });
            var lastY = -99;
            labels.forEach(function (line) {
                var y = Math.max(line.endY + 4, lastY + 14);
                lastY = y;
                svg += '<text class="rp-end-label" x="' + (m.l + pw + 10) + '" y="' + y.toFixed(1) + '">' + esc(nick(line.seat).slice(0, 12)) + ' ' + line.endValue + '</text>';
            });
        }
        svg += '<line class="rp-hover" id="rpChartHover" y1="' + m.t + '" y2="' + (m.t + ph) + '" x1="0" x2="0" visibility="hidden"/>' +
            '<line class="rp-cursor" id="rpChartCursor" y1="' + (m.t - 4) + '" y2="' + (m.t + ph) + '" x1="0" x2="0"/>';
        host.innerHTML = '<svg viewBox="0 0 ' + W + ' ' + H + '" width="' + W + '" height="' + H + '" role="img" aria-label="Vida de cada jogador no fim de cada turno">' + svg + '</svg>' +
            '<div class="rp-chart-tip" id="rpChartTip" hidden></div>';
        legend.innerHTML = series.map(function (line) {
            var out = outAt(line.seat);
            return '<span class="' + (out ? 'is-out' : '') + '" style="--player: ' + color(line.seat) + '"><i></i>' + esc(nick(line.seat)) +
                ' <b>' + line.values[line.values.length - 1] + '</b>' + (out ? ' <span class="dim">saiu no turno ' + TURNS[out.t].n + '</span>' : '') + '</span>';
        }).join('');
        chartGeo = { W: W, H: H, m: m, pw: pw, X: X, T: T, series: series };
        drawCursor();
    }
    function drawCursor() {
        var line = $('rpChartCursor');
        if (!line || !chartGeo) return;
        var x = chartGeo.X(progress() * chartGeo.T).toFixed(1);
        line.setAttribute('x1', x);
        line.setAttribute('x2', x);
    }
    function chartIndex(event) {
        var svg = $('rpChart').querySelector('svg'), box = svg.getBoundingClientRect();
        var x = (event.clientX - box.left) / Math.max(1, box.width) * chartGeo.W;
        return clamp(Math.round((x - chartGeo.m.l) / Math.max(1, chartGeo.pw) * chartGeo.T), 0, chartGeo.T);
    }
    function chartHover(event) {
        if (!chartGeo || !event.target.closest('svg')) return;
        var index = chartIndex(event), tip = $('rpChartTip'), hover = $('rpChartHover'), host = $('rpChart');
        var x = chartGeo.X(index);
        hover.setAttribute('x1', x.toFixed(1));
        hover.setAttribute('x2', x.toFixed(1));
        hover.setAttribute('visibility', 'visible');
        var rows = chartGeo.series.slice().sort(function (a, b) { return b.values[index] - a.values[index]; });
        tip.innerHTML = '<h4>' + (index ? 'Fim do turno ' + TURNS[index - 1].n : 'Começo da partida') + '</h4>' + rows.map(function (line) {
            return '<div style="--player: ' + color(line.seat) + '"><i></i>' + esc(nick(line.seat)) + '<b>' + line.values[index] + '</b></div>';
        }).join('');
        tip.hidden = false;
        var svgBox = host.querySelector('svg').getBoundingClientRect(), hostBox = host.getBoundingClientRect();
        var left = svgBox.left - hostBox.left + x / chartGeo.W * svgBox.width + 14;
        if (left + tip.offsetWidth > host.clientWidth - 4) left = left - tip.offsetWidth - 28;
        tip.style.left = Math.max(4, left) + 'px';
        tip.style.top = '18px';
    }
    function chartLeave() {
        if ($('rpChartTip')) $('rpChartTip').hidden = true;
        if ($('rpChartHover')) $('rpChartHover').setAttribute('visibility', 'hidden');
    }
    function toStage() {
        var box = stage.getBoundingClientRect();
        if (box.top < 0 || box.top > window.innerHeight * .5) stage.scrollIntoView({ block: 'start', behavior: reduce.matches ? 'auto' : 'smooth' });
    }
    if ($('rpChart')) {
        $('rpChart').addEventListener('pointermove', chartHover);
        $('rpChart').addEventListener('pointerdown', chartHover);
        $('rpChart').addEventListener('pointerleave', chartLeave);
        $('rpChart').addEventListener('click', function (event) {
            if (!chartGeo || !event.target.closest('svg')) return;
            var index = chartIndex(event);
            if (index) go(index - 1); else place(0, 0);
            toStage();
        });
    }

    /* ---------------- Resumo ---------------- */
    function drawSummary() {
        var box = $('rpSummary'), sum = DATA.summary;
        if (!box || !sum) return;
        var items = '';
        var see = function (t, s, label) {
            return '<button type="button" class="btn btn-ghost btn-sm" data-jump="' + t + ':' + s + '">' + icon('play') + ' ' + label + '</button>';
        };
        if (DATA.winner != null) {
            var who = PLAYERS[DATA.winner] || {}, win = null;
            (DATA.moments || []).forEach(function (moment) { if (moment[2] === 'win') win = moment; });
            items += '<li class="is-win"><span class="rp-mark">' + icon('trophy') + '</span><p><b>' + esc(who.nickname || 'Jogador') + '</b> venceu a partida' +
                (who.commander ? '<small>com ' + esc(who.commander) + '</small>' : '') + '</p>' + (win ? see(win[0], win[1], 'Ver') : '') + '</li>';
        }
        (sum.outs || []).forEach(function (out) {
            items += '<li class="is-out"><span class="rp-mark">' + icon('skull') + '</span><p>' + outText(out) +
                '<small>turno ' + TURNS[out.t].n + (out.commander ? ' &middot; ' + esc(out.commander) : '') + '</small></p>' + see(out.t, out.s, 'Ver') + '</li>';
        });
        if (sum.hit) {
            items += '<li class="is-hit"><span class="rp-mark">' + icon('lightning') + '</span><p>Maior golpe: <b>' + sum.hit.amount + '</b>' +
                (sum.hit.by != null && sum.hit.by !== sum.hit.to ? ' de ' + esc(nick(sum.hit.by)) : '') + ' em ' + esc(nick(sum.hit.to)) +
                '<small>turno ' + TURNS[sum.hit.t].n + (sum.hit.commander ? ' &middot; ' + esc(sum.hit.commander) : '') + '</small></p>' + see(sum.hit.t, sum.hit.s, 'Ver') + '</li>';
        }
        var rows = (sum.players || []).map(function (line) {
            var who = PLAYERS[line.seat] || { nickname: 'Jogador' };
            return '<tr><td><span class="rp-sum-who">' + UI.avatar(who, 'xs') + '<span>' + esc(who.nickname) + '</span></span></td><td>' + line.life +
                '</td><td>' + line.dealt + '</td><td>' + line.taken + '</td><td>' + line.healed + '</td><td>' + line.played + '</td><td>' + line.tokens +
                '</td><td>' + line.draws + '</td></tr>';
        }).join('');
        box.innerHTML = '<div class="panel-head"><h2>' + icon('ranking') + ' Resumo da partida</h2>' +
            (DATA.finished ? '' : '<span class="tiny dim">até agora</span>') + '</div>' +
            '<div class="rp-sum-top"><div><b>' + sum.turns + '</b><small>' + (sum.turns === 1 ? 'turno' : 'turnos') + '</small></div><div><b>' + span(sum.ms || 0) +
            '</b><small>de jogo</small></div><div><b>' + sum.plays + '</b><small>jogadas</small></div></div>' +
            (items ? '<ul class="rp-sum-list">' + items + '</ul>' : '') +
            '<div class="rp-sum-scroll"><table class="rp-sum-table"><thead><tr><th>Jogador</th><th title="Vida no fim">Vida</th><th title="Dano causado aos outros">Causou</th>' +
            '<th title="Vida perdida">Levou</th><th title="Vida ganha">Curou</th><th title="Cartas que entraram no campo pela mão dele, pelo comando ou de volta de outra zona">Baixou</th>' +
            '<th>Fichas</th><th title="Cartas compradas">Comprou</th></tr></thead><tbody>' + rows + '</tbody></table></div>';
        box.addEventListener('click', function (event) {
            var button = event.target.closest('[data-jump]');
            if (!button) return;
            var parts = button.dataset.jump.split(':');
            showMoment(parseInt(parts[0], 10), parseInt(parts[1], 10));
            toStage();
        });
    }

    /* ---------------- Começo ---------------- */
    function relayout() {
        finishAll();
        boardKey = null;
        chartGeo = null;
        strip.classList.toggle('is-dense', TURNS.length > (narrow.matches ? 14 : 34));
        renderAll(false);
        drawChart();
    }
    if (narrow.addEventListener) narrow.addEventListener('change', relayout); else if (narrow.addListener) narrow.addListener(relayout);
    if (sizeWatch) {
        if (board) sizeWatch.observe(board);
        if ($('rpChart')) sizeWatch.observe($('rpChart'));
    } else window.addEventListener('resize', function () { if (view) fit(); drawChart(); });

    setSpeed();
    buildStrip();
    buildSeatsBar();
    setPlayButton();
    drawSummary();
    var query = new URLSearchParams(window.location.search);
    var asked = parseInt(query.get('t'), 10), askedStep = parseInt(query.get('s'), 10), start = -1;
    TURNS.forEach(function (turn, index) { if (turn.n === asked) start = index; });
    if (start === -1) place(0, 0);
    else place(start, isNaN(askedStep) ? count(start) : askedStep);
    drawChart();

    window.REPLAY = {
        go: function (index) { go(index); },
        at: place,
        play: play,
        stop: stop,
        step: function (direction) { if (direction < 0) backward(); else { stop(); return forward(); } },
        settle: finishAll,
        current: function () { return cur.t; },
        pos: function () { return { t: cur.t, s: cur.s }; },
        playing: function () { return playing; },
        busy: function () { return anims.length; },
        state: function () { return view ? clone(view) : null; },
        stateAt: stateAt,
        canon: canon,
        verify: verify,
        seat: function (seat) { if (seat != null) { shownSeat = seat; following = false; finishAll(); renderAll(false); } return shownSeat; }
    };
})();
