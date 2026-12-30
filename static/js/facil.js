/* FACIL: as jogadas de toda hora com menos toques. Carregado depois dos outros pacotes da mesa.
     atacar     botao no topo com quantas criaturas podem; com o painel aberto, a carta do campo marca e o jogador vira alvo
     pagar      "Pagar" na fileira dos terrenos: um toque no numero e a mesa vira os terrenos certos (realtime/facil.py)
     vida       toques seguidos no + e no - viram uma mudanca so
     passar     aviso de terreno esquecido e de morte na volta, antes de passar o turno
     perigo     quanto cada oponente consegue bater em mim no proximo turno, contra os meus bloqueadores */
const FC = (function () {
    'use strict';
    const esc = escapeHtml, watching = typeof IS_SPECTATOR !== 'undefined' && IS_SPECTATOR;
    const field = seat => (((gameState.zones_data || {})[seat] || {}).battlefield || []);
    const front = card => String((card && card.type_line) || '').split(' // ')[0];
    const isLand = card => /\bLand\b/.test(front(card));
    const me = () => (watching || !gameState || !gameState.players ? null : findPlayerBySeat(mySeat));
    const playing = () => { const player = me(); return !!player && player.is_alive && gameState.status !== 'finished'; };
    const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

    // ---------------------------------------------------------------- atacar
    const canAttack = id => typeof BT !== 'undefined' && BT.attackReady() && BT.creaturesOf(mySeat).some(unit => unit.id === id && !unit.why);

    function attack(ids) {
        if (watching || typeof BT === 'undefined') return;
        if (!BT.attackReady()) { if (playing()) showToast(isMyTurn() ? 'Ainda não dá para atacar.' : 'Você ataca na sua vez.', true); return; }
        BT.openAttack(ids);
    }

    function paintAttack() {
        const button = document.getElementById('attackBtn');
        if (!button) return;
        const ready = !watching && typeof BT !== 'undefined' && BT.attackReady(), state = ready ? BT.state() : {};
        const kept = state.fight && state.fight.kind === 'attack' ? state.fight.chosen.size : 0, able = ready ? BT.ableCount() : 0;
        button.hidden = !ready;
        button.disabled = !able && !kept;
        button.classList.toggle('is-ready', able > 0);
        button.title = able ? `Escolher quem ataca (A): ${plural(able, 'criatura pode', 'criaturas podem')}` : 'Nenhuma criatura sua pode atacar agora';
        button.querySelector('b').textContent = able || '';
    }

    // Entrar na etapa dos atacantes ja abre a escolha
    const phaseBase = goToPhase, nextPhaseBase = nextPhase;
    const openSoon = () => { if (typeof BT !== 'undefined' && BT.attackReady() && BT.ableCount() && !BT.state().fight) BT.openAttack(); };
    goToPhase = function (phase) { phaseBase(phase); if (phase === 'combat_attackers' && isMyTurn()) openSoon(); };
    nextPhase = function () { const now = gameState && gameState.current_phase; nextPhaseBase(); if (now === 'combat_begin' && isMyTurn()) openSoon(); };

    // Antes dos cliques da mesa: com o painel de ataque aberto, a mesa tambem escolhe
    let press = null;
    document.addEventListener('pointerdown', e => { press = { x: e.clientX, y: e.clientY }; }, true);
    document.addEventListener('click', function (e) {
        if (typeof BT === 'undefined' || !e.target.closest || e.target.closest('#btFight, button, .context-menu')) return;
        const now = BT.state();
        if (!now.fight || now.fight.kind !== 'attack' || now.minimized) return;
        if (press && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 8) return;
        const area = e.target.closest('.player-area');
        if (!area) return;
        const seat = Number(area.dataset.seat), card = e.target.closest('.player-battlefield .card');
        if (seat === mySeat ? card && BT.fieldToggle(card.dataset.id) : BT.fieldTarget(seat)) { e.preventDefault(); e.stopPropagation(); }
    }, true);

    // ---------------------------------------------------------------- pagar com um toque
    let pad = null, colors = '';
    const upLands = () => field(mySeat).filter(card => isLand(card) && !card.is_tapped && !card.is_face_down);

    function closePad() { if (pad) pad.remove(); pad = null; colors = ''; }

    function openPad(anchor) {
        if (pad) { closePad(); return; }
        pad = document.createElement('div');
        pad.className = 'fc-pad';
        pad.setAttribute('role', 'dialog');
        pad.setAttribute('aria-label', 'Pagar mana');
        pad.addEventListener('click', onPad);
        document.body.appendChild(pad);
        paintPad();
        const at = anchor.getBoundingClientRect();
        pad.style.left = Math.max(8, Math.min(innerWidth - pad.offsetWidth - 8, at.right - pad.offsetWidth)) + 'px';
        pad.style.top = Math.max(8, at.top - pad.offsetHeight - 8 > 8 ? at.top - pad.offsetHeight - 8 : Math.min(innerHeight - pad.offsetHeight - 8, at.bottom + 8)) + 'px';
    }

    function paintPad() {
        const most = Math.min(20, Math.max(upLands().length, 1));
        pad.innerHTML = `<div class="fc-pad-head"><b>Quanto você paga?</b><button type="button" class="fc-x" data-fc="close" aria-label="Fechar">${UI.icon('x')}</button></div>
            <div class="fc-nums">${Array.from({ length: most }, (_, i) => i + 1).map(n => `<button type="button" data-fc="n" data-n="${n}" ${n < colors.length ? 'disabled' : ''}>${n}</button>`).join('')}</div>
            <div class="fc-colors"><span>${colors ? 'Com' : 'Precisa de cor?'}</span>${colors ? `<span class="fc-picked">${[...colors].map(one => UI.mana('{' + one + '}')).join('')}</span><button type="button" class="fc-link" data-fc="clear">limpar</button>` : ''}
                <div>${[...'WUBRG'].map(one => `<button type="button" data-fc="color" data-c="${one}" aria-label="Uma mana ${{ W: 'branca', U: 'azul', B: 'preta', R: 'vermelha', G: 'verde' }[one]}">${UI.mana('{' + one + '}')}</button>`).join('')}</div></div>
            <p>Toque no total: a mesa vira os terrenos certos.</p>`;
    }

    function onPad(e) {
        const el = e.target.closest('[data-fc]');
        e.stopPropagation();
        if (!el || el.disabled) return;
        if (el.dataset.fc === 'close') closePad();
        else if (el.dataset.fc === 'clear') { colors = ''; paintPad(); }
        else if (el.dataset.fc === 'color') { if (colors.length < Math.min(20, upLands().length)) colors += el.dataset.c; paintPad(); }
        else if (sendAction('mana_virar', { n: Number(el.dataset.n), cores: colors })) closePad();
    }
    document.addEventListener('pointerdown', e => { if (pad && !e.target.closest('.fc-pad, .fc-pay')) closePad(); }, true);
    document.addEventListener('keydown', e => { if (pad && e.key === 'Escape') { closePad(); e.stopPropagation(); } }, true);

    function paintPay() {
        const row = document.querySelector(`.battlefield-row[data-row="lands"][data-seat="${mySeat}"]`);
        if (!row) return;
        // Celular: a fileira e curta e o botao cobriria um terreno; ele mora ao lado do Auto-Pay
        const chips = document.body.classList.contains('tq-phone') ? document.querySelector(`#playerArea-${mySeat} .cf-named`) : null, home = chips || row;
        document.querySelectorAll('.fc-pay').forEach(el => { if (el.parentNode !== home) el.remove(); });
        let button = home.querySelector('.fc-pay');
        const many = playing() ? upLands().length : 0;
        if (many < 2) { if (button) button.remove(); if (pad) closePad(); return; }
        if (!button) {
            button = document.createElement('button');
            button.type = 'button';
            button.className = 'fc-pay';
            button.title = 'Virar os terrenos que pagam um custo';
            button.innerHTML = UI.icon('arrow-clockwise') + '<span>Pagar</span><b></b>';
            button.addEventListener('click', e => { e.stopPropagation(); openPad(button); });
            home.insertBefore(button, chips ? chips.querySelector('.ap-dock') : null);
        }
        button.querySelector('b').textContent = many;
    }

    // ---------------------------------------------------------------- vida: toques seguidos viram um so
    const WAIT = 750;
    const held = new Map();       // assento -> { delta, timer }
    const lifeBase = changeLife, sendBase = sendAction;
    const flushing = { on: false };

    function flushLife(only) {
        [...held.keys()].filter(seat => only === undefined || seat === only).forEach(seat => {
            const one = held.get(seat);
            held.delete(seat);
            clearTimeout(one.timer);
            flushing.on = true;
            try { if (one.delta) lifeBase(seat, one.delta); } finally { flushing.on = false; }
        });
        paintLife();
    }
    changeLife = function (seat, delta) {
        const player = findPlayerBySeat(seat);
        if (!player || !player.is_alive) return lifeBase(seat, delta);
        const one = held.get(seat) || { delta: 0 };
        one.delta += delta;
        held.set(seat, one);
        clearTimeout(one.timer);
        if (player.life + one.delta <= 0) { flushLife(seat); return; }   // chegou a zero: pergunta na hora, com o total
        one.timer = setTimeout(() => flushLife(seat), WAIT);
        paintLife();
    };
    // Outra jogada no meio: a vida vai antes, para a ordem do registro ser a da mesa
    sendAction = function (action, data) {
        if (held.size && !flushing.on) flushLife();
        return sendBase(action, data);
    };
    window.addEventListener('pagehide', () => flushLife());

    function paintLife() {
        document.querySelectorAll('.fc-sum').forEach(el => { if (!held.has(Number(el.dataset.seat))) el.remove(); });
        held.forEach((one, seat) => {
            const player = findPlayerBySeat(seat);
            if (!player) return;
            const total = player.life + one.delta, said = (one.delta > 0 ? '+' : '−') + Math.abs(one.delta);
            document.querySelectorAll(`.player-area[data-seat="${seat}"] .player-life .life, .tq-strip [data-seat="${seat}"] .tq-chip-life, .tq-sheet.show [data-fc-life="${seat}"]`).forEach(el => { el.textContent = total; });
            const wrap = document.querySelector(`.player-area[data-seat="${seat}"] .player-life`);
            if (!wrap) return;
            let tag = wrap.querySelector('.fc-sum');
            if (!tag) { tag = document.createElement('span'); tag.className = 'fc-sum'; tag.dataset.seat = seat; wrap.appendChild(tag); }
            tag.textContent = said;
            tag.classList.toggle('is-down', one.delta < 0);
        });
    }

    // ---------------------------------------------------------------- quem pode me matar
    const never = unit => unit.idle || /aura/.test(unit.why || '') || unit.kw.has('defender') || unit.kw.has('cant_attack');
    const commanderOn = id => Number((((gameState.commander_damage || {})[mySeat]) || {})[id] || 0);

    // O melhor bloqueio que a conta rapida acha: cada bloqueador segura quem mais machuca e ele pode bloquear
    function bestBlocks(attackers, mine) {
        const free = mine.slice().sort((a, b) => b.toughness - a.toughness), blocks = {};
        const worth = unit => unit.power * (unit.kw.has('double strike') ? 2 : 1) + (unit.commander && commanderOn(unit.id) + unit.power >= 21 ? 1000 : 0);
        attackers.slice().sort((a, b) => worth(b) - worth(a)).forEach(attacker => {
            if (worth(attacker) <= 0) return;
            const need = attacker.kw.has('menace') ? 2 : 1, able = free.filter(unit => !BT.blockProblem(Object.assign({}, attacker, { kw: new Set([...attacker.kw].filter(key => key !== 'menace')) }), [unit]));
            if (able.length < need) return;
            // atropelar pede resistencia; o resto, a menor criatura que serve
            const group = (attacker.kw.has('trample') ? able : able.slice().reverse()).slice(0, need);
            blocks[attacker.id] = group;
            group.forEach(unit => free.splice(free.indexOf(unit), 1));
        });
        return blocks;
    }

    function dangers() {
        if (!playing() || typeof BT === 'undefined') return [];
        const life = me().life, mine = BT.creaturesOf(mySeat).filter(unit => unit.canBlock && !unit.tapped && !unit.idle);
        return gameState.players.filter(player => player.is_alive && player.seat_position !== mySeat).map(player => {
            const units = BT.creaturesOf(player.seat_position).filter(unit => !never(unit) && unit.power > 0);
            const open = BT.resolve(units, {}), held = BT.resolve(units, bestBlocks(units, mine));
            const boss = out => units.find(unit => unit.commander && (out.unblocked[unit.id] || 0) + commanderOn(unit.id) >= 21);
            return { player, units, open: open.playerDamage, held: held.playerDamage, dies: life - held.playerDamage <= 0 || !!boss(held), risk: life - open.playerDamage <= 0 || !!boss(open), boss: boss(held) || boss(open) || null };
        }).filter(one => one.units.length).sort((a, b) => b.dies - a.dies || b.risk - a.risk || b.held - a.held || b.open - a.open);
    }

    let dangerBox = null;
    function closeDanger() { if (dangerBox) dangerBox.remove(); dangerBox = null; }
    function dangerHtml(list) {
        const life = me().life, all = list.reduce((sum, one) => sum + one.open, 0);
        return `<div class="fc-box"><div class="fc-pad-head"><b>Quem pode me matar</b><button type="button" class="fc-x" data-fc="close" aria-label="Fechar">${UI.icon('x')}</button></div>
            <p>Se cada um atacar você com tudo no próximo turno. Você tem ${Number(life)} de vida.</p>
            <ul>${list.map(one => `<li class="${one.dies ? 'is-dead' : ''}">${UI.avatar(one.player, 'sm')}<div><b>${esc(one.player.nickname)}</b>
                <span class="fc-says">${one.dies ? 'Mata, mesmo com os seus bloqueios' : one.risk ? 'Mata se você não bloquear' : 'Não mata'}</span>
                ${one.boss ? `<small>${esc(one.boss.name)} chega a 21 de dano de comandante</small>` : ''}</div>
                <dl><div><dt>Sem bloqueio</dt><dd>${one.open}</dd></div><div><dt>Bloqueando</dt><dd>${one.held}</dd></div></dl></li>`).join('') || '<li class="is-none">Nenhum oponente tem criatura que ataque.</li>'}</ul>
            ${list.length > 1 ? `<p class="fc-all">Todos juntos, sem bloqueio: <b>${all}</b>${life - all <= 0 ? ', e isso mata você' : ''}.</p>` : ''}
            <small class="fc-note">Conta o que está na mesa agora e as suas criaturas em pé. Não prevê mágicas, truques, veneno nem criatura que ainda vai entrar.</small></div>`;
    }
    function openDanger() {
        if (!playing()) return;
        closeDanger();
        dangerBox = document.createElement('div');
        dangerBox.className = 'fc-shade';
        dangerBox.setAttribute('role', 'dialog');
        dangerBox.innerHTML = dangerHtml(dangers());
        dangerBox.addEventListener('click', e => { if (e.target === dangerBox || e.target.closest('[data-fc="close"]')) closeDanger(); });
        document.body.appendChild(dangerBox);
    }
    document.addEventListener('keydown', e => { if (dangerBox && e.key === 'Escape') { closeDanger(); e.stopPropagation(); } }, true);

    function paintDanger() {
        const life = document.querySelector(`#playerArea-${mySeat} .player-life-counters .player-life`), list = dangers(), top = list[0];
        let chip = document.querySelector('.fc-danger');
        if (!life || !top) { if (chip) chip.remove(); closeDanger(); return; }
        if (!chip || chip.previousElementSibling !== life) {
            if (chip) chip.remove();
            chip = document.createElement('button');
            chip.type = 'button';
            chip.className = 'fc-danger';
            chip.addEventListener('click', e => { e.stopPropagation(); openDanger(); });
            life.after(chip);
        }
        const worst = Math.max(...list.map(one => one.held)), dies = list.some(one => one.dies), risk = list.some(one => one.risk);
        const html = `${UI.icon(dies ? 'skull' : 'shield')}<span>${dies ? 'Perigo' : 'Levo até'}</span><b>${worst}</b>`;
        if (chip.dataset.sig !== html) { chip.dataset.sig = html; chip.innerHTML = html; }
        chip.classList.toggle('is-dead', dies);
        chip.classList.toggle('is-risk', !dies && risk);
        chip.title = `Quem pode me matar: até ${worst} de dano no próximo turno, com os seus bloqueios`;
        if (dangerBox) dangerBox.innerHTML = dangerHtml(list);
    }

    // ---------------------------------------------------------------- aviso antes de passar o turno
    const KEY = 'mesa:avisar';
    const warnOn = () => { try { return localStorage.getItem(KEY) !== '0'; } catch (err) { return true; } };
    const box = document.getElementById('fcWarn');
    if (box) {
        box.checked = warnOn();
        box.addEventListener('change', () => { try { localStorage.setItem(KEY, box.checked ? '1' : '0'); } catch (err) { /* vale so agora */ } });
    }
    const nextTurnBase = nextTurn;
    let asking = false;
    nextTurn = function () {
        if (!playing() || !isMyTurn() || !warnOn()) return nextTurnBase();
        if (asking) return;
        const said = [], hand = ((gameState.zones_data || {})[mySeat] || {}).hand || [];
        const land = hand.find(isLand), played = Number((((gameState.facil || {}).terrenos) || {})[mySeat] || 0);
        if (land && !played) said.push(`Você tem ${land.name} na mão e não baixou terreno neste turno.`);
        const killer = dangers().find(one => one.dies);
        if (killer) said.push(`${killer.player.nickname} consegue te matar no próximo turno: ${killer.held} de dano, mesmo com os seus bloqueios.`);
        if (!said.length) return nextTurnBase();
        const turn = gameState.turn_number;
        asking = true;
        cfDialog({ title: land && !played ? 'Passar sem baixar terreno?' : 'Passar assim mesmo?', text: said.join(' '), okLabel: 'Passar o turno', cancelLabel: 'Voltar' })
            .then(ok => { asking = false; if (ok === true && gameState.turn_number === turn && isMyTurn()) nextTurnBase(); });
    };

    cfAfterRender.push(function () { [paintAttack, paintPay, paintDanger, paintLife].forEach(paint => { try { paint(); } catch (err) { console.error(err); } }); });
    if (typeof gameState !== 'undefined' && gameState && gameState.players) [paintAttack, paintPay, paintDanger].forEach(paint => paint());
    return { attack, canAttack, dangers, openDanger, openPad, flushLife };
})();
