/* GOLPE: a carta que ataca voa ate quem ela acertou e a mesa treme. Dois ajustes, por aparelho:
     golpe   a carta sai do lugar, bate e volta          tremer  tela e aparelho tremem quando atacam voce
   So mostra o que o servidor ja resolveu (o resumo `last` do combate); nada aqui muda a partida. */
const GOLPE = (function () {
    'use strict';
    const KEYS = { golpe: 'mesa:golpe', tremer: 'mesa:tremer' };
    const on = { golpe: true, tremer: true };
    Object.keys(KEYS).forEach(key => { try { on[key] = localStorage.getItem(KEYS[key]) !== 'off'; } catch (err) { /* vale so nesta pagina */ } });
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
    const MOST = 8, STEP = 170, GO = 360, BACK = 300;
    let started = false, seenAttack = '', seenHit = '', life = null, places = new Map(), playing = 0;

    const mine = seat => !IS_SPECTATOR && Number(seat) === Number(mySeat);
    const me = () => (gameState.players || []).find(one => mine(one.seat_position));
    const bots = () => gameState.bot || null;
    const last = () => {
        if (bots()) return bots().last || null;
        const lasts = (gameState.gente && gameState.gente.lasts) || [];
        return lasts[lasts.length - 1] || null;
    };
    const attack = () => {
        const list = bots() ? [bots().combat].concat((gameState.duelo || {}).combats || []) : (gameState.gente && gameState.gente.combats) || [];
        return list.find(one => one && mine(one.defender_seat)) || null;
    };

    /* ---- tremer: 1 = estao atacando, 2 = tomei dano, 3 = tomei muito */
    function shake(force) {
        if (!on.tremer) return;
        if (navigator.vibrate) try { navigator.vibrate(force === 1 ? 70 : force === 2 ? [150, 50, 170] : [260, 60, 320]); } catch (err) { /* sem motor */ }
        const table = document.getElementById('gameContainer');
        if (calm.matches || !table || !table.animate) return;
        const far = [0, 3, 8, 14][force], turns = [0, 4, 6, 9][force], frames = [];
        for (let i = 0; i <= turns; i++) {
            const left = far * (1 - i / turns) * (i % 2 ? 1 : -1);
            frames.push({ transform: 'translate(' + left + 'px,' + (i % 3 - 1) * far * .4 * (1 - i / turns) + 'px)' });
        }
        frames[0] = frames[turns] = { transform: 'none' };
        document.documentElement.classList.add('golpe-tremendo');      // sem barra de rolagem piscando
        table.animate(frames, { duration: [0, 220, 380, 560][force], easing: 'linear' }).onfinish = () => document.documentElement.classList.remove('golpe-tremendo');
    }

    /* ---- o golpe */
    const seen = box => box && box.width > 4 && box.height > 4 && box.bottom > 0 && box.right > 0 && box.top < innerHeight && box.left < innerWidth;
    const center = box => ({ x: box.left + box.width / 2, y: box.top + box.height / 2 });
    const cardOf = id => document.querySelector('.player-battlefield .card[data-id="' + CSS.escape(String(id)) + '"]');
    function areaOf(seat) {
        const area = document.getElementById('playerArea-' + Number(seat)), part = name => area && area.querySelector(name);
        // No celular so um jogador aparece por vez: os outros sao o quadrinho do topo
        for (const el of [part('.player-life'), part('.player-avatar'), area, document.querySelector('.tq-strip [data-seat="' + Number(seat) + '"]')]) {
            const box = el && el.getBoundingClientRect();
            if (seen(box)) return box;
        }
        return null;
    }
    function placeOf(id, seat) {
        const el = cardOf(id), box = el && el.getBoundingClientRect();
        if (seen(box)) return box;
        const kept = places.get(String(id));        // morreu neste combate: vale onde ela estava
        return kept && seen(kept) ? kept : areaOf(seat);
    }
    function remember() {
        const next = new Map();
        document.querySelectorAll('.player-battlefield .card[data-id]').forEach(el => next.set(el.dataset.id, el.getBoundingClientRect()));
        places = next;
    }
    function spark(at, text) {
        const el = document.createElement('div');
        el.className = 'golpe-hit';
        el.style.left = at.x + 'px';
        el.style.top = at.y + 'px';
        if (text) { const b = document.createElement('b'); b.textContent = text; el.appendChild(b); }
        document.body.appendChild(el);
        setTimeout(() => el.remove(), 900);
    }
    function lunge(row, hit, wait, landed) {
        const blocker = (row.blockers || [])[0];
        const from = placeOf(row.id, row.seat != null ? row.seat : hit.attacker_seat), to = blocker ? placeOf(blocker.id, hit.defender_seat) : row.aim ? placeOf(row.aim, hit.defender_seat) : areaOf(hit.defender_seat);
        if (!from || !to || !row.image) { setTimeout(landed, wait + GO); return; }
        const real = cardOf(row.id), wide = Math.min(Math.max(Math.min(from.width, from.height * .72), 56), 120), tall = wide * 1.4;
        const a = center(from), b = center(to), dx = b.x - a.x, dy = b.y - a.y, tilt = Math.max(-16, Math.min(16, dx / 30));
        const el = document.createElement('img');
        el.className = 'golpe-card';
        el.alt = '';
        el.src = row.image;
        el.style.cssText = 'left:' + (a.x - wide / 2) + 'px;top:' + (a.y - tall / 2) + 'px;width:' + wide + 'px;height:' + tall + 'px';
        const at = (x, y, size, turn) => 'translate(' + x + 'px,' + y + 'px) scale(' + size + ') rotate(' + turn + 'deg)';
        setTimeout(() => {
            document.body.appendChild(el);
            if (real) real.classList.add('golpe-out');
            el.animate([{ transform: at(0, 0, 1, 0), easing: 'ease-out' }, { transform: at(-dx * .07, -dy * .07, 1.22, -tilt / 2), offset: .42, easing: 'cubic-bezier(.6,0,.9,.4)' },
                { transform: at(dx * .94, dy * .94, 1.06, tilt) }], { duration: GO, fill: 'forwards' }).onfinish = () => {
                spark(b, '');
                landed();
                const back = row.died ? [{ transform: at(dx * .94, dy * .94, 1.06, tilt), opacity: 1 }, { transform: at(dx * .86, dy * .86, .7, tilt * 2), opacity: 0 }]
                    : [{ transform: at(dx * .94, dy * .94, 1.06, tilt), easing: 'ease-out' }, { transform: at(0, 0, 1, 0) }];
                el.animate(back, { duration: BACK, fill: 'forwards' }).onfinish = () => { el.remove(); const now = cardOf(row.id); if (now) now.classList.remove('golpe-out'); if (real) real.classList.remove('golpe-out'); };
            };
        }, wait);
    }
    const force = amount => amount >= 10 ? 3 : 2;
    function land(hit) {
        const box = areaOf(hit.defender_seat);
        if (hit.player_damage > 0 && box) spark(center(box), '-' + hit.player_damage);
        if (hit.player_damage > 0 && mine(hit.defender_seat)) shake(force(hit.player_damage));
    }
    const shows = hit => on.golpe && !calm.matches && !document.hidden && !!document.body.animate && (hit.rows || []).length > 0;
    /* Quanto a tela de resultado espera para nao cobrir o golpe */
    const wait = hit => hit && shows(hit) ? Math.min(hit.rows.length, MOST) * STEP + GO + 260 : 0;
    function strike(hit) {
        if (!shows(hit)) return land(hit);
        const rows = hit.rows.slice(0, MOST);
        playing = Date.now() + wait(hit);
        let left = rows.length;
        rows.forEach((row, i) => lunge(row, hit, i * STEP, () => { if (!--left) land(hit); }));
    }

    function watch() {
        if (!gameState) return;
        const hit = last(), coming = attack(), player = me(), now = player ? Number(player.life) : null;
        const fresh = hit && hit.id !== seenHit && Number(hit.turn) === Number(gameState.turn_number);
        if (started) {
            if (coming && coming.id !== seenAttack) shake(1);
            if (fresh) strike(hit);
            // Dano fora do combate (magica, gatilho): so na vez dos outros, porque na minha eu mesmo posso estar pagando vida
            else if (now !== null && life !== null && now < life && !isMyTurn() && !(hit && Date.now() < playing)) shake(force(life - now));
        }
        started = true;
        seenHit = hit ? hit.id : seenHit;
        seenAttack = coming ? coming.id : '';
        life = now;
        remember();
    }

    function set(key, value) {
        on[key] = !!value;
        try { localStorage.setItem(KEYS[key], value ? 'on' : 'off'); } catch (err) { /* vale so nesta pagina */ }
        if (value && key === 'tremer') shake(2);
    }
    Object.keys(KEYS).forEach(key => {
        const box = document.getElementById('golpe-' + key);
        if (box) { box.checked = on[key]; box.addEventListener('change', () => set(key, box.checked)); }
    });
    cfAfterRender.push(watch);
    return { wait: wait, strike: strike, shake: shake, on: on };
})();
