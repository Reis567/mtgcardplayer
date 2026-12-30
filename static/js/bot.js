/* BOT-TELA: partida contra a maquina, na mesa.

   Carregado depois do script da partida e do assist.js (game.html) e usa o que eles ja tem:
   gameState, mySeat, sendAction, moveCard, showToast, askConfirm, cfAfterRender, cfMarkParts, UI...
   Aqui fica SO a tela. Quem joga pelo bot, escolhe bloqueios e faz a conta do combate e o
   servidor (engine/bot e as acoes bot_control, bot_block e bot_attack): a previa que este
   arquivo mostra e a mesma conta, refeita na tela para o jogador decidir, e o que vale e o
   resultado que volta do servidor em gameState.bot.last.

   Mesa de pessoas (gameState.bot vazio): valem so os avisos das jogadas dos outros, o resumo quando a vez
   volta e o painel "Jogadas" (gameState.gente, de game/gente.py). O resto deste arquivo nao aparece. */
const BT = (function () {
    'use strict';

    const esc = escapeHtml;
    // Palavras-chave que entram na conta do combate (engine/bot/combat.py), com o nome mostrado ao jogador
    const KW_NAMES = {
        'flying': 'voar', 'reach': 'alcance', 'first strike': 'iniciativa', 'double strike': 'golpe duplo',
        'deathtouch': 'toque mortífero', 'trample': 'atropelar', 'lifelink': 'vínculo com a vida',
        'vigilance': 'vigilância', 'haste': 'ímpeto', 'menace': 'ameaçar', 'defender': 'defensor',
        'indestructible': 'indestrutível', 'unblockable': 'imbloqueável', 'cant_block': 'não bloqueia',
    };
    const KW_KEYS = {};
    Object.keys(KW_NAMES).forEach(key => { KW_KEYS[KW_NAMES[key]] = key; });
    const KW_TEXT = Object.keys(KW_NAMES).filter(key => key !== 'unblockable' && key !== 'cant_block');
    const KW_OTHER = /^(ward|protection|hexproof|shroud|flash|changeling|devoid)\b/;
    const LEVEL_NOTES = {
        noob: 'Joga quase ao acaso, esquece de atacar e bloqueia mal, mas sempre faz alguma coisa no turno.',
        medio: 'Usa a mana na curva, joga o comandante, ataca quando a troca compensa e bloqueia para não morrer. Joga instantâneas e criaturas com lampejo na sua vez, mas não anula. Faz a conta só com poder e resistência.',
        bom: 'Avalia a mesa, guarda remoção para o que importa, faz a conta de combate com palavras-chave e responde fora da vez dele (remoção no seu ataque, truque de combate).',
        hard: 'Tudo do Bom, mais: melhor sequência do turno pensando na mana do turno seguinte, combates simulados, letal em dois ataques e relógio da corrida. Em mesa cheia mira em quem pode matá-lo, guarda a remoção única para o comandante e segura a limpa-mesa quando está na frente.',
    };
    const STAGES = {
        start: 'começando o turno', main1: 'jogando cartas', attack: 'decidindo o ataque', combat: 'decidindo o ataque',
        blocks: 'esperando o seu bloqueio', main2: 'jogando cartas', end: 'terminando o turno',
    };
    const SPEEDS = [['slow', 'Devagar'], ['normal', 'Normal'], ['fast', 'Rápido']];
    const FEED_MS = { slow: 6500, normal: 5200, fast: 3800 };

    let recapBox = null;     // quadro "Desde o seu ultimo turno" aberto: { root, shade }
    let recapFrom = 0;       // o meu ultimo turno: o quadro conta dali para a frente
    let recapDue = false;    // o quadro espera outro painel sair da frente
    let lastBot = null;      // bot que esta jogando: { seat, turn }
    let dock = null;         // controles do bot (barra de fases no computador, flutuando no celular)
    let botsBox = null;      // painel "Bots" aberto: { root, shade }
    let fight = null;        // painel de combate aberto: { kind: 'block' | 'attack' | 'result', root, shade, ... }
    let startBox = null;     // cartao de inicio (mao inicial)
    let feedBox = null;      // avisos das jogadas dos bots
    let seenFeed = null;     // ids do feed ja mostrados (null = ainda nao chegou o primeiro estado)
    let minimized = false;   // painel de bloqueio recolhido para olhar a mesa
    let dismissed = '';      // ataque (id) cujo painel o jogador recolheu
    let waiting = '';        // comando mandado, esperando a mesa responder: 'pause' | 'pass' | ...
    let waitingAt = 0;
    let plays = [];          // jogadas dos bots que esta aba ja viu, da mais velha para a mais nova
    let playsReady = false;  // ja leu o que estava guardado desta partida
    let playsBox = null;     // painel "Jogadas" aberto: { root, shade, rect, seat }
    let mutedTodo = new Set();  // frases de gatilho que o jogador pediu para nao avisar mais
    let doneTodo = new Set();   // pendencias (id da jogada) que o jogador ja deu por feitas
    let myTurnSeen = 0;      // numero do meu ultimo turno (para o resumo "enquanto voce esperava")
    let lifeAtPass = null;   // a minha vida quando passei a vez
    let wasMine = null;      // a vez era minha no ultimo estado
    let stepMode = null;     // ritmo "passo a passo" (null = ainda nao leu o que estava guardado)
    let stepGo = null;       // um passo solto, esperando acabar: { top, key, whole, at }

    // ---------------------------------------------------------------- leitura do estado
    function bot() {
        const state = gameState && gameState.bot;
        return state && state.seats && Object.keys(state.seats).length ? state : null;
    }

    // GENTE: a mesa de pessoas manda as jogadas no mesmo formato (sem ritmo, sem niveis, sem botoes de bot)
    // `combats` e um por jogador atacado, e `lasts` os resultados do turno: a tela quer o que e comigo
    let genteOf = null;
    let genteNow = null;

    function gente() {
        const state = gameState && gameState.gente;
        if (!state || bot()) return null;
        if (genteOf !== state) {
            const mine = one => !IS_SPECTATOR && (Number(one.defender_seat) === mySeat || Number(one.attacker_seat) === mySeat);
            const lasts = (state.lasts || []).slice().reverse();
            genteOf = state;
            genteNow = Object.assign({}, state, {
                combat: null,     // DUELO: quem le e pendingBlock, por duels()
                last: lasts.find(mine) || lasts[0] || null,
            });
        }
        return genteNow;
    }

    function src() {
        return bot() || gente();
    }

    function botSeat(seat) {
        const state = bot();
        return state ? (state.seats[seat] || state.seats[String(seat)] || null) : null;
    }

    function isBotSeat(seat) {
        return !!botSeat(seat);
    }

    function playing() {
        return !!gameState && gameState.status !== 'finished';
    }

    function me() {
        return IS_SPECTATOR ? null : findPlayerBySeat(mySeat);
    }

    function canAct() {
        const player = me();
        return !!player && player.is_alive && playing();
    }

    // BOT-16: fui eliminado e a partida segue aberta (dois ou mais bots vivos): os bots nao continuam sem
    // o humano. O "stage" do bot que deu o golpe fica parado em "blocks" e nada mais espera bloqueio.
    function humanOut() {
        const player = me();
        const state = bot();
        return !!state && !!state.started && !!player && !player.is_alive && playing() && typeof isSolo === 'function' && (isSolo() || !!state.stopped);
    }

    // SALA: as pessoas da mesa (partida com amigos e bots)
    function people() {
        return gameState.players.filter(player => !isBotSeat(player.seat_position));
    }

    function activeBot() {
        if (!bot() || !playing()) return null;
        const player = findPlayerBySeat(gameState.active_player_seat);
        return player && player.is_alive && isBotSeat(player.seat_position) ? player : null;
    }

    // DUELO: os combates entre pessoas, na mesa de pessoas (gente) e na mesa que tambem tem bots (duelo).
    // `deal` = os bloqueios ja foram propostos e a conta espera os dois; sem ele, o defensor ainda escolhe.
    function duels() {
        const state = gente() || (gameState && gameState.duelo) || {};
        return playing() ? state.combats || [] : [];
    }

    function isDuel(combat) {
        return !!combat && String(combat.id || '').charAt(0) === 'h';
    }

    function inDuel(one) {
        return !IS_SPECTATOR && (Number(one.attacker_seat) === mySeat || Number(one.defender_seat) === mySeat);
    }

    // A conta que espera a minha confirmacao vem antes da que so espera o outro
    function pendingDeal() {
        if (!canAct()) return null;
        const mine = duels().filter(one => one.deal && inDuel(one));
        return mine.find(one => !(one.deal.ok || []).includes(mySeat)) || mine[0] || null;
    }

    // O ataque (de um bot ou de uma pessoa) que espera os MEUS bloqueios
    function pendingBlock() {
        const state = src();
        const combat = (state && state.combat) || duels().find(one => !one.deal && !IS_SPECTATOR && Number(one.defender_seat) === mySeat);
        return combat && canAct() && Number(combat.defender_seat) === mySeat && (combat.attackers || []).length ? combat : null;
    }

    function sheetMode() {
        return document.body.classList.contains('tq') || window.innerWidth <= 700;
    }

    function oneSeatView() {
        return document.body.classList.contains('tq-one');
    }

    function fieldOf(seat) {
        const zones = gameState && gameState.zones_data && gameState.zones_data[seat];
        return (zones && zones.battlefield) || [];
    }

    function cardById(id) {
        if (!gameState || !gameState.players) return null;
        for (const player of gameState.players) {
            const card = fieldOf(player.seat_position).find(item => item.id === id);
            if (card) return card;
        }
        return null;
    }

    function plural(count, one, many) {
        return `${count} ${count === 1 ? one : many}`;
    }

    function levelNote(seat) {
        const info = botSeat(seat) || {};
        return info.level_note || LEVEL_NOTES[info.level] || '';
    }

    // ---------------------------------------------------------------- criaturas e a conta do combate
    function count(value) {
        const number = parseInt(value, 10);
        return Number.isFinite(number) ? number : 0;
    }

    // Palavras-chave lidas do texto, so de linhas que sao lista de palavras-chave ("Flying, trample")
    function keywordsOfText(text) {
        const found = new Set();
        String(text || '').split('\n').forEach(line => {
            const clean = line.replace(/\([^)]*\)/g, '').trim().toLowerCase();
            if (!clean) return;
            const parts = clean.split(/\s*[,;]\s*/);
            if (!parts.every(part => KW_TEXT.includes(part) || KW_OTHER.test(part))) return;
            parts.forEach(part => { if (KW_TEXT.includes(part)) found.add(part); });
        });
        return found;
    }

    function isCreatureCard(card) {
        return rowOf(card) === 'creatures' || /creature|criatura/i.test(String(card.type_line || '').split(' // ')[0]);
    }

    // Uma criatura como o servidor a ve (bot.units, quando ele manda) ou lida da carta na mesa
    function unitOf(id, seen) {
        const state = src() || {};
        const sent = seen || (state.units || {})[id] || (state.idle || {})[id];
        const card = cardById(id);
        if (sent) {
            const keys = Array.isArray(sent.kw) ? sent.kw : (sent.keywords || []).map(name => KW_KEYS[name]).filter(Boolean);
            return {
                id, name: sent.name || (card && card.name) || 'Criatura', power: count(sent.power), toughness: count(sent.toughness),
                kw: new Set(keys), seat: Number(sent.seat), tapped: sent.tapped !== undefined ? !!sent.tapped : !!(card && card.is_tapped),
                canBlock: sent.can_block !== undefined ? !!sent.can_block : !(card && card.is_tapped),
                canAttack: sent.can_attack !== undefined ? !!sent.can_attack : !(card && card.is_tapped),
                commander: !!sent.is_commander, token: !!sent.is_token,
                // por que nao ataca agora ('' = pode) e se nem criatura e (deus sem devocao, veiculo sem tripulacao)
                why: String(sent.why || ''), idle: !!sent.idle,
                image: sent.image || (card && card.image_small) || '', big: (card && (card.image_normal || card.image_small)) || sent.image || '',
                exact: true, aim: sent.aim && sent.aim.id ? sent.aim : null,     // DUELO: ataca um planeswalker ou uma batalha
                // BOT-17: poder/resistencia que o texto da carta define e a mesa nao sabe calcular. Os numeros
                // sao palpite; enquanto o lapis nao disser o valor, a conta nao da a criatura por morta por dano.
                ptUnknown: Array.isArray(sent.pt_unknown) ? sent.pt_unknown.slice() : [], ptNote: String(sent.pt_note || ''),
            };
        }
        if (!card) return null;
        const counters = card.counters || {};
        const plus = count(counters['+1/+1']) - count(counters['-1/-1']);
        const kw = keywordsOfText(card.oracle_text);
        const now = (gameState.pt || {})[id];   // BONUS: a conta do servidor, com anexos e hinos
        const sized = now && now.p !== undefined;
        const power = sized ? now.p : Math.max(0, count(card.power) + plus);
        return {
            id, name: card.name || 'Criatura', power, toughness: sized ? now.t : count(card.toughness) + plus, kw,
            seat: Number(card.controller_seat), tapped: !!card.is_tapped, canBlock: !card.is_tapped,
            canAttack: !card.is_tapped && !kw.has('defender'), why: card.is_tapped ? 'virada' : kw.has('defender') ? 'tem defensor' : '', idle: false, commander: !!card.is_commander, token: !!card.is_token,
            image: card.image_small || '', big: card.image_normal || card.image_small || '', exact: false,
        };
    }

    function creaturesOf(seat) {
        const units = (src() || {}).units;
        const list = [];
        fieldOf(seat).forEach(card => {
            if (units ? !units[card.id] : !isCreatureCard(card)) return;
            const unit = unitOf(card.id);
            if (unit) list.push(unit);
        });
        return list;
    }

    // As cartas que ainda nao sao criatura, com o motivo (o servidor conta a devocao e sabe da tripulacao)
    function idleOf(seat) {
        const idle = (src() || {}).idle || {};
        return fieldOf(seat).filter(card => idle[card.id]).map(card => unitOf(card.id)).filter(Boolean);
    }

    function idleHtml(seat) {
        const list = idleOf(seat);
        if (!list.length) return '';
        return `<p class="bt-fine is-idle">${UI.icon('info')}<span>Não ${list.length === 1 ? 'bloqueia' : 'bloqueiam'}: ${list.slice(0, 5).map(unit => `<b>${esc(unit.name)}</b> (${esc(unit.why)})`).join(', ')}${list.length > 5 ? ` e mais ${list.length - 5}` : ''}.</span></p>`;
    }

    // Poder e resistencia ajustados a mao no painel: { id: [poder, resistencia] }
    function adjusted(unit, pt) {
        const changed = pt && pt[unit.id];
        if (!changed) return unit;
        return Object.assign({}, unit, { power: changed[0], toughness: changed[1], adjusted: true, ptUnknown: [], ptNote: '' });
    }

    // Por que este bloqueio nao vale pelas palavras-chave ('' = vale). Igual a combat.block_problem.
    function blockProblem(attacker, blockers) {
        for (const blocker of blockers) {
            if (blocker.tapped) return `${blocker.name} está virada`;
            if (!blocker.canBlock || blocker.kw.has('cant_block')) return `${blocker.name} não pode bloquear`;
            if (attacker.kw.has('unblockable')) return `${attacker.name} não pode ser bloqueada`;
            if (attacker.kw.has('flying') && !(blocker.kw.has('flying') || blocker.kw.has('reach'))) return `${attacker.name} voa: só bloqueia quem tem voar ou alcance`;
        }
        if (attacker.kw.has('menace') && blockers.length === 1) return `${attacker.name} tem ameaçar: precisa de dois bloqueadores ou nenhum`;
        return '';
    }

    // A conta do combate, igual a engine/bot/combat.resolve. blocks: { idAtacante: [criaturas] }
    function resolve(attackers, blocks) {
        const out = { playerDamage: 0, commanderDamage: 0, unblocked: {}, aimed: {}, dead: new Set(), marked: {}, lifelink: {}, killedBy: {} };
        const touched = new Set();
        const alive = new Map();
        attackers.forEach(unit => alive.set(unit.id, unit));
        const blocked = {};
        attackers.forEach(attacker => {
            blocked[attacker.id] = (blocks[attacker.id] || []).slice();
            blocked[attacker.id].forEach(blocker => alive.set(blocker.id, blocker));
        });
        const lethal = (unit, touch) => touch ? ((out.marked[unit.id] || 0) > 0 ? 0 : 1) : Math.max(0, unit.toughness - (out.marked[unit.id] || 0));
        const strikes = (unit, first) => unit.kw.has('double strike') || unit.kw.has('first strike') === first;
        const link = (source, amount) => {
            if (source.kw.has('lifelink')) out.lifelink[source.seat] = (out.lifelink[source.seat] || 0) + amount;
        };
        const needsFirst = [...alive.values()].some(unit => unit.kw.has('first strike') || unit.kw.has('double strike'));
        (needsFirst ? [true, false] : [false]).forEach(first => {
            const pending = [];
            attackers.forEach(attacker => {
                if (!alive.has(attacker.id)) return;
                const group = blocked[attacker.id];
                const living = group.filter(blocker => alive.has(blocker.id));
                if (strikes(attacker, first) && attacker.power > 0) {
                    if (!group.length) pending.push([null, attacker, attacker.power]);
                    else {
                        let left = attacker.power;
                        const touch = attacker.kw.has('deathtouch');
                        const order = living.slice().sort((a, b) => lethal(a, touch) - lethal(b, touch));
                        order.forEach((blocker, index) => {
                            const give = (attacker.kw.has('trample') || index < order.length - 1) ? Math.min(left, lethal(blocker, touch)) : left;
                            if (give > 0) {
                                pending.push([blocker, attacker, give]);
                                left -= give;
                            }
                        });
                        if (left > 0 && attacker.kw.has('trample')) pending.push([null, attacker, left]);
                    }
                }
                living.forEach(blocker => { if (strikes(blocker, first) && blocker.power > 0) pending.push([attacker, blocker, blocker.power]); });
            });
            pending.forEach(([target, source, amount]) => {
                link(source, amount);
                if (!target && source.aim) {      // DUELO
                    out.aimed[source.id] = (out.aimed[source.id] || 0) + amount;
                    return;
                }
                if (!target) {
                    out.playerDamage += amount;
                    out.unblocked[source.id] = (out.unblocked[source.id] || 0) + amount;
                    if (source.commander) out.commanderDamage += amount;
                    return;
                }
                out.marked[target.id] = (out.marked[target.id] || 0) + amount;
                if (source.kw.has('deathtouch')) touched.add(target.id);
                if (!out.killedBy[target.id]) out.killedBy[target.id] = source.name;
            });
            [...alive.values()].forEach(unit => {
                // (igual a combat.py: resistencia que so o texto define nao morre por dano na conta, so por toque mortifero)
                const guess = (unit.ptUnknown || []).includes('toughness');
                let dead = unit.toughness <= 0 && !guess;
                if (!dead && !unit.kw.has('indestructible')) dead = ((out.marked[unit.id] || 0) >= unit.toughness && !guess) || touched.has(unit.id);
                if (dead) {
                    out.dead.add(unit.id);
                    alive.delete(unit.id);
                }
            });
        });
        return out;
    }

    // ---------------------------------------------------------------- pedacos de HTML
    function picHtml(unit, extra) {
        const big = unit.big || unit.image || '';
        const cls = 'bt-pic' + (extra ? ' ' + extra : '');
        if (!unit.image) return `<span class="${cls} is-blank" title="${esc(unit.name)}">${UI.icon(unit.token ? 'circle' : 'cards')}</span>`;
        return `<img class="${cls}" src="${esc(unit.image)}" alt="" loading="lazy" data-big="${esc(big)}">`;
    }

    function kwHtml(unit) {
        const names = unit.kw ? [...unit.kw].map(key => KW_NAMES[key]).filter(Boolean) : (unit.keywords || []);
        return names.map(name => `<i class="bt-kw">${esc(name)}</i>`).join('');
    }

    // O "?" marca o numero que e palpite (asterisco na carta que a mesa nao sabe calcular)
    function ptHtml(unit) {
        const unknown = unit.ptUnknown || unit.pt_unknown || [];
        const mark = stat => (unknown.includes(stat) ? '<i>?</i>' : '');
        return `<b class="bt-pt${unit.adjusted ? ' is-adjusted' : ''}${unknown.length ? ' is-guess' : ''}"${unknown.length ? ` title="${esc(unit.ptNote || unit.pt_note || 'depende do texto da carta')}"` : ''}>${Number(unit.power)}${mark('power')}/${Number(unit.toughness)}${mark('toughness')}</b>`;
    }

    function ptNoteHtml(unit) {
        return unit.ptNote ? `<small class="bt-ptnote">${UI.icon('warning')}<span>${esc(unit.ptNote)}</span></small>` : '';
    }

    // Abre o lapis na primeira criatura com P/R que depende do texto (e ali que o jogador precisa mexer)
    function firstGuess(list) {
        const unit = list.find(item => item && item.ptNote);
        return unit ? unit.id : null;
    }

    function avatarHtml(player, size) {
        return `<span style="--player: ${playerColor(player)}; display: contents">${UI.avatar(player, size || 'sm')}</span>`;
    }

    function lifeOf(seat) {
        const player = findPlayerBySeat(seat);
        return player ? Number(player.life) : 0;
    }

    // ---------------------------------------------------------------- etiqueta no assento
    cfMarkParts.push(player => {
        const info = botSeat(player.seat_position);
        if (!info) return '';
        const state = bot();
        const level = info.level_name || (state.levels || {})[info.level] || 'Bot';
        const about = 'Bot, nível ' + level + '. ' + levelNote(player.seat_position);
        const plain = `<span class="cf-mark bt-mark" title="${esc(about)}">${UI.icon('robot')}<b>${esc(level)}</b></span>`;
        if (!player.is_alive || !playing()) return plain;
        // Uma etiqueta so (o assento de uma mesa de 4 e estreito): o nivel e, na vez do bot, o que ele
        // esta fazendo. A etiqueta amarela ja e o "na vez": a da mesa sai do assento do bot (bt-turn).
        const active = gameState.active_player_seat === player.seat_position;
        const combat = state.combat && Number(state.combat.attacker_seat) === player.seat_position;
        const thinking = info.thinking !== undefined ? info.thinking : (active && state.started);
        const turn = active ? ' is-turn' : '';
        const one = (cls, icon, what, tip) => `<span class="cf-mark bt-mark ${cls}${turn}" title="${esc((active ? 'Na vez: ' : '') + tip + '. ' + about)}">${UI.icon(icon)}<b>${esc(level)}</b><i class="bt-mark-st">${what}</i></span>`;
        if (humanOut()) return one('is-paused', 'pause', 'parado', 'você foi eliminado e os bots não continuam sem você');
        if (stepMode && state.paused) return active ? one('is-live', 'play', 'passo a passo', 'esperando você mandar o próximo passo') : plain;
        if (state.paused) return one('is-paused', 'pause', 'pausado', 'os bots estão pausados');
        if (combat) return one('is-live', 'sword', 'atacando', 'esperando os bloqueios');
        if (thinking) return one('is-live', 'robot', 'jogando<i class="bt-dots"><i></i><i></i><i></i></i>', STAGES[info.stage] || 'jogando');
        if (active) return one('is-live', 'play', 'na vez', 'vai jogar');
        return plain;
    });

    // Mana aberta do bot: fontes desviradas em campo (terrenos e permanentes com "{T}: Add"). Importa para
    // saber se o Bom ou o Hard podem responder fora da vez. A tela nao sabe do enjoo de invocacao.
    function openMana(seat) {
        let open = 0, total = 0;
        fieldOf(seat).forEach(card => {
            const text = String(card.oracle_text || '');
            const land = /\bLand\b/.test(card.type_line || '');
            const source = land ? (!text || /\bBasic\b/.test(card.type_line || '') || /\bAdd\b/.test(text)) : /\{T\}[^.:]*: Add\b/.test(text);
            if (!source) return;
            total += 1;
            if (!card.is_tapped) open += 1;
        });
        return { open, total };
    }

    // No cabecalho do assento do bot, junto dos contadores de zona (biblioteca, mao, cemiterio, exilio)
    function seatMana() {
        gameState.players.forEach(player => {
            if (!isBotSeat(player.seat_position)) return;
            const area = document.getElementById(`playerArea-${player.seat_position}`);
            const row = area && area.querySelector('.player-zones-mini');
            if (!row) return;
            let el = row.querySelector('.bt-mana');
            if (!player.is_alive || !playing()) { if (el) el.remove(); return; }
            if (!el) {
                // depois dos quatro contadores da mesa (ela os atualiza pela ordem) e antes do relogio
                el = document.createElement('span');
                el.className = 'mini-zone bt-mana';
                row.insertBefore(el, row.querySelector('.mini-clock'));
            }
            const mana = openMana(player.seat_position);
            const sig = mana.open + '/' + mana.total;
            if (el.dataset.sig === sig) return;
            el.dataset.sig = sig;
            el.classList.toggle('is-open', mana.open > 0);
            el.title = `Mana aberta de ${player.nickname}: ${plural(mana.open, 'fonte desvirada', 'fontes desviradas')} de ${mana.total} (terrenos e permanentes que geram mana)`;
            el.innerHTML = `${UI.icon('drop')}<b>${mana.open}</b><i>/${mana.total}</i>`;
        });
    }

    // Celular: na faixa de jogadores cabem poucas letras e "Bot Médio 2" virava "Bot …". O que distingue
    // um bot do outro e o nivel: a faixa mostra "Médio 2", com o robo do avatar dizendo que e bot.
    function stripNames() {
        const strip = document.getElementById('tqStrip');
        if (!strip || !bot()) return;
        strip.querySelectorAll('.tq-chip[data-seat]').forEach(chip => {
            const seat = Number(chip.dataset.seat);
            const player = isBotSeat(seat) ? findPlayerBySeat(seat) : null;
            const name = chip.querySelector('.tq-chip-name');
            if (!player || !name) return;
            const short = String(player.nickname || '').replace(/^Bot\s+/i, '') || player.nickname;
            if (name.textContent !== short) name.textContent = short;
        });
    }
    (function watchStrip() {
        const strip = document.getElementById('tqStrip');
        if (!strip || typeof MutationObserver === 'undefined') return;
        new MutationObserver(() => { try { stripNames(); } catch (err) { console.error(err); } }).observe(strip, { childList: true });
    })();

    // Classes no assento do bot: o nome nao encolhe (bt-seat) e o "Na vez" da mesa sai quando a etiqueta do bot ja diz (bt-turn)
    function seatClasses() {
        if (!gameState || !gameState.players) return;
        gameState.players.forEach(player => {
            const area = document.getElementById(`playerArea-${player.seat_position}`);
            if (!area) return;
            const isBot = isBotSeat(player.seat_position);
            area.classList.toggle('bt-seat', isBot);
            area.classList.toggle('bt-turn', isBot && !!area.querySelector('.bt-mark.is-turn'));
        });
    }

    // "Vez de Bot Médio 2" no alto da tela: a barra e apertada e as reticencias comiam justamente o que
    // distingue um bot do outro. Quando nao cabe, encurta o comeco ("Vez de", depois "Bot") e nunca o fim.
    function paintWho() {
        const span = document.querySelector('#activePlayer > span:last-child:not(.avatar)');
        if (!span || !bot()) return;
        const player = findPlayerBySeat(gameState.active_player_seat);
        if (!player || !isBotSeat(player.seat_position)) return;
        const nick = String(player.nickname || '');
        const rest = nick.replace(/^bot\s+/i, '');
        const tries = [`Vez de ${nick}`, nick];
        if (rest && rest !== nick) tries.push(`B. ${rest}`, rest);
        // (o relogio ao lado muda de largura a cada segundo: nada a refazer enquanto a largura for a mesma)
        const sig = nick + '|' + span.clientWidth;
        if (span.dataset.btWho === sig && tries.includes(span.textContent)) return;
        span.title = `Vez de ${nick}`;
        // mede com uns pixels de folga, para o texto nao ganhar reticencias no proximo segundo do relogio
        span.style.paddingRight = '8px';
        for (const text of tries) {
            span.textContent = text;
            if (span.scrollWidth <= span.clientWidth) break;
        }
        span.style.paddingRight = '';
        span.dataset.btWho = nick + '|' + span.clientWidth;
    }
    setInterval(() => {
        try { if (bot() && playing()) paintWho(); } catch (err) { console.error(err); }
    }, 1000);

    // Bot nao tem conexao: nada de "fora da mesa" nem de "passar a vez de quem caiu" no assento dele
    const awaySecondsBase = awaySeconds;
    awaySeconds = function (seat) {
        return isBotSeat(seat) ? null : awaySecondsBase(seat);
    };
    // O recado de presenca nao traz os bots: aqui eles entram como "na mesa" antes de a mesa desenhar
    const applyPresenceBase = applyPresence;
    applyPresence = function () {
        if (bot() && gameState.players) {
            gameState.players.forEach(player => {
                if (isBotSeat(player.seat_position)) presence[player.seat_position] = { online: true };
            });
        }
        return applyPresenceBase.apply(this, arguments);
    };
    const renderPresenceBase = renderPresence;
    renderPresence = function () {
        renderPresenceBase();
        if (!bot()) return;
        gameState.players.forEach(player => {
            if (!isBotSeat(player.seat_position)) return;
            const area = document.getElementById(`playerArea-${player.seat_position}`);
            if (!area) return;
            area.classList.remove('is-away');
            const el = area.querySelector('.net-state');
            if (el && el.dataset.sig !== 'bot') {
                el.dataset.sig = 'bot';
                el.className = 'net-state';
                el.innerHTML = '';
                el.title = '';
            }
        });
    };

    // ---------------------------------------------------------------- comandos
    function control(op, extra) {
        if (!sendAction('bot_control', Object.assign({ op }, extra || {}))) return false;
        waiting = op;
        waitingAt = Date.now();
        return true;
    }

    function togglePause() {
        const state = bot();
        if (state) control(state.paused ? 'resume' : 'pause');
        paintDock();
    }

    function forcePass() {
        const active = activeBot();
        if (!active) {
            showToast('Não é a vez de um bot.', true);
            return;
        }
        const turn = gameState.turn_number;
        askConfirm(`Forçar ${active.nickname} a passar?`,
            `${active.nickname} larga o que estiver fazendo (até um ataque esperando bloqueio) e o turno passa. O registro mostra que foi você.`,
            'Forçar a passar').then(ok => {
            if (ok && gameState.turn_number === turn && activeBot()) control('pass');
        });
    }

    function setSpeed(speed) {
        control('speed', { speed });
    }

    function startGame(now) {
        control('start', now === true ? { now: true } : {});
        paintStart();
    }

    // ---------------------------------------------------------------- passo a passo
    // Um quarto ritmo, so da tela: os bots ficam pausados e cada "Proximo passo" solta UMA jogada (uma
    // linha do registro) e pausa de novo. Quem para o bot e o servidor (`one`, em engine/bot/runner.py); a
    // conta daqui fica de reserva.
    function loadStep() {
        try { stepMode = sessionStorage.getItem(playsStore('step')) === '1' || sessionStorage.getItem('bt-step-next') === '1'; } catch (err) { stepMode = false; }
        try { if (sessionStorage.getItem('bt-step-next')) { sessionStorage.removeItem('bt-step-next'); sessionStorage.setItem(playsStore('step'), stepMode ? '1' : '0'); } } catch (err) { /* sem sessionStorage */ }
    }

    function setStep(on) {
        stepMode = !!on;
        stepGo = null;
        try { sessionStorage.setItem(playsStore('step'), stepMode ? '1' : '0'); } catch (err) { /* so nesta aba */ }
        const state = bot();
        if (state && state.started && canAct()) {
            if (stepMode && activeBot() && !state.paused && !pendingBlock()) control('pause', { quiet: true });
            if (!stepMode && state.paused) control('resume', { quiet: true });
        }
        paintDock();
        paintBots();
    }

    // A ultima jogada de bot (comando meu, como pausar e soltar, nao conta como passo)
    function feedTop() {
        const top = ((bot() || {}).feed || []).find(item => !item.control);
        return top ? String(top.id) : '';
    }

    function turnKey() {
        return gameState.turn_number + ':' + gameState.active_player_seat;
    }

    // Solta uma jogada (ou o turno inteiro do bot da vez)
    function stepNext(whole) {
        const state = bot();
        if (!stepMode || !state || !activeBot() || stepGo || !canAct()) return;
        stepGo = { top: feedTop(), key: turnKey(), whole: !!whole, at: Date.now() };
        if (state.paused) control('resume', { quiet: true, one: whole ? 'turn' : 'play' });
        paintDock();
        paintBots();
    }

    // A cada estado: o passo acabou (linha nova, ou a vez passou)? Pausa de novo. Vez de bot solta: pausa.
    function stepWatch() {
        const state = bot();
        if (stepMode === null) loadStep();
        // "Turno todo" e o bot me atacou no meio: o pedido continua valendo depois dos meus bloqueios
        if (stepGo && stepGo.whole && pendingBlock() && stepGo.key === turnKey() && canAct()) { stepGo.at = Date.now(); return; }
        if (!stepMode || !state || !state.started || IS_SPECTATOR || !canAct() || !activeBot() || pendingBlock()) {
            stepGo = null;
            // na minha vez os bots ficam soltos: bot pausado nao anula, nao responde e nao aplica gatilho
            if (stepMode && state && state.started && state.paused && !IS_SPECTATOR && canAct() && !activeBot()
                && !(waiting === 'resume' && Date.now() - waitingAt < 1500)) control('resume', { quiet: true });
            return;
        }
        if (stepGo) {
            const moved = stepGo.key !== turnKey();
            const line = !stepGo.whole && stepGo.top !== feedTop();
            if (!moved && !line && Date.now() - stepGo.at < 20000) {
                if (state.paused && !(waiting === 'resume' && Date.now() - waitingAt < 1500)) control('resume', { quiet: true, one: stepGo.whole ? 'turn' : 'play' });
                return;
            }
            stepGo = null;
        }
        if (!state.paused && !(waiting === 'pause' && Date.now() - waitingAt < 1500)) control('pause', { quiet: true });
    }

    // ---------------------------------------------------------------- controles (doca)
    function dockHtml() {
        const state = bot();
        if (gente() && playing()) return genteDock() + `${!IS_SPECTATOR && isMyTurn() && sinceItems().length ? `<button type="button" class="bt-btn is-recap" data-bt="recap" title="O que a mesa fez desde o seu último turno">${UI.icon('eye')}<span>O que houve</span></button>` : ''}${playsButton()}`;
        if (!state || !playing()) return '';
        const spectator = IS_SPECTATOR;
        const active = activeBot();
        const block = pendingBlock();
        const info = active ? botSeat(active.seat_position) : null;
        let html = '';
        if (!spectator && humanOut()) {
            // Eliminado: nada de "esperando o seu bloqueio" nem de pausar ou forcar; so o que ainda da para fazer
            html += `<span class="bt-live is-out" title="Você foi eliminado: os bots não continuam sem você e ninguém venceu">${UI.icon('skull')}<span class="bt-live-tx"><b>Você foi eliminado</b><small>os bots pararam</small></span></span>`;
            if (canUndo()) html += `<button type="button" class="bt-btn" data-bt="undo" title="${esc(undoTip())}">${UI.icon('arrow-counter-clockwise')}<span>Desfazer</span></button>`;
            html += `<button type="button" class="bt-btn is-main" data-bt="close-game" title="Encerrar a partida contra a máquina, sem vencedor">${UI.icon('flag')}<span>Encerrar</span></button>`;
            html += `<button type="button" class="bt-btn is-icon" data-bt="bots" title="Bots: níveis, ritmo, últimas jogadas e o que eles não fazem" aria-label="Bots">${UI.icon('robot')}</button>`;
            return html;
        }
        if (!spectator && block) {
            const total = block.attackers.length;
            html += `<button type="button" class="bt-btn is-alert" data-bt="block" title="Escolher os bloqueadores">${UI.icon('shield')}<span>Bloquear</span><b>${total}</b></button>`;
        } else if (active && state.started) {
            // (antes de comecar quem fala e o cartao da mao inicial)
            const stepping = stepMode && !humanOut();
            const stage = stepping ? (state.ask ? 'esperando a mesa' : stepGo ? (STAGES[info && info.stage] || 'jogando') : 'passo a passo') : state.paused ? 'pausado' : state.ask ? 'esperando a mesa' : (STAGES[info && info.stage] || 'jogando');
            const moving = stepping ? !!stepGo : !state.paused && state.started;
            html += `<span class="bt-live${(state.paused && !stepping) || (stepping && !stepGo) ? ' is-paused' : ''}" title="${esc(active.nickname + ': ' + stage)}">${UI.icon('robot')}<span class="bt-live-tx"><b>${esc(active.nickname)}</b><small>${esc(stage)}${moving ? '<i class="bt-dots"><i></i><i></i><i></i></i>' : ''}</small></span></span>`;
        } else if (state.paused && !stepMode && !duels().length) {
            html += `<span class="bt-live is-paused" title="Os bots estão pausados">${UI.icon('pause')}<span class="bt-live-tx"><b>Bots pausados</b><small>não jogam até você soltar</small></span></span>`;
        }
        html += DU.dock(duels());
        if (!spectator && canAct()) {
            if (isMyTurn() && state.started && ableCount() + (fight && fight.kind === 'attack' && minimized ? 1 : 0)) {
                const kept = fight && fight.kind === 'attack' && minimized;
                html += kept
                    ? `<button type="button" class="bt-btn is-attack is-kept" data-bt="attack" title="Voltar ao ataque que você estava montando">${UI.icon('sword')}<span>Atacar</span><b>${fight.chosen.size}</b></button>`
                    : `<button type="button" class="bt-btn is-attack" data-bt="attack" title="Declarar ataque contra um bot: ele escolhe os bloqueios e a mesa faz a conta">${UI.icon('sword')}<span>Atacar</span><b>${ableCount()}</b></button>`;
            }
            html += resultButton();
            if (stepMode && state.started) {
                // passo a passo: no lugar de pausar/continuar, soltar uma jogada ou o turno inteiro do bot
                if (active) {
                    html += `<button type="button" class="bt-btn is-main" data-bt="step" ${stepGo ? 'disabled' : ''} title="Soltar a próxima jogada de ${esc(active.nickname)} e parar de novo">${UI.icon('play')}<span>Próximo passo</span></button>`;
                    html += `<button type="button" class="bt-btn is-step-turn" data-bt="step-turn" ${stepGo ? 'disabled' : ''} title="Deixar ${esc(active.nickname)} jogar o turno inteiro e parar no próximo bot">${UI.icon('fast-forward')}<span>Turno todo</span></button>`;
                }
            } else if (state.started && (active || state.paused)) {
                html += state.paused
                    ? `<button type="button" class="bt-btn is-main" data-bt="pause" title="Soltar os bots: eles voltam a jogar">${UI.icon('play')}<span>Continuar</span></button>`
                    : `<button type="button" class="bt-btn" data-bt="pause" title="Pausar os bots: eles param onde estão até você soltar">${UI.icon('pause')}<span>Pausar</span></button>`;
            }
            if (active && state.started) {
                html += `<button type="button" class="bt-btn" data-bt="pass" title="Forçar o bot a passar o turno">${UI.icon('skip-forward')}<span>Forçar a passar</span></button>`;
            }
        }
        if (!spectator && isMyTurn() && state.started && sinceItems().length) html += `<button type="button" class="bt-btn is-recap" data-bt="recap" title="O que os bots fizeram desde o seu último turno">${UI.icon('eye')}<span>O que houve</span></button>`;
        html += playsButton();
        html += `<button type="button" class="bt-btn is-icon" data-bt="bots" title="Bots: níveis, ritmo e o que eles não fazem" aria-label="Bots">${UI.icon('robot')}</button>`;
        return html;
    }

    // GENTE: o ataque que espera os meus bloqueios, os que eu fiz e esperam os outros, e o resumo recolhido
    function genteDock() {
        const block = pendingBlock();
        return (block ? `<button type="button" class="bt-btn is-alert" data-bt="block" title="Escolher os bloqueadores">${UI.icon('shield')}<span>Bloquear</span><b>${block.attackers.length}</b></button>` : '')
            + DU.dock(duels())
            + resultButton();
    }

    // O resumo do combate recolhido (D4)
    function resultButton() {
        if (!fight || fight.kind !== 'result' || !minimized) return '';
        const left = deadHere().length;
        return `<button type="button" class="bt-btn is-result${left ? ' is-todo' : ''}" data-bt="result" title="${left ? 'Criaturas suas que morreram no combate e ainda estão no campo' : 'Ver o resumo do último combate'}">${UI.icon(left ? 'skull' : 'sword')}<span>${left ? 'Mover as mortas' : 'Combate'}</span>${left ? `<b>${left}</b>` : ''}</button>`;
    }

    // "Jogadas": rever o que os bots fizeram, turno a turno. Com pendencia para mim, o botao chama.
    function playsButton() {
        if (!src().started) return '';
        const todo = pendingCount();
        if (todo) return `<button type="button" class="bt-btn is-todo" data-bt="plays" title="O bot deixou ${plural(todo, 'coisa', 'coisas')} para você fazer à mão: veja qual">${UI.icon('hand-pointing')}<span>A fazer</span><b>${todo}</b></button>`;
        return `<button type="button" class="bt-btn is-plays" data-bt="plays" title="${bot() ? 'Jogadas dos bots' : 'Jogadas da mesa'}, turno a turno: o que cada um jogou, em quem e o combate">${UI.icon('clock-counter-clockwise')}<span>Jogadas</span></button>`;
    }

    function paintDock() {
        const state = bot();
        document.body.classList.toggle('bt-on', !!state);
        // Todos os outros sao bots: "Respondo" e "Sem resposta" nao tem quem ouca; no lugar entram os controles do bot
        const solo = !!state && gameState.players.every(player => player.seat_position === mySeat || isBotSeat(player.seat_position) || !player.is_alive);
        document.body.classList.toggle('bt-solo', solo);
        document.body.classList.toggle('bt-gente', !!gente());
        if (!src()) {
            if (dock) dock.remove();
            dock = null;
            return;
        }
        if (!dock) {
            dock = document.createElement('span');
            dock.id = 'btDock';
            dock.className = 'bt-dock';
            dock.addEventListener('click', onDockClick);
        }
        // Computador: na faixa do titulo da mao, que ja existe e tem o meio vazio (nao gasta altura da
        // mesa). Mao recolhida, celular ou quem assiste: flutua num canto, so quando ha o que fazer.
        const header = document.querySelector('#myHandContainer.show .my-hand-header');
        const inHand = !!header && header.getClientRects().length > 0 && !IS_SPECTATOR;
        if (inHand && dock.parentNode !== header) header.insertBefore(dock, header.querySelector('.hand-close-btn'));
        else if (!inHand && dock.parentNode !== document.body) document.body.appendChild(dock);
        dock.classList.toggle('is-hand', inHand);
        dock.classList.toggle('is-float', !inHand);
        const phone = document.body.classList.contains('tq-phone');
        dock.classList.toggle('is-phone', !inHand && phone);
        if (!inHand && phone) {
            const zones = document.querySelector('.my-zones-row');
            let top = zones && zones.getClientRects().length ? zones.getBoundingClientRect().top : window.innerHeight;
            // os botoes "Respondo" e "Sem resposta" flutuam no mesmo lugar: a doca fica por cima deles
            const answer = document.querySelector('.cf-respond.cf-respond-float');
            if (answer && answer.getClientRects().length && answer.childElementCount) top = Math.min(top, answer.getBoundingClientRect().top);
            dock.style.bottom = Math.max(8, Math.round(window.innerHeight - top) + 8) + 'px';
        } else dock.style.bottom = '';
        const html = dockHtml();
        if (dock.dataset.sig !== html) {
            dock.dataset.sig = html;
            dock.innerHTML = html;
        }
        // No celular a doca so aparece quando ha o que fazer com ela (o painel "Bots" fica no menu "...")
        const useful = !!dock.querySelector('.bt-live, [data-bt="block"], [data-bt="deal"], [data-bt="attack"], [data-bt="pause"], [data-bt="result"], .bt-btn.is-todo');
        // (eliminado, no celular: o cartao "Voce foi eliminado" ja traz os mesmos botoes)
        dock.hidden = !inHand && phone && (!useful || (!!fight && !minimized) || !!botsBox || !!playsBox || humanOut());
    }

    function onDockClick(e) {
        const el = e.target.closest('[data-bt]');
        if (!el) return;
        e.stopPropagation();
        const act = el.dataset.bt;
        if (act === 'pause') togglePause();
        else if (act === 'pass') forcePass();
        else if (act === 'bots') openBots(el);
        else if (act === 'plays') openPlays(el);
        else if (act === 'recap') openRecap();
        else if (act === 'step') stepNext(false);
        else if (act === 'step-turn') stepNext(true);
        else if (act === 'undo') undoLast();
        else if (act === 'close-game') soloClose();
        else if (act === 'attack') {
            openAttack();
        } else if (act === 'result') restore();
        else if (act === 'deal') openDeal(el.dataset.key, true);
        else if (act === 'duel-hand') DU.byHand(el.dataset.key);
        else if (act === 'block') openBlock(true);
    }

    // ---------------------------------------------------------------- painel "Bots"
    function feedText(item) {
        return String(item.text || '');
    }

    function feedRows(limit) {
        const state = bot();
        const feed = ((state && state.feed) || []).slice(0, limit);
        if (!feed.length) return '<p class="bt-empty">Os bots ainda não fizeram nada.</p>';
        return '<ul class="bt-feed-list">' + feed.map(item => {
            const who = item.seat !== undefined && item.seat !== null ? findPlayerBySeat(Number(item.seat)) : null;
            const todo = (item.todo || []).map(text => `<span class="bt-todo">${UI.icon('hand-pointing')}${esc(text)}</span>`).join('');
            const unread = (item.unread || []).length
                ? `<details class="bt-unread"><summary>${UI.icon('book-open')}Texto que o bot não aplicou (confira)</summary>${item.unread.map(text => `<p>${esc(text)}</p>`).join('')}</details>` : '';
            return `<li class="${item.problem ? 'is-problem' : ''}">
                ${item.image ? `<img class="bt-pic" src="${esc(item.image)}" alt="" loading="lazy" data-big="${esc(String(item.image).replace('/small/', '/normal/'))}">` : `<span class="bt-pic is-blank">${UI.icon(item.control ? 'hand-pointing' : (item.problem ? 'warning' : 'robot'))}</span>`}
                <span class="bt-feed-tx"><span>${esc(feedText(item))}</span><small>Turno ${Number(item.turn) || 0}${who ? ' · ' + esc(who.nickname) : ''}</small>${todo}${unread}</span></li>`;
        }).join('') + '</ul>';
    }

    function botsHtml() {
        const state = bot();
        const active = activeBot();
        const rows = gameState.players.filter(player => isBotSeat(player.seat_position)).map(player => {
            const info = botSeat(player.seat_position);
            const zones = (gameState.zones_data || {})[player.seat_position] || {};
            const commander = (zones.command || []).concat(fieldOf(player.seat_position)).filter(card => card.is_commander).map(card => card.name).join(' + ');
            let status = 'esperando a vez';
            if (!player.is_alive) status = 'eliminado';
            else if (humanOut()) status = 'parado: você foi eliminado';
            else if (state.paused) status = 'pausado';
            else if (state.combat && Number(state.combat.attacker_seat) === player.seat_position) status = Number(state.combat.defender_seat) === mySeat ? 'esperando o seu bloqueio' : 'esperando o bloqueio de ' + ((findPlayerBySeat(Number(state.combat.defender_seat)) || {}).nickname || 'outro jogador');
            else if (active && active.seat_position === player.seat_position) status = state.started ? (state.ask ? 'esperando a resposta da mesa' : STAGES[info.stage] || 'jogando') : people().length > 1 ? 'esperando vocês começarem' : 'esperando você começar';
            return `<div class="bt-bot${player.is_alive ? '' : ' is-dead'}">
                ${avatarHtml(player, 'md')}
                <div class="bt-bot-tx">
                    <b>${esc(player.nickname)}</b>
                    <span>${commander ? UI.icon('crown') + esc(commander) : 'Bot'}</span>
                    <small>${esc(levelNote(player.seat_position))}</small>
                </div>
                <div class="bt-bot-side"><b class="${player.life <= 10 ? 'is-low' : ''}">${player.is_alive ? Number(player.life) : UI.icon('skull')}</b><small>${esc(status)}</small></div>
            </div>`;
        }).join('');
        const can = canAct() && state.started;
        const controls = IS_SPECTATOR ? '' : `
            <div class="bt-ctl">
                ${stepMode
                    ? `<button type="button" class="bt-btn is-main" data-bt="step" ${can && active && !stepGo ? '' : 'disabled'}>${UI.icon('play')}<span>Próximo passo</span></button>`
                    : `<button type="button" class="bt-btn${state.paused ? ' is-main' : ''}" data-bt="pause" ${can ? '' : 'disabled'}>${UI.icon(state.paused ? 'play' : 'pause')}<span>${state.paused ? 'Continuar' : 'Pausar os bots'}</span></button>`}
                <button type="button" class="bt-btn" data-bt="pass" ${can && active ? '' : 'disabled'}>${UI.icon('skip-forward')}<span>Forçar a passar</span></button>
            </div>
            <div class="bt-speed" role="radiogroup" aria-label="Ritmo dos bots">
                <span>Ritmo</span>
                ${SPEEDS.map(([key, label]) => `<button type="button" role="radio" aria-checked="${!stepMode && state.speed === key}" class="${!stepMode && state.speed === key ? 'is-on' : ''}" data-speed="${key}" ${canAct() ? '' : 'disabled'}>${label}</button>`).join('')}
                <button type="button" role="radio" aria-checked="${!!stepMode}" class="is-step${stepMode ? ' is-on' : ''}" data-speed="step" ${canAct() ? '' : 'disabled'} title="Os bots param depois de cada jogada e esperam você mandar a próxima">Passo a passo</button>
            </div>
            ${stepMode ? `<p class="bt-note">${UI.icon('info')}<span>Passo a passo: cada bot para depois de cada jogada. "Próximo passo" solta uma; "Turno todo" deixa o bot terminar o turno.</span></p>` : ''}
            ${counterRow()}
            ${typeof BTR !== 'undefined' ? BTR.panelRow() : ''}`;
        const last = state.last ? `<button type="button" class="bt-link" data-bt="last">${UI.icon('sword')}Ver o último combate</button>` : '';
        return `
            <div class="bt-head">
                <div class="bt-title"><div class="bt-kicker">${isSolo() ? 'Partida contra a máquina' : 'Mesa com bots'}</div><h3>Bots</h3></div>
                <button type="button" class="bt-x" data-bt="close" aria-label="Fechar">${UI.icon('x')}</button>
            </div>
            <div class="bt-body">
                <div class="bt-bots">${rows}</div>
                ${controls}
                ${state.stopped ? `<p class="bt-note">${UI.icon('info')}<span>Você saiu da partida: os bots pararam.</span></p>` : ''}
                <div class="bt-sec"><h4>Últimas jogadas dos bots</h4><span class="bt-sec-acts">${last}<button type="button" class="bt-link" data-bt="plays">${UI.icon('clock-counter-clockwise')}Rever por turno</button></span></div>
                ${feedRows(4)}
                <details class="bt-limits"><summary>${UI.icon('info')}O que o bot ainda não faz</summary>
                    <ul>${(state.limits || []).map(text => `<li>${esc(text)}</li>`).join('')}</ul>
                    <p>Ele não olha a sua mão nem o seu grimório. O que ele não aplica aparece no registro para você resolver à mão.</p>
                </details>
            </div>`;
    }

    // "Bots podem anular": so aparece quando o servidor manda o campo (bot.counter); so o Bom e o Hard anulam
    function counterRow() {
        const state = bot();
        if (!state || typeof state.counter !== 'boolean') return '';
        const able = gameState.players.some(player => player.is_alive && isBotSeat(player.seat_position) && ['bom', 'hard'].includes(String(botSeat(player.seat_position).level || '')));
        const note = !able ? 'Nesta mesa nenhum bot anula: só o Bom e o Hard sabem.'
            : state.counter ? 'O Bom e o Hard podem anular uma carta que você conjurar (ou a de outro bot).' : 'Nenhum bot anula mágica nesta partida.';
        return `<div class="bt-opt"><span class="bt-opt-tx"><b>Bots podem anular</b><small>${note}</small></span>
            <button type="button" class="bt-switch${state.counter ? ' is-on' : ''}" role="switch" aria-checked="${state.counter}" data-bt="counter" ${canAct() ? '' : 'disabled'} aria-label="Bots podem anular mágicas"><i></i><span>${state.counter ? 'Ligado' : 'Desligado'}</span></button></div>`;
    }

    function openBots(anchor) {
        if (!bot()) return;
        if (botsBox) { closeBots(); return; }
        hideContextMenu();
        const root = document.createElement('div');
        root.className = 'bt-panel is-bots';
        root.id = 'btBots';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Bots');
        const shade = document.createElement('div');
        shade.className = 'bt-shade';
        shade.addEventListener('click', closeBots);
        root.addEventListener('click', onBotsClick);
        botsBox = { root, shade, rect: anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null, open: null };
        document.body.appendChild(shade);
        document.body.appendChild(root);
        paintBots();
        paintDock();
    }

    function closeBots() {
        if (!botsBox) return;
        botsBox.root.remove();
        botsBox.shade.remove();
        botsBox = null;
        paintDock();
    }

    function paintBots() {
        if (!botsBox) return;
        if (!bot()) { closeBots(); return; }
        const root = botsBox.root;
        const html = botsHtml();
        if (root.dataset.sig !== html) {
            const body = root.querySelector('.bt-body');
            const scroll = body ? body.scrollTop : 0;
            const opened = [...root.querySelectorAll('details[open]')].map(el => el.className + '|' + el.querySelector('summary').textContent);
            root.dataset.sig = html;
            root.innerHTML = html;
            root.querySelectorAll('details').forEach(el => { if (opened.includes(el.className + '|' + el.querySelector('summary').textContent)) el.open = true; });
            const again = root.querySelector('.bt-body');
            if (again) again.scrollTop = scroll;
        }
        placePop(botsBox);
    }

    function onBotsClick(e) {
        if (e.target.closest('[data-br], [data-br-mode]')) { BTR.onClick(e); return; }
        const el = e.target.closest('button');
        if (!el || el.disabled) return;
        if (el.dataset.speed === 'step') setStep(true);
        else if (el.dataset.speed) { if (stepMode) setStep(false); setSpeed(el.dataset.speed); }
        else if (el.dataset.bt === 'step') stepNext(false);
        else if (el.dataset.bt === 'counter') control('counter', { on: !bot().counter });
        else if (el.dataset.bt === 'close') closeBots();
        else if (el.dataset.bt === 'pause') togglePause();
        else if (el.dataset.bt === 'pass') forcePass();
        else if (el.dataset.bt === 'last') { closeBots(); openResult((bot() || {}).last, true); }
        else if (el.dataset.bt === 'plays') { const rect = botsBox.rect; closeBots(); openPlays(rect ? { getBoundingClientRect: () => rect } : null); }
    }

    // ---------------------------------------------------------------- jogadas dos bots, turno a turno
    // O servidor manda so as ultimas linhas (bot.feed). A tela guarda o que ja viu nesta aba (e na
    // sessao do navegador, para sobreviver a um recarregar), e com isso da para rever o turno que
    // passou: quem jogou o que, com a carta em imagem, o alvo e o combate.
    const PLAYS_MAX = 400;

    function playsStore(suffix) {
        return 'bt-' + suffix + '-' + (typeof gameId !== 'undefined' ? gameId : '');
    }

    function loadPlays() {
        playsReady = true;
        try {
            const kept = JSON.parse(sessionStorage.getItem(playsStore('plays')) || '[]');
            if (Array.isArray(kept)) plays = kept.filter(item => item && item.id);
            const done = JSON.parse(sessionStorage.getItem(playsStore('done')) || '[]');
            if (Array.isArray(done)) doneTodo = new Set(done.map(String));
            const muted = JSON.parse(sessionStorage.getItem(playsStore('muted')) || '[]');
            if (Array.isArray(muted)) mutedTodo = new Set(muted.map(String));
        } catch (err) { plays = []; }
    }

    function savePlays() {
        try {
            sessionStorage.setItem(playsStore('plays'), JSON.stringify(plays.slice(-PLAYS_MAX)));
            sessionStorage.setItem(playsStore('done'), JSON.stringify([...doneTodo].slice(-200)));
            sessionStorage.setItem(playsStore('muted'), JSON.stringify([...mutedTodo]));
        } catch (err) { /* sem espaco: fica so na memoria desta aba */ }
    }

    // Junta o que chegou no estado com o que a tela ja guardava. Devolve as linhas novas (da mais velha para a mais nova).
    function syncPlays() {
        const state = src();
        if (!state) return [];
        if (!playsReady) loadPlays();
        const feed = state.feed || [];
        const ids = new Set(feed.map(item => String(item.id)));
        let changed = false;
        if (!feed.length) {
            changed = plays.length > 0;
            plays = [];
        } else {
            // Desfeito: o que eu guardava de mais novo que a linha mais velha do servidor e ele nao manda mais
            // (o que vem antes da primeira linha que os dois tem em comum so saiu da janela do servidor: fica)
            const at = plays.findIndex(item => ids.has(item.id));
            const newest = Number(feed[0].turn) || 0;
            const kept = plays.filter((item, index) => (at >= 0 ? index < at || ids.has(item.id) : (Number(item.turn) || 0) <= newest));
            changed = kept.length !== plays.length;
            plays = kept;
        }
        const known = new Set(plays.map(item => item.id));
        const fresh = [];
        // depois de um desfazer a janela do servidor anda para tras e pode trazer linhas que eu nunca vi: vao na frente
        const oldies = [];
        const common = feed.map(item => String(item.id)).filter(id => known.has(id)).pop();
        let past = !!common;
        feed.slice().reverse().forEach(item => {
            const id = String(item.id);
            if (!item.image && COMBAT_LINE.test(item.text || '')) item.image = fighterImage(item);
            if (id === common) past = false;
            if (known.has(id)) { if (!bot()) changed = retarget(id, item) || changed; return; }
            const live = Number(item.turn) === Number(gameState.turn_number);
            const play = {
                id, text: String(item.text || ''), turn: Number(item.turn) || 0, seat: item.seat === null || item.seat === undefined ? null : Number(item.seat),
                owner: live ? Number(gameState.active_player_seat) : null, card: item.card || '', card_id: item.card_id || '', image: item.image || '',
                marks: item.marks || [], todo: item.todo || [], unread: item.unread || [], problem: !!item.problem, control: item.control || '',
                counter: item.counter || null, trigger: item.trigger || null, countered: !!item.countered, kind: item.kind || '',
            };
            if (past) { oldies.push(play); return; }
            plays.push(play);
            fresh.push(play);
        });
        if (oldies.length) { plays.splice(plays.findIndex(item => item.id === common), 0, ...oldies); changed = true; }
        if (fresh.length || changed) {
            if (plays.length > PLAYS_MAX) plays = plays.slice(-PLAYS_MAX);
            savePlays();
        }
        return fresh;
    }

    // GENTE: a seta sai depois da carta. O alvo entra na jogada que ja estava na tela, e o aviso se refaz
    function retarget(id, item) {
        const play = plays.find(one => one.id === id);
        if (!play || (play.marks || []).length === (item.marks || []).length) return false;
        play.marks = item.marks || [];
        const waits = tickQueue.find(one => String(one.item.id) === id);
        if (waits) waits.item = item;
        else if (!IS_SPECTATOR && Number(item.seat) === mySeat) return true;
        else if (seenFeed && Number(item.turn) === Number(gameState.turn_number) && genteTicks() !== 'off') {
            if (tickNow && String(tickNow.item.id) === id) tickNow.at = 0;   // no lugar do que esta na tela
            pushTick(genteEntry(item));
        }
        return true;
    }

    const COMBAT_LINE = /^Combate: /;

    // Rodada 4 (contrato "cerebro -> tela"): anulacao (item.counter), jogada de bot anulada
    // (item.countered) e gatilho de permanente de bot (item.trigger: aplicado sozinho ou deixado para mim)
    function counterOf(item) {
        return item && item.counter && typeof item.counter === 'object' ? item.counter : null;
    }

    function counterMine(item) {
        const info = counterOf(item);
        return !!info && !IS_SPECTATOR && Number(info.spell_seat) === mySeat;
    }

    function triggerOf(item) {
        return item && item.trigger && typeof item.trigger === 'object' ? item.trigger : null;
    }

    function isProblem(item) {
        const trigger = triggerOf(item);
        return !!item.problem || !!(trigger && trigger.capped);
    }

    // "Bot Hard anulou Craw Wurm com Counterspell" + o resto da linha do servidor (para onde a carta foi)
    function counterHtml(item) {
        const info = counterOf(item);
        const who = findPlayerBySeat(Number(info.by));
        const text = String(item.text || '');
        const cut = text.indexOf(': ');
        const rest = cut >= 0 ? text.slice(cut + 2) : '';
        const cost = (text.slice(0, cut >= 0 ? cut : text.length).match(/ por ((?:\{[^{}\s]{1,7}\})+)$/) || [])[1] || '';
        return `<span class="bt-say">${esc(who ? who.nickname : 'Bot')} anulou ${counterMine(item) ? 'sua mágica ' : ''}<b>${esc(info.spell || 'a mágica')}</b> com ${esc(info.with || item.card || 'uma anulação')}${cost ? ' ' + richText(cost) : ''}</span>
            ${rest ? `<small class="bt-after">${richText(rest.charAt(0).toUpperCase() + rest.slice(1))}${counterMine(item) ? '. Desfazer volta a sua jogada e a anulação.' : ''}</small>` : ''}`;
    }

    function tagsHtml(item) {
        const trigger = triggerOf(item);
        return (counterOf(item) ? `<i class="bt-tag is-counter">${UI.icon('prohibit')}anulação</i>` : '')
            + (item.countered ? `<i class="bt-tag is-counter">${UI.icon('prohibit')}anulada</i>` : '')
            + (trigger ? `<i class="bt-tag">${UI.icon('lightning')}${trigger.applied ? 'gatilho' : 'gatilho para você'}</i>` : '');
    }

    // Os turnos que tiveram jogada de bot, do mais novo para o mais velho: { turn, owner, items }
    function playTurns(seat) {
        const turns = [];
        plays.forEach(item => {
            if (item.control) return;
            let group = turns.length ? turns[turns.length - 1] : null;
            if (!group || group.turn !== item.turn) { group = { turn: item.turn, owner: null, items: [] }; turns.push(group); }
            group.items.push(item);
        });
        turns.forEach(group => {
            const seen = group.items.find(item => item.owner !== null && item.owner !== undefined);
            const plain = group.items.find(item => !OFF_TURN.test(item.text) && !COMBAT_LINE.test(item.text) && !/^No fim do turno de /.test(item.text));
            const combat = group.items.find(item => COMBAT_LINE.test(item.text));
            const attacker = combat ? gameState.players.slice().sort((a, b) => b.nickname.length - a.nickname.length).find(player => combat.text.startsWith('Combate: ' + player.nickname + ' atacou ')) : null;
            if (seen) group.owner = seen.owner;
            else if (plain && plain.seat !== null) group.owner = plain.seat;
            else if (attacker) group.owner = attacker.seat_position;
            else group.owner = IS_SPECTATOR ? null : mySeat;
        });
        const wanted = seat === null || seat === undefined ? turns : turns.map(group => group.owner === seat ? group
            : Object.assign({}, group, { items: group.items.filter(item => item.seat === seat) })).filter(group => group.items.length);
        return wanted.reverse();
    }

    // O que o bot deixou para eu fazer a mao e ainda nao dei por feito
    function pendingTodo() {
        if (IS_SPECTATOR) return [];
        return plays.filter(item => openTodo(item).length);
    }

    // uma linha pode trazer varias coisas a fazer ("3 gatilhos para voce aplicar"): cada uma tem o seu "Feito"
    // (doneTodo guarda o id da jogada, tudo feito, ou "id#n", so aquela)
    function todoDone(item, index) {
        return doneTodo.has(item.id) || doneTodo.has(`${item.id}#${index}`);
    }

    function openTodo(item) {
        return (item.todo || []).filter((text, index) => !todoDone(item, index) && !isMuted(item, text));
    }

    // O mesmo gatilho dispara toda rodada (Smothering Tithe a cada compra): da para pedir que ele nao avise mais.
    // So vale para gatilho que o bot deixou; o que pede algo diretamente de mim continua avisando.
    function canMute(item) {
        const trigger = triggerOf(item);
        return !!trigger && trigger.applied === false && !trigger.capped;
    }

    function isMuted(item, text) {
        return canMute(item) && mutedTodo.has(String(text));
    }

    // As pendencias, com a mesma frase repetida numa linha so: { text, keys, item (a mais nova), mute }
    function pendingGroups() {
        const groups = new Map();
        pendingTodo().forEach(item => (item.todo || []).forEach((text, index) => {
            if (todoDone(item, index) || isMuted(item, text)) return;
            const group = groups.get(text) || { text, keys: [] };
            group.keys.push(`${item.id}#${index}`);
            group.item = item;
            group.mute = canMute(item);
            groups.delete(text);
            groups.set(text, group);
        }));
        return [...groups.values()];
    }

    function pendingCount() {
        return pendingGroups().length;
    }

    // some da tela o aviso que ja nao pede nada
    function settleTodo() {
        savePlays();
        if (feedBox) {
            [...feedBox.children].forEach(node => {
                const play = node.classList.contains('has-todo') ? plays.find(item => item.id === node.dataset.id) : null;
                if (play && !openTodo(play).length) dropTick(node);
            });
        }
        paintDock();
        paintPlays();
    }

    // uma chave ("id" ou "id#n") ou varias separadas por espaco
    function markDone(keys) {
        String(keys).split(' ').forEach(key => doneTodo.add(key));
        settleTodo();
    }

    function setMuted(text, on) {
        if (on) mutedTodo.add(String(text)); else mutedTodo.clear();
        settleTodo();
    }

    // {1}{W} em simbolos de mana
    function richText(text) {
        return esc(text).replace(/(?:\{[^{}\s]{1,7}\})+/g, cost => (typeof renderManaCostSymbols === 'function' ? `<span class="bt-cost">${renderManaCostSymbols(cost)}</span>` : cost));
    }

    // combate entre bots: a linha vem sem carta, e a imagem fica sendo a do primeiro atacante citado
    function fighterImage(item) {
        const zones = ((gameState && gameState.zones_data) || {})[item.seat] || {};
        const text = String(item.text || '').replace(/^Combate: .+? atacou .+?\. /, '');
        const cards = ['battlefield', 'graveyard', 'command'].flatMap(zone => zones[zone] || [])
            .map(card => ({ at: card.name ? text.indexOf(String(card.name).split(' // ')[0]) : -1, image: card.image_small || card.image_normal || '' }))
            .filter(card => card.at >= 0 && card.image);
        return cards.length ? cards.reduce((a, b) => (b.at < a.at ? b : a)).image : '';
    }

    function bigOf(image) {
        return String(image || '').replace('/small/', '/normal/');
    }

    function isLastCombat(item) {
        const last = (src() || {}).last;
        return !!last && COMBAT_LINE.test(item.text) && Number(item.turn) === Number(last.turn)
            && item.text.startsWith(`Combate: ${last.attacker_name} atacou ${last.defender_name}`);
    }

    // O que a mesa abre para eu fazer a pendencia num toque (so quando a frase e para mim)
    function todoGo(text) {
        const player = me();
        if (!player || !String(text).startsWith(player.nickname + ' ')) return null;
        if (/\b(buscar|procurar|busca)\b.*\bbiblioteca\b/i.test(text)) return ['library', 'Abrir a biblioteca'];
        return null;
    }

    // as pendencias dentro da linha da jogada (so texto: o "Feito" fica no bloco do alto)
    function todoHtml(item) {
        return (item.todo || []).map((text, index) => {
            const off = todoDone(item, index) || isMuted(item, text);
            return `<span class="bt-todo${off ? ' is-done' : ''}${off && !todoDone(item, index) ? ' is-muted' : ''}">${UI.icon(todoDone(item, index) ? 'check' : 'hand-pointing')}<span>${richText(text)}</span></span>`;
        }).join('');
    }

    function pendingRow(group, index) {
        const item = group.item;
        const go = todoGo(group.text);
        const times = group.keys.length;
        return `<div class="bt-pending-row">${item.image ? `<img class="bt-pic" src="${esc(item.image)}" alt="" data-big="${esc(bigOf(item.image))}">` : ''}<span class="bt-pending-tx">
            <span class="bt-todo${go ? ' has-go' : ''}">${UI.icon('hand-pointing')}<span>${richText(group.text)}</span><span class="bt-todo-acts">${go ? `<button type="button" class="bt-todo-ok is-go" data-todo="${go[0]}">${esc(go[1])}</button>` : ''}<button type="button" class="bt-todo-ok" data-done="${esc(group.keys.join(' '))}">Feito</button></span></span>
            <small>${times > 1 ? `<b>${times} vezes</b> · a última no turno ${item.turn}` : `Turno ${item.turn} · ${esc(item.card || item.text.slice(0, 60))}`}${group.mute ? `<button type="button" class="bt-link" data-mute="${index}">Não avisar mais</button>` : ''}</small></span></div>`;
    }

    function playHtml(item, group) {
        let text = item.text;
        const who = item.seat !== null ? findPlayerBySeat(item.seat) : null;
        const combat = COMBAT_LINE.test(text);
        // o cabecalho do turno ja diz quem jogou
        if (who && group && item.seat === group.owner && text.startsWith(who.nickname + ' ')) text = text.slice(who.nickname.length + 1);
        else if (who && group && item.seat === group.owner && text.startsWith(who.nickname + ': ')) text = text.slice(who.nickname.length + 2);
        if (combat) text = text.slice('Combate: '.length);
        text = text.charAt(0).toUpperCase() + text.slice(1);
        const info = counterOf(item);
        const trigger = triggerOf(item);
        const marks = (item.marks || []).slice(0, 8).map((mark, index) => mark.player ? `<span class="bt-mark-who">${esc(!IS_SPECTATOR && Number(mark.seat) === mySeat ? 'você' : mark.name || '')}</span>` : mark.image
            ? `<img class="bt-pic is-mark${!IS_SPECTATOR && Number(mark.seat) === mySeat ? ' is-mine' : ''}${info && index === 0 ? ' is-countered' : ''}" src="${esc(mark.image)}" alt="${esc(mark.name || '')}" title="${esc(mark.name || '')}" loading="lazy" data-big="${esc(bigOf(mark.image))}">`
            : `<span class="bt-pic is-mark is-blank" title="${esc(mark.name || '')}">${UI.icon('circle')}</span>`).join('');
        const unread = (item.unread || []).length
            ? `<details class="bt-unread"><summary>${UI.icon('book-open')}Texto que o bot não aplicou (confira)</summary>${item.unread.map(line => `<p>${richText(line)}</p>`).join('')}</details>` : '';
        const pic = item.image
            ? `<img class="bt-pic is-play" src="${esc(item.image)}" alt="" loading="lazy" data-big="${esc(bigOf(item.image))}">`
            : `<span class="bt-pic is-play is-blank">${UI.icon(playIcon(item))}</span>`;
        const again = isLastCombat(item) ? `<button type="button" class="bt-link" data-bt="last">${UI.icon('sword')}Ver a conta deste combate</button>` : '';
        const tags = tagsHtml(item);
        // gatilho aplicado: a frase da carta, para dar para conferir o que o bot leu
        const why = trigger && trigger.applied && trigger.text ? `<small class="bt-trig">${richText(trigger.text)}</small>` : '';
        return `<li class="bt-play${combat ? ' is-combat' : ''}${isProblem(item) ? ' is-problem' : ''}${!combat && marks ? ' has-marks' : ''}${info ? ' is-counter' : ''}${counterMine(item) ? ' is-mine' : ''}${item.countered ? ' is-countered' : ''}">
            ${pic}
            <span class="bt-play-tx">${tags ? `<span class="bt-tags">${tags}</span>` : ''}<span>${richText(text)}</span>${marks ? `<span class="bt-marks">${combat ? '' : UI.icon(info ? 'prohibit' : item.kind === 'attack' ? 'sword' : 'arrow-right')}${marks}</span>` : ''}${why}${todoHtml(item)}${unread}${again}</span></li>`;
    }

    const FEED_SIZE = 40;   // quantas linhas o servidor manda (engine/bot/actions.py)

    function playsHtml() {
        const seat = playsBox.seat;
        const turns = playTurns(seat);
        const table = !bot();   // mesa de pessoas
        const bots = gameState.players.filter(player => table ? player.seat_position !== mySeat || IS_SPECTATOR : isBotSeat(player.seat_position));
        const tabs = bots.length > 1 ? `<div class="bt-tabs" role="tablist" aria-label="De quem">
            <button type="button" role="tab" aria-selected="${seat === null}" class="${seat === null ? 'is-on' : ''}" data-seat="">Todos</button>
            ${bots.map(player => `<button type="button" role="tab" aria-selected="${seat === player.seat_position}" class="${seat === player.seat_position ? 'is-on' : ''}" data-seat="${player.seat_position}">${avatarHtml(player, 'xs')}<span>${esc(String(player.nickname).replace(/^Bot\s+/i, ''))}</span></button>`).join('')}
        </div>` : '';
        const pending = pendingGroups();
        const todo = pending.length ? `<div class="bt-pending"><h4>${UI.icon('hand-pointing')}Para você fazer à mão${pending.length > 1 ? `<button type="button" class="bt-link" data-bt="done-all">${UI.icon('check')}Tudo feito</button>` : ''}</h4>
            ${pending.map(pendingRow).join('')}</div>` : '';
        const muted = mutedTodo.size && !IS_SPECTATOR ? `<p class="bt-plays-note">${UI.icon('info')}<span>${plural(mutedTodo.size, 'gatilho sem aviso', 'gatilhos sem aviso')} (só na lista de jogadas). <button type="button" class="bt-link" data-bt="unmute">Voltar a avisar</button></span></p>` : '';
        const body = turns.length ? turns.map(group => {
            const owner = group.owner !== null ? findPlayerBySeat(group.owner) : null;
            const mine = owner && !IS_SPECTATOR && owner.seat_position === mySeat;
            const count = group.items.filter(item => !COMBAT_LINE.test(item.text)).length;
            const fought = group.items.some(item => COMBAT_LINE.test(item.text));
            return `<section class="bt-turn${Number(group.turn) === Number(gameState.turn_number) ? ' is-now' : ''}">
                <header>${owner ? avatarHtml(owner, 'sm') : ''}<b>${owner ? (mine ? 'Sua vez' : (seat !== null && seat !== undefined && owner.seat_position !== seat ? 'Na vez de ' : '') + esc(owner.nickname)) : 'Turno'}</b><span>Turno ${group.turn}${Number(group.turn) === Number(gameState.turn_number) ? ' · agora' : ''}</span>
                    <small>${mine ? (table ? plural(count, 'jogada', 'jogadas') : 'o que os bots fizeram na sua vez') : plural(count, 'jogada', 'jogadas') + (fought ? ' · atacou' : '')}</small></header>
                <ul>${group.items.map(item => playHtml(item, group)).join('')}</ul></section>`;
        }).join('') : `<p class="bt-empty">${table ? 'Nenhuma jogada ainda.' : plays.length ? 'Este bot ainda não fez nada.' : 'Os bots ainda não fizeram nada.'}</p>`;
        const short = (src().feed || []).length >= FEED_SIZE && plays.filter(item => !item.control).length <= FEED_SIZE;
        return `
            <div class="bt-head">
                <div class="bt-title">${table ? '<h3>Jogadas da mesa</h3>' : '<div class="bt-kicker">Partida contra a máquina</div><h3>Jogadas dos bots</h3>'}</div>
                <button type="button" class="bt-x" data-bt="close" aria-label="Fechar">${UI.icon('x')}</button>
            </div>
            ${tabs}
            ${table && !IS_SPECTATOR ? prefHtml() : ''}
            ${DU.wayHtml()}
            <div class="bt-body">${todo}${muted}${body}
                ${short ? `<p class="bt-plays-note">${UI.icon('info')}<span>Daqui para trás a mesa só guarda as últimas jogadas; o registro da partida tem todas.</span></p>` : ''}
            </div>`;
    }

    // GENTE: como a jogada dos outros aparece (guardado neste aparelho)
    const GENTE_WAYS = [['big', 'Carta grande'], ['line', 'Só uma linha'], ['off', 'Não mostrar']];

    function genteTicks() {
        try { return localStorage.getItem('bt-gente') || 'big'; } catch (err) { return 'big'; }
    }

    function prefHtml() {
        const now = genteTicks();
        return `<div class="bt-way" role="group" aria-label="Como avisar a jogada dos outros"><span>Avisar as jogadas</span>${GENTE_WAYS.map(([key, name]) => `<button type="button" data-way="${key}" aria-pressed="${now === key}" class="${now === key ? 'is-on' : ''}">${name}</button>`).join('')}</div>`;
    }

    // O tamanho do aviso: terreno e ficha numa linha; em mesa cheia, so o que mexe comigo ou pesa na mesa fica grande
    function genteEntry(item) {
        const mine = hitsMe(item);
        const crowd = gameState.players.filter(player => player.is_alive).length >= 5;
        const heavy = item.kind === 'attack' || item.kind === 'combat' || / conjurou o comandante /.test(item.text || '');
        const line = item.kind === 'land' || (!mine && (item.kind === 'token' || item.kind === 'down' || genteTicks() === 'line' || (crowd && !heavy)));
        return { item, long: mine, kind: mine ? 'heavy' : line ? 'light' : (item.marks || []).length ? 'heavy' : 'plain', line };
    }

    // O que vira aviso na hora. O que so sai do campo, ou se resolve, fica para o resumo da rodada
    const GENTE_SHOWN = ['cast', 'land', 'put', 'down', 'attack', 'activate', 'token', 'combat'];

    function openPlays(anchor, seat) {
        if (!src()) return;
        if (playsBox) { closePlays(); return; }
        closeBots();
        closeRecap();
        hideContextMenu();
        const root = document.createElement('div');
        root.className = 'bt-panel is-plays';
        root.id = 'btPlays';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', bot() ? 'Jogadas dos bots' : 'Jogadas da mesa');
        const shade = document.createElement('div');
        shade.className = 'bt-shade';
        shade.addEventListener('click', closePlays);
        root.addEventListener('click', onPlaysClick);
        playsBox = { root, shade, rect: anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null, seat: seat === undefined ? null : seat };
        document.body.appendChild(shade);
        document.body.appendChild(root);
        paintPlays();
        paintDock();
    }

    function closePlays() {
        if (!playsBox) return;
        playsBox.root.remove();
        playsBox.shade.remove();
        playsBox = null;
        paintDock();
    }

    // Abre para cima do botao que chamou (ele fica embaixo, na faixa da mao) ou para baixo, o que couber
    function placePop(box) {
        const root = box.root;
        const sheet = sheetMode();
        root.classList.toggle('is-sheet', sheet);
        box.shade.classList.toggle('is-sheet', sheet);
        if (sheet) {
            root.style.left = root.style.top = '';
            return;
        }
        const rect = box.rect;
        const width = root.offsetWidth || 420;
        const height = root.offsetHeight || 500;
        const left = rect ? rect.left + rect.width / 2 - width / 2 : window.innerWidth - width - 12;
        let top = rect ? rect.top - height - 10 : 96;
        if (top < 12) top = rect && rect.bottom + 10 + height <= window.innerHeight - 12 ? rect.bottom + 10 : 12;
        root.style.left = Math.max(12, Math.min(left, window.innerWidth - width - 12)) + 'px';
        root.style.top = Math.round(top) + 'px';
    }

    function paintPlays() {
        if (!playsBox) return;
        if (!src() || !playing()) { closePlays(); return; }
        const root = playsBox.root;
        const html = playsHtml();
        if (root.dataset.sig !== html) {
            const body = root.querySelector('.bt-body');
            const scroll = body ? body.scrollTop : 0;
            const opened = [...root.querySelectorAll('details[open]')].map(el => el.closest('li') ? el.closest('li').innerText.slice(0, 80) : '');
            root.dataset.sig = html;
            root.innerHTML = html;
            root.querySelectorAll('details').forEach(el => { if (el.closest('li') && opened.includes(el.closest('li').innerText.slice(0, 80))) el.open = true; });
            const again = root.querySelector('.bt-body');
            if (again) again.scrollTop = scroll;
        }
        placePop(playsBox);
    }

    function onPlaysClick(e) {
        const el = e.target.closest('button');
        if (!el || el.disabled) return;
        if (el.dataset.act === 'duel-way') { DU.setWay(el.dataset.to); paintPlays(); }
        else if (el.dataset.done) markDone(el.dataset.done);
        else if (el.dataset.mute !== undefined) { const group = pendingGroups()[Number(el.dataset.mute)]; if (group) setMuted(group.text, true); }
        else if (el.dataset.way) {
            try { localStorage.setItem('bt-gente', el.dataset.way); } catch (err) { /* so nesta vez */ }
            if (el.dataset.way === 'off') clearTicks();
            paintPlays();
        } else if (el.dataset.bt === 'unmute') setMuted('', false);
        else if (el.dataset.bt === 'done-all') markDone(pendingTodo().map(item => item.id).join(' '));
        else if (el.dataset.todo === 'library') {
            // a biblioteca inteira, para buscar a carta (a pendencia continua ate o "Feito")
            closePlays();
            sendAction('view_library');
        } else if (el.dataset.seat !== undefined) {
            playsBox.seat = el.dataset.seat === '' ? null : Number(el.dataset.seat);
            paintPlays();
            const body = playsBox.root.querySelector('.bt-body');
            if (body) body.scrollTop = 0;
        } else if (el.dataset.bt === 'close') closePlays();
        else if (el.dataset.bt === 'last') { closePlays(); openResult((src() || {}).last, true); }
    }

    // ---------------------------------------------------------------- avisos das jogadas dos bots
    // Mexe comigo: alvo meu, magica minha anulada, ou a frase fala de mim (dano, descarte, sacrificio).
    // O que esta entre parenteses e o motivo do gatilho ("Reis conjurou X"), nao o efeito.
    function hitsMe(item) {
        if (IS_SPECTATOR || Number(item.seat) === mySeat) return false;
        if ((item.marks || []).some(mark => Number(mark.seat) === mySeat)) return true;
        const player = me();
        if (!player) return false;
        const flat = String(item.text || '').replace(/^No fim do turno de .+?, /, '').replace(/\((?!de )[^()]*\)/g, '');
        return new RegExp('(^|[^\\p{L}\\d])' + rx(player.nickname) + '($|[^\\p{L}\\d])', 'u').test(flat);
    }

    function playIcon(item) {
        if (COMBAT_LINE.test(item.text || '') || item.kind === 'attack') return 'sword';
        return isProblem(item) ? 'warning' : bot() ? 'robot' : 'cards';
    }

    function rx(text) {
        return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    }

    // Terreno, mana e busca de terreno: passam depressa e pequenos
    function isLight(item) {
        if (item.kind === 'land') return !hitsMe(item);
        return !(item.todo || []).length && !(item.marks || []).length && !counterOf(item) && !isProblem(item) && !hitsMe(item)
            && /( jogou o terreno | deixou \d+ de mana aberta| sacrificou .+ e buscou )/.test(String(item.text || ''));
    }

    // A linha do servidor em frase de gente: { main, rest } (o efeito na frente, "sua carta" quando e minha).
    // O que nao casa com um formato conhecido sai como veio. name === false tira o nome do bot (o quadro ja diz).
    function sayPlay(item, name) {
        const text = String(item.text || '');
        const who = item.seat !== null && item.seat !== undefined ? findPlayerBySeat(Number(item.seat)) : null;
        const nick = who ? who.nickname : '';
        const mine = !IS_SPECTATOR && me() ? me().nickname : '';
        const lead = name === false ? '' : `${esc(nick)} `;
        const up = html => name === false ? html.trim().replace(/^(<b>)?(\p{Ll})/u, (all, tag, letter) => (tag || '') + letter.toUpperCase()) : html;
        const tidy = part => {
            let out = String(part);
            if (mine) {
                const n = rx(mine);
                out = out.replace(new RegExp('\\(de ' + n + '\\)', 'g'), '(sua)').replace(new RegExp('^' + n + ' '), 'você ').replace(new RegExp(' de vida de ' + n + '(?=$|[ .,;:])', 'g'), ' da sua vida')
                    .replace(new RegExp(' (a|em) ' + n + '(?=$|[ .,;:])', 'g'), ' $1 você');
            }
            return richText(out);
        };
        const war = text.match(/^Combate: (.+?) atacou (.+?)\. (.*)$/);
        if (war) {
            const damage = war[3].match(/levou (\d+) de dano \((-?\d+) -> (-?\d+)\)(?:, (\d+) de comandante)?/);
            const detail = war[3].replace(/\s*[^.;]+ levou \d+ de dano \([^)]*\)[^.]*\./, '').replace(/\s*Nenhum dano em [^.]+\./, '').trim();
            return { main: up(`${name === false ? '' : esc(war[1]) + ' '}atacou <b>${war[2] === mine ? 'você' : esc(war[2])}</b>: ${damage ? `<b>${damage[1]} de dano</b>` : 'nenhum dano passou'}`),
                rest: [damage ? `Vida: ${damage[2]} → ${damage[3]}${damage[4] ? `, ${damage[4]} de comandante` : ''}` : '', detail].filter(Boolean).map(richText) };
        }
        if (!nick) return { main: up(tidy(text)), rest: [] };
        if (!text.startsWith(nick)) {
            // "No fim do turno de Fulano, Bot Hard conjurou ...": a jogada primeiro, o momento embaixo
            const cut = text.indexOf(`, ${nick} `);
            if (cut <= 0 || !/^(Em resposta|No combate|No fim)/.test(text)) return { main: up(tidy(text)), rest: [] };
            const said = sayPlay(Object.assign({}, item, { text: text.slice(cut + 2) }), name);
            return { main: said.main, rest: said.rest.concat(tidy(text.slice(0, cut))) };
        }
        const body = text.slice(nick.length);
        if (item.kind && item.kind !== 'activate') {
            // mesa de pessoas: a frase ja vem pronta; so o nome da carta ganha peso, e o meu nome vira "voce"
            const calm = mine ? body.replace(new RegExp(' (atacou|a|em|de) ' + rx(mine) + '(?=$|[ .,;:])', 'g'), (all, word) => word === 'de' ? ' seu' : ` ${word} você`) : body;
            const at = item.card ? calm.indexOf(item.card) : -1;
            const bold = at < 0 ? richText(calm) : `${richText(calm.slice(0, at))}<b>${esc(item.card)}</b>${richText(calm.slice(at + item.card.length))}`;
            return { main: up((name === false ? '' : esc(nick)) + bold), rest: [] };
        }
        const effectsOf = tail => (tail ? tail.split('; ') : []);
        // "exilou X (de Fulano)" -> "exilou sua carta X com Y"
        const aimed = (first, tool) => {
            const hit = String(first || '').match(/^([\p{Ll}\d+/-]+(?: [\p{Ll}\d+/-]+)*) (\p{Lu}.*?) \(de ([^()]+)\)(.*)$/u);
            if (!hit || !gameState.players.some(player => player.nickname === hit[3])) return '';
            const own = hit[3] === mine;
            return `${lead}${esc(hit[1])} ${own ? 'sua carta ' : ''}<b>${esc(hit[2])}</b>${own ? '' : ' de ' + esc(hit[3])}${hit[4].startsWith(' (') ? '' : tidy(hit[4])} com <b>${esc(tool)}</b>${hit[4].startsWith(' (') ? tidy(hit[4]) : ''}`;
        };
        let m = body.match(/^ (conjurou|ativou) (o comandante )?(.+)$/);
        if (m) {
            // o nome da carta pode ter ": " (Summon: Fenrir): vale o nome que o servidor manda a parte
            const real = item.card && m[3].startsWith(item.card) ? item.card : m[3].replace(/( por \{| \(|: ).*$/, '');
            const after = m[3].slice(real.length);
            const cost = (after.match(/^ por ((?:\{[^{}\s]{1,7}\})+)/) || after.match(/^ \(([^()]*)\)/) || [])[1] || '';
            const colon = after.indexOf(': ');
            const effects = effectsOf(colon >= 0 ? after.slice(colon + 2) : '');
            const front = aimed(effects[0], real);
            if (front) return { main: up(front), rest: effects.slice(1).map(tidy) };
            return { main: up(`${lead}${m[1]} ${m[2] || ''}<b>${esc(real)}</b>${cost && m[1] === 'conjurou' ? ' ' + richText(cost) : ''}`),
                rest: (cost && m[1] === 'ativou' ? [richText(cost)] : []).concat(effects.map(tidy)) };
        }
        m = body.match(/^ jogou o terreno (.+?)( \(entra virado\))?(?:: (.*))?$/);
        if (m) return { main: up(`${lead}jogou o terreno <b>${esc(m[1])}</b>`), rest: effectsOf(m[3]).map(tidy) };
        m = body.match(/^: (?:\d+ )?gatilhos? para você aplicar(?: \((.*?)\))?: (.*)$/);
        if (m) return { main: `${body.startsWith(': gatilho ') ? 'Gatilho' : 'Gatilhos'} para você aplicar: <b>${esc(m[2])}</b>`, rest: m[1] ? [tidy(m[1])] : [] };
        m = body.match(/^: gatilho de (.+?)(?: \(([^()]*)\))?: (.*)$/);
        if (m) {
            const effects = effectsOf(m[3]);
            const front = aimed(effects[0], m[1]);
            return { main: front ? up(front) : `<b>${esc(m[1])}</b>: ${tidy(effects[0] || '')}`, rest: effects.slice(1).map(tidy).concat(m[2] ? [`Gatilho: ${tidy(m[2])}`] : []) };
        }
        return { main: up((name === false ? '' : esc(nick)) + tidy(body)), rest: [] };
    }

    // ---- a fila: uma jogada por vez, com tempo de ler; o que e leve passa depressa e a fila comprida anda mais rapido
    const READ_MS = { light: 900, plain: 1900, heavy: 3400 };
    const READ_SPEED = { slow: 1.6, normal: 1, fast: 0.6 };
    // perguntas e paineis que esperam uma resposta minha: aviso e quadro nao abrem por cima
    const ASKING = '.br-box, .pd-ask, .bt-panel.is-fight, .bn-pick, .bn-panel, .ap-panel, .as-search, .attach-banner';
    const asking = () => [...document.querySelectorAll(ASKING)].filter(node => node.getClientRects().length);
    let tickQueue = [];
    let tickNow = null;        // { node, item, at, need, held }
    let tickTimer = 0;
    let sumWait = null;        // turno de bot que acabou, esperando a hora de mostrar o resumo no assento dele

    function readFactor() {
        return READ_SPEED[(src() || {}).speed] || 1;
    }

    // aviso escondido por uma pergunta aberta: o tempo dele nao corre
    function feedHidden() {
        return !!pendingBlock() || (!!feedBox && feedBox.classList.contains('is-held'));
    }

    function pushTick(entry) {
        if (entry.item.image) new Image().src = bigOf(entry.item.image);   // a carta grande ja chega pronta
        tickQueue.push(entry);
        // muito atrasado: sai da fila a jogada mais leve e mais velha (continua na tira do turno e em "Jogadas")
        while (tickQueue.length > 5) {
            const at = ['light', 'plain', 'heavy'].map(kind => tickQueue.findIndex(one => one.kind === kind)).find(index => index >= 0);
            tickQueue.splice(at, 1);
        }
        pumpTicks();
    }

    function pumpTicks() {
        clearTimeout(tickTimer);
        if (tickNow && (!tickNow.node.isConnected || tickNow.node.classList.contains('is-leaving'))) tickNow = null;
        // jogada desfeita enquanto esperava na fila nao aparece mais
        tickQueue = tickQueue.filter(entry => plays.some(play => play.id === String(entry.item.id)));
        if (!tickQueue.length) { if (!tickNow) seatSum(); return; }
        const hidden = tickNow && feedHidden();
        if (hidden) tickNow.at = Date.now();
        const wait = tickNow ? tickNow.at + tickNow.need * (tickQueue.length >= 3 ? 0.6 : 1) - Date.now() : 0;
        if (wait > 0 || (tickNow && tickNow.held)) { tickTimer = setTimeout(pumpTicks, Math.max(80, wait)); return; }
        showTick(tickQueue.shift());
        if (sumWait && ![tickNow.item].concat(tickQueue.map(one => one.item)).some(item => Number(item.seat) === sumWait.seat)) seatSum();
        if (tickQueue.length) tickTimer = setTimeout(pumpTicks, 80);
    }

    function clearTicks() {
        tickQueue = [];
        clearTimeout(tickTimer);
        if (tickNow) dropTick(tickNow.node);
        tickNow = null;
    }

    function marksHtml(item, limit) {
        const info = counterOf(item);
        return (item.marks || []).slice(0, limit).map((mark, index) => {
            const own = !IS_SPECTATOR && Number(mark.seat) === mySeat;
            if (mark.player) {
                const player = findPlayerBySeat(Number(mark.seat));
                return `<span class="bt-target is-player" title="${esc(mark.name || '')}">${player ? avatarHtml(player, 'sm') : ''}<small>${own ? 'você' : esc(mark.name || '')}</small></span>`;
            }
            return `<span class="bt-target">${mark.image
                ? `<img class="bt-pic is-mini${own ? ' is-mine' : ''}${info && index === 0 ? ' is-countered' : ''}" src="${esc(bigOf(mark.image))}" alt="${esc(mark.name || '')}" title="${esc(mark.name || '')}" data-big="${esc(bigOf(mark.image))}">`
                : `<span class="bt-pic is-mini is-blank" title="${esc(mark.name || '')}">${UI.icon('circle')}</span>`}${own ? '<small>sua</small>' : ''}</span>`;
        }).join('');
    }

    // as jogadas deste bot neste turno, ate esta: miniaturas, com a de agora marcada
    function trailHtml(item) {
        const turn = plays.filter(play => !play.control && play.turn === Number(item.turn) && play.seat === Number(item.seat) && !COMBAT_LINE.test(play.text));
        const list = turn.slice(0, turn.findIndex(play => play.id === String(item.id)) + 1).filter(play => play.image);
        if (list.length < 2) return '';
        return `<span class="bt-trail" aria-hidden="true">${list.slice(-7).map(play => `<img class="${play.id === String(item.id) ? 'is-now' : ''}" src="${esc(play.image)}" alt="">`).join('')}</span>`;
    }

    function showTick(entry) {
        const item = entry.item;
        ensureTicker();
        feedBox.querySelectorAll('.bt-tick:not(.is-round)').forEach(node => node.remove());
        document.querySelectorAll(`.bt-seatsum[data-seat="${Number(item.seat)}"]`).forEach(node => node.remove());
        const info = counterOf(item);
        const combatLine = COMBAT_LINE.test(item.text || '') || item.kind === 'attack';
        const todo = (item.todo || []).length > 0;
        const mine = hitsMe(item) || counterMine(item);
        const problem = isProblem(item);
        const who = item.seat !== null && item.seat !== undefined ? findPlayerBySeat(Number(item.seat)) : null;
        const said = info ? null : sayPlay(item);
        const node = document.createElement('div');
        node.className = 'bt-tick' + (entry.kind === 'light' ? ' is-light' : '') + (entry.line ? ' is-line' : '') + (mine ? ' is-mine' : '') + (problem ? ' is-problem' : '') + (entry.long ? ' is-long' : '') + (combatLine ? ' is-combat' : '') + (combatLine && (item.marks || []).length > 2 ? ' is-many' : '') + (info ? ' is-counter' : '') + (todo ? ' has-todo' : '');
        node.dataset.id = String(item.id);
        const limit = combatLine ? 4 : 2;
        const marks = marksHtml(item, limit);
        const more = (item.marks || []).length - limit;
        const todoBits = (item.todo || []).map(text => `<span class="bt-todo">${UI.icon('hand-pointing')}<span>${richText(text)}</span></span>`).join('');
        node.innerHTML = `
            <span class="bt-tick-head">${who ? avatarHtml(who, 'xs') : ''}<b>${esc(who ? who.nickname : bot() ? 'Bot' : '')}</b>${mine ? '<i class="bt-tag is-you">mexeu com você</i>' : ''}<small>turno ${Number(item.turn) || 0}</small>
                ${entry.long ? `<button type="button" class="bt-x" data-bt="ok" aria-label="${todo ? 'Feito' : 'Entendi'}" title="${todo ? 'Já fiz' : 'Entendi'}">${UI.icon('check')}</button>` : ''}</span>
            <span class="bt-tick-body">
            ${combatLine && marks ? '' : item.image ? `<img class="bt-pic is-stage" src="${esc(bigOf(item.image))}" alt="" data-big="${esc(bigOf(item.image))}">` : combatLine ? '' : `<span class="bt-pic is-stage is-blank">${UI.icon(info ? 'prohibit' : playIcon(item))}</span>`}
            <span class="bt-tick-tx">${info ? counterHtml(item) : `<span class="bt-say">${said.main}</span>${said.rest.map(line => `<small class="bt-rest">${line}</small>`).join('')}`}${todoBits}
                ${(item.todo || []).length > 1 ? `<small class="bt-more">e mais ${item.todo.length - 1}: toque para ver</small>` : ''}
                ${(item.unread || []).length ? `<small>${UI.icon('book-open')}Tem texto que o bot não aplica: toque para ver.</small>` : ''}
                ${trailHtml(item)}</span>
            ${marks ? `<span class="bt-marks">${UI.icon(info ? 'prohibit' : combatLine ? 'sword' : 'arrow-right')}${marks}${more > 0 ? `<small>+${more}</small>` : ''}</span>` : ''}</span>`;
        // parar o mouse em cima segura o aviso (e a fila)
        const now = { node, item, at: Date.now(), need: READ_MS[entry.kind] * readFactor(), held: false };
        node.addEventListener('mouseenter', () => { if (!document.body.classList.contains('tq')) now.held = true; });
        node.addEventListener('mouseleave', () => { now.held = false; });
        feedBox.appendChild(node);
        tickNow = now;
        const ms = bot() ? FEED_MS[bot().speed] || FEED_MS.normal : 3100;
        const leave = () => {
            if (!node.isConnected) return;
            if (feedHidden()) { setTimeout(leave, 2600); return; }
            // no passo a passo a jogada fica na tela ate a proxima
            if (now.held || (stepMode && !!bot() && activeBot() && !todo)) { setTimeout(leave, 700); return; }
            dropTick(node);
            setTimeout(pumpTicks, 260);
        };
        setTimeout(leave, entry.long ? Math.round(ms * 2.3) : entry.kind === 'light' ? Math.round(ms * 0.7) : ms + ((item.unread || []).length ? 2500 : 0));
        glowPlay(item);
        placeTicker(item.seat);
    }

    // Acabou a vez de um bot: no assento dele fica, por uns segundos, o que ele fez no turno (computador)
    function seatSum() {
        const wait = sumWait;
        sumWait = null;
        if (!wait || asking().length || sheetMode() || recapBox || recapDue || isMyTurn()) return;
        const items = plays.filter(play => !play.control && play.turn === wait.turn && play.seat === wait.seat);
        const spot = seatRoom(wait.seat);
        const who = findPlayerBySeat(wait.seat);
        if (items.length < 2 || !spot || spot.room < 130 || !who) return;
        const rows = Math.max(2, Math.floor((spot.room - 66) / 52));
        const two = items.length > rows && spot.rect.width > 560;
        const fit = two ? rows * 2 : rows;
        const order = items.filter(item => !isLight(item)).concat(items.filter(isLight));
        const shown = new Set(order.slice(0, fit));
        const node = document.createElement('div');
        node.className = 'bt-seatsum' + (two ? ' is-two' : '');
        node.dataset.seat = String(wait.seat);
        node.innerHTML = `<b class="bt-sum-h">${avatarHtml(who, 'xs')}${esc(who.nickname)}<small>o que fez no turno ${wait.turn}</small></b>
            <span class="bt-sum-list">${items.filter(item => shown.has(item)).map(sumRow).join('')}</span>
            ${items.length > shown.size ? `<small class="bt-sum-more">e mais ${items.length - shown.size}: clique para ver</small>` : ''}`;
        node.style.right = Math.max(8, Math.round(document.documentElement.clientWidth - spot.rect.right) + 10) + 'px';
        node.style.bottom = Math.max(8, Math.round(window.innerHeight - spot.rect.bottom) + 10) + 'px';
        node.style.maxWidth = Math.min(two ? 640 : 480, Math.round(spot.rect.width) - 20) + 'px';
        node.addEventListener('click', () => { node.remove(); if (!playsBox) openPlays(null, wait.seat); });
        document.body.appendChild(node);
        setTimeout(() => dropTick(node), 7500 * readFactor());
    }

    function sayHtml(item) {
        return counterOf(item) ? counterHtml(item).replace(/<small[\s\S]*$/, '') : sayPlay(item, false).main;
    }

    function sumRow(item) {
        return `<span class="bt-sum-row${hitsMe(item) || counterMine(item) ? ' is-mine' : ''}${isLight(item) ? ' is-light' : ''}">${item.image ? `<img src="${esc(item.image)}" alt="">` : `<i>${UI.icon(playIcon(item))}</i>`}<span>${sayHtml(item)}</span></span>`;
    }

    function inFight(last) {
        return !!last && !IS_SPECTATOR && (Number(last.attacker_seat) === mySeat || Number(last.defender_seat) === mySeat);
    }

    function showFeed() {
        const state = src();
        if (!state) {
            if (feedBox) feedBox.remove();
            feedBox = null;
            seenFeed = null;
            return;
        }
        const feed = state.feed || [];
        const news = syncPlays();
        if (news.length) { paintDock(); paintPlays(); }
        if (seenFeed === null) {
            // Primeiro estado desta pagina: o que ja aconteceu nao e novidade
            seenFeed = new Set(feed.map(item => item.id));
            return;
        }
        // novidade e so o que esta acima da primeira linha ja vista (o desfazer pode trazer de volta linhas mais velhas)
        const top = feed.findIndex(item => seenFeed.has(item.id));
        feed.slice(top < 0 ? feed.length : top).forEach(item => seenFeed.add(item.id));
        const fresh = feed.filter(item => !seenFeed.has(item.id)).reverse();
        if (!fresh.length) { roundTick(); return; }
        fresh.forEach(item => seenFeed.add(item.id));
        if (!bot()) {
            const ways = genteTicks();
            fresh.forEach(item => {
                if (!IS_SPECTATOR && Number(item.seat) === mySeat) return;   // a minha jogada eu ja vi
                if (ways === 'off' || !GENTE_SHOWN.includes(item.kind)) return;
                if (item.kind === 'attack' && pendingBlock()) return;   // o painel de bloqueio ja diz tudo
                if (item.combat && state.last && state.last.id === item.combat && inFight(state.last)) return;   // tem janela propria
                pushTick(genteEntry(item));
            });
            roundTick();
            return;
        }
        fresh.forEach(item => {
            // Combate resolvido tem a propria janela; comandos meus (pausar, forcar) eu ja vi acontecer
            const combatLine = !!item.combat || COMBAT_LINE.test(item.text || '');
            const last = state.last;
            const inMine = last && !IS_SPECTATOR && (Number(last.attacker_seat) === mySeat || Number(last.defender_seat) === mySeat);
            if (item.control || (combatLine && inMine && String(item.text).startsWith(`Combate: ${last.attacker_name} atacou ${last.defender_name}.`))) return;
            // jogada do bot dentro do meu combate (resposta ao ataque, truque): o resumo do combate ja traz
            // (se ficou algo para eu fazer a mao, o aviso continua aparecendo, ao lado do painel)
            if (inMine && OFF_TURN.test(item.text || '') && Number(item.turn) === Number(last.turn) && !(item.todo || []).length && !(item.unread || []).length && !item.problem) return;
            // magica que outro bot anulou: a linha da anulacao ja conta as duas coisas
            if (item.countered && fresh.some(one => counterOf(one) && counterOf(one).spell === item.card)) return;
            const todo = (item.todo || []).length > 0;
            if (todo && item.todo.every(text => isMuted(item, text))) return;   // "Nao avisar mais"
            // Nenhum aviso fica preso: o que pede algo de mim dura mais e, quando sai, continua em "A fazer"
            // (o mesmo gatilho de novo passa rapido: ja esta contado em "A fazer")
            const again = todo && canMute(item) && item.todo.every(text => plays.some(play => play.id !== String(item.id) && (play.todo || []).includes(text)));
            // o mesmo gatilho enquanto o primeiro ainda esta na tela ou na fila: um aviso so
            if (again && (tickNow && tickNow.node.isConnected ? [tickNow.item] : []).concat(tickQueue.map(one => one.item)).some(one => (one.todo || []).includes(item.todo[0]))) return;
            const long = hitsMe(item) || counterMine(item) || (todo && !again) || isProblem(item);
            pushTick({ item, long, kind: long ? 'heavy' : isLight(item) ? 'light' : (item.marks || []).length ? 'heavy' : 'plain' });
        });
        roundTick();
    }

    function ensureTicker() {
        if (!feedBox) {
            feedBox = document.createElement('div');
            feedBox.className = 'bt-ticker';
            feedBox.setAttribute('role', 'log');
            feedBox.setAttribute('aria-live', 'polite');
            feedBox.addEventListener('click', e => {
                const item = e.target.closest('.bt-tick');
                if (!item) return;
                if (e.target.closest('[data-bt="ok"]')) {
                    // "feito": a pendencia sai tambem do botao "A fazer"
                    if (item.querySelector('.bt-todo') && item.dataset.id) markDone(item.dataset.id);
                    dropTick(item);
                    setTimeout(pumpTicks, 260);
                } else if (item.classList.contains('is-round')) {
                    dropTick(item);
                    openRecap();
                } else if (!e.target.closest('details')) { dropTick(item); if (!playsBox) openPlays(); }
            });
            document.body.appendChild(feedBox);
        }
    }

    // A vez voltou para mim: o que os bots fizeram desde o meu ultimo turno. No computador abre um quadro sobre os
    // assentos deles (da para pedir que nao abra sozinho); no celular, um aviso que abre o quadro com um toque.
    function sinceItems() {
        const turn = Number(gameState.turn_number);
        const until = isMyTurn() ? turn : turn + 1;
        return plays.filter((item, index) => !(item.kind === 'attack' && plays.some((one, at) => at > index && one.kind === 'combat' && one.turn === item.turn && one.seat === item.seat)) && !item.control && item.turn > recapFrom && item.turn < until && item.seat !== null && (IS_SPECTATOR || item.seat !== mySeat) && item.kind !== 'resolve');
    }

    function lifeHtml() {
        const player = me();
        return player && lifeAtPass !== null && Number(player.life) !== lifeAtPass
            ? `Sua vida: <b>${lifeAtPass}</b> ${UI.icon('arrow-right')} <b class="${Number(player.life) < lifeAtPass ? 'is-down' : ''}">${Number(player.life)}</b>` : '';
    }

    function roundTick() {
        const state = src();
        if (!state || IS_SPECTATOR || !canAct()) return;
        const mine = isMyTurn();
        const turn = Number(gameState.turn_number);
        const player = me();
        if (wasMine === null) {
            // primeiro estado desta pagina: nada a resumir sozinho, mas o quadro abre a mao com o que a tela guardou
            wasMine = mine;
            if (mine) myTurnSeen = turn;
            else lastBot = { seat: Number(gameState.active_player_seat), turn };
            const round = gameState.players.filter(one => one.is_alive).length;
            recapFrom = Math.max(0, turn - (mine ? round : round - 1));
            return;
        }
        if (lastBot && lastBot.turn !== turn) {
            if (bot()) sumWait = lastBot;   // (na mesa de pessoas, quem volta a jogar tem o resumo da rodada)
            lastBot = null;
            pumpTicks();
        }
        if (!mine) lastBot = { seat: Number(gameState.active_player_seat), turn };
        if (wasMine && !mine) {
            if (player) lifeAtPass = Number(player.life);
            recapFrom = myTurnSeen;
            document.querySelectorAll('.bt-tick.is-round').forEach(dropTick);
            recapDue = false;
            closeRecap();
        }
        if (!wasMine && mine && turn !== myTurnSeen) {
            const since = sinceItems();
            if (since.length) {
                document.querySelectorAll('.bt-seatsum').forEach(dropTick);
                sumWait = null;
                // o que ainda estava na fila esta no quadro; o que pede algo de mim continua em "A fazer"
                if (bot() && !sheetMode() && recapAuto()) { clearTicks(); recapDue = true; }
                else {
                    clearTicks();
                    roundNote(since);
                }
            }
        }
        if (mine) myTurnSeen = turn;
        wasMine = mine;
    }

    function roundNote(since) {
        ensureTicker();
        const hits = since.filter(item => hitsMe(item) || counterMine(item));
        const shown = hits.concat(since.filter(item => !hits.includes(item) && !isLight(item) && item.kind !== 'left')).filter(item => item.image).slice(0, 5);
        const life = lifeHtml();
        const node = document.createElement('div');
        node.className = 'bt-tick is-round';
        node.innerHTML = `<span class="bt-tick-body"><span class="bt-tick-tx"><span class="bt-say"><b>Enquanto você esperava</b>: ${plural(since.length, 'jogada', 'jogadas')}${hits.length ? `, <b class="is-down">${hits.length} em você</b>` : ''}</span>
                ${shown.length ? `<span class="bt-round-pics">${shown.map(item => `<img class="bt-pic${hits.includes(item) ? ' is-mine' : ''}" src="${esc(item.image)}" alt="">`).join('')}</span>` : ''}
                ${life ? `<span class="bt-round">${life}</span>` : ''}
                <small>${UI.icon('cursor-click')}Toque para ver uma por uma.</small></span></span>`;
        feedBox.appendChild(node);
        setTimeout(() => dropTick(node), 9000);
        placeTicker(mySeat);
    }

    // ---- o quadro
    function recapAuto() {
        try { return localStorage.getItem('bt-recap') !== '0'; } catch (err) { return true; }
    }

    // espera o resumo do combate, uma pergunta ou outro painel sair da frente
    function dueRecap() {
        if (!recapDue) return;
        if (!isMyTurn() || !playing()) { recapDue = false; return; }
        if ((fight && !minimized) || playsBox || botsBox || document.querySelector('.cf-dialog') || asking().length) return;
        recapDue = false;
        openRecap();
    }

    // uma pergunta pode abrir ou fechar sem a mesa mudar de estado
    function keepClear() {
        dueRecap();
        if (feedBox && feedBox.children.length) placeTicker(null);
    }

    function recapHtml() {
        const items = sinceItems();
        const hits = items.filter(item => hitsMe(item) || counterMine(item));
        const bots = gameState.players.filter(player => items.some(item => item.seat === player.seat_position));
        const row = item => {
            const said = counterOf(item) ? null : sayPlay(item, false);
            const marks = marksHtml(item, 4);
            return `<li class="${hits.includes(item) ? 'is-mine' : ''}">${item.image && !(marks && COMBAT_LINE.test(item.text)) ? `<img class="bt-pic" src="${esc(bigOf(item.image))}" alt="" data-big="${esc(bigOf(item.image))}">` : `<span class="bt-pic is-blank">${UI.icon(playIcon(item))}</span>`}
                <span class="bt-recap-tx"><span class="bt-say">${sayHtml(item)}</span>${said ? said.rest.slice(0, 3).map(line => `<small class="bt-rest">${line}</small>`).join('') : ''}${marks ? `<span class="bt-marks">${marks}</span>` : ''}</span></li>`;
        };
        const life = lifeHtml();
        const auto = recapAuto();
        return `<div class="bt-head"><div class="bt-title"><h3>Desde o seu último turno</h3></div>
                <span class="bt-recap-note">${hits.length ? `<b class="is-down">${plural(hits.length, 'jogada mexeu', 'jogadas mexeram')} com você</b>` : 'Nada mexeu com você'}${life ? ' · ' + life : ''}</span>
                <button type="button" class="bt-x" data-recap="close" aria-label="Fechar">${UI.icon('x')}</button></div>
            <div class="bt-recap-cols">${bots.map(player => {
                const list = items.filter(item => item.seat === player.seat_position);
                const gone = list.filter(item => item.kind === 'left' && !hits.includes(item));   // so saiu do campo: uma linha
                const light = list.filter(isLight);
                const lands = [];
                light.filter(item => item.card).forEach(item => {
                    const found = item.text.match(/ sacrificou .+ e buscou (.+)$/);
                    if (found && lands.includes(item.card)) lands[lands.indexOf(item.card)] = `${item.card} (buscou ${found[1]})`;
                    else lands.push(found ? `${item.card} (buscou ${found[1]})` : item.card);
                });
                return `<section><h4>${avatarHtml(player, 'xs')}<b>${esc(player.nickname)}</b><small>${player.is_alive ? Number(player.life) + ' de vida' : 'eliminado'}</small></h4>
                    <ul>${list.filter(item => hits.includes(item)).concat(list.filter(item => !light.includes(item) && !gone.includes(item) && !hits.includes(item))).map(row).join('')}</ul>
                    ${lands.length ? `<p>${UI.icon('mountains')}<span>${lands.length === 1 ? 'Terreno' : 'Terrenos'}: ${lands.map(esc).join(', ')}</span></p>` : ''}${gone.length ? `<p>${UI.icon('arrow-right')}<span>${gone.length === 1 ? 'Saiu' : 'Saíram'} do campo: ${gone.map(item => esc(item.card)).join(', ')}</span></p>` : ''}</section>`;
            }).join('')}</div>
            <div class="bt-recap-foot"><button type="button" class="bt-link" data-recap="plays">${UI.icon('clock-counter-clockwise')}Rever turno a turno</button>
                ${sheetMode() || !bot() ? '' : `<button type="button" class="bt-link" data-recap="auto" aria-pressed="${auto}">${UI.icon(auto ? 'check-square' : 'square')}Abrir sozinho na minha vez</button>`}</div>`;
    }

    function openRecap() {
        if (!src() || !sinceItems().length) { if (!playsBox) openPlays(); return; }
        if (recapBox) { closeRecap(); return; }
        closeBots();
        closePlays();
        const root = document.createElement('div');
        root.className = 'bt-panel is-recap';
        root.id = 'btRecap';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'O que aconteceu desde o seu último turno');
        root.addEventListener('click', e => {
            const el = e.target.closest('[data-recap]');
            if (!el) return;
            if (el.dataset.recap === 'close') closeRecap();
            else if (el.dataset.recap === 'plays') { closeRecap(); openPlays(); }
            else {
                try { localStorage.setItem('bt-recap', recapAuto() ? '0' : '1'); } catch (err) { /* so nesta vez */ }
                paintRecap();
            }
        });
        const shade = document.createElement('div');
        shade.className = 'bt-shade';
        shade.addEventListener('click', closeRecap);
        recapBox = { root, shade };
        document.body.appendChild(shade);
        document.body.appendChild(root);
        paintRecap();
        paintDock();
    }

    function closeRecap() {
        if (!recapBox) return;
        recapBox.root.remove();
        recapBox.shade.remove();
        recapBox = null;
        paintDock();
    }

    // Computador: por cima dos assentos dos bots, sem encostar no meu campo nem na mao
    function paintRecap() {
        if (!recapBox) return;
        if (!src() || !playing()) { closeRecap(); return; }
        const root = recapBox.root;
        const html = recapHtml();
        if (root.dataset.sig !== html) { root.dataset.sig = html; root.innerHTML = html; }
        const sheet = sheetMode();
        root.classList.toggle('is-sheet', sheet);
        recapBox.shade.classList.toggle('is-sheet', sheet);
        root.style.cssText = '';
        const grid = document.getElementById('playersGrid');
        const seat = document.getElementById(`playerArea-${mySeat}`);
        if (sheet || !grid || !seat) return;
        const all = grid.getBoundingClientRect();
        const own = seat.getBoundingClientRect();
        const above = own.top - all.top;
        const box = above >= 230 ? { left: all.left, width: all.width, height: above }
            : own.left - all.left > 420 ? { left: all.left, width: own.left - all.left, height: all.height }
                : all.right - own.right > 420 ? { left: own.right, width: all.right - own.right, height: all.height }
                    : { left: all.left, width: all.width, height: 300 };
        const wide = Math.min(box.width - 16, root.querySelectorAll('.bt-recap-cols > section').length * 440 + 24);
        root.style.left = Math.round(box.left + 8) + 'px';
        root.style.top = Math.round(all.top + 6) + 'px';
        root.style.width = Math.max(400, Math.round(wide)) + 'px';
        root.style.maxHeight = Math.round(box.height - 12) + 'px';
        root.classList.toggle('is-tight', box.height < 480);
    }

    // ---------------------------------------------------------------- destaque na mesa: a carta que o bot jogou e o alvo
    // O aviso diz o nome; a mesa mostra ONDE: a carta que acabou de entrar pisca com contorno amarelo e
    // o alvo fica com contorno tracejado (vermelho quando e carta minha). Some sozinho em poucos segundos.
    const glow = new Map();   // id da carta em campo -> { cls, until }

    function glowPlay(item) {
        const ms = 4500;
        const combat = COMBAT_LINE.test(item.text || '');
        const seat = item.seat === null || item.seat === undefined ? null : Number(item.seat);
        let card = '';
        if (!combat && !item.countered && !counterOf(item)) {
            if (item.card_id) card = String(item.card_id);
            else if (item.card && seat !== null) {
                // (o servidor manda o nome: entre copias iguais, a que entrou por ultimo e ainda nao esta marcada)
                const same = fieldOf(seat).filter(one => one.name === item.card && !glow.has(String(one.id)));
                if (same.length) card = String(same[same.length - 1].id);
            }
            if (card) glow.set(card, { cls: ['bt-just'], until: Date.now() + ms });
        }
        (item.marks || []).forEach(mark => {
            if (!mark.id || String(mark.id) === card) return;
            // combate entre bots: as marcas sao os atacantes; nos outros casos, o alvo do efeito
            const mine = !IS_SPECTATOR && Number(mark.seat) === mySeat;
            glow.set(String(mark.id), { cls: combat ? ['bt-just'] : (mine ? ['bt-hit', 'bt-hit-mine'] : ['bt-hit']), until: Date.now() + ms + 1500 });
        });
        paintGlow();
        setTimeout(paintGlow, ms + 60);
        setTimeout(paintGlow, ms + 1560);
    }

    function paintGlow() {
        const now = Date.now();
        document.querySelectorAll('.card.bt-just, .card.bt-hit').forEach(el => el.classList.remove('bt-just', 'bt-hit', 'bt-hit-mine'));
        glow.forEach((info, id) => {
            if (info.until <= now) { glow.delete(id); return; }
            const el = fieldCardEl(id);
            if (el) info.cls.forEach(cls => el.classList.add(cls));
        });
    }

    // Os avisos aparecem no assento do bot que jogou (canto de baixo, sobre o fim da fileira de
    // terrenos), e nao por cima do cabecalho de ninguem. No celular ficam no alto, em largura inteira.
    // O assento e a altura livre nele, do cabecalho para baixo (os avisos nao podem subir alem disso)
    function seatRoom(seat) {
        const area = seat !== undefined && seat !== null ? document.getElementById(`playerArea-${seat}`) : null;
        if (!area || !area.getClientRects().length) return null;
        const rect = area.getBoundingClientRect();
        const head = area.querySelector('.player-header');
        const floor = head && head.getClientRects().length ? head.getBoundingClientRect().bottom : rect.top;
        return { rect, room: rect.bottom - 10 - floor - 6 };
    }

    function placeTicker(seat) {
        if (!feedBox) return;
        if (seat !== null && seat !== undefined) feedBox.dataset.seat = String(seat);
        let spot = !sheetMode() ? seatRoom(feedBox.dataset.seat) : null;
        // Assento sem altura para um aviso (bot eliminado, assento recolhido): vai para o meu campo
        if (!sheetMode() && (!spot || spot.room < 130) && !IS_SPECTATOR) spot = seatRoom(mySeat) || spot;
        const rect = spot ? spot.rect : null;
        feedBox.classList.toggle('is-seat', !!rect);
        if (!rect) {
            feedBox.style.right = feedBox.style.width = '';
            feedBox.style.removeProperty('--bt-th');
            feedBox.classList.remove('is-held');
            // Celular: logo acima da doca do bot (ou das zonas, se a doca nao estiver na tela)
            const floor = dock && !dock.hidden && dock.classList.contains('is-phone') ? dock : document.querySelector('.my-zones-row');
            let top = floor && floor.getClientRects().length ? floor.getBoundingClientRect().top : 0;
            // o aviso nunca tapa o que eu posso apertar agora: Respondo e Resolver
            document.querySelectorAll('.cf-respond-float, #mgBar.is-float, .pd-tray, .pd-tax').forEach(node => { const at = node.getClientRects().length ? node.getBoundingClientRect().top : 0; if (at > 320) top = Math.min(top, at); });
            feedBox.style.bottom = top ? Math.max(8, Math.round(window.innerHeight - top) + 8) + 'px' : '';
            return;
        }
        // tamanho pela altura livre do assento: a carta fica o maior que couber sem tapar o cabecalho
        feedBox.style.width = Math.min(620, Math.round(rect.width) - 20) + 'px';
        feedBox.style.setProperty('--bt-th', Math.max(104, Math.min(250, spot.room - 62)) + 'px');
        feedBox.classList.remove('is-held');
        // Nunca por cima de uma pergunta aberta (bloqueio, meu ataque, Auto-Pay, anexar, alvo): o aviso vai para o
        // lado ou para cima dela; sem lugar livre, espera a pergunta fechar
        feedBox.classList.remove('is-full');
        if (feedBox.offsetHeight > spot.room) feedBox.classList.add('is-full');   // muita coisa: aperta em vez de tapar o cabecalho
        const view = document.documentElement.clientWidth;
        const width = feedBox.offsetWidth;
        const height = Math.min(feedBox.offsetHeight || spot.room, spot.room);
        const walls = [...document.querySelectorAll(ASKING + ', .pd-tray, .pd-tax')].filter(node => node.getClientRects().length).map(node => node.getBoundingClientRect());
        const home = { x: Math.min(view - 8, rect.right - 10) - width, y: Math.min(window.innerHeight - 8, rect.bottom - 10) - height };
        const spots = [home].concat(...walls.map(wall => [{ x: home.x, y: wall.top - 10 - height }, { x: wall.left - 10 - width, y: home.y }, { x: wall.right + 10, y: home.y }]));
        const table = (document.getElementById('playersGrid') || document.body).getBoundingClientRect();
        const free = at => at.x >= Math.max(0, table.left) && at.x + width <= table.right + 4 && at.y >= Math.max(0, table.top - 4)
            && walls.every(wall => at.x + width <= wall.left || at.x >= wall.right || at.y + height <= wall.top || at.y >= wall.bottom);
        const at = spots.find(free);
        feedBox.classList.toggle('is-held', !at);
        feedBox.style.right = Math.round(view - (at || home).x - width) + 'px';
        feedBox.style.bottom = Math.round(window.innerHeight - (at || home).y - height) + 'px';
        // Medido, e nao presumido: se a pilha de avisos alcanca o cabecalho do assento, os mais antigos saem
        while (feedBox.children.length > 1 && feedBox.offsetHeight > spot.room) feedBox.firstElementChild.remove();
    }

    function dropTick(node) {
        if (!node || !node.parentNode) return;
        node.classList.add('is-leaving');
        setTimeout(() => node.remove(), 240);
    }

    // ---------------------------------------------------------------- inicio: a mao inicial
    function listed(names) {
        return names.length > 1 ? names.slice(0, -1).join(', ') + ' e ' + names[names.length - 1] : names[0] || '';
    }

    function paintStart() {
        const state = bot();
        const show = !!state && !state.started && canAct();
        if (!show) {
            if (startBox) startBox.remove();
            startBox = null;
            return;
        }
        if (!startBox) {
            startBox = document.createElement('div');
            startBox.className = 'bt-start';
            startBox.id = 'btStart';
            startBox.setAttribute('role', 'dialog');
            startBox.setAttribute('aria-label', 'Começar a partida contra a máquina');
            startBox.addEventListener('click', e => {
                const el = e.target.closest('button');
                if (!el || el.disabled) return;
                if (el.dataset.bt === 'start') startGame();
                else if (el.dataset.bt === 'start-now') startGame(true);
                else if (el.dataset.bt === 'mulligan') performMulligan();
            });
            document.body.appendChild(startBox);
        }
        const names = gameState.players.filter(player => isBotSeat(player.seat_position)).map(player => player.nickname);
        const first = findPlayerBySeat(gameState.active_player_seat);
        // SALA: com mais gente, cada um fica com a sua mao e os bots esperam todos
        const crowd = people().filter(player => player.is_alive), kept = (state.ready || []).map(Number);
        const mineKept = kept.includes(mySeat), late = crowd.filter(player => !kept.includes(player.seat_position)).map(player => player.nickname);
        if (mineKept && !startBox.dataset.kept) { startBox.dataset.kept = '1'; if (waiting === 'start') waiting = ''; }
        const rivals = gameState.players.filter(player => player.seat_position !== mySeat).map(player => player.nickname);
        const busy = waiting === 'start' && Date.now() - waitingAt < 4000, dummy = Object.values(state.seats || {}).every(info => info.dummy);
        const html = `
            <div class="bt-start-ico">${UI.icon('robot')}</div>
            <div class="bt-start-tx">
                <b>${mineKept ? 'Você ficou com a mão' : 'Você contra ' + esc(listed(crowd.length > 1 ? rivals : names) || 'o bot')}</b>
                <span>${mineKept ? `Esperando ${esc(listed(late))} decidir a mão. Os bots começam quando todos ficarem com a sua.` : `${dummy ? 'O boneco não joga nada, só recebe os ataques.' : 'Os bots já decidiram a mão deles.'} Veja a sua mão: se não servir, faça mulligan. ${first ? (first.seat_position === mySeat ? 'Você começa.' : esc(first.nickname) + ' começa.') : ''}`}</span>
            </div>
            <div class="bt-start-acts">
                ${mineKept ? `<button type="button" class="bt-btn" data-bt="start-now" ${busy ? 'disabled' : ''} title="Os bots começam agora, mesmo com alguém ainda decidindo">${UI.icon('play')}<span>Começar sem esperar</span></button>`
                    : `<button type="button" class="bt-btn" data-bt="mulligan">${UI.icon('shuffle')}<span>Mulligan</span></button>
                <button type="button" class="bt-btn is-main" data-bt="start" ${busy ? 'disabled' : ''}>${UI.icon(crowd.length > 1 ? 'check' : 'play')}<span>${crowd.length > 1 ? 'Ficar com a mão' : 'Ficar com a mão e começar'}</span></button>`}
            </div>`;
        if (startBox.dataset.sig !== html) {
            startBox.dataset.sig = html;
            startBox.innerHTML = html;
        }
    }

    // ---------------------------------------------------------------- casca dos paineis de combate
    function openFight(kind, data) {
        const from = fight && fight.corner ? fight.corner : null;
        closeFight(true);
        closeBots();
        closeRecap();
        hideContextMenu();
        const root = document.createElement('div');
        root.className = 'bt-panel is-fight is-' + kind;
        root.id = 'btFight';
        root.setAttribute('role', 'dialog');
        const shade = document.createElement('div');
        shade.className = 'bt-shade';
        shade.addEventListener('click', () => {
            if (fight && fight.kind !== 'result') minimize();
            else closeFight();
        });
        root.addEventListener('click', onFightClick);
        root.addEventListener('change', onFightChange);
        fight = Object.assign({ kind, root, shade, pt: {}, error: '', busy: false }, data);
        // O resumo do combate abre onde estava o painel de bloqueio ou de ataque que o gerou
        if (kind === 'result' && from) fight.corner = from;
        minimized = false;
        document.body.appendChild(shade);
        document.body.appendChild(root);
        paintFight();
        paintDock();
        markField();
    }

    function closeFight(quiet) {
        if (!fight) return;
        const wasResult = fight.kind === 'result';
        fight.root.remove();
        fight.shade.remove();
        fight = null;
        minimized = false;
        if (typeof hideCardHoverPreview === 'function') hideCardHoverPreview();
        if (!quiet) {
            paintDock();
            markField();
            if (wasResult) { openBlock(false); if (!fight) dueDeal(); }   // o ataque que chegou enquanto eu lia o resumo
        }
    }

    // Recolher o painel para olhar a mesa: o ataque do bot continua esperando, o meu fica montado.
    // Ao voltar, o painel reaparece no mesmo canto, com o que ja estava escolhido.
    function minimize() {
        if (!fight) return;
        minimized = true;
        if (fight.kind === 'block') dismissed = fight.combat.id;
        fight.root.hidden = true;
        fight.shade.hidden = true;
        paintDock();
    }

    // As minhas criaturas que morreram neste combate e continuam no campo (a mesa espera eu mandar)
    function deadHere() {
        if (!fight || fight.kind !== 'result' || IS_SPECTATOR) return [];
        return (fight.last.dead_human || []).filter(item => Number(item.seat) === mySeat && cardById(item.id) && !fight.moved.has(item.id));
    }

    // D4: o resumo do combate nao atrapalha o jogo. Quando a vez volta para mim (ou quando eu jogo com ele aberto)
    // ele se recolhe num botao da doca, que diz quantas criaturas ainda faltam mover.
    function tuckResult() {
        if (fight && fight.kind === 'result' && !minimized) minimize();
    }

    function restore() {
        if (!fight) return;
        minimized = false;
        fight.root.hidden = false;
        fight.shade.hidden = false;
        paintFight();
        paintDock();
    }

    // ---- a previa do servidor (bot_preview): a conta da tela responde na hora, a dele e a que vale
    function previewBody() {
        if (!fight) return null;
        const pt = {};
        Object.keys(fight.pt).forEach(id => { pt[id] = fight.pt[id]; });
        if (fight.kind === 'block') {
            const blocks = {};
            Object.keys(fight.blocks).forEach(id => { if (fight.blocks[id].length) blocks[id] = fight.blocks[id].slice(); });
            return { combat_id: fight.combat.id, blocks, pt, force: true };
        }
        if (fight.kind === 'attack' && fight.chosen.size && isBotSeat(fight.target)) return { target_seat: fight.target, attackers: [...fight.chosen].sort(), pt, at: aimsNow(), force: anyIdle() };
        return null;
    }

    function askPreview() {
        if (!fight || fight.kind === 'result' || fight.busy) return;
        const body = previewBody();
        const sig = body ? JSON.stringify(body) : '';
        fight.sig = sig;
        if (sig === fight.askedSig) return;
        fight.askedSig = sig;
        clearTimeout(fight.askTimer);
        if (!body) return;
        fight.askTimer = setTimeout(() => {
            if (!fight || fight.sig !== sig || fight.busy) return;
            if (!sendAction('bot_preview', body)) return;
            fight.sent = (fight.sent || 0) + 1;
            fight.sentSig = sig;
        }, 80);
    }

    function onPreview(result) {
        if (!fight || fight.kind === 'result') return;
        fight.got = (fight.got || 0) + 1;
        if (fight.got !== fight.sent) return;   // ja ha um pedido mais novo a caminho
        if (!result.success || !result.preview) return;
        fight.preview = { sig: fight.sentSig, data: result.preview };
        paintFight();
    }

    // O resultado da previa do servidor no formato da conta da tela (null se ainda nao chegou a desta montagem)
    function serverOutcome() {
        const saved = fight.preview;
        if (!saved || saved.sig !== fight.sig || !saved.data || !(saved.data.rows || []).length) return null;
        const data = saved.data;
        const out = { playerDamage: Number(data.player_damage) || 0, commanderDamage: Number(data.commander_damage) || 0, unblocked: {}, aimed: {}, poison: Number(data.poison) || 0, struck: data.struck || [], dead: new Set(), lethal: !!data.lethal, exact: true,
            // por que e letal: 'life' (a vida chega a zero) ou 'commander' (um comandante chega a 21, com a vida ainda positiva)
            lethalBy: String(data.lethal_by || ''), lethalCommander: data.lethal_commander || null, warnings: {}, notices: data.notices || [] };
        data.rows.forEach(row => {
            if (row.warning) out.warnings[row.id] = String(row.warning);
            if (row.to_player) out.unblocked[row.id] = Number(row.to_player);
            if (row.to_aim) out.aimed[row.id] = Number(row.to_aim);
            if (row.died) out.dead.add(row.id);
            (row.blockers_died || []).forEach(id => out.dead.add(id));
        });
        (data.dead || []).forEach(item => out.dead.add(item.id));
        return out;
    }

    function paintFight() {
        if (!fight) return;
        askPreview();
        const root = fight.root;
        const html = fight.kind === 'block' ? blockHtml() : fight.kind === 'attack' ? attackHtml() : fight.kind === 'deal' ? DU.dealHtml(fight) : resultHtml();
        if (root.dataset.sig !== html) {
            const body = root.querySelector('.bt-body');
            const scroll = body ? body.scrollTop : 0;
            root.dataset.sig = html;
            root.innerHTML = html;
            const again = root.querySelector('.bt-body');
            if (again) again.scrollTop = scroll;
        }
        const sheet = sheetMode();
        root.classList.toggle('is-sheet', sheet);
        fight.shade.classList.toggle('is-sheet', sheet);
        placeFight(sheet);
        if (feedBox && feedBox.children.length) placeTicker(null);
        root.setAttribute('aria-label', fight.kind === 'block' ? 'Bloqueio' : fight.kind === 'attack' ? 'Declarar ataque' : fight.kind === 'deal' ? 'Conferir o combate' : 'Resultado do combate');
    }

    // ---- o canto do painel de combate (computador)
    // O painel cobre um pedaco da mesa; o canto e o que cobre menos do que o jogador precisa ver agora.
    // Numa mesa de 2 os assentos tem a largura toda e as cartas ficam a esquerda: sobra o lado direito,
    // em cima (sobre o campo vazio do bot) ou embaixo (sobre as minhas zonas e a ponta da mao). Pesa
    // mais cobrir os atacantes, depois as cartas dos dois lados do combate, a mao, as zonas e as faixas.
    // Quem mudar o painel de canto pelos botoes do cabecalho fica com esse canto ate o fim da partida
    // (vale para recolher e voltar, para o proximo painel e para recarregar a pagina).
    function cornerKey() {
        return 'bt-corner-' + gameId;
    }

    function savedCorner() {
        try {
            const raw = sessionStorage.getItem(cornerKey());
            if (raw === null) return null;
            const parts = raw.split('|');
            return [parts[0] === 'is-left' ? 'is-left' : '', parts[1] === 'is-top' ? 'is-top' : ''];
        } catch (err) { return null; }
    }

    function fightCover(corner) {
        const root = fight.root;
        const last = fight.last || {};
        const other = fight.kind === 'block' ? Number(fight.combat.attacker_seat)
            : fight.kind === 'attack' ? Number(fight.target)
                : (Number(last.attacker_seat) === mySeat ? Number(last.defender_seat) : Number(last.attacker_seat));
        const key = new Set(fight.kind === 'block' ? fight.combat.attackers.map(item => item.id)
            : fight.kind === 'attack' ? Object.keys(fight.units || {}) : []);
        const items = [];
        const add = (el, weight) => {
            if (el && el.getClientRects().length) items.push({ rect: el.getBoundingClientRect(), weight });
        };
        gameState.players.forEach(player => {
            const seat = player.seat_position;
            const area = document.getElementById(`playerArea-${seat}`);
            if (!area || !area.getClientRects().length) return;
            const party = seat === mySeat || seat === other;
            area.querySelectorAll('.player-battlefield .card').forEach(card => add(card, key.has(card.dataset.id) ? 12 : party ? 5 : 2));
            // da faixa do jogador o que nao pode sumir e o nome e a vida; os contadores da ponta pesam pouco
            add(area.querySelector('.player-header'), 0.3);
            area.querySelectorAll('.player-header .player-info, .player-header .life, .player-header .life-down, .player-header .life-up').forEach(el => add(el, party ? 8 : 3));
        });
        document.querySelectorAll('#myHand .card').forEach(card => add(card, 3));
        add(document.querySelector('.my-zones-row'), 1.5);
        const width = root.offsetWidth || 456;
        const height = Math.max(root.offsetHeight || 0, 320);
        const left = corner[0] === 'is-left' ? 12 : window.innerWidth - 12 - width;
        const top = corner[1] === 'is-top' ? 112 : window.innerHeight - 12 - height;
        // as cartas entram no campo pela esquerda: um painel desse lado tapa as proximas que chegarem
        const growth = corner[0] === 'is-left' ? 40000 : 0;
        return growth + items.reduce((sum, item) => sum + item.weight
            * Math.max(0, Math.min(left + width, item.rect.right) - Math.max(left, item.rect.left))
            * Math.max(0, Math.min(top + height, item.rect.bottom) - Math.max(top, item.rect.top)), 0);
    }

    function bestCorner() {
        let best = null;
        // (na ordem de preferencia quando empata: embaixo a direita, em cima a direita, e os da esquerda)
        [['', ''], ['', 'is-top'], ['is-left', ''], ['is-left', 'is-top']].forEach(corner => {
            const cover = fightCover(corner);
            if (!best || cover < best.cover - 1500) best = { corner, cover };
        });
        return best.corner;
    }

    function placeFight(sheet) {
        const root = fight.root;
        if (sheet) {
            root.classList.remove('is-left', 'is-top');
            return;
        }
        if (fight.corner === undefined) {
            const saved = savedCorner();
            fight.corner = saved || bestCorner();
            fight.cornerBy = saved ? 'saved' : 'auto';
        }
        root.classList.toggle('is-left', fight.corner[0] === 'is-left');
        root.classList.toggle('is-top', fight.corner[1] === 'is-top');
    }

    // Botoes do cabecalho: passar o painel para o outro lado, ou para cima/baixo
    function moveCorner(axis) {
        if (!fight || sheetMode()) return;
        const corner = (fight.corner || ['', '']).slice();
        if (axis === 'side') corner[0] = corner[0] ? '' : 'is-left';
        else corner[1] = corner[1] ? '' : 'is-top';
        fight.corner = corner;
        fight.cornerBy = 'hand';
        try { sessionStorage.setItem(cornerKey(), corner.join('|')); } catch (err) {}
        placeFight(false);
        if (feedBox && feedBox.children.length) placeTicker(null);
    }

    function cornerTools() {
        return `<span class="bt-tools">
                <button type="button" class="bt-x is-tool" data-act="side" aria-label="Passar o painel para o outro lado da tela" title="Passar o painel para o outro lado da tela (a mesa lembra o canto)">${UI.icon('arrows-left-right')}</button>
                <button type="button" class="bt-x is-tool" data-act="rise" aria-label="Passar o painel para cima ou para baixo" title="Passar o painel para cima ou para baixo (a mesa lembra o canto)">${UI.icon('arrows-down-up')}</button>
            </span>`;
    }

    // Selo nas cartas do campo enquanto o painel esta aberto: quem bloqueia e quem vai atacar
    function markField() {
        document.querySelectorAll('.card.bt-blocker, .card.bt-chosen').forEach(el => el.classList.remove('bt-blocker', 'bt-chosen'));
        if (!fight) return;
        if (fight.kind === 'block') {
            Object.values(fight.blocks).forEach(ids => ids.forEach(id => {
                const el = fieldCardEl(id);
                if (el) el.classList.add('bt-blocker');
            }));
        } else if (fight.kind === 'attack') {
            fight.chosen.forEach(id => {
                const el = fieldCardEl(id);
                if (el) el.classList.add('bt-chosen');
            });
        }
    }

    function ptEditor(unit, base) {
        return `<div class="bt-edit" data-id="${esc(unit.id)}">
            <span>Poder</span>${stepper('p', unit.power, unit.power > 0)}
            <span>Resistência</span>${stepper('t', unit.toughness, unit.toughness > -99)}
            ${base && base.ptNote && !unit.adjusted ? `<button type="button" class="bt-mini is-wide" data-act="pt-keep" data-id="${esc(unit.id)}" title="O número mostrado é palpite: se ele está certo, confirme e a conta passa a valer para esta criatura">${UI.icon('check')}Vale ${Number(unit.power)}/${Number(unit.toughness)}</button>` : ''}
            ${unit.adjusted ? `<button type="button" class="bt-mini is-wide" data-act="pt-reset" data-id="${esc(unit.id)}" title="Voltar para ${Number(base.power)}/${Number(base.toughness)}">${UI.icon('arrow-counter-clockwise')}</button>` : ''}
        </div>`;
    }

    function stepper(which, value, canDown) {
        return `<span class="bt-step">
            <button type="button" class="bt-mini" data-act="pt" data-which="${which}" data-step="-1" ${canDown ? '' : 'disabled'} aria-label="menos 1">${UI.icon('minus')}</button>
            <b>${Number(value)}</b>
            <button type="button" class="bt-mini" data-act="pt" data-which="${which}" data-step="1" aria-label="mais 1">${UI.icon('plus')}</button>
        </span>`;
    }

    function changePt(id, which, step) {
        const base = fight.units[id];
        if (!base) return;
        const now = fight.pt[id] || [base.power, base.toughness];
        const next = [which === 'p' ? Math.max(0, Math.min(99, now[0] + step)) : now[0], which === 't' ? Math.max(-9, Math.min(99, now[1] + step)) : now[1]];
        // (criatura com P/R de palpite: por o numero no lapis, mesmo igual, e o que tira a marca)
        if (next[0] === base.power && next[1] === base.toughness && !base.ptNote) delete fight.pt[id];
        else fight.pt[id] = next;
    }

    function unitRow(unit, base, opts) {
        const options = opts || {};
        const editing = fight.editing === unit.id;
        return `<div class="bt-unit">
            ${picHtml(unit)}
            <div class="bt-unit-tx">
                <b>${unit.commander ? UI.icon('crown') : ''}${esc(unit.name)}</b>
                <span class="bt-kws">${kwHtml(unit)}${options.note || ''}</span>
                ${ptNoteHtml(unit)}
            </div>
            <button type="button" class="bt-ptbtn${editing ? ' is-on' : ''}${unit.ptNote ? ' is-guess' : ''}" data-act="edit" data-id="${esc(unit.id)}" title="${unit.ptNote ? esc('O número é palpite (' + unit.ptNote.split(':')[0] + '). Clique e ponha o valor certo.') : 'Poder/resistência. Clique para ajustar à mão (efeitos que a mesa não conhece).'}">${ptHtml(unit)}${UI.icon('pencil-simple')}</button>
            ${options.side || ''}
        </div>${editing ? ptEditor(unit, base) : ''}`;
    }

    // ---------------------------------------------------------------- o bot ataca: escolher bloqueadores
    function openBlock(byHand) {
        const combat = pendingBlock();
        if (!combat) return;
        if (fight && fight.kind === 'block' && fight.combat.id === combat.id) {
            if (minimized) restore();
            return;
        }
        if (!byHand && dismissed === combat.id) return;
        const units = {};
        combat.attackers.forEach(item => {
            const unit = unitOf(item.id, item);
            if (unit) units[unit.id] = unit;
        });
        creaturesOf(mySeat).forEach(unit => { units[unit.id] = unit; });
        // GENTE: o atacante mudou o ataque com o painel aberto: o que eu ja tinha escolhido continua
        const kept = fight && fight.kind === 'block' && isDuel(combat) ? fight : isDuel(combat) && combat.draft ? combat.draft : {};
        const blocks = {};
        combat.attackers.forEach(item => { blocks[item.id] = ((kept.blocks || {})[item.id] || []).slice(); });
        openFight('block', { combat, units, blocks, pt: Object.assign({}, kept.pt),  picking: null, editing: firstGuess(combat.attackers.map(item => units[item.id])) });
    }

    // ---------------------------------------------------------------- DUELO: os dois conferem a conta (o desenho e de duelo.js)
    function openDeal(key, byHand) {
        const combat = duels().find(one => one.key === key && one.deal);
        if (!combat) return;
        if (fight && fight.kind === 'deal' && fight.key === key) {
            if (byHand && minimized) restore();
            return;
        }
        openFight('deal', { combat, key, units: {}, editing: null });
    }

    // Abre sozinho so quando falta a minha palavra
    function dueDeal() {
        const due = pendingDeal();
        if (due && !(due.deal.ok || []).includes(mySeat)) openDeal(due.key, false);
    }

    function blockView() {
        const pt = fight.pt;
        const attackers = fight.combat.attackers.map(item => fight.units[item.id]).filter(Boolean).map(unit => adjusted(unit, pt));
        const mine = creaturesOf(mySeat).map(unit => {
            fight.units[unit.id] = unit;
            return adjusted(unit, pt);
        });
        const byId = {};
        mine.forEach(unit => { byId[unit.id] = unit; });
        const assign = {};
        attackers.forEach(attacker => {
            // Bloqueador que saiu do campo (ou virou) enquanto o painel estava aberto sai do bloqueio
            fight.blocks[attacker.id] = (fight.blocks[attacker.id] || []).filter(id => byId[id]);
            assign[attacker.id] = fight.blocks[attacker.id].map(id => byId[id]);
        });
        const used = new Set();
        Object.values(fight.blocks).forEach(ids => ids.forEach(id => used.add(id)));
        return { attackers, mine, byId, assign, used, outcome: serverOutcome() || resolve(attackers, assign) };
    }

    // "21 de dano de comandante de X: você perde" (ou "... perde", quando quem leva e o bot)
    function commanderLossText(cmd, who) {
        return `${Number(cmd.total) || 21} de dano de comandante de ${esc(cmd.name || 'um comandante')}: ${who}.`;
    }

    // O que acontece se ESTA criatura entrar no bloqueio deste atacante (para ajudar a escolher)
    function blockHint(view, attacker, blocker) {
        const group = view.assign[attacker.id].concat([blocker]);
        const assign = Object.assign({}, view.assign, { [attacker.id]: group });
        const out = resolve(view.attackers, assign);
        const kills = out.dead.has(attacker.id);
        const dies = out.dead.has(blocker.id);
        const hint = kills && !dies ? ['mata e sobrevive', 'good']
            : kills && dies ? ['troca: as duas morrem', 'even']
                : !kills && dies ? ['morre sem matar', 'bad'] : ['segura o dano', 'even'];
        // BOT-8: contra ameacar uma criatura so nao bloqueia. A conta acima vale com outra junto (a pior
        // hipotese para esta: o atacante da todo o dano nela), e a opcao diz isso antes de qualquer promessa.
        if (attacker.kw.has('menace') && group.length < 2) return [`sozinha não vale (ameaçar pede duas); com outra junto: ${hint[0]}`, 'warn'];
        return hint;
    }

    function blockHtml() {
        const view = blockView();
        const combat = fight.combat;
        const attackerPlayer = findPlayerBySeat(Number(combat.attacker_seat));
        const out = view.outcome;
        const life = lifeOf(mySeat);
        const after = life - out.playerDamage;
        const rows = view.attackers.map(attacker => {
            const group = view.assign[attacker.id];
            const problem = group.length ? (blockProblem(attacker, group) || out.warnings && out.warnings[attacker.id] || '') : '';
            const dead = out.dead.has(attacker.id);
            const through = out.unblocked[attacker.id] || 0;
            let verdict;
            const hits = out.aimed[attacker.id] || 0;
            if (!group.length && attacker.aim) verdict = `<span class="bt-verdict is-bad">${UI.icon('target')}passa: <b>${hits}</b> em ${esc(DU.shortName(attacker.aim.name))}</span>`;
            else if (!group.length) verdict = `<span class="bt-verdict is-bad">${UI.icon('sword')}passa: você leva <b>${through}</b></span>`;
            else {
                const lost = group.filter(blocker => out.dead.has(blocker.id)).map(blocker => blocker.name);
                // bloqueio que a regra nao aceita (uma so contra ameacar, sem voar contra voar): a conta so vale se eu confirmar assim mesmo
                verdict = (problem ? `<span class="bt-verdict is-void">${UI.icon('warning')}não vale pela regra; se confirmar assim mesmo:</span>` : '')
                    + `<span class="bt-verdict ${dead ? 'is-good' : ''}">${UI.icon(dead ? 'skull' : 'shield')}${dead ? 'atacante morre' : 'atacante sobrevive'}</span>`
                    + (lost.length ? `<span class="bt-verdict is-bad">${UI.icon('skull')}você perde ${esc(lost.join(', '))}</span>` : `<span class="bt-verdict is-good">${UI.icon('shield-check')}seus bloqueadores sobrevivem</span>`)
                    + (through || hits ? `<span class="bt-verdict is-bad">${UI.icon('sword')}atropela: passam <b>${through || hits}</b>${hits ? ' em ' + esc(DU.shortName(attacker.aim.name)) : ''}</span>` : '');
            }
            const chips = group.map(blocker => `<span class="bt-chip">${picHtml(blocker, 'is-mini')}<span>${esc(blocker.name)} ${ptHtml(blocker)}</span>${blocker.ptNote || blocker.adjusted ? `<button type="button" class="bt-chip-x is-edit${fight.editing === blocker.id ? ' is-on' : ''}" data-act="edit" data-id="${esc(blocker.id)}" aria-label="Ajustar poder/resistência de ${esc(blocker.name)}" title="Ajustar poder/resistência à mão">${UI.icon('pencil-simple')}</button>` : ''}<button type="button" class="bt-chip-x" data-act="unblock" data-atk="${esc(attacker.id)}" data-id="${esc(blocker.id)}" aria-label="Tirar ${esc(blocker.name)} do bloqueio">${UI.icon('x')}</button></span>`).join('');
            const picking = fight.picking === attacker.id;
            const free = view.mine.filter(unit => !view.used.has(unit.id));
            let chooser = '';
            if (picking) {
                chooser = `<div class="bt-choose">` + (free.length ? free.map(blocker => {
                    const why = blockProblem(attacker, [blocker]).replace(/^.* tem ameaçar.*$/, '');
                    const hint = why ? [why, 'off'] : blockHint(view, attacker, blocker);
                    return `<button type="button" class="bt-opt${why ? ' is-off' : ''}" data-act="block" data-atk="${esc(attacker.id)}" data-id="${esc(blocker.id)}">
                        ${picHtml(blocker)}
                        <span class="bt-opt-tx"><b>${esc(blocker.name)}</b><span class="bt-kws">${kwHtml(blocker)}</span><small class="is-${hint[1]}">${esc(hint[0])}</small>${ptNoteHtml(blocker)}</span>
                        ${ptHtml(blocker)}</button>`;
                }).join('') : `<p class="bt-empty">Você não tem outra criatura no campo para bloquear.</p>`) + `</div>`;
            }
            // Sem criatura minha nao ha o que escolher: a linha fica so com o atacante e o dano que passa.
            // Atacante sem bloqueio: o "passa: voce leva N" vai na propria linha (com muitos atacantes o painel fica na metade)
            const side = view.mine.length ? `<button type="button" class="bt-add${picking ? ' is-on' : ''}" data-act="pick" data-atk="${esc(attacker.id)}" ${free.length || picking ? '' : 'disabled'}>${UI.icon(picking ? 'caret-up' : 'shield')}<span>${group.length ? 'Mais um' : 'Bloquear'}</span></button>` : '';
            const note = group.length ? '' : verdict;
            if (!group.length) verdict = '';
            return `<li class="bt-atk${group.length ? ' is-blocked' : ''}">
                ${unitRow(attacker, fight.units[attacker.id], { side, note })}
                ${chips ? `<div class="bt-chips">${chips}</div>` : ''}
                ${group.filter(blocker => fight.editing === blocker.id).map(blocker => ptEditor(blocker, fight.units[blocker.id])).join('')}
                ${group.filter(blocker => blocker.ptNote).map(blocker => `<p class="bt-fine is-guess">${UI.icon('warning')}<span><b>${esc(blocker.name)}</b>: ${esc(blocker.ptNote)}. Enquanto o número for palpite, a conta não a dá por morta por dano.</span></p>`).join('')}
                ${problem ? `<p class="bt-warn">${UI.icon('warning')}<span>${esc(problem.replace(/\.$/, ''))}. Do jeito que está, esse bloqueio não vale: escolha mais uma criatura ou tire esta. Se um efeito seu permite, confirme assim mesmo.</span></p>` : ''}
                ${verdict ? `<div class="bt-verdicts">${verdict}</div>` : ''}
                ${chooser}
            </li>`;
        }).join('');
        const lost = [...out.dead].map(id => view.byId[id]).filter(Boolean).map(unit => unit.name);
        const killed = view.attackers.filter(unit => out.dead.has(unit.id)).map(unit => unit.name);
        const total = Object.values(fight.blocks).reduce((sum, ids) => sum + ids.length, 0);
        const lethal = out.lethal !== undefined ? out.lethal : after <= 0;
        const byCommander = lethal && out.lethalBy === 'commander' && out.lethalCommander ? out.lethalCommander : null;
        const anyProblem = view.attackers.some(attacker => view.assign[attacker.id].length && blockProblem(attacker, view.assign[attacker.id]));
        const inexact = Object.values(fight.units).some(unit => !unit.exact);
        return `
            <div class="bt-head">
                ${attackerPlayer ? avatarHtml(attackerPlayer, 'md') : ''}
                <div class="bt-title"><div class="bt-kicker">${isDuel(combat) ? 'Você foi atacado' : 'Ataque do bot'}</div><h3>${esc(combat.attacker_name || 'O outro jogador')} ataca você com ${plural(view.attackers.length, 'criatura', 'criaturas')}</h3></div>
                ${cornerTools()}
                <button type="button" class="bt-x" data-act="min" aria-label="Recolher para olhar a mesa" title="Recolher para olhar a mesa (o ataque continua esperando)">${UI.icon('minus')}</button>
            </div>
            <div class="bt-body">
                ${isDuel(combat) ? `<p class="bt-fine">${UI.icon('info')}<span>${DU.attackerWaits(combat) ? `Escolha quem bloqueia. Depois ${esc(combat.attacker_name)} confere a mesma conta, e só então a vida muda.` : 'Escolha quem bloqueia. Ao confirmar, a conta já vale.'}</span></p>` : ''}
                <ul class="bt-atks">${rows}</ul>
                ${view.mine.length ? '' : `<p class="bt-note">${UI.icon('info')}<span>Você não tem criatura no campo: não há como bloquear.</span></p>`}
                ${idleHtml(mySeat)}
                <p class="bt-fine">${UI.icon('info')}<span>A conta usa poder, resistência e as palavras-chave mostradas. Efeito que a mesa não conhece (truque, hino, proteção)? Ajuste o número no lápis antes de confirmar.${inexact ? ' Os números das suas criaturas vêm do texto da carta e dos marcadores +1/+1.' : ''}</span></p>
                ${isDuel(combat) ? DU.wayHtml() : ''}
            </div>
            <div class="bt-foot">
                <div class="bt-sum${lethal ? ' is-lethal' : ''}">
                    <span class="bt-sum-life"><small>Sua vida</small><b>${life}</b>${UI.icon('arrow-right')}<b class="${out.playerDamage ? 'is-down' : ''}">${after}</b></span>
                    <span class="bt-sum-tx">${out.playerDamage ? `Você leva <b>${out.playerDamage}</b> de dano${out.commanderDamage ? ` (${out.commanderDamage} de comandante)` : ''}.` : out.poison || Object.keys(out.aimed).length ? '' : 'Nenhum dano passa.'}${DU.extraText(out, true)}
                        ${killed.length ? ` ${isDuel(combat) ? 'Do outro lado morre' : 'Morre do bot'}: ${esc(killed.join(', '))}.` : ''}${lost.length ? ` Você perde: ${esc(lost.join(', '))}.` : ''}${byCommander ? ` <b>${commanderLossText(byCommander, 'você perde')}</b>` : lethal ? ' <b>Isso mata você.</b>' : ''}</span>
                </div>
                ${fight.error ? `<p class="bt-warn is-error">${UI.icon('warning-circle')}<span>${esc(fight.error)}</span></p>` : ''}
                <div class="bt-acts">
                    ${!isDuel(combat) ? '' : `<button type="button" class="bt-btn" data-act="by-hand" ${fight.busy ? 'disabled' : ''} title="Largar a conta: ninguém perde nada e vocês ajustam a vida e as cartas na mesa">${UI.icon('hand-palm')}<span>Resolver à mão</span></button>`}
                    ${total ? `<button type="button" class="bt-btn" data-act="clear" ${fight.busy ? 'disabled' : ''}>${UI.icon('eraser')}<span>Limpar</span></button>` : ''}
                    <button type="button" class="bt-btn is-main" data-act="send-block" ${fight.busy ? 'disabled' : ''}>${UI.icon(total ? 'shield-check' : 'sword')}<span>${fight.busy ? 'Resolvendo' : total ? (anyProblem ? 'Confirmar assim mesmo' : `Confirmar ${plural(total, 'bloqueio', 'bloqueios')}`) : `Não bloquear${out.playerDamage && !(isDuel(combat) && DU.attackerWaits(combat)) ? ' e levar ' + out.playerDamage : ''}`}</span><kbd>Enter</kbd></button>
                </div>
            </div>`;
    }

    function sendBlock() {
        if (!fight || fight.kind !== 'block' || fight.busy) return;
        const view = blockView();
        const blocks = {};
        let force = false;
        view.attackers.forEach(attacker => {
            const ids = fight.blocks[attacker.id];
            if (!ids.length) return;
            blocks[attacker.id] = ids.slice();
            if (blockProblem(attacker, view.assign[attacker.id])) force = true;
        });
        const send = () => {
            const pt = {};
            Object.keys(fight.pt).forEach(id => { pt[id] = fight.pt[id]; });
            if (!sendAction(isDuel(fight.combat) ? 'duel_block' : 'bot_block', { combat_id: fight.combat.id, blocks, pt, force: force || fight.forced === true })) return;
            fight.busy = true;
            fight.busyAt = Date.now();
            fight.error = '';
            paintFight();
        };
        const how = Object.keys(blocks).length ? 'Com esses bloqueios' : 'Sem bloquear,';
        const lethal = view.outcome.lethal !== undefined ? view.outcome.lethal : lifeOf(mySeat) - view.outcome.playerDamage <= 0;
        const cmd = lethal && view.outcome.lethalBy === 'commander' ? view.outcome.lethalCommander : null;
        if (cmd) {
            // BOT-7: a vida fica positiva; quem mata e o dano de comandante, e a pergunta diz isso
            askConfirm('Você perde por dano de comandante', `${how} ${cmd.name || 'o comandante'} chega a ${Number(cmd.total) || 21} de dano de comandante em você: com 21 de um mesmo comandante você perde a partida, mesmo com ${lifeOf(mySeat) - view.outcome.playerDamage} de vida.`, 'Confirmar mesmo assim', true)
                .then(ok => { if (ok && fight && fight.kind === 'block') send(); });
        } else if (lethal) {
            askConfirm('Esse dano mata você', `${how} você leva ${view.outcome.playerDamage} de dano e fica com ${lifeOf(mySeat) - view.outcome.playerDamage} de vida.`, 'Confirmar mesmo assim', true)
                .then(ok => { if (ok && fight && fight.kind === 'block') send(); });
        } else send();
    }

    // ---------------------------------------------------------------- eu ataco um bot
    function botTargets() {
        return gameState.players.filter(player => player.is_alive && player.seat_position !== mySeat);
    }

    const readyToAttack = () => { const state = src(); return !!state && !!state.started && canAct() && isMyTurn() && botTargets().length > 0; };
    // Quantas criaturas minhas podem atacar agora, para o botao do topo
    const ableCount = () => (readyToAttack() ? attackPool().filter(unit => !unit.why).length : 0);

    // FACIL: com o painel aberto, tocar na carta do campo marca e desmarca; tocar no jogador escolhe quem apanha
    function fieldToggle(id) {
        if (!fight || fight.kind !== 'attack' || fight.busy || minimized) return false;
        const unit = attackPool().find(one => one.id === id);
        if (!unit) return false;
        if (fight.chosen.has(id)) { fight.chosen.delete(id); fight.allowed.delete(id); }
        else if (unit.why) { fight.left = [{ id, name: unit.name, why: unit.why }]; }
        else fight.chosen.add(id);
        paintFight();
        markField();
        return true;
    }

    function fieldTarget(seat) {
        if (!fight || fight.kind !== 'attack' || fight.busy || minimized || !botTargets().some(player => player.seat_position === seat)) return false;
        fight.target = seat;
        paintFight();
        markField();
        return true;
    }

    // O painel abre com o que ja esta selecionado na mesa (ou com as cartas do menu) marcado. Ataque recolhido
    // volta com o que tinha, mais a selecao nova. Selecionada que nao pode atacar fica de fora, e o painel diz por que.
    function openAttack(ids, seat, at) {
        const state = src();
        if (!state || !canAct()) return;
        if (!isMyTurn()) {
            showToast('Você só declara ataque no seu turno.', true);
            return;
        }
        const targets = botTargets();
        if (!targets.length) return;
        const mine = new Set(fieldOf(mySeat).map(card => card.id));
        const wanted = [...new Set((ids || []).concat([...selectedCards]))].filter(id => mine.has(id));
        const kept = fight && fight.kind === 'attack' && !fight.busy;
        const units = {};
        attackPool().forEach(unit => { units[unit.id] = unit; });
        const chosen = new Set(kept ? fight.chosen : []);
        const left = [];
        wanted.forEach(id => {
            const unit = units[id];
            if (unit && !unit.why) chosen.add(id);
            else if (!chosen.has(id)) left.push({ id, name: unit ? unit.name : ((cardById(id) || {}).name || 'Carta'), why: unit ? unit.why : 'não é criatura' });
        });
        // A selecao passou para o painel (cancelar devolve): a mesa fica livre para somar mais cartas depois
        if (wanted.length) {
            [...selectedCards].forEach(id => { if (mine.has(id)) selectedCards.delete(id); });
            updateCardSelectionVisual();
        }
        const target = targets.find(player => player.seat_position === seat);
        if (kept) {
            fight.chosen = chosen;
            Object.assign(fight.units, units);
            if (target) fight.target = target.seat_position;
            wanted.forEach(id => { if (at) fight.at[id] = at; else delete fight.at[id]; });
            if (wanted.length) fight.left = left;
            restore();
            markField();
            return;
        }
        const aims = {};
        if (at) wanted.forEach(id => { aims[id] = at; });
        openFight('attack', { units, chosen, left, at: aims, allowed: new Set(), target: (target || targets[0]).seat_position, editing: firstGuess(Object.values(units).filter(unit => chosen.has(unit.id))) });
    }

    // Quem aparece no painel de ataque: as criaturas e, no fim, o que ainda nao e criatura
    function attackPool() {
        return creaturesOf(mySeat).concat(idleOf(mySeat));
    }

    // DUELO: { atacante: planeswalker ou batalha } do que ainda esta em campo
    function aimsNow() {
        const open = new Set(DU.preys(fight.target).map(one => one.id));
        const out = {};
        [...fight.chosen].sort().forEach(id => { if (open.has(fight.at[id])) out[id] = fight.at[id]; });
        return out;
    }

    function attackView() {
        const mine = attackPool();
        mine.forEach(unit => { fight.units[unit.id] = unit; });
        const now = {};
        mine.forEach(unit => { now[unit.id] = unit; });
        // Saiu do campo, virou, ou deixou de poder (sem eu ter dito "assim mesmo"): sai do ataque
        [...fight.chosen].forEach(id => { if (!now[id] || now[id].tapped || (now[id].why && !fight.allowed.has(id))) fight.chosen.delete(id); });
        const targets = botTargets();
        if (!targets.some(player => player.seat_position === fight.target) && targets.length) fight.target = targets[0].seat_position;
        const off = unit => unit.why && !fight.chosen.has(unit.id);
        const shown = mine.filter(unit => !off(unit)).concat(mine.filter(off)).map(unit => adjusted(unit, fight.pt));
        const aims = aimsNow(), preys = DU.preys(fight.target);
        const attackers = shown.filter(unit => fight.chosen.has(unit.id)).map(unit => (aims[unit.id] ? Object.assign({}, unit, { aim: preys.find(one => one.id === aims[unit.id]) }) : unit));
        return { preys, aims, mine: shown, attackers, targets, outcome: (attackers.length && serverOutcome()) || resolve(attackers, {}) };
    }

    function attackHtml() {
        const view = attackView();
        const target = findPlayerBySeat(fight.target);
        const out = view.outcome;
        const life = target ? Number(target.life) : 0;
        const able = view.mine.filter(unit => !unit.why);
        const blockers = target ? creaturesOf(target.seat_position).filter(unit => unit.canBlock && !unit.tapped) : [];
        const rows = view.mine.map(unit => {
            const on = fight.chosen.has(unit.id);
            const off = !!unit.why && !on;
            const side = off ? '' : `<button type="button" class="bt-check${on ? ' is-on' : ''}" data-act="toggle" data-id="${esc(unit.id)}" role="checkbox" aria-checked="${on}" aria-label="${esc((on ? 'Tirar do ataque: ' : 'Atacar com ') + unit.name)}">${UI.icon('check')}</button>`;
            return `<li class="bt-atk is-pick${on ? ' is-on' : ''}${off ? ' is-off' : ''}"${off ? '' : ` data-act="toggle" data-id="${esc(unit.id)}"`}>
                ${unitRow(unit, fight.units[unit.id], { side })}
                ${on && view.preys.length ? `<div class="du-aim" role="radiogroup" aria-label="O que ${esc(unit.name)} ataca"><span>Ataca</span>${[{ id: '', name: target ? target.nickname : 'o jogador' }].concat(view.preys).map(one => `<button type="button" role="radio" aria-checked="${(view.aims[unit.id] || '') === one.id}" class="${(view.aims[unit.id] || '') === one.id ? 'is-on' : ''}" data-act="aim" data-id="${esc(unit.id)}" data-at="${esc(one.id)}">${esc(DU.shortName(one.name))}</button>`).join('')}</div>` : ''}
                ${off ? `<div class="bt-why"><span>${UI.icon('prohibit')}${esc(unit.why)}</span>${unit.tapped ? '' : `<button type="button" class="bt-link" data-act="allow" data-id="${esc(unit.id)}" title="Se um efeito que a mesa não conhece deixa, o ataque vale">atacar mesmo assim</button>`}</div>` : ''}
                ${on && unit.why ? `<div class="bt-why is-forced"><span>${UI.icon('warning')}${esc(unit.why)}: vai atacar porque você mandou</span></div>` : ''}
            </li>`;
        }).join('');
        const targetsHtml = view.targets.length > 1 ? `<div class="bt-targets" role="radiogroup" aria-label="Quem você ataca">
            ${view.targets.map(player => `<button type="button" role="radio" aria-checked="${player.seat_position === fight.target}" class="${player.seat_position === fight.target ? 'is-on' : ''}" data-act="target" data-seat="${Number(player.seat_position)}">${avatarHtml(player, 'xs')}<span>${esc(player.nickname)}</span><b>${Number(player.life)}</b></button>`).join('')}
        </div>` : '';
        const count = view.attackers.length;
        const lethal = count > 0 && (out.lethal !== undefined ? out.lethal : life - out.playerDamage <= 0);
        return `
            <div class="bt-head">
                ${target ? avatarHtml(target, 'md') : ''}
                <div class="bt-title"><div class="bt-kicker">Seu ataque</div><h3>Atacar ${esc(target ? target.nickname : 'o bot')}</h3><p class="bt-how">Toque nas criaturas aqui ou direto na mesa.</p></div>
                ${cornerTools()}
                <button type="button" class="bt-x" data-act="min" aria-label="Recolher para olhar a mesa" title="Recolher para olhar a mesa (o ataque fica montado)">${UI.icon('minus')}</button>
            </div>
            <div class="bt-body">
                ${targetsHtml}
                ${(fight.left || []).length ? `<p class="bt-warn is-left">${UI.icon('info')}<span>Ficou de fora: ${fight.left.slice(0, 5).map(item => `<b>${esc(item.name)}</b> (${esc(item.why)})`).join(', ')}${fight.left.length > 5 ? ` e mais ${fight.left.length - 5}` : ''}.</span></p>` : ''}
                ${view.mine.length ? `<div class="bt-sec"><h4>${able.length === view.mine.length ? 'Suas criaturas' : `Podem atacar (${able.length} de ${view.mine.length})`}</h4>
                    <span class="bt-sec-acts"><button type="button" class="bt-link is-pill" data-act="all" ${able.length && able.some(unit => !fight.chosen.has(unit.id)) ? '' : 'disabled'}>Marcar todas</button><button type="button" class="bt-link is-pill" data-act="none" ${count ? '' : 'disabled'}>Limpar</button></span></div>
                    <ul class="bt-atks">${rows}</ul>`
                    : `<p class="bt-note">${UI.icon('info')}<span>Você não tem criatura no campo para atacar.</span></p>`}
                ${(out.notices || []).map(text => `<p class="bt-warn">${UI.icon('warning')}<span>${esc(text)}.</span></p>`).join('')}
                <div class="bt-sec"><h4>${blockers.length ? `Quem pode bloquear (${blockers.length})` : 'Bloqueio'}</h4></div>
                ${blockers.length
                    ? `<div class="bt-chips is-foe">${blockers.slice(0, 8).map(unit => `<span class="bt-chip">${picHtml(unit, 'is-mini')}<span>${esc(unit.name)} ${ptHtml(unit)}</span>${unit.kw.size ? `<small>${esc([...unit.kw].map(key => KW_NAMES[key]).filter(Boolean).slice(0, 2).join(', '))}</small>` : ''}</span>`).join('')}${blockers.length > 8 ? `<span class="bt-chip"><span>e mais ${blockers.length - 8}</span></span>` : ''}</div>`
                    : `<p class="bt-fine">${UI.icon('shield')}<span>${esc(target ? target.nickname : 'O bot')} não tem criatura desvirada para bloquear.</span></p>`}
                ${target ? idleHtml(target.seat_position) : ''}
                <p class="bt-fine">${UI.icon('info')}<span>${target && !isBotSeat(target.seat_position) ? `${esc(target.nickname)} escolhe os bloqueios, e vocês dois conferem a conta antes de valer.` : `O bot escolhe os bloqueios na hora. A mesa faz a conta e aplica vida, dano de comandante e as criaturas dele que morrerem; as suas que morrerem você move. Quem não tem vigilância vira. Dá para desfazer (Ctrl+Z).`}</span></p>
            </div>
            <div class="bt-foot">
                <div class="bt-sum${lethal ? ' is-good' : ''}">
                    <span class="bt-sum-life"><small>Vida de ${esc(target ? target.nickname : 'o bot')}</small><b>${life}</b>${UI.icon('arrow-right')}<b class="${out.playerDamage ? 'is-down' : ''}">${life - out.playerDamage}</b></span>
                    <span class="bt-sum-tx">${count ? `Se nada for bloqueado: <b>${out.playerDamage}</b> de dano${out.commanderDamage ? ` (${out.commanderDamage} de comandante)` : ''}.${DU.extraText(out, false)}${lethal ? (out.lethalBy === 'commander' && out.lethalCommander ? ` <b>${commanderLossText(out.lethalCommander, 'o bot perde se passar')}</b>` : ' <b>É letal se passar.</b>') : ''}` : 'Marque as criaturas que atacam.'}</span>
                </div>
                ${fight.error ? `<p class="bt-warn is-error">${UI.icon('warning-circle')}<span>${esc(fight.error)}</span></p>` : ''}
                <div class="bt-acts">
                    <button type="button" class="bt-btn" data-act="close" ${fight.busy ? 'disabled' : ''}><span>Cancelar</span></button>
                    <button type="button" class="bt-btn is-main" data-act="send-attack" ${count && !fight.busy ? '' : 'disabled'}>${UI.icon('sword')}<span>${fight.busy ? 'Resolvendo' : count ? `Atacar com ${plural(count, 'criatura', 'criaturas')}` : 'Atacar'}</span><kbd>Enter</kbd></button>
                </div>
            </div>`;
    }

    // "Atacar mesmo assim" com o que a mesa ainda nao da por criatura: o servidor pede a confirmacao no pedido
    function anyIdle() {
        return [...fight.chosen].some(id => fight.units[id] && fight.units[id].idle);
    }

    function sendAttack() {
        if (!fight || fight.kind !== 'attack' || fight.busy || !fight.chosen.size) return;
        const pt = {};
        Object.keys(fight.pt).forEach(id => { if (fight.chosen.has(id)) pt[id] = fight.pt[id]; });
        if (!isBotSeat(fight.target)) { attackPerson(); return; }
        if (!sendAction('bot_attack', { target_seat: fight.target, attackers: [...fight.chosen], pt, at: aimsNow(), force: anyIdle() })) return;
        fight.busy = true;
        fight.busyAt = Date.now();
        fight.error = '';
        selectedCards.clear();
        updateCardSelectionVisual();
        paintFight();
    }

    // Contra pessoa: declara quem ataca o que; ela escolhe os bloqueios e os dois conferem a conta (duelo.js)
    function attackPerson() {
        const aims = aimsNow(), groups = {}, seat = fight.target;
        [...fight.chosen].forEach(id => { const at = aims[id] || ''; (groups[at] = groups[at] || []).push(id); });
        if (!Object.keys(groups).every(at => sendAction('declare_attack', Object.assign({ object_ids: groups[at], target_seat: seat }, at ? { target_object: at } : {})))) return;
        selectedCards.clear();
        updateCardSelectionVisual();
        closeFight();
    }

    // "Atacar <bot>" no menu da carta abre o painel (o bot bloqueia e a conta e feita) em vez de so pôr o selo
    const declareAttackBase = declareAttack;
    declareAttack = function (cardId, seat, at) {
        if (seat !== null && seat !== undefined && isBotSeat(seat) && canAct()) {
            hideContextMenu();
            const mine = new Set(fieldOf(mySeat).map(card => card.id));
            const ids = (cardId ? [cardId] : [...selectedCards]).filter(id => mine.has(id));
            if (!ids.length) return;
            openAttack(ids, Number(seat), at);
            return;
        }
        return at ? DU.declare(cardId, seat, at) : declareAttackBase(cardId, seat);
    };

    // ---------------------------------------------------------------- resultado do combate
    function lastKey() {
        return 'bt-last-' + gameId;
    }

    function seenLast() {
        try { return sessionStorage.getItem(lastKey()) || ''; } catch (err) { return ''; }
    }

    function markLast(id) {
        try { sessionStorage.setItem(lastKey(), id); } catch (err) {}
    }

    function openResult(last, byHand) {
        if (!last || !last.id) return;
        if (fight && fight.kind === 'result' && fight.last.id === last.id) {
            if (byHand) { fight.byHand = true; restore(); }   // pedido pelo painel Jogadas com ele recolhido na doca
            return;
        }
        markLast(last.id);
        const waiting = pendingBlock();
        openFight('result', { last, byHand: !!byHand, moved: new Set(), waiting: waiting ? waiting.id : '' });
    }

    function resultUnit(item) {
        return {
            id: item.id, name: item.name, power: item.power, toughness: item.toughness, keywords: item.keywords || [],
            image: item.image || '', big: String(item.image || '').replace('/small/', '/normal/'), commander: !!item.is_commander,
            ptUnknown: Array.isArray(item.pt_unknown) ? item.pt_unknown : [], ptNote: String(item.pt_note || ''),
        };
    }

    // "2/3?" no resumo: o numero usado na conta foi palpite
    function editBtn(unit, on) {
        return on ? `<button type="button" class="bt-chip-x is-edit${fight.editing === unit.id ? ' is-on' : ''}" data-act="edit" data-id="${esc(unit.id)}" aria-label="Ajustar poder/resistência de ${esc(unit.name)}" title="Ajustar poder/resistência à mão">${UI.icon('pencil-simple')}</button>` : '';
    }

    function resultPt(unit) {
        const mark = stat => (unit.ptUnknown.includes(stat) ? '?' : '');
        return `${Number(unit.power)}${mark('power')}/${Number(unit.toughness)}${mark('toughness')}`;
    }

    function resultGuessHtml(unit) {
        if (!unit.ptNote) return '';
        const what = unit.ptUnknown.includes('toughness') ? 'não morreu na conta' : 'dano de palpite';
        return `<small class="bt-res-note">${UI.icon('warning')}${esc(unit.ptNote.split(':')[0])}: ${what}</small>`;
    }

    // O Bom e o Hard jogam fora da vez deles dentro do meu combate: remocao em resposta ao meu ataque
    // (o atacante some do resumo) e truque de combate (a conta muda). Essas linhas do registro vem para
    // dentro do resumo, que e onde o jogador procura por que o combate saiu diferente da previa.
    const OFF_TURN = /^(Em resposta ao ataque|No combate), /;

    function offTurnLines(last) {
        const state = src();
        const feed = (state && state.feed) || [];
        const head = `Combate: ${last.attacker_name} atacou ${last.defender_name}`;
        const out = [];
        let seen = false;
        for (const item of feed) {   // da mais nova para a mais velha
            const text = String(item.text || '');
            if (!seen) {
                seen = Number(item.turn) === Number(last.turn) && text.indexOf(head) === 0;
                continue;
            }
            if (Number(item.turn) !== Number(last.turn) || /^Combate: /.test(text)) break;
            if (OFF_TURN.test(text)) out.push(item);
        }
        return out.reverse();
    }

    function offTurnHtml(last) {
        return offTurnLines(last).map(item => `<p class="bt-note is-offturn">${item.image ? `<img class="bt-pic is-mini" src="${esc(item.image)}" alt="" data-big="${esc(String(item.image).replace('/small/', '/normal/'))}">` : UI.icon('lightning')}<span>${esc(item.text)}</span></p>`).join('');
    }

    function resultTitle(last) {
        if (!IS_SPECTATOR && Number(last.attacker_seat) === mySeat) return `Você atacou ${last.defender_name}`;
        if (!IS_SPECTATOR && Number(last.defender_seat) === mySeat) return `${last.attacker_name} atacou você`;
        return `${last.attacker_name} atacou ${last.defender_name}`;
    }

    // Quem atacou, quem bloqueou quem, quem morreu e o dano que passou
    // `soon`: a conta ainda nao valeu (DUELO); `edit`: com o lapis em cada criatura
    function resultRowsHtml(last, soon, edit) {
        const died_ = soon ? 'morre' : 'morreu', lives = soon ? 'sobrevive' : 'sobreviveu';
        return (last.rows || []).map(row => {
            const attacker = resultUnit(row);
            const died = new Set(row.blockers_died || []);
            const blockers = (row.blockers || []).map(item => {
                const unit = resultUnit(item);
                return `<span class="bt-res-unit${died.has(item.id) ? ' is-dead' : ''}">${picHtml(unit)}<span><b>${esc(unit.name)}</b><small>${resultPt(unit)} · ${died.has(item.id) ? died_ : lives}</small>${resultGuessHtml(unit)}</span>${editBtn(unit, edit)}</span>`;
            }).join('');
            return `<li class="bt-res-row">
                <span class="bt-res-unit${row.died ? ' is-dead' : ''}">${picHtml(attacker)}<span><b>${attacker.commander ? UI.icon('crown') : ''}${esc(attacker.name)}</b><small>${resultPt(attacker)}${row.died ? ' · ' + died_ : ''}</small>${resultGuessHtml(attacker)}</span>${editBtn(attacker, edit)}</span>
                <span class="bt-res-mid">${UI.icon(row.blockers && row.blockers.length ? 'shield' : 'arrow-right')}</span>
                <span class="bt-res-side">${blockers || `<span class="bt-res-free">${row.held ? 'bloqueada: o bloqueador saiu do campo' : 'sem bloqueio'}</span>`}
                    ${row.to_player ? `<span class="bt-res-dmg">${UI.icon('sword')}${Number(row.to_player)} de dano</span>` : ''}${row.to_aim ? `<span class="bt-res-dmg">${UI.icon('target')}${Number(row.to_aim)} em ${esc(DU.shortName(((last.struck || []).find(one => one.id === row.aim) || {}).name || 'planeswalker'))}</span>` : ''}</span>
                ${edit ? DU.editorFor(row) : ''}
            </li>`;
        }).join('');
    }

    // A vida de quem defendeu, antes e depois, e o dano
    function resultSumHtml(last, soon) {
        const iDefended = !IS_SPECTATOR && Number(last.defender_seat) === mySeat;
        const damage = Number(last.player_damage) || 0;
        const link = Object.keys(last.lifelink || {}).map(seat => {
            const player = findPlayerBySeat(Number(seat));
            return player ? `${esc(player.nickname)} ${soon ? 'ganha' : 'ganhou'} ${Number(last.lifelink[seat])} de vida (vínculo com a vida).` : '';
        }).join(' ');
        const cmd = last.lethal_by === 'commander' && last.lethal_commander ? last.lethal_commander : null;
        const loss = cmd ? ` <b>${commanderLossText(cmd, iDefended ? (soon ? 'você perde' : 'você perdeu') : esc(last.defender_name) + (soon ? ' perde' : ' perdeu'))}</b>` : '';
        return `<div class="bt-sum is-result${damage && iDefended ? ' is-lethal' : ''}">
                    <span class="bt-sum-life"><small>${iDefended ? 'Sua vida' : 'Vida de ' + esc(last.defender_name)}</small><b>${Number(last.life_before)}</b>${UI.icon('arrow-right')}<b class="${damage ? 'is-down' : ''}">${Number(last.life_after)}</b></span>
                    <span class="bt-sum-tx">${damage ? `<b>${damage}</b> de dano${last.commander_damage ? `, ${Number(last.commander_damage)} de comandante` : ''}.` : last.poison || (last.struck || []).length ? '' : soon ? 'Nenhum dano passa.' : (iDefended ? 'Você não levou dano.' : 'Nenhum dano passou.')}${DU.extraText(last, iDefended)}${loss} ${link}</span>
                </div>`;
    }

    function resultHtml() {
        const last = fight.last;
        const iAttacked = !IS_SPECTATOR && Number(last.attacker_seat) === mySeat;
        const defender = findPlayerBySeat(Number(last.defender_seat));
        const rows = resultRowsHtml(last);
        const mineDead = (last.dead_human || []).filter(item => !IS_SPECTATOR && Number(item.seat) === mySeat);
        const stillThere = mineDead.filter(item => cardById(item.id) && !fight.moved.has(item.id));
        const deadRows = mineDead.map(item => {
            const here = cardById(item.id) && !fight.moved.has(item.id);
            const unit = resultUnit(item);
            return `<li>${picHtml(unit)}<span class="bt-dead-tx"><b>${esc(item.name)}</b><small>${item.why ? esc(item.why) : item.by ? 'morta por ' + esc(item.by) : 'recebeu dano letal'}</small></span>
                ${here ? `<span class="bt-dead-acts">${item.is_commander
                    ? `<button type="button" class="bt-mini is-wide" data-act="bury" data-id="${esc(item.id)}">${UI.icon('crown')}Zona de comando</button><button type="button" class="bt-mini is-wide" data-act="move" data-id="${esc(item.id)}" data-zone="graveyard">${UI.icon('skull')}Cemitério</button>`
                    : `<button type="button" class="bt-mini is-wide" data-act="bury" data-id="${esc(item.id)}">${UI.icon('skull')}Cemitério</button>`}</span>`
                    : `<span class="bt-dead-ok">${UI.icon('check')}saiu do campo</span>`}</li>`;
        }).join('');
        const botDead = (last.dead_bot || []).map(item => item.name);
        const title = resultTitle(last);
        return `
            <div class="bt-head">
                ${defender ? avatarHtml(iAttacked ? defender : (findPlayerBySeat(Number(last.attacker_seat)) || defender), 'md') : ''}
                <div class="bt-title"><div class="bt-kicker">Combate resolvido · turno ${Number(last.turn) || 0}</div><h3>${esc(title)}</h3></div>
                ${cornerTools()}
                <button type="button" class="bt-x" data-act="close" aria-label="Fechar">${UI.icon('x')}</button>
            </div>
            <div class="bt-body">
                ${resultSumHtml(last)}
                ${offTurnHtml(last)}
                ${(last.rows || []).length ? `<ul class="bt-res">${rows}</ul>` : `<p class="bt-note">${UI.icon('info')}<span>Nenhum atacante sobrou no combate.</span></p>`}
                ${botDead.length ? `<p class="bt-note">${UI.icon('skull')}<span>Do bot morreram e já saíram do campo: <b>${esc(botDead.join(', '))}</b>.</span></p>` : ''}
                ${mineDead.length ? `<div class="bt-dead">
                    <div class="bt-sec"><h4>Suas criaturas que morreram</h4>${stillThere.length > 1 ? `<span class="bt-sec-acts"><button type="button" class="bt-link" data-act="move-all">${stillThere.some(item => item.is_commander) ? 'Mover todas (comandante para a zona de comando)' : 'Mover todas para o cemitério'}</button></span>` : ''}</div>
                    <ul>${deadRows}</ul>
                    <p class="bt-fine">${UI.icon('info')}<span>A mesa é manual: as suas cartas só saem do campo quando você mandar. Se alguma sobrevive por um efeito seu, é só deixar onde está.</span></p>
                </div>` : ''}
                ${last.forced ? `<p class="bt-fine">${UI.icon('warning')}<span>Bloqueio confirmado fora da regra${(last.rows || []).filter(row => row.warning).length ? ': ' + esc((last.rows || []).filter(row => row.warning).map(row => String(row.warning).replace(/\.$/, '')).join('; ')) : ''}.</span></p>` : ''}
                ${last.adjusted ? `<p class="bt-fine">${UI.icon('pencil-simple')}<span>Combate resolvido com poder/resistência ajustados à mão.</span></p>` : ''}
                ${(last.rows || []).some(row => row.pt_note || (row.blockers || []).some(item => item.pt_note)) ? `<p class="bt-fine is-guess">${UI.icon('warning')}<span>Criatura com poder ou resistência que depende do texto da carta: a conta usou um palpite e não a deu por morta por dano. Se ela morreu, mova à mão; se o número era outro, desfaça e ponha o valor no lápis.</span></p>` : ''}
            </div>
            <div class="bt-foot">
                <div class="bt-acts">
                    ${bot() || canUndo() ? `<button type="button" class="bt-btn" data-act="undo" title="Desfaz o combate inteiro (Ctrl+Z)">${UI.icon('arrow-counter-clockwise')}<span>Desfazer</span></button>` : ''}
                    <button type="button" class="bt-btn is-main" data-act="close"><span>${stillThere.length ? 'Fechar sem mover' : 'Fechar'}</span><kbd>Enter</kbd></button>
                </div>
            </div>`;
    }

    // Cemiterio (comandante: zona de comando) pelo servidor, numa entrada so do desfazer
    function buryDead(ids) {
        if (!fight || fight.kind !== 'result') return;
        const here = ids.filter(id => cardById(id) && !fight.moved.has(id));
        if (!here.length || !sendAction('bot_bury', { object_ids: here })) return;
        here.forEach(id => fight.moved.add(id));
    }

    // Comandante que o jogador prefere mandar para o cemiterio: a jogada comum da mesa
    function moveDead(id, zone) {
        if (!fight || fight.kind !== 'result' || !cardById(id)) return;
        fight.moved.add(id);
        moveCard(id, zone);
    }

    // ---------------------------------------------------------------- cliques dos paineis de combate
    function onFightClick(e) {
        const el = e.target.closest('[data-act]');
        if (!el || el.disabled || !fight) return;
        const act = el.dataset.act;
        const id = el.dataset.id;
        if (act === 'toggle' && e.target.closest('.bt-edit, .du-aim, .bt-why')) return;   // o ajuste mora dentro da linha
        if (act === 'close') {
            // Cancelar o ataque devolve a selecao para a mesa: "Atacar" de novo nao pede para escolher outra vez
            const back = fight.kind === 'attack' ? [...fight.chosen] : [];
            closeFight();
            back.forEach(id => selectedCards.add(id));
            if (back.length) updateCardSelectionVisual();
            return;
        }
        if (act === 'min') { minimize(); return; }
        if (act === 'side' || act === 'rise') { moveCorner(act); return; }
        if (act === 'duel-way') { DU.setWay(el.dataset.to); paintFight(); return; }
        if (fight.kind === 'deal' && DU.click(act, el, fight)) return;
        if (act === 'edit') fight.editing = fight.editing === id ? null : id;
        else if (act === 'pt') changePt(el.closest('.bt-edit').dataset.id, el.dataset.which, Number(el.dataset.step));
        else if (act === 'pt-reset') delete fight.pt[id];
        else if (act === 'pt-keep') { if (fight.units[id]) fight.pt[id] = [fight.units[id].power, fight.units[id].toughness]; }
        else if (act === 'pick') fight.picking = fight.picking === el.dataset.atk ? null : el.dataset.atk;
        else if (act === 'block') {
            fight.blocks[el.dataset.atk].push(id);
            fight.picking = null;
            fight.error = '';
        } else if (act === 'unblock') {
            fight.blocks[el.dataset.atk] = fight.blocks[el.dataset.atk].filter(item => item !== id);
            fight.error = '';
        } else if (act === 'clear') {
            Object.keys(fight.blocks).forEach(key => { fight.blocks[key] = []; });
            fight.picking = null;
            fight.error = '';
        } else if (act === 'send-block') { sendBlock(); return; }
        else if (act === 'toggle') {
            if (fight.chosen.has(id)) { fight.chosen.delete(id); fight.allowed.delete(id); } else fight.chosen.add(id);
        } else if (act === 'allow') {
            fight.allowed.add(id);
            fight.chosen.add(id);
            fight.left = (fight.left || []).filter(item => item.id !== id);
        } else if (act === 'all') attackPool().forEach(unit => { if (!unit.why) fight.chosen.add(unit.id); });
        else if (act === 'none') fight.chosen.clear();
        else if (act === 'target') fight.target = Number(el.dataset.seat);
        else if (act === 'aim') { if (el.dataset.at) fight.at[id] = el.dataset.at; else delete fight.at[id]; }
        else if (act === 'by-hand') {
            if (sendAction('duel_hand', { combat_id: fight.combat.id })) { dismissed = fight.combat.id; closeFight(true); paintDock(); }
            return;
        } else if (act === 'send-attack') { sendAttack(); return; }
        else if (act === 'move') moveDead(id, el.dataset.zone);
        else if (act === 'bury') buryDead([id]);
        else if (act === 'move-all') buryDead((fight.last.dead_human || []).filter(item => Number(item.seat) === mySeat).map(item => item.id));
        else if (act === 'undo') { closeFight(); undoLast(); return; }
        paintFight();
        markField();
    }

    function onFightChange() {}

    // Carta grande ao parar o mouse numa miniatura dos paineis
    document.addEventListener('mouseover', function (e) {
        const el = e.target.closest && e.target.closest('.bt-pic[data-big]');
        if (!el || !el.dataset.big || document.body.classList.contains('tq')) return;
        showCardHoverPreview(e, el.dataset.big);
    });
    document.addEventListener('mousemove', function (e) {
        if (e.target.closest && e.target.closest('.bt-pic[data-big]')) updateCardHoverPosition(e);
    });
    document.addEventListener('mouseout', function (e) {
        if (e.target.closest && e.target.closest('.bt-pic[data-big]')) hideCardHoverPreview();
    });

    // ---------------------------------------------------------------- fim de jogo da partida contra a maquina
    // A tela de fim de jogo e a da mesa (#winnerOverlay); aqui entra o que so a partida solo tem:
    // quem eram os bots e de que nivel, e os caminhos para a proxima partida.
    const TELA = window.BOT_TELA || {};

    function isSolo() {
        return TELA.kind ? TELA.kind === 'solo' : !!bot();
    }

    function levelOf(seat) {
        const info = botSeat(seat);
        const state = bot();
        return info ? (info.level_name || ((state && state.levels) || {})[info.level] || 'Bot') : '';
    }

    function soloActionsHtml() {
        if (IS_SPECTATOR) return `<a class="bt-btn" href="/game/${gameId}/resumo/">${UI.icon('clipboard-text')}<span>Ver o resumo</span></a>`;
        const change = '/lobby/solo/' + (TELA.deck ? '?deck=' + encodeURIComponent(TELA.deck) : '');
        return `<form method="post" action="/game/${gameId}/de-novo/" class="bt-again">
                <input type="hidden" name="csrfmiddlewaretoken" value="${esc(csrfToken)}">
                <button type="submit" class="bt-btn is-main" title="Outra partida com o mesmo deck e os mesmos bots">${UI.icon('arrow-clockwise')}<span>Jogar de novo</span></button>
            </form>
            <a class="bt-btn" data-end="change" href="${esc(change)}" title="Escolher outros bots, com este deck">${UI.icon('swap')}<span>Trocar oponentes</span></a>
            <a class="bt-btn" data-end="summary" href="/game/${gameId}/resumo/" title="Turnos, tempo e o registro da partida">${UI.icon('clipboard-text')}<span>Ver o resumo</span></a>`;
    }

    // "Jogar de novo" vale uma vez por clique (o servidor tambem segura o clique duplo)
    function onAgainSubmit(e) {
        const form = e.target.closest && e.target.closest('form.bt-again');
        if (!form) return;
        if (form.dataset.sent === '1') {
            e.preventDefault();
            return;
        }
        form.dataset.sent = '1';
        const button = form.querySelector('button');
        if (button) {
            button.classList.add('is-busy');
            const label = button.querySelector('span');
            if (label) label.textContent = 'Abrindo a mesa';
        }
    }
    document.addEventListener('submit', onAgainSubmit, true);

    // O combate que acabou a partida. A tela de fim de jogo cobre a mesa e o painel de resultado nao
    // abre por baixo dela: o resumo daquele combate vem aqui dentro (quem atacou, quem bloqueou, o dano).
    function endFightHtml() {
        const state = bot();
        const last = state && state.last;
        if (!last || !last.id || Number(last.turn) !== Number(gameState.turn_number)) return '';
        const defender = findPlayerBySeat(Number(last.defender_seat));
        if (!defender || defender.is_alive) return '';
        const final = !!last.lethal || Number(last.life_after) <= 0;
        const rows = (last.rows || []).length;
        return `<section class="bt-end-fight" data-combat="${esc(last.id)}">
                <div class="bt-end-fight-head">
                    <span class="bt-kicker">${final ? 'O golpe final' : 'Último combate'} · turno ${Number(last.turn) || 0}</span>
                    <b>${esc(resultTitle(last))}</b>
                    <small>${plural(rows, 'atacante', 'atacantes')}</small>
                </div>
                ${resultSumHtml(last)}
                ${offTurnHtml(last)}
                <ul class="bt-res">${resultRowsHtml(last)}</ul>
            </section>`;
    }

    // BOT-19: por que este jogador saiu pela regra (21 de dano de um mesmo comandante, 10 de veneno). A
    // mesa avisa isso num aviso vermelho que, no fim de jogo, cai em cima do avatar de quem venceu; na
    // tela de fim da partida solo o motivo vira uma frase comum, sobre quem perdeu, junto do resultado.
    function lossReason(player) {
        const seat = player.seat_position;
        const taken = typeof commanderDamageOn === 'function' ? commanderDamageOn(seat) : {};
        let worst = 0;
        let from = '';
        Object.keys(taken || {}).forEach(key => { if (Number(taken[key]) > worst) { worst = Number(taken[key]); from = key; } });
        if (worst >= 21) {
            const last = (bot() || {}).last;
            let name = last && Number(last.defender_seat) === seat && last.lethal_commander ? String(last.lethal_commander.name || '') : '';
            if (!name) {
                const card = cardById(from) || gameState.players.reduce((found, other) => found || (((gameState.zones_data || {})[other.seat_position] || {}).command || []).find(item => String(item.id) === String(from)), null);
                name = card ? String(card.name || '') : '';
            }
            return { short: 'dano de comandante', text: `recebeu ${worst} de dano de comandante${name ? ' de ' + esc(name) : ''}` };
        }
        const poison = Number(player.poison_counters) || 0;
        if (poison >= 10) return { short: 'veneno', text: `chegou a ${poison} marcadores de veneno` };
        // biblioteca vazia: so o registro diz ("Fulano não tem mais cartas na biblioteca e perdeu")
        const line = `${player.nickname} não tem mais cartas na biblioteca e perdeu`;
        if ((gameState.recent_actions || []).some(item => String(item.display_text || '').indexOf(line) >= 0)) return { short: 'sem biblioteca', text: 'não tinha mais cartas na biblioteca' };
        return null;
    }

    function endWhyHtml(winner) {
        const state = bot();
        const last = state && state.last;
        const out = gameState.players.filter(player => !player.is_alive && (!winner || player.id !== winner.id));
        // quem levou o golpe final vem primeiro; senao, qualquer um que tenha saido pela regra
        out.sort((a, b) => (last && Number(last.defender_seat) === b.seat_position ? 1 : 0) - (last && Number(last.defender_seat) === a.seat_position ? 1 : 0));
        for (const player of out) {
            const why = lossReason(player);
            if (!why) continue;
            const mine = !IS_SPECTATOR && player.seat_position === mySeat;
            return `<span class="bt-end-why">${mine ? 'Você ' + why.text : esc(player.nickname) + ' ' + why.text}.</span>`;
        }
        return '';
    }

    function endHtml() {
        const winner = gameState.players.find(player => player.id === gameState.winner_id);
        const iWon = !!winner && !IS_SPECTATOR && winner.seat_position === mySeat;
        const bots = gameState.players.filter(player => isBotSeat(player.seat_position));
        const turn = Number(gameState.turn_number) || 0;
        let lead = '';
        if (iWon) {
            lead = bots.length === 1
                ? `Você derrotou <b>${esc(bots[0].nickname)}</b>, nível ${esc(levelOf(bots[0].seat_position))}, no turno ${turn}.`
                : `Você derrotou os ${bots.length} bots no turno ${turn}.`;
        } else if (winner && isBotSeat(winner.seat_position)) {
            lead = `<b>${esc(winner.nickname)}</b>, nível ${esc(levelOf(winner.seat_position))}, venceu no turno ${turn}.`;
        } else if (winner) {
            lead = `<b>${esc(winner.nickname)}</b> venceu no turno ${turn}.`;
        }
        const status = player => {
            if (winner && player.id === winner.id) return `<span class="bt-end-st is-won">${UI.icon('crown')}venceu · ${Number(player.life)} de vida</span>`;
            if (!player.is_alive) {
                const why = lossReason(player);
                return `<span class="bt-end-st is-out">${UI.icon('skull')}eliminado${why ? `<i class="bt-end-st-why"> · ${why.short}</i>` : ''}</span>`;
            }
            return `<span class="bt-end-st">${Number(player.life)} de vida</span>`;
        };
        const rows = gameState.players.slice().sort((a, b) => a.seat_position - b.seat_position).map(player => {
            const isBot = isBotSeat(player.seat_position);
            const mine = !IS_SPECTATOR && player.seat_position === mySeat;
            const sub = isBot ? `Bot · nível <b>${esc(levelOf(player.seat_position))}</b>` : (player.commander_name ? esc(player.commander_name) : 'Jogador');
            return `<li class="bt-end-seat${winner && player.id === winner.id ? ' is-winner' : ''}" data-seat="${Number(player.seat_position)}"${isBot ? ` data-level="${esc(levelOf(player.seat_position))}"` : ''}>
                ${avatarHtml(player, 'sm')}
                <span class="bt-end-tx"><b>${mine ? 'Você' : esc(player.nickname)}</b><small>${sub}</small></span>
                ${status(player)}
            </li>`;
        }).join('');
        return `
            ${lead ? `<p class="bt-end-lead">${lead}${endWhyHtml(winner)}</p>` : ''}
            ${endFightHtml()}
            <ul class="bt-end-seats${gameState.players.length > 2 ? ' is-many' : ''}">${rows}</ul>
            <div class="bt-end-acts">${soloActionsHtml()}</div>`;
    }

    // BOT-15: a tela de fim tem de caber inteira na janela (motivo da derrota + golpe final + ate
    // quatro assentos + duas fileiras de botoes), em 1440x900 e em 1280x720. O que sobra de altura e
    // medido: primeiro o topo encolhe, depois a lista do golpe final (que ja rola) e por fim o avatar sai.
    let endFit = '';

    function fitEnd(force) {
        const overlay = document.getElementById('winnerOverlay');
        const box = document.getElementById('btEnd');
        if (!overlay || !box || !overlay.classList.contains('show')) return;
        const undo = document.getElementById('winnerUndoBtn');
        const key = [box.dataset.sig.length, window.innerWidth, window.innerHeight, undo && !undo.hidden ? 1 : 0].join('|');
        if (!force && key === endFit) return;
        endFit = key;
        const list = box.querySelector('.bt-end-fight .bt-res');
        const body = document.body.classList;
        body.remove('bt-end-tight', 'bt-end-tighter');
        if (list) list.style.maxHeight = '';
        const over = () => overlay.scrollHeight - overlay.clientHeight;
        const squeeze = floor => {
            if (!list || over() <= 0) return;
            list.style.maxHeight = Math.max(floor, list.clientHeight - over()) + 'px';
        };
        if (over() <= 0) return;
        body.add('bt-end-tight');
        squeeze(118);
        if (over() <= 0) return;
        body.add('bt-end-tighter');
        if (list) list.style.maxHeight = '';
        squeeze(62);
    }

    function paintEnd() {
        const overlay = document.getElementById('winnerOverlay');
        if (!overlay) return;
        const ended = !!bot() && isSolo() && gameState.status === 'finished' && !!gameState.winner_id;
        let box = document.getElementById('btEnd');
        const lobby = document.getElementById('lobbyLink');
        const more = overlay.querySelector('.winner-more');
        document.body.classList.toggle('bt-ended', ended);
        if (!ended) {
            if (box) box.remove();
            endFit = '';
            document.body.classList.remove('bt-end-tight', 'bt-end-tighter');
            // O fim de jogo foi desfeito: o "Voltar ao lobby" volta para o lugar dele
            if (lobby && more && lobby.parentNode === more) overlay.insertBefore(lobby, more);
            return;
        }
        if (!box) {
            // A tela de fim acabou de abrir: aviso que ficou da mesa (o "pela regra, e derrota", ou um
            // desfazer de instantes atras) nao fica por cima do titulo e do avatar
            document.querySelectorAll('.g-toast').forEach(node => node.remove());
            box = document.createElement('div');
            box.id = 'btEnd';
            box.className = 'bt-end';
            overlay.insertBefore(box, lobby && lobby.parentNode === overlay ? lobby : more);
        }
        // Os caminhos da partida solo sao os botoes principais; "Voltar ao lobby" desce para a fila de baixo
        if (lobby && more && lobby.parentNode !== more) more.insertBefore(lobby, more.firstChild);
        const html = endHtml();
        if (box.dataset.sig !== html) {
            box.dataset.sig = html;
            box.innerHTML = html;
            // (a entrada da tela e animada: mede de novo quando ela assenta)
            setTimeout(() => fitEnd(true), 750);
        }
        fitEnd(false);
    }

    // ---------------------------------------------------------------- encerrar e conceder na partida solo
    // As perguntas da mesa falam em "todos os jogadores" e em "os outros continuam jogando". Contra a
    // maquina nao ha outros: encerrar e so meu, e conceder com mais de um bot vivo encerra a partida.
    let conceded = false;   // fui eu que desisti (o aviso de partida encerrada diz isso)

    function soloTable() {
        return isSolo() && !!bot() && !IS_SPECTATOR;
    }

    function soloConcede() {
        const alive = gameState.players.filter(player => isBotSeat(player.seat_position) && player.is_alive);
        const again = 'Depois dá para jogar de novo com o mesmo deck e os mesmos bots.';
        const many = alive.length > 1;
        const title = many ? 'Conceder e encerrar a partida?' : 'Conceder a partida?';
        const text = many
            ? `Ainda há ${alive.length} bots vivos: se você sair, ninguém vence e a partida contra a máquina termina aqui, sem vencedor. ${again}`
            : `${alive.length ? alive[0].nickname : 'O bot'} vence e a partida contra a máquina termina. ${again}`;
        return askConfirm(title, text, many ? 'Conceder e encerrar' : 'Conceder', true).then(ok => {
            if (!ok) return false;
            conceded = true;
            sendAction('concede');
            return true;
        });
    }

    function soloClose() {
        return askConfirm('Encerrar esta partida contra a máquina?',
            `Ela termina sem vencedor e sai do início. Não dá para reabrir, mas dá para jogar de novo com o mesmo deck e os mesmos bots.`,
            'Encerrar partida', true).then(ok => {
            if (!ok) return false;
            if (typeof closeSettingsModal === 'function') closeSettingsModal();
            sendAction('close_game');
            return true;
        });
    }

    if (typeof confirmConcede === 'function') {
        const confirmConcedeBase = confirmConcede;
        confirmConcede = function () {
            if (!soloTable()) return confirmConcedeBase.apply(this, arguments);
            soloConcede();
        };
    }
    if (typeof closeGameForAll === 'function') {
        const closeGameForAllBase = closeGameForAll;
        closeGameForAll = function () {
            if (!soloTable()) return closeGameForAllBase.apply(this, arguments);
            soloClose();
        };
    }
    // BOT-11: desfazer contra a maquina. A mesa decide na tela de quem foi a ultima jogada e barra o
    // desfazer quando nao foi minha; com bot isso e quase sempre (ele segue jogando logo depois do
    // combate). O servidor sabe voltar o meu combate por cima das jogadas dos bots: aqui a tela so manda
    // a acao e mostra a resposta dele. Vale para o botao do alto, Ctrl+Z, o menu do celular, o resumo do
    // combate, o cartao de eliminado e a tela de fim de jogo (todos passam por canUndo/undoLast).
    if (typeof canUndo === 'function') {
        const canUndoBase = canUndo;
        canUndo = function () {
            if (!soloTable()) return canUndoBase.apply(this, arguments);
            return !!(gameState && gameState.undo);
        };
    }
    if (typeof undoLast === 'function') {
        const undoLastBase = undoLast;
        undoLast = function () {
            if (!soloTable()) return undoLastBase.apply(this, arguments);
            if (!gameState || !gameState.undo) { showToast('Não há jogada para desfazer.'); return; }
            sendAction('undo');
        };
    }

    // A ultima jogada da pilha e de um bot: o que volta e o meu combate com ele e o que ele jogou depois
    function undoOverBot() {
        return soloTable() && !!gameState && !!gameState.undo && Number(gameState.undo.seat) !== mySeat;
    }

    function undoTip() {
        if (!gameState || !gameState.undo) return 'Desfazer a última jogada';
        return undoOverBot() ? 'Desfazer o seu combate com o bot e tudo o que ele jogou depois' : 'Desfazer: ' + (gameState.undo.label || 'a última jogada');
    }

    function soloUndoLabels() {
        if (!soloTable() || !undoOverBot()) return;
        const top = document.getElementById('undoBtn');
        if (top) top.title = undoTip() + ' (Ctrl+Z)';
        const end = document.getElementById('winnerUndoBtn');
        if (end && !end.hidden) end.title = undoTip();
    }

    if (typeof showClosedNotice === 'function') {
        const showClosedNoticeBase = showClosedNotice;
        showClosedNotice = function (by) {
            showClosedNoticeBase.apply(this, arguments);
            try { soloClosedNotice(by); } catch (err) { console.error(err); }
        };
    }

    // O aviso de partida encerrada, na partida solo: sem "para todos", e com os caminhos para a proxima
    function soloClosedNotice(by) {
        if (!isSolo() || IS_SPECTATOR) return;
        const box = document.querySelector('.closed-overlay');
        if (!box || box.dataset.bt) return;
        box.dataset.bt = '1';
        box.classList.add('bt-closed');
        const text = box.querySelector('p');
        if (text) {
            text.textContent = conceded ? 'Você desistiu com mais de um bot vivo: a partida contra a máquina terminou sem vencedor.'
                : by ? 'Você encerrou a partida contra a máquina: ela terminou sem vencedor.'
                    : 'Esta partida contra a máquina foi encerrada sem vencedor.';
        }
        const acts = box.querySelector('.co-actions');
        if (!acts) return;
        const old = acts.querySelector('a[href*="/resumo/"]');
        if (old) old.remove();
        const mine = document.createElement('div');
        mine.className = 'bt-end-acts';
        mine.innerHTML = soloActionsHtml();
        acts.parentNode.insertBefore(mine, acts);
        if (againAt && Date.now() - againAt < 8000) {
            // vim do "Jogar de novo" do cartao de eliminado: a partida nova abre sem mais um clique
            const form = mine.querySelector('form.bt-again');
            if (form) { if (form.requestSubmit) form.requestSubmit(); else form.submit(); }
        }
    }

    // A linha "Encerrar a partida" da janela de configuracoes fala em "mesa inteira" e "para todos":
    // contra a maquina nao ha mais ninguem na mesa, a frase e a dica dizem o que acontece de fato
    function soloLabels() {
        const button = document.getElementById('closeGameBtn');
        if (!button || button.dataset.bt || !soloTable()) return;
        button.dataset.bt = '1';
        [...button.childNodes].filter(node => node.nodeType === 3 && /para todos/i.test(node.textContent))
            .forEach(node => { node.textContent = node.textContent.replace(/\s*para todos/i, ''); });
        button.title = 'Encerrar a partida contra a máquina, sem vencedor';
        const row = button.closest('.settings-row');
        const note = row ? row.querySelector('small') : null;
        if (note) note.textContent = 'Termina a partida contra a máquina, sem vencedor. A mesa pede confirmação antes.';
    }

    // "Jogar de novo" do cartao de eliminado: encerra esta partida (ja nao ha o que jogar nela) e, quando
    // a mesa confirma o encerramento, pede a partida nova ao servidor (o mesmo "de novo" da tela de fim).
    let againAt = 0;
    function againNow() {
        if (againAt && Date.now() - againAt < 8000) return;
        againAt = Date.now();
        sendAction('close_game');
        paintOut();
        setTimeout(paintOut, 8100);
    }

    // Fui eliminado (vida, ou 21 de um comandante) e ainda ha mais de um bot vivo: ninguem venceu, os bots
    // nao continuam sem o humano e a mesa ficaria parada sem dizer nada. O cartao diz e da a saida.
    function paintOut() {
        const together = !!bot() && !IS_SPECTATOR && !isSolo() && !!bot().stopped;     // SALA: todas as pessoas cairam
        const player = soloTable() || together ? me() : null;
        const alive = player ? botTargets().length : 0;
        const show = !!player && !player.is_alive && playing() && alive > 1 && !!bot().started;
        let box = document.getElementById('btOut');
        if (!show) {
            if (box) box.remove();
            return;
        }
        if (!box) {
            box = document.createElement('div');
            box.id = 'btOut';
            box.className = 'bt-start bt-out';
            box.setAttribute('role', 'dialog');
            box.setAttribute('aria-label', 'Você foi eliminado');
            box.addEventListener('click', e => {
                const el = e.target.closest('button');
                if (!el || el.disabled) return;
                if (el.dataset.out === 'undo') undoLast();
                else if (el.dataset.out === 'close') soloClose();
                else if (el.dataset.out === 'again') againNow(el);
            });
            document.body.appendChild(box);
        }
        const html = `
            <div class="bt-start-ico">${UI.icon('skull')}</div>
            <div class="bt-start-tx">
                <b>${together ? 'Ninguém da turma sobrou' : 'Você foi eliminado'}</b>
                <span>${together ? `Ainda há ${alive} bots vivos e eles não continuam sem vocês. Encerre a partida para abrir outra mesa${canUndo() ? ', ou desfaça a última jogada se foi engano' : ''}.</span>` : `Ainda há ${alive} bots vivos e eles não continuam sem você: ninguém venceu. Jogue de novo com o mesmo deck e os mesmos bots (esta partida é encerrada)${canUndo() ? ', ou desfaça a última jogada se foi engano' : ''}.</span>`}
            </div>
            <div class="bt-start-acts">
                ${canUndo() ? `<button type="button" class="bt-btn" data-out="undo" title="${esc(undoTip())}">${UI.icon('arrow-counter-clockwise')}<span>Desfazer</span></button>` : ''}
                <button type="button" class="bt-btn" data-out="close" title="Encerrar sem abrir outra partida">${UI.icon('flag')}<span>Encerrar</span></button>
                ${together ? '' : `<button type="button" class="bt-btn is-main" data-out="again" ${againAt && Date.now() - againAt < 8000 ? 'disabled' : ''} title="Encerra esta partida e abre outra com o mesmo deck e os mesmos bots">${UI.icon('arrow-clockwise')}<span>${againAt && Date.now() - againAt < 8000 ? 'Abrindo a mesa' : 'Jogar de novo'}</span></button>`}
            </div>`;
        if (box.dataset.sig !== html) {
            box.dataset.sig = html;
            box.innerHTML = html;
        }
    }

    // ---------------------------------------------------------------- a mesa mudou
    function onState() {
        const state = src();
        if (waiting && (Date.now() - waitingAt > 4000 || !state)) waiting = '';
        if (!state || !playing()) {
            // Sem bot, ou a partida acabou (a tela de fim de jogo cobre a mesa): nada do bot fica aberto
            if (state && state.last && state.last.id) markLast(state.last.id);
            closeFight(true);
            closeBots();
            closePlays();
            closeRecap();
            clearTicks();
            document.querySelectorAll('.bt-seatsum').forEach(node => node.remove());
            if (feedBox) feedBox.innerHTML = '';
            return;
        }
        // Resultado de um combate em que eu estava: abre uma vez
        const last = state.last;
        const mineLast = last && last.id && !IS_SPECTATOR && (Number(last.attacker_seat) === mySeat || Number(last.defender_seat) === mySeat);
        const busy = fight && fight.busy;
        if (mineLast && last.id !== seenLast()) {
            // Ao abrir a pagina, combate de turno antigo nao pula na tela
            if (busy || Number(last.turn) === Number(gameState.turn_number)) {
                const wait = typeof GOLPE !== 'undefined' ? GOLPE.wait(last) : 0;      // GOLPE: a carta bate antes de o resumo cobrir a mesa
                markLast(last.id);
                if (wait) setTimeout(() => { if (((src() || {}).last || {}).id === last.id) openResult(last, false); }, wait);
                else openResult(last, false);
            }
            else markLast(last.id);
        }
        if (fight && fight.kind === 'block') {
            const combat = pendingBlock();
            if (combat && isDuel(combat) && isDuel(fight.combat) && combat.id !== fight.combat.id && !minimized) openBlock(true);
            else if (!combat || combat.id !== fight.combat.id) closeFight(true);
        }
        if (fight && fight.kind === 'deal') {
            const now = duels().find(one => one.key === fight.key && one.deal);
            if (now) { fight.combat = now; DU.settled(fight); }
            else closeFight(true);
        }
        if (fight && fight.kind === 'attack' && (!isMyTurn() || !canAct() || !botTargets().length)) closeFight(true);
        if (fight && fight.kind === 'result' && fight.last && state.last && state.last.id !== fight.last.id && !fight.byHand) closeFight(true);
        if (fight && fight.kind === 'result' && !state.last) closeFight(true);   // o combate foi desfeito
        if (fight && fight.busy && Date.now() - (fight.busyAt || 0) > 6000) fight.busy = false;
        stepWatch();
        if (fight) fight.askedSig = null;   // a mesa mudou: a previa do servidor e pedida de novo
        if (feedBox && feedBox.children.length) placeTicker(null);
        // Ataque novo com o resumo do anterior ainda aberto: o resumo sai, senao o bot espera os bloqueios e parece travado
        const asked = pendingBlock();
        if (asked && fight && fight.kind === 'result' && (minimized || asked.id !== fight.waiting) && asked.id !== dismissed) closeFight(true);
        if (fight && fight.kind === 'result' && !fight.byHand) {
            // D4: a vez voltou para mim com o resumo aberto: ele sai da frente da mao; recolhido e sem nada a mover, some no fim da vez
            if (isMyTurn() && Number(fight.last.turn) !== Number(gameState.turn_number) && !fight.tucked) { fight.tucked = true; tuckResult(); }
            else if (minimized && !isMyTurn() && !deadHere().length) closeFight(true);
        }
        if (!fight && asked) openBlock(false);
        if (!fight && !asked) dueDeal();
        if (!pendingBlock()) dismissed = '';
        paintRecap();
    }

    setInterval(keepClear, 350);

    // Abrir ou recolher a mao e mudar o tamanho da janela nao redesenham a mesa: a doca se acerta aqui
    if (typeof toggleHand === 'function') {
        const toggleHandBase = toggleHand;
        toggleHand = function () {
            const out = toggleHandBase.apply(this, arguments);
            try { paintDock(); paintStart(); } catch (err) { console.error(err); }
            return out;
        };
    }
    window.addEventListener('resize', () => {
        if (!bot()) return;
        paintWho();
        paintDock();
        if (feedBox && feedBox.children.length) placeTicker(null);
        fitEnd(false);
    });

    cfAfterRender.push(function () {
        if (typeof DU === 'undefined') return;     // a mesa chegou antes de duelo.js: ele redesenha quando carrega
        onState();
        paintDock();
        paintStart();
        paintBots();
        paintPlays();
        paintEnd();
        paintOut();
        soloLabels();
        soloUndoLabels();
        seatClasses();
        seatMana();
        stripNames();
        paintWho();
        if (fight && !minimized) paintFight();
        markField();
        showFeed();
        if (glow.size) paintGlow();
        // Enquanto um ataque espera os meus bloqueios, os avisos de jogada saem da frente dos atacantes
        // (e, eliminado, do cartao "Voce foi eliminado")
        if (feedBox) feedBox.classList.toggle('is-off', !!pendingBlock() || humanOut());
    });

    const handleMessageBase = handleMessage;
    handleMessage = function (data) {
        handleMessageBase(data);
        try {
            if (!data || data.type !== 'action_result' || !data.result) return;
            if (data.action === 'bot_preview') onPreview(data.result);
            else if (DU.onResult(data)) return;
            else if (data.action === 'bot_block' || data.action === 'duel_block' || data.action === 'bot_attack') {
                if (!fight) return;
                if (data.result.success) return;   // o resultado chega com o estado novo (bot.last)
                fight.busy = false;
                if (data.result.code === 'gone') {
                    closeFight();
                    showToast(data.result.error || 'Esse ataque já foi resolvido.', false);
                    return;
                }
                fight.error = data.result.error || 'A mesa recusou. Tente de novo.';
                if (data.result.code === 'illegal' && data.action !== 'bot_attack') fight.forced = true;
                paintFight();
            } else if (data.action === 'bot_control') {
                waiting = '';
                if (!data.result.success && data.result.error) showToast(data.result.error, true);
                paintStart();
            }
        } catch (err) { console.error(err); }
    };

    // Teclas, antes dos atalhos da mesa: Esc recolhe/fecha, Enter confirma. Com um painel de combate
    // aberto os atalhos do jogo nao valem (nada acontece na mesa por engano no meio do combate).
    document.addEventListener('keydown', function (e) {
        if ((!fight || minimized) && !botsBox && !playsBox && !recapBox) return;
        if (cfDialogNow) return;
        const field = e.target.closest && e.target.closest('input, textarea, select, [contenteditable="true"]');
        if (field && !field.closest('.bt-panel')) return;
        if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            if (playsBox) closePlays();
            else if (recapBox) closeRecap();
            else if (botsBox) closeBots();
            else if (!fight || minimized) return;
            else if (fight.kind !== 'result') minimize();
            else closeFight();
            return;
        }
        if (!fight || minimized || e.ctrlKey || e.metaKey || e.altKey || e.key === 'Tab') return;
        // D4: o resumo so informa. As teclas da mesa continuam valendo com ele aberto (e jogar o recolhe)
        if (fight.kind === 'result' && e.key !== 'Enter') {
            if (/^[dnp]$/i.test(e.key) && !field) setTimeout(tuckResult, 0);
            return;
        }
        e.stopPropagation();
        if (e.key === 'Enter' && !(e.target.closest && e.target.closest('button, input, textarea, select'))) {
            e.preventDefault();
            if (fight.kind === 'block') sendBlock();
            else if (fight.kind === 'attack') sendAttack();
            else if (fight.kind === 'deal') DU.confirm(fight);
            else closeFight();
        }
    }, true);

    document.addEventListener('mousedown', function (e) {
        // D4: pegar uma carta da mao com o resumo do combate aberto: ele se recolhe na doca
        if (fight && fight.kind === 'result' && !minimized && !sheetMode() && e.target.closest('#myHand .card')) tuckResult();
        // jogar (clicar na mesa ou na mao) fecha o quadro da rodada sozinho
        if (recapBox && !sheetMode() && !recapBox.root.contains(e.target) && !e.target.closest('#btDock, .cf-dialog')) closeRecap();
        if (botsBox && !sheetMode() && !botsBox.root.contains(e.target) && !e.target.closest('#btDock, .cf-dialog')) closeBots();
        if (playsBox && !sheetMode() && !playsBox.root.contains(e.target) && !e.target.closest('#btDock, .cf-dialog, .bt-ticker')) closePlays();
    }, true);

    window.addEventListener('resize', function () {
        paintDock();
        paintBots();
        paintPlays();
        paintRecap();
        if (feedBox && feedBox.children.length) placeTicker(null);
        if (fight && !minimized) paintFight();
    });

    // Celular: o painel "Bots" entra no menu "..." (a doca flutuante so aparece quando ha o que fazer)
    if (typeof TQ !== 'undefined' && TQ && typeof TQ.openMenu === 'function') {
        const openMenuBase = TQ.openMenu;
        TQ.openMenu = function () {
            openMenuBase();
            if (!src() || !playing()) return;
            const grid = document.querySelector('.tq-sheet[data-kind="menu"] .tq-grid') || document.querySelector('.tq-sheet .tq-grid');
            if (!grid || grid.querySelector('.is-plays')) return;
            if (!bot()) {
                const list = document.createElement('button');
                list.type = 'button';
                list.className = 'tq-tile is-plays';
                list.innerHTML = UI.icon('clock-counter-clockwise') + '<span>Jogadas</span>';
                list.addEventListener('click', () => { TQ.closeSheet(); openPlays(); });
                grid.appendChild(list);
                return;
            }
            // Conceder contra a maquina: a pergunta diz o que acontece (o bot vence, ou a partida encerra)
            const concede = grid.querySelector('.tq-tile.is-danger');
            if (concede && soloTable()) concede.onclick = () => { TQ.closeSheet(); soloConcede(); };
            const tile = document.createElement('button');
            tile.type = 'button';
            tile.className = 'tq-tile is-bots';
            tile.innerHTML = UI.icon('robot') + '<span>Bots</span>';
            tile.addEventListener('click', () => { TQ.closeSheet(); openBots(); });
            grid.insertBefore(tile, grid.firstChild);
            const seen = document.createElement('button');
            seen.type = 'button';
            seen.className = 'tq-tile is-bots is-plays';
            seen.innerHTML = UI.icon('clock-counter-clockwise') + '<span>Jogadas dos bots</span>';
            seen.addEventListener('click', () => { TQ.closeSheet(); openPlays(); });
            grid.insertBefore(seen, tile.nextSibling);
        };
    }

    const kit = { picHtml, ptHtml, ptEditor, avatarHtml, cornerTools, resultUnit, resultRowsHtml, resultSumHtml, inDuel, minimize, closeFight, paintFight, paintDock, playing };
    return { kit, step: () => ({ on: !!stepMode, go: stepGo }), setStep, stepNext, openMana, glowing: () => [...glow.keys()], openPlays, closePlays, openRecap, closeRecap, clearTicks, sayPlay, plays: () => plays.slice(), queue: () => tickQueue.length, playTurns, pendingTodo, openBots, closeBots, openAttack, attackReady: readyToAttack, ableCount, fieldToggle, fieldTarget, creaturesOf, openBlock, openResult, togglePause, forcePass, resolve, blockProblem, state: () => ({ fight, minimized }), cover: corner => (fight ? fightCover(corner) : 0) };
})();
