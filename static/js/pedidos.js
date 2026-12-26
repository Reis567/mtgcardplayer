/* PEDIDOS: pedir algo na carta do outro. Quem joga escolhe o alvo e o que quer; o dono aplica.

   Carregado depois do bonus.js. Usa o que a mesa ja tem (gameState, mySeat, sendAction, moveCard, UI,
   cfAfterRender...). Tudo passa pelo servidor (realtime/pedidos.py): aqui so se desenha e se pergunta. */
const PD = (function () {
    'use strict';

    const esc = escapeHtml;
    const watching = typeof IS_SPECTATOR !== 'undefined' && IS_SPECTATOR;
    const typeOf = card => String((card && card.type_line) || '').split(' // ')[0];
    const isSpell = card => /\b(?:Instant|Sorcery)\b/.test(typeOf(card));
    const isAura = card => /\bAura\b/.test(typeOf(card));
    const seats = () => (gameState.players || []).map(player => player.seat_position);
    const fieldOf = seat => (((gameState.zones_data || {})[seat] || {}).battlefield || []);
    const myCard = id => fieldOf(mySeat).find(card => card.id === id) || null;
    const inField = id => { for (const seat of seats()) { const card = fieldOf(seat).find(item => item.id === id); if (card) return card; } return null; };
    const playerOf = seat => (gameState.players || []).find(player => player.seat_position === seat) || {};
    const nickOf = seat => playerOf(seat).nickname || 'outro jogador';
    const canOf = id => ((gameState.ped_can || {})[id] || '');
    const asks = () => gameState.asks || [];
    const waiting = ask => ask.status === 'open' || ask.status === 'hold';
    const one = () => document.body.classList.contains('tq-one');
    const closeSheets = () => { hideContextMenu(); if (typeof TQ !== 'undefined' && TQ.closeSheet) { try { TQ.closeSheet(); } catch (err) {} } };

    // acao -> [botao de quem pede, icone, "quer ... X", botao do dono]
    const OPS = {
        exile: ['Exilar', 'prohibit', name => `exilar ${name}`, 'Exilar'],
        destroy: ['Destruir', 'skull', name => `destruir ${name}`, 'Destruir'],
        sacrifice: ['Sacrificar', 'knife', name => `que você sacrifique ${name}`, 'Sacrificar'],
        bounce: ['Voltar para a mão', 'hand', name => `devolver ${name} para a mão`, 'Para a mão'],
        control: ['Tomar o controle', 'user-switch', name => `o controle de ${name}`, 'Entregar'],
        tap: ['Virar', 'arrow-clockwise', name => `virar ${name}`, 'Virar'],
        untap: ['Desvirar', 'arrow-counter-clockwise', name => `desvirar ${name}`, 'Desvirar'],
        damage: ['Dano', 'fire', (name, ask) => `dar ${ask.n} de dano em ${name}`, 'Marcar dano'],
        shrink: ['Dar -N/-N', 'arrow-fat-down', (name, ask) => `dar -${ask.n}/-${ask.n} a ${name}`, 'Aplicar'],
        counter: ['Marcador', 'tag', (name, ask) => `pôr ${ask.n} ${esc(ask.counter)} em ${name}`, 'Pôr marcador'],
        shuffle: ['Embaralhar na biblioteca', 'shuffle', name => `embaralhar ${name} na biblioteca`, 'Embaralhar'],
        top: ['Topo da biblioteca', 'arrow-up', name => `pôr ${name} no topo da biblioteca`, 'Pôr no topo'],
        bottom: ['Fundo da biblioteca', 'arrow-down', name => `pôr ${name} no fundo da biblioteca`, 'Pôr no fundo'],
        other: ['Outro efeito', 'note', (name, ask) => `${esc(ask.text)} em ${name}`, 'Feito'],
    };
    const NUMBERED = ['damage', 'shrink', 'counter'];
    const LEAVES = ['exile', 'destroy', 'sacrifice', 'bounce', 'shuffle', 'top', 'bottom', 'damage', 'shrink'];

    function aimLabel(aim) {
        if (aim.op === 'damage' && aim.n) return `${aim.n} de dano`;
        if (aim.op === 'shrink' && aim.n) return `-${aim.n}/-${aim.n}`;
        if (aim.op === 'counter') return `${aim.n ? aim.n + ' ' : ''}${aim.counter}`;
        return OPS[aim.op][0];
    }

    function thumb(card, extra = '') {
        const src = card && !(card.is_token && !card.is_copy) ? (card.image_small || card.img) : '';
        const size = card && typeof BN !== 'undefined' && card.type_line !== undefined ? BN.shownSize(card) : '';
        return `<span class="pd-pic ${extra}">${src ? `<img src="${esc(src)}" alt="">` : UI.icon(card && card.is_face_down ? 'eye-slash' : 'sparkle')}${size ? `<b>${esc(size)}</b>` : ''}</span>`;
    }

    // ---------------------------------------------------------------- montar o pedido
    let comp = null;     // { source, targets, aim, op, n, counter, text, more, opts, table, root }

    const SPELLS_FIRST = (a, b) => (isSpell(b) ? 1 : 0) - (isSpell(a) ? 1 : 0);
    const mySources = () => fieldOf(mySeat).filter(card => canOf(card.id).includes('a')).sort(SPELLS_FIRST);

    function openAsk({ source = null, target = null } = {}) {
        if (watching) return;
        closeSheets();
        closeAsk();
        closeWipe();
        const root = document.createElement('div');
        root.className = 'pd-box pd-ask';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Pedir algo na carta de outro jogador');
        document.body.appendChild(root);
        comp = { source, targets: target ? [target] : [], aim: null, op: '', n: null, counter: '+1/+1', text: '', more: false, opts: null, table: false, root };
        root.addEventListener('click', onAskClick);
        root.addEventListener('input', onAskInput);
        root.addEventListener('keydown', e => {
            e.stopPropagation();
            if (e.key === 'Escape') closeAsk();
            else if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); sendAsk(); }
        });
        askOptions();
        paintAsk(true);
    }

    function closeAsk() {
        if (!comp) return;
        comp.root.remove();
        comp = null;
        document.body.classList.remove('as-aiming', 'pd-aiming');
        document.querySelectorAll('.card.pd-can').forEach(el => el.classList.remove('pd-can', 'as-can'));
    }

    function askOptions() {
        if (!comp) return;
        const data = {};
        if (comp.source) data.source_id = comp.source;
        if (comp.targets[0]) data.target_id = comp.targets[0];
        if (!comp.source && !comp.targets[0]) return;
        sendAction('ask_options', data);
    }

    function onOptions(result) {
        if (!comp || (result.source_id || null) !== comp.source || (result.target_id || null) !== (comp.targets[0] || null)) return;
        const first = !comp.opts;
        comp.opts = result;
        if (first && !comp.op && result.aims.length && (result.aims[0].ok || result.aims.length === 1)) pickAim(0);
        // com o alvo trocado a lista muda de ordem: a escolha segue a mesma acao
        else if (comp.aim !== null) comp.aim = Math.max(0, result.aims.findIndex(aim => aim.op === comp.op && (aim.counter || '') === (comp.counterRead || '')));
        paintAsk(true);
    }

    function pickAim(index) {
        const aim = comp.opts && comp.opts.aims[index];
        if (!aim) return;
        comp.aim = index;
        comp.op = aim.op;
        comp.n = aim.n || comp.n;
        comp.counterRead = aim.counter || '';
        if (aim.counter) comp.counter = aim.counter;
        comp.more = false;
    }

    const aimNow = () => (comp && comp.aim !== null && comp.opts ? comp.opts.aims[comp.aim] : null);

    function candidates() {
        const aim = aimNow();
        const fit = aim ? new Set(aim.fit) : null;
        const list = [];
        seats().filter(seat => seat !== mySeat && playerOf(seat).is_alive !== false).forEach(seat => fieldOf(seat).forEach(card => { if (!isSpell(card)) list.push(card); }));
        const good = fit ? list.filter(card => fit.has(card.id)) : list;
        return good.length ? good : list;
    }

    function paintAsk(force = false) {
        if (!comp) return;
        const source = comp.source ? findCardById(comp.source) : null;
        if (comp.source && !source) return closeAsk();
        const had = comp.targets.length;
        comp.targets = comp.targets.filter(id => { const card = inField(id); return card && card.controller_seat !== mySeat; });
        if (had && !comp.targets.length) { showToast('A carta escolhida saiu do campo.', false); force = true; }
        const picking = !comp.targets.length || !!comp.adding;
        const list = picking ? candidates() : [];
        const sig = JSON.stringify([picking, comp.table, list.map(card => [card.id, card.image_small, card.controller_seat]), comp.targets, mySources().map(card => card.id)]);
        document.body.classList.toggle('as-aiming', picking);
        document.body.classList.toggle('pd-aiming', picking);
        document.querySelectorAll('.card.pd-can').forEach(el => el.classList.remove('pd-can', 'as-can'));
        list.forEach(card => { const el = fieldCardEl(card.id); if (el) el.classList.add('pd-can', 'as-can'); });
        if (!force && comp.sig === sig) return;
        comp.sig = sig;
        const old = comp.root.querySelector('.pd-list');
        const left = old ? old.scrollLeft : 0;
        comp.root.classList.toggle('is-table', comp.table);
        comp.root.innerHTML = picking ? pickHtml(source, list) : composeHtml(source);
        const now = comp.root.querySelector('.pd-list');
        if (now) now.scrollLeft = left;
    }

    function aimsHtml() {
        const aims = (comp.opts && comp.opts.aims) || [];
        return aims.map((aim, index) => `<button type="button" class="pd-op ${comp.aim === index ? 'is-on' : ''}" data-aim="${index}">${UI.icon(OPS[aim.op][1])}<span>${esc(aimLabel(aim))}</span></button>`).join('');
    }

    function pickHtml(source, list) {
        const aims = (comp.opts && comp.opts.aims) || [];
        const many = comp.adding ? 'Mais uma carta' : (source ? `${esc(source.name)}: em qual carta?` : 'Em qual carta?');
        const bySeat = seats().filter(seat => list.some(card => card.controller_seat === seat));
        const items = bySeat.map(seat => `<div class="pd-seat"><span>${esc(nickOf(seat))}</span><div>${list.filter(card => card.controller_seat === seat).map(card =>
            `<button type="button" class="pd-card ${comp.targets.includes(card.id) ? 'is-on' : ''}" data-target="${esc(card.id)}" title="${esc(card.name || 'Carta')}">${thumb(card)}<i>${esc(card.name || 'Carta')}</i></button>`).join('')}</div></div>`).join('');
        return `<div class="pd-head">${UI.icon('crosshair')}<div><b>${many}</b><span>${list.length ? 'Toque na miniatura ou na carta na mesa.' : 'Nenhuma carta dos outros jogadores está no campo.'}</span></div>
                <button type="button" class="pd-plain" data-pd="${comp.adding ? 'added' : 'close'}">${comp.adding ? 'Pronto' : 'Agora não'}</button></div>
            ${aims.length > 1 && !comp.adding ? `<div class="pd-ops">${aimsHtml()}</div>` : ''}
            <div class="pd-list">${items}</div>
            ${comp.opts && comp.opts.sweeps && !comp.adding ? `<div class="pd-ops"><button type="button" class="pd-op is-more" data-pd="wipe">${UI.icon('broom')}<span>Atingir todas de uma vez</span></button></div>` : ''}
            <button type="button" class="pd-plain pd-table" data-pd="table">${UI.icon('hand-tap')}<span>${comp.table ? 'Ver as miniaturas' : 'Escolher na mesa'}</span></button>`;
    }

    function composeHtml(source) {
        const targets = comp.targets.map(inField);
        const owners = [...new Set(targets.map(card => card.controller_seat))];
        const who = owners.length === 1 ? nickOf(owners[0]) : `${owners.length} jogadores`;
        const aim = aimNow(), aims = (comp.opts && comp.opts.aims) || [];
        const sources = mySources();
        const all = comp.more || (comp.opts && !aims.length) || !comp.source;
        const ops = all ? Object.keys(OPS).map(op => `<button type="button" class="pd-op ${comp.op === op && comp.aim === null ? 'is-on' : ''}" data-op="${op}">${UI.icon(OPS[op][1])}<span>${OPS[op][0]}</span></button>`).join('') : '';
        const notes = aim && targets.length === 1 ? aim.notes : [];
        const riders = aim ? aim.riders : [];
        const title = targets.length === 1 ? `O que acontece com ${esc(targets[0].name || 'a carta')}?` : `O que acontece com estas ${targets.length} cartas?`;
        let field = '';
        if (NUMBERED.includes(comp.op)) {
            field = `<div class="pd-field"><span>${comp.op === 'counter' ? 'Quantos' : (comp.op === 'damage' ? 'Quanto de dano' : 'Quanto (-N/-N)')}</span>
                <button type="button" data-step="-1" aria-label="Menos um">${UI.icon('minus')}</button><input type="number" inputmode="numeric" min="1" max="99" name="n" value="${comp.n || ''}" aria-label="Número"><button type="button" data-step="1" aria-label="Mais um">${UI.icon('plus')}</button></div>`;
            if (comp.op === 'counter') field += `<div class="pd-field"><span>Marcador</span><input type="text" maxlength="30" name="counter" value="${esc(comp.counter)}" aria-label="Tipo de marcador"></div>`;
        } else if (comp.op === 'other') {
            field = `<div class="pd-field"><input type="text" maxlength="80" name="text" placeholder="Escreva o que a carta faz" value="${esc(comp.text)}" aria-label="O que a carta faz"></div>`;
        }
        return `<div class="pd-head"><div class="pd-pair">${source ? thumb(source) : `<span class="pd-pic is-blank">${UI.icon('sparkle')}</span>`}${UI.icon('arrow-right')}${targets.slice(0, 3).map(card => thumb(card)).join('')}${targets.length > 3 ? `<em>+${targets.length - 3}</em>` : ''}</div>
                <div><b>${title}</b><span>${source ? esc(source.name) : 'Por um efeito'} <button type="button" class="pd-link" data-pd="add">Mais uma carta</button></span></div>
                <button type="button" class="pd-x" data-pd="close" aria-label="Fechar">${UI.icon('x')}</button></div>
            ${!comp.source && sources.length ? `<div class="pd-ops is-src"><span>Com qual carta?</span>${sources.slice(0, 6).map(card => `<button type="button" class="pd-op" data-source="${esc(card.id)}">${esc(card.name)}</button>`).join('')}</div>` : ''}
            <div class="pd-ops">${aimsHtml()}${ops}${!all && comp.source ? `<button type="button" class="pd-op is-more" data-pd="more">Outra coisa</button>` : ''}</div>
            ${comp.opts && comp.opts.sweeps && comp.source ? `<div class="pd-ops"><button type="button" class="pd-op is-more" data-pd="wipe">${UI.icon('broom')}<span>Atingir todas de uma vez</span></button></div>` : ''}
            ${field}
            ${riders.length ? `<p class="pd-note">${UI.icon('plus-circle')}<span>Junto com isso, para ${esc(who)}: ${riders.map(esc).join(', ')}.</span></p>` : ''}
            ${notes.length ? `<p class="pd-note is-warn">${UI.icon('warning-circle')}<span>Atenção: ${notes.map(esc).join(', ')}.</span></p>` : ''}
            <div class="pd-foot"><span>Só muda na mesa quando ${owners.length === 1 ? esc(who) + ' aplicar' : 'cada dono aplicar'}.</span>
                <button type="button" class="pd-main" data-pd="send" ${comp.op ? '' : 'disabled'}>Pedir a ${esc(who)}</button></div>`;
    }

    function onAskInput(e) {
        if (!comp) return;
        if (e.target.name === 'n') comp.n = parseInt(e.target.value, 10) || null;
        else if (e.target.name === 'counter') comp.counter = e.target.value;
        else if (e.target.name === 'text') comp.text = e.target.value;
    }

    function onAskClick(e) {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button || !comp) return;
        const data = button.dataset;
        if (data.target) return chooseTarget(data.target);
        if (data.aim) { pickAim(Number(data.aim)); return paintAsk(true); }
        if (data.op) {
            comp.op = data.op; comp.aim = null;
            paintAsk(true);
            const input = comp.root.querySelector('.pd-field input');
            if (input && !one()) input.focus();
            return;
        }
        if (data.source) { comp.source = data.source; comp.opts = null; comp.op = ''; askOptions(); return paintAsk(true); }
        if (data.step) { comp.n = Math.min(99, Math.max(1, (comp.n || 0) + Number(data.step))); comp.root.querySelector('[name=n]').value = comp.n; return; }
        if (data.pd === 'close') closeAsk();
        else if (data.pd === 'more') { comp.more = true; paintAsk(true); }
        else if (data.pd === 'add') { comp.adding = true; paintAsk(true); }
        else if (data.pd === 'added') { comp.adding = false; paintAsk(true); }
        else if (data.pd === 'table') { comp.table = !comp.table; paintAsk(true); }
        else if (data.pd === 'wipe') openWipe(comp.source);
        else if (data.pd === 'send') sendAsk();
    }

    function chooseTarget(id) {
        const card = inField(id);
        if (!comp || !card || card.controller_seat === mySeat) return;
        if (comp.adding && comp.targets.includes(id)) comp.targets = comp.targets.filter(item => item !== id);
        else if (comp.targets.length < 10 && !comp.targets.includes(id)) comp.targets.push(id);
        if (!comp.adding) askOptions();
        paintAsk(true);
    }

    function sendAsk() {
        if (!comp || !comp.op || !comp.targets.length) return;
        if (NUMBERED.includes(comp.op) && !comp.n) return showToast('Diga o número.');
        if (comp.op === 'other' && !comp.text.trim()) return showToast('Escreva o que a carta faz.');
        const data = { op: comp.op, target_ids: comp.targets };
        if (comp.source) data.source_id = comp.source;
        if (NUMBERED.includes(comp.op)) data.n = comp.n;
        if (comp.op === 'counter') data.counter = comp.counter;
        if (comp.op === 'other') data.text = comp.text.trim();
        sendAction('ask_send', data);
    }

    // Na mesa: com a escolha aberta, o clique numa carta destacada escolhe o alvo
    window.addEventListener('click', function (e) {
        if (!comp || !e.target.closest || e.target.closest('.pd-box')) return;
        if (comp.targets.length && !comp.adding) return;
        const el = e.target.closest('.player-battlefield .card[data-id]');
        if (!el) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        const card = inField(el.dataset.id);
        if (card && card.controller_seat === mySeat) return showToast('Essa carta é sua: é só mexer nela.');
        chooseTarget(el.dataset.id);
    }, true);
    window.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && comp && !document.querySelector('.cf-dialog')) { e.stopPropagation(); closeAsk(); }
    }, true);

    // ---------------------------------------------------------------- soltar em cima da carta do outro
    const wanted = new Map();    // carta minha que esta entrando no campo -> alvo
    const TARGETS = /\btarget\b|\benchanted\b/i;

    function dropTarget(e) {
        if (watching || !draggedCard || draggedCards.size > 1 || !e.target || !e.target.closest) return null;
        const el = e.target.closest('.player-battlefield .card[data-id]');
        const host = el && inField(el.dataset.id);
        const card = host && findCardById(draggedCard);
        if (!card || host.controller_seat === mySeat || isSpell(host)) return null;
        const zone = findCardZone(card.id);
        if (!['hand', 'command', 'battlefield'].includes(zone) || zone === 'battlefield' && !myCard(card.id)) return null;
        if (!isSpell(card) && !TARGETS.test(card.oracle_text || '')) return null;
        return { card, host, zone, el };
    }

    const unmark = () => document.querySelectorAll('.card.pd-over').forEach(el => el.classList.remove('pd-over'));
    document.addEventListener('dragover', function (e) {
        const hit = dropTarget(e);
        unmark();
        if (!hit) return;
        hit.el.classList.add('pd-over');
        e.preventDefault();
    }, true);
    document.addEventListener('dragend', unmark, true);
    document.addEventListener('drop', function (e) {
        const hit = dropTarget(e);
        unmark();
        if (!hit) return;
        e.preventDefault();
        e.stopPropagation();
        ['drag-over', 'dragging', 'drag-over-player', 'drop-ready'].forEach(name => document.querySelectorAll('.' + name).forEach(el => el.classList.remove(name)));
        draggedCard = null;
        draggedCardData = null;
        draggedCards.clear();
        if (isAura(hit.card)) {
            if (hit.zone === 'battlefield') sendAction('attach', { object_id: hit.card.id, target_id: hit.host.id });
            else { BN.want(hit.card.id, hit.host.id); moveCard(hit.card.id, 'battlefield'); }
            if (/\bYou control enchanted\b/i.test(hit.card.oracle_text || '')) wanted.set(hit.card.id, { host: hit.host.id, at: Date.now() });
            if (hit.zone !== 'battlefield') return;
        }
        if (hit.zone === 'battlefield') return isAura(hit.card) && !wanted.has(hit.card.id) ? undefined : openAsk({ source: hit.card.id, target: hit.host.id });
        wanted.set(hit.card.id, { host: hit.host.id, at: Date.now() });
        moveCard(hit.card.id, 'battlefield');
    }, true);

    // A seta de uma magica para a carta do outro vale como apontar o alvo
    const arrowBase = startArrowToCard;
    startArrowToCard = function (targetId) {
        const from = arrowMode && arrowSourceCards.size === 1 ? [...arrowSourceCards][0] : null;
        arrowBase(targetId);
        const card = from && myCard(from), host = inField(targetId);
        if (card && isSpell(card) && canOf(card.id).includes('a') && host && host.controller_seat !== mySeat) openAsk({ source: from, target: targetId });
    };

    // ---------------------------------------------------------------- carta minha que acabou de entrar
    let known = null;
    const fresh = new Set();      // permanentes que entraram agora e podem ter alvo ("When ~ enters")
    const wiped = new Set();      // cartas com que eu ja abri uma limpeza
    const ENTERS = /\bWhen(?:ever)?\b[^.\n]*\benters\b|\bWhen you cast this spell\b/i;

    function onArrivals() {
        const now = new Set(fieldOf(mySeat).map(card => card.id));
        if (known) {
            now.forEach(id => {
                if (known.has(id)) return;
                const card = myCard(id), want = wanted.get(id);
                asks().forEach(ask => { if (ask.src && ask.src.id === id) spent.add(ask.id); });
                wiped.delete(id);
                if (ENTERS.test(card.oracle_text || '')) fresh.add(id);
                if (want) {
                    wanted.delete(id);
                    if (inField(want.host)) openAsk({ source: id, target: want.host });
                }
            });
            [...fresh].forEach(id => { if (!now.has(id)) fresh.delete(id); });
        }
        known = now;
        wanted.forEach((want, id) => { if (Date.now() - want.at > 120000) wanted.delete(id); });
    }

    // recusado ou retirado: a magica volta a poder escolher outra carta
    const spent = new Set();      // pedidos de uma passagem anterior da mesma carta pelo campo
    const asked = id => asks().some(ask => ask.from === mySeat && ask.src && ask.src.id === id && !spent.has(ask.id)
        && ask.status !== 'refused' && ask.status !== 'cancelled');

    // MAGICA: quem toca em Resolver num limpa-mesa ainda nao aberto ja cai na limpeza (a carta pode ter ido ao cemiterio)
    const sweeps = new Set();
    function onResolved(done) {
        if (!done || done.to === 'stay' || !sweeps.has(done.id)) return;
        sweeps.delete(done.id);
        if (watching || wiped.has(done.id) || asked(done.id) || wipes().some(item => item.src.id === done.id)) return;
        if (['graveyard', 'exile'].includes(done.to)) openWipe(done.id);
    }

    // ---------------------------------------------------------------- onde as caixas flutuantes ficam
    // A bandeja de pedidos e o imposto medem o que se toca em volta (lembretes, Resolver, controles do bot,
    // Respondo, mao, cabecalhos) e param no lugar livre mais perto do seu canto. So saem dali se algo encostar.
    const GAP = 6, STEP = 10;
    const KEEP_CLEAR = '#asPill, #mgBar, .bt-dock, .bt-start, .cf-respond, .game-header, .phase-tracker, #myHandContainer.show, #handToggleBtn, .my-zones-row, .player-area .player-header';
    const boxOf = el => { const box = el.getBoundingClientRect(); return box.width > 2 && box.height > 2 && getComputedStyle(el).visibility !== 'hidden' ? box : null; };
    const touching = (a, b) => a.left < b.right + GAP && a.right > b.left - GAP && a.top < b.bottom + GAP && a.bottom > b.top - GAP;

    function around(self, other, loose) {
        const found = [];
        const add = el => { if (!el || el === self || self.contains(el)) return; const box = boxOf(el); if (box) found.push(box); };
        document.querySelectorAll(KEEP_CLEAR).forEach(add);
        const area = document.getElementById(`playerArea-${mySeat}`);
        if (area) area.querySelectorAll('button, [role="button"], input, .ap-row > *, .mg-tag, .pd-tag').forEach(el => { if (!el.closest('.card') || (!loose && el.matches('.mg-tag, .pd-tag'))) add(el); });
        if (other) add(other);
        return found;
    }

    function settle(node, side, other, loose) {
        if (!node || !node.getClientRects().length) return true;
        const wide = one(), hard = around(node, other, loose);
        const size = { w: node.offsetWidth, h: node.offsetHeight };
        const now = node.getBoundingClientRect();
        const inside = now.left >= 2 && now.top >= 2 && now.right <= innerWidth - 2 && now.bottom <= innerHeight - 2;
        // ja escolheu um lugar e ele continua livre: nao anda debaixo do dedo
        if (node.dataset.at === `${size.w}x${size.h}` && inside && !hard.some(box => touching(now, box))) return true;
        const cards = [...document.querySelectorAll('#playersGrid .card')].map(boxOf).filter(Boolean);
        const area = document.getElementById(`playerArea-${mySeat}`), home = area && boxOf(area);
        const corner = { left: side === 'left' ? 12 : (home ? home.right - 8 : innerWidth - 100) - size.w, bottom: home ? home.bottom - 8 : innerHeight - 60 };
        let best = null;
        for (let bottom = innerHeight - 8; bottom - size.h >= 8; bottom -= STEP) {
            for (let left = wide ? now.left : 8; left + size.w <= innerWidth - (wide ? 0 : 8); left += STEP) {
                const spot = { left, right: left + size.w, top: bottom - size.h, bottom };
                if (!hard.some(box => touching(spot, box))) {
                    let cost = Math.abs(bottom - corner.bottom) + (wide ? 0 : Math.abs(left - corner.left));
                    // carta tapada pesa pouco: vale andar um pouco para tapar menos
                    cards.forEach(box => { cost += Math.max(0, Math.min(spot.right, box.right) - Math.max(left, box.left)) * Math.max(0, Math.min(bottom, box.bottom) - Math.max(spot.top, box.top)) / 80; });
                    if (!best || cost < best.cost) best = { left, bottom, cost };
                }
                if (wide) break;
            }
        }
        if (!best) return false;
        if (!wide) { node.style.left = best.left + 'px'; node.style.right = 'auto'; } else { node.style.left = ''; node.style.right = ''; }
        node.style.bottom = Math.round(innerHeight - best.bottom) + 'px';
        node.dataset.at = `${size.w}x${size.h}`;
        return true;
    }

    // Sem lugar para a caixa inteira (tela baixa): a bandeja encolhe a lista; o imposto fica recolhido na barra
    function arrange() {
        if (!gameState) return;
        if (tray) {
            const list = tray.querySelector('ul');
            let fits = false;
            for (const high of ['', '230px', '150px']) {
                if (list) list.style.maxHeight = high;
                if (settle(tray, 'left', null)) { fits = true; break; }
            }
            if (!fits && !folded && !trayAsked) { folded = trayAuto = true; paintTray(); settle(tray, 'left', null); }
            else if (!fits) settle(tray, 'left', null, true);
        }
        if (taxBox && !settle(taxBox, 'right', tray)) {
            if (!taxFold && !taxAsked) { taxFold = taxAuto = true; paintTax(); settle(taxBox, 'right', tray); }
            // aberto a mao num lugar apertado: pode tapar etiqueta de carta, nunca um controle
            else settle(taxBox, 'right', tray, true);
        }
    }

    function drawTags() {
        document.querySelectorAll('.pd-tag, .pd-mark').forEach(el => el.remove());
        document.querySelectorAll('.card.pd-hit').forEach(el => el.classList.remove('pd-hit'));
        if (!watching) fieldOf(mySeat).forEach(card => {
            const can = canOf(card.id);
            if (!can || !(isSpell(card) || fresh.has(card.id))) return;
            if (can.includes('w') && isSpell(card)) sweeps.add(card.id);
            const aim = can.includes('a') && !asked(card.id);
            const wipe = !can.includes('a') && !wiped.has(card.id) && !wipes().some(item => item.src.id === card.id);
            const el = (aim || wipe) && fieldCardEl(card.id);
            if (!el) return;
            const tag = document.createElement('button');
            tag.type = 'button';
            const tiny = el.offsetWidth > 0 && el.offsetWidth < 74;
            // Carta pequena: so o icone. No toque, ali, ela e so um sinal: o dedo pega a carta (arrastar, virar, abrir), e a acao esta no topo do painel
            tag.className = 'bn-loose pd-tag' + (tiny ? ' is-tiny' : '') + (tiny && document.body.classList.contains('tq') ? ' is-mark' : '');
            tag.setAttribute('aria-label', aim ? 'Escolher o alvo' : 'Limpar a mesa');
            tag.innerHTML = aim ? `${UI.icon('crosshair')}<span>alvo?</span>` : `${UI.icon('broom')}<span>limpar</span>`;
            tag.title = aim ? 'Escolher a carta de outro jogador que recebe este efeito' : 'Cada jogador recebe as próprias cartas atingidas para conferir';
            tag.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); if (aim) openAsk({ source: card.id }); else openWipe(card.id); });
            tag.addEventListener('dblclick', e => e.stopPropagation());
            el.appendChild(tag);
        });
        const marks = {};
        asks().filter(waiting).forEach(ask => { (marks[ask.card.id] = marks[ask.card.id] || []).push(ask); });
        Object.keys(marks).forEach(id => {
            const el = fieldCardEl(id);
            if (!el) return;
            const mark = document.createElement('span');
            mark.className = 'pd-mark';
            mark.innerHTML = UI.icon(marks[id].length > 1 ? 'crosshair' : OPS[marks[id][0].op][1]) + (marks[id].length > 1 ? `<b>${marks[id].length}</b>` : '');
            mark.title = marks[id].map(ask => `${nickOf(ask.from)}: ${ask.src.name}`).join('; ');
            el.classList.add('pd-hit');
            el.appendChild(mark);
        });
    }

    // ---------------------------------------------------------------- pedidos esperando resposta
    let tray = null, folded = false;
    let trayAuto = false, trayAsked = false;    // recolhida por falta de lugar; aberta de novo pela pessoa
    const seen = new Map();      // id -> status, para avisar so quando muda
    let firstLoad = true;

    const sizeNow = id => (gameState.pt || {})[id] || null;
    function lethal(ask) {
        const card = inField(ask.card.id), size = sizeNow(ask.card.id);
        const tough = size && size.t !== undefined ? (size.un ? null : size.t) : parseInt((card || {}).toughness, 10);
        if (!card || tough === null || Number.isNaN(tough)) return null;
        const hurt = (((gameState.assist_eot || {})[card.id]) || {}).dmg || 0;
        if (ask.op === 'shrink') return tough - ask.n <= 0;
        return ask.notes.includes('é indestrutível') ? false : ask.n + hurt >= tough;
    }

    function answerButtons(ask) {
        const b = (label, data, main) => `<button type="button" class="${main ? 'pd-main' : 'pd-plain'}" ${data}>${label}</button>`;
        const act = (label, extra, main = true) => b(label, `data-apply="${ask.id}" ${extra || ''}`, main);
        const card = inField(ask.card.id) || {};
        const creature = card.is_face_down || /\bCreature\b/.test(typeOf(card));
        let out = [];
        if ((ask.op === 'damage' || ask.op === 'shrink') && creature) {
            const dies = lethal(ask);
            const mark = ask.op === 'damage' ? `Marcar ${ask.n}` : `Dar -${ask.n}/-${ask.n}`;
            out = dies === true ? [act('Morreu', 'data-dies="1"'), act('Sobreviveu', 'data-dies="0"', false)]
                : [act(mark, 'data-dies="0"'), act('Morreu', 'data-dies="1"', false)];
            if (ask.commander) out.splice(dies === true ? 1 : 2, 0, act('Zona de comando', 'data-dies="1" data-command="1"', false));
        } else if (ask.commander && LEAVES.includes(ask.op)) {
            out = [act('Zona de comando', 'data-command="1"'), act(OPS[ask.op][3], '', false)];
        } else out = [act(OPS[ask.op][3])];
        return out.join('') + (ask.status === 'hold' ? '' : b('Tenho resposta', `data-hold="${ask.id}"`)) + b('Recusar', `data-refuse="${ask.id}"`);
    }

    function rowIn(ask) {
        const name = `<b>${esc(ask.card.name)}</b>`;
        const extra = [esc(ask.src.name)].concat((ask.riders || []).map(item => 'para você: ' + esc(item.say)));
        return `<li class="pd-row"><div class="pd-pair">${thumb(ask.src)}${UI.icon('arrow-right')}${thumb(inField(ask.card.id) || {})}</div>
            <div class="pd-tx"><p><b>${esc(nickOf(ask.from))}</b> quer ${OPS[ask.op][2](name, ask)}</p><span>${extra.join(' · ')}</span>
            ${ask.notes && ask.notes.length ? `<span class="is-warn">${UI.icon('warning-circle')}${ask.notes.map(esc).join(', ')}</span>` : ''}
            ${ask.status === 'hold' ? `<span class="is-hold">${UI.icon('hand-palm')}Você disse que tem resposta</span>` : ''}</div>
            <div class="pd-acts">${answerButtons(ask)}</div></li>`;
    }

    function rowOut(ask) {
        const away = typeof awaySeconds === 'function' ? awaySeconds(ask.to) : null;
        const wait = ask.status === 'hold' ? `${esc(nickOf(ask.to))} tem resposta` : (away !== null && away > 5 ? `${esc(nickOf(ask.to))} está fora da mesa` : `esperando ${esc(nickOf(ask.to))}`);
        return `<li class="pd-row is-out">${UI.icon(ask.status === 'hold' ? 'hand-palm' : 'hourglass')}<div class="pd-tx"><p>${esc(ask.src.name)} em <b>${esc(ask.card.name)}</b></p><span>${wait}</span></div>
            <button type="button" class="pd-plain" data-cancel="${ask.id}">Retirar</button></li>`;
    }

    function paintTray() {
        const incoming = watching ? [] : asks().filter(ask => waiting(ask) && ask.to === mySeat);
        const outgoing = watching ? [] : asks().filter(ask => waiting(ask) && ask.from === mySeat);
        const cleaning = wipes();
        if (!incoming.length && !outgoing.length && !cleaning.length) {
            if (tray) tray.remove();
            tray = null;
            folded = trayAuto = trayAsked = false;
            document.body.classList.remove('pd-has-tray');
            return;
        }
        if (!tray) {
            tray = document.createElement('section');
            tray.className = 'pd-box pd-tray';
            tray.setAttribute('aria-label', 'Pedidos na mesa');
            tray.setAttribute('aria-live', 'polite');
            tray.addEventListener('click', onTrayClick);
            document.body.appendChild(tray);
            document.body.classList.add('pd-has-tray');
        }
        const title = !incoming.length && cleaning.length ? 'Limpando a mesa' : incoming.length ? (incoming.length === 1 ? 'Pedido na sua carta' : `${incoming.length} pedidos nas suas cartas`)
            : (outgoing.length === 1 ? 'Seu pedido' : `${outgoing.length} pedidos seus`);
        const html = `<button type="button" class="pd-bar" data-pd="fold" aria-expanded="${!folded}">${UI.icon(incoming.length ? 'crosshair' : cleaning.length ? 'broom' : 'hourglass')}<b>${title}</b>${UI.icon(folded ? 'caret-up' : 'caret-down')}</button>
            ${folded ? '' : `<ul>${incoming.map(rowIn).join('')}${cleaning.map(rowWipe).join('')}${outgoing.map(rowOut).join('')}</ul>`}`;
        tray.classList.toggle('is-calm', !incoming.length);
        if (tray.dataset.html === html) return;
        const list = tray.querySelector('ul'), top = list ? list.scrollTop : 0;
        tray.innerHTML = html;
        tray.dataset.html = html;
        const now = tray.querySelector('ul');
        if (now) now.scrollTop = top;
    }

    function onTrayClick(e) {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button) return;
        const data = button.dataset;
        if (data.pd === 'fold') { trayAsked = folded; trayAuto = false; folded = !folded; paintTray(); return arrange(); }
        if (data.wipe) { showMine(data.wipe); return; }
        if (data.wend) {
            if (sendAction('wipe_end', { id: data.wend })) button.disabled = true;
            return;
        }
        const id = data.apply || data.hold || data.refuse || data.cancel;
        if (!id) return;
        let ok;
        if (data.apply) {
            const request = { id };
            if (data.dies) request.dies = data.dies === '1';
            if (data.command) request.command = true;
            ok = sendAction('ask_apply', request);
        } else ok = sendAction('ask_reply', { id, say: data.hold ? 'hold' : data.refuse ? 'refuse' : 'cancel' });
        // um toque por resposta: os botoes da linha esperam a mesa voltar
        if (ok) (button.closest('li') || tray).querySelectorAll('button').forEach(el => { el.disabled = true; });
    }

    function news() {
        const now = new Set();
        asks().forEach(ask => {
            now.add(ask.id);
            const was = seen.get(ask.id);
            seen.set(ask.id, ask.status);
            if (firstLoad || was === ask.status || watching) return;
            if (ask.to === mySeat && was === undefined && ask.status === 'open') folded = false;
            if (ask.from !== mySeat || !was) return;
            const who = nickOf(ask.to !== undefined ? ask.to : ask.toWas);
            if (ask.status === 'hold') showToast(`${who} tem resposta para ${ask.src.name}.`, false, 4000);
            else if (ask.status === 'done') showToast(`${ask.src.name}: ${ask.said || 'aplicado'}.`, false, 4000);
            else if (ask.status === 'refused') showToast(`${ask.src.name} não foi aplicada em ${ask.card.name}${ask.said ? ': ' + ask.said : ''}.`, false, 5000);
        });
        [...seen.keys()].forEach(id => { if (!now.has(id)) seen.delete(id); });
        firstLoad = false;
    }

    // ---------------------------------------------------------------- limpa-mesa: quem abre
    const wipes = () => gameState.wipes || [];
    const nextOf = names => names.length < 2 ? names.join('') : names.slice(0, -1).join(', ') + ' e ' + names[names.length - 1];
    const KINDS = { creature: 'Criaturas', artifact: 'Artefatos', enchantment: 'Encantamentos', planeswalker: 'Planeswalkers', land: 'Terrenos', nonland: 'Tudo menos terrenos', permanent: 'Tudo' };
    const SWEEP_OPS = ['destroy', 'exile', 'bounce', 'sacrifice', 'damage', 'shrink', 'bottom', 'shuffle', 'tap'];
    let sweep = null;       // { source, opts, picks:Set, x, seat, own, op, kinds:Set, who, n, root }

    function openWipe(source) {
        if (watching) return;
        closeSheets();
        closeAsk();
        closeWipe();
        const root = document.createElement('div');
        root.className = 'pd-box pd-ask pd-sweep';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Limpar a mesa');
        document.body.appendChild(root);
        sweep = { source: source || null, opts: null, picks: new Set(), x: null, seat: null, own: false, op: '', kinds: new Set(), who: 'each', n: null, root };
        root.addEventListener('click', onWipeClick);
        root.addEventListener('input', onWipeInput);
        root.addEventListener('keydown', e => {
            e.stopPropagation();
            if (e.key === 'Escape') closeWipe();
            else if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); sendWipe(); }
        });
        sendAction('wipe_options', source ? { source_id: source } : {});
        paintWipe(true);
    }

    function closeWipe() {
        if (sweep) sweep.root.remove();
        sweep = null;
    }

    function onWipeOptions(result) {
        if (!sweep || (result.source_id || null) !== sweep.source || (result.x || null) !== (sweep.x || null)) return;
        const first = !sweep.opts;
        sweep.opts = result;
        if (first) {
            if (!result.modes.length) sweep.own = true;
            else if (result.modes.length === 1) sweep.picks.add(result.modes[0].i);
        }
        paintWipe(true);
    }

    function countsText(counts) {
        const said = Object.keys(counts).filter(seat => counts[seat]).map(seat => `${Number(seat) === mySeat ? 'você' : esc(nickOf(Number(seat)))} ${counts[seat]}`);
        return said.length ? said.join(' · ') : 'nada no campo agora';
    }

    function paintWipe(force = false) {
        if (!sweep) return;
        const source = sweep.source ? findCardById(sweep.source) : null;
        if (sweep.source && !source) return closeWipe();
        if (!force) return;
        const modes = (sweep.opts && sweep.opts.modes) || [];
        const chosen = modes.filter(mode => sweep.picks.has(mode.i));
        const needX = !sweep.own && (chosen.length ? chosen : modes).some(mode => mode.x);
        const needN = sweep.own && ['damage', 'shrink'].includes(sweep.op);
        const oneSeat = !sweep.own && chosen.some(mode => mode.who === 'one');
        const chip = (on, attr, text, icon) => `<button type="button" class="pd-op ${on ? 'is-on' : ''}" ${attr} aria-pressed="${!!on}">${icon ? UI.icon(icon) : ''}<span>${text}</span></button>`;
        const field = (name, label, value) => `<div class="pd-field"><span>${label}</span><button type="button" data-step="-1" aria-label="Menos um">${UI.icon('minus')}</button><input type="number" inputmode="numeric" min="1" max="99" name="${name}" value="${value || ''}" aria-label="${label}"><button type="button" data-step="1" aria-label="Mais um">${UI.icon('plus')}</button></div>`;
        const ready = sweep.own ? sweep.op && sweep.kinds.size : chosen.length && (!oneSeat || sweep.seat !== null);
        sweep.root.innerHTML = `<div class="pd-head">${source ? `<div class="pd-pair">${thumb(source)}</div>` : UI.icon('broom')}<div><b>${source ? esc(source.name) : 'Limpar a mesa'}</b><span>Cada jogador confere as próprias cartas antes de perder.</span></div>
                <button type="button" class="pd-x" data-pd="close" aria-label="Fechar">${UI.icon('x')}</button></div>
            ${!sweep.opts ? '<p class="pd-note">Lendo a carta...</p>' : ''}
            ${sweep.own ? `${modes.length ? '' : '<p class="pd-note">O app não leu esta carta. O que sai do campo?</p>'}
                <div class="pd-ops">${SWEEP_OPS.map(op => chip(sweep.op === op, `data-sop="${op}"`, OPS[op][0], OPS[op][1])).join('')}</div>
                <div class="pd-ops"><span>O quê</span>${Object.keys(KINDS).map(kind => chip(sweep.kinds.has(kind), `data-kind="${kind}"`, KINDS[kind])).join('')}</div>
                <div class="pd-ops"><span>De quem</span>${chip(sweep.who === 'each', 'data-who="each"', 'De todos')}${chip(sweep.who === 'others', 'data-who="others"', 'Só dos outros')}</div>`
            : `<div class="pd-modes">${modes.map(mode => `<button type="button" class="pd-mode ${sweep.picks.has(mode.i) ? 'is-on' : ''}" data-mode="${mode.i}" aria-pressed="${sweep.picks.has(mode.i)}">
                    <i>${sweep.picks.has(mode.i) ? UI.icon('check') : ''}</i><span><b>${esc(mode.say)}</b><em>${mode.x && !sweep.x ? 'diga o valor de X' : countsText(mode.counts)}</em></span></button>`).join('')}</div>`}
            ${needX ? field('x', 'Valor de X', sweep.x) : ''}${needN ? field('n', sweep.op === 'damage' ? 'Quanto de dano' : 'Quanto (-N/-N)', sweep.n) : ''}
            ${oneSeat ? `<div class="pd-ops"><span>De quem</span>${(gameState.players || []).filter(player => player.is_alive !== false && player.seat_position !== mySeat).map(player => chip(sweep.seat === player.seat_position, `data-seat="${player.seat_position}"`, esc(player.nickname))).join('')}</div>` : ''}
            ${!sweep.own && chosen.some(mode => mode.loose) ? `<p class="pd-note is-warn">${UI.icon('warning-circle')}<span>O texto tem uma condição que o app não leu. Cada um ajusta as suas.</span></p>` : ''}
            <div class="pd-foot">${modes.length ? `<button type="button" class="pd-plain" data-pd="own">${sweep.own ? 'Voltar ao texto da carta' : 'Outra coisa'}</button>` : '<span></span>'}
                <button type="button" class="pd-main" data-pd="send" ${ready ? '' : 'disabled'}>Avisar a mesa</button></div>`;
    }

    let askX = 0;
    function setX(value) {
        sweep.x = value;
        clearTimeout(askX);
        askX = setTimeout(() => { if (sweep && sweep.source) sendAction('wipe_options', sweep.x ? { source_id: sweep.source, x: sweep.x } : { source_id: sweep.source }); }, 350);
    }

    function onWipeInput(e) {
        if (!sweep) return;
        const value = Math.min(99, Math.max(0, parseInt(e.target.value, 10) || 0)) || null;
        if (e.target.name === 'x') setX(value);
        else if (e.target.name === 'n') sweep.n = value;
    }

    function onWipeClick(e) {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button || !sweep) return;
        const data = button.dataset;
        if (data.step) {
            const input = button.closest('.pd-field').querySelector('input');
            const value = Math.min(99, Math.max(1, (parseInt(input.value, 10) || 0) + Number(data.step)));
            input.value = value;
            if (input.name === 'x') setX(value); else sweep.n = value;
            return;
        }
        if (data.mode) {
            const index = Number(data.mode), mode = sweep.opts.modes.find(item => item.i === index);
            if (sweep.picks.has(index)) sweep.picks.delete(index);
            else {
                if (!mode.modal) sweep.picks.clear();
                sweep.picks.add(index);
            }
        } else if (data.sop) sweep.op = data.sop;
        else if (data.kind) {
            if (sweep.kinds.has(data.kind)) sweep.kinds.delete(data.kind);
            else { if (['nonland', 'permanent'].includes(data.kind)) sweep.kinds.clear(); else { sweep.kinds.delete('nonland'); sweep.kinds.delete('permanent'); } sweep.kinds.add(data.kind); }
        } else if (data.who) sweep.who = data.who;
        else if (data.seat) sweep.seat = Number(data.seat);
        else if (data.pd === 'own') sweep.own = !sweep.own;
        else if (data.pd === 'close') return closeWipe();
        else if (data.pd === 'send') return sendWipe();
        paintWipe(true);
    }

    function sendWipe() {
        if (!sweep) return;
        const data = {};
        if (sweep.source) data.source_id = sweep.source;
        if (sweep.own) {
            if (!sweep.op || !sweep.kinds.size) return showToast('Diga o que sai do campo.');
            if (['damage', 'shrink'].includes(sweep.op) && !sweep.n) return showToast('Diga o número.');
            data.custom = { op: sweep.op, kinds: [...sweep.kinds], who: sweep.who };
            if (sweep.n) data.custom.n = sweep.n;
        } else {
            data.picks = [...sweep.picks];
            if (sweep.x) data.x = sweep.x;
            if (sweep.seat !== null) data.seat = sweep.seat;
            if (sweep.opts && sweep.opts.modes.some(mode => sweep.picks.has(mode.i) && mode.x) && !sweep.x) return showToast('Diga o valor de X.');
        }
        sendAction('wipe_start', data);
    }

    // ---------------------------------------------------------------- limpa-mesa: as minhas cartas
    let mine = null;         // { id, marks: Map, more, command, root }
    const opened = new Set();
    const myPart = wipe => { const part = (wipe.seats || {})[mySeat]; return part && !part.done ? part : null; };

    function closeMine() {
        if (mine) mine.root.remove();
        mine = null;
        if (tray) paintTray();
    }

    function showMine(id) {
        const wipe = wipes().find(item => item.id === id), part = wipe && myPart(wipe);
        if (!part || watching) return;
        closeAsk();
        closeWipe();
        closeMine();
        closeSheets();
        opened.add(id);
        const root = document.createElement('div');
        root.className = 'pd-box pd-ask pd-mine';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'O que sai do seu campo');
        document.body.appendChild(root);
        mine = { id, marks: new Map(part.items.map(item => [item.id, item.on])), more: false, command: true, root };
        root.addEventListener('click', onMineClick);
        root.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'Escape') closeMine(); });
        paintMine(true);
        paintTray();     // com o painel aberto, a bandeja nao repete o botao
    }

    // "Fica com ate 4 de poder e sacrifica o resto": quanto do limite ja foi usado com o que esta desmarcado
    function keepLine(part) {
        if (!part.keep || part.keep[0] === 'kinds') return '';
        const [kind, most] = part.keep;
        const kept = part.items.filter(item => !mine.marks.get(item.id) && myCard(item.id));
        const used = kind === 'power' ? kept.reduce((sum, item) => sum + (item.p || 0), 0) : kept.length;
        const over = used > most;
        const said = kind === 'power' ? `Ficam ${used} de poder. O limite é ${most}.` : `${used === 1 ? 'Fica' : 'Ficam'} ${used}. O limite é ${most}.`;
        return `<p class="pd-note ${over ? 'is-warn' : ''}">${UI.icon(over ? 'warning-circle' : 'check')}<span>${said}${over ? ' Marque mais cartas para sair.' : ''}</span></p>`;
    }

    function paintMine(force = false) {
        if (!watching) wipes().forEach(wipe => { if (myPart(wipe) && !opened.has(wipe.id) && !mine && !comp && !sweep) showMine(wipe.id); });
        if (!mine) return;
        const wipe = wipes().find(item => item.id === mine.id), part = wipe && myPart(wipe);
        if (!part) return closeMine();
        const items = new Map(part.items.map(item => [item.id, item]));
        const cards = part.items.map(item => myCard(item.id)).filter(Boolean);
        const others = fieldOf(mySeat).filter(card => !items.has(card.id) && !isSpell(card));
        const shown = cards.concat(mine.more ? others : others.filter(card => mine.marks.get(card.id)));
        const out = shown.filter(card => mine.marks.get(card.id));
        const missing = Object.keys(wipe.seats).filter(seat => !wipe.seats[seat].done && Number(seat) !== mySeat).map(seat => nickOf(Number(seat)));
        const sig = JSON.stringify([shown.map(card => [card.id, card.image_small, !!mine.marks.get(card.id)]), missing, mine.command, mine.more]);
        if (!force && mine.sig === sig) return;
        mine.sig = sig;
        const old = mine.root.querySelector('.pd-grid'), top = old ? old.scrollTop : 0;
        const leader = wipe.op !== 'bounce' && wipe.op !== 'tap' && out.some(card => card.is_commander);
        const verb = wipe.op === 'tap' ? 'viram' : 'saem';
        const label = !out.length ? (wipe.op === 'tap' ? 'Nada vira' : 'Nada sai') : out.length === 1 ? `Confirmar: 1 ${wipe.op === 'tap' ? 'vira' : 'sai'}` : `Confirmar: ${out.length} ${verb}`;
        mine.root.innerHTML = `<div class="pd-head"><div class="pd-pair">${thumb(wipe.src)}</div><div><b>${esc(wipe.src.name)}${wipe.by === mySeat ? '' : `, de ${esc(nickOf(wipe.by))}`}</b>
                <span>${esc(wipe.say)}. ${part.pick ? `Escolha ${part.pick}.` : part.keep ? 'Marcamos uma sugestão do que sai. Toque para trocar.' : 'Toque para marcar ou desmarcar.'}</span></div>
                <button type="button" class="pd-x" data-pd="close" aria-label="Ver a mesa">${UI.icon('caret-down')}</button></div>
            ${wipe.loose ? `<p class="pd-note is-warn">${UI.icon('warning-circle')}<span>O texto tem uma condição que o app não leu. Confira as marcadas.</span></p>` : ''}
            ${keepLine(part)}
            <div class="pd-grid">${shown.map(card => {
                const on = !!mine.marks.get(card.id), item = items.get(card.id);
                return `<button type="button" class="pd-card ${on ? 'is-out' : ''}" data-card="${esc(card.id)}" aria-pressed="${on}" title="${esc(card.name || 'Carta')}">${thumb(card)}<u>${on ? UI.icon(wipe.op === 'tap' ? 'arrow-clockwise' : 'x') : ''}</u><i>${esc(card.name || 'Carta')}</i>${item && item.note ? `<em>${esc(item.note)}</em>` : item && item.p !== undefined ? `<em>poder ${item.p}</em>` : ''}</button>`;
            }).join('')}</div>
            <div class="pd-ops">${others.length ? `<button type="button" class="pd-op is-more" data-pd="more">${mine.more ? 'Esconder as outras' : 'Mostrar as outras'}</button>` : ''}
                ${leader ? `<button type="button" class="pd-op ${mine.command ? 'is-on' : ''}" data-pd="command" aria-pressed="${mine.command}">${UI.icon('crown')}<span>Comandante para a zona de comando</span></button>` : ''}</div>
            <div class="pd-foot"><span>${missing.length ? `Também ${missing.length === 1 ? 'falta' : 'faltam'} ${esc(nextOf(missing))}.` : 'Só falta você.'}</span>
                <button type="button" class="pd-main" data-pd="confirm">${label}</button></div>`;
        const now = mine.root.querySelector('.pd-grid');
        if (now) now.scrollTop = top;
    }

    function onMineClick(e) {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button || !mine) return;
        const data = button.dataset;
        if (data.card) mine.marks.set(data.card, !mine.marks.get(data.card));
        else if (data.pd === 'more') mine.more = !mine.more;
        else if (data.pd === 'command') mine.command = !mine.command;
        else if (data.pd === 'close') { closeMine(); return paintTray(); }
        else if (data.pd === 'confirm') {
            const ids = fieldOf(mySeat).filter(card => mine.marks.get(card.id)).map(card => card.id);
            if (sendAction('wipe_confirm', { id: mine.id, ids, command: mine.command })) button.disabled = true;
            return;
        }
        paintMine(true);
    }

    function onWipeResult(action, result) {
        if (!result.success) {
            showToast(result.error || 'Não deu para fazer isso.');
            if (tray) { tray.dataset.html = ''; paintTray(); }
            if (action === 'wipe_confirm') paintMine(true);
            return;
        }
        if (action === 'wipe_start') {
            if (sweep && sweep.source) wiped.add(sweep.source);
            closeWipe();
        } else if (action === 'wipe_confirm') closeMine();
    }

    function rowWipe(wipe) {
        const missing = Object.keys(wipe.seats).filter(seat => !wipe.seats[seat].done).map(Number);
        const names = missing.map(seat => {
            const away = typeof awaySeconds === 'function' && seat !== mySeat ? awaySeconds(seat) : null;
            return seat === mySeat && !watching ? 'você' : esc(nickOf(seat)) + (away !== null && away > 5 ? ' (fora da mesa)' : '');
        });
        const starterAway = typeof awaySeconds === 'function' && wipe.by !== mySeat ? awaySeconds(wipe.by) : null;
        const canEnd = !watching && (wipe.by === mySeat || starterAway !== null && starterAway > 5);
        return `<li class="pd-row is-wipe"><div class="pd-pair">${thumb(wipe.src)}</div><div class="pd-tx"><p><b>${esc(wipe.src.name)}</b></p><span>${missing.length === 1 ? 'Falta' : 'Faltam'} ${nextOf(names)}</span></div>
            <div class="pd-acts">${!watching && myPart(wipe) && !(mine && mine.id === wipe.id) ? `<button type="button" class="pd-main" data-wipe="${wipe.id}">Conferir as minhas</button>` : ''}
            ${canEnd ? `<button type="button" class="pd-plain" data-wend="${wipe.id}">Encerrar sem esperar</button>` : ''}</div></li>`;
    }

    // ---------------------------------------------------------------- imposto da mesa (Rhystic Study, Smothering Tithe...)
    const taxes = () => gameState.taxes || [];
    const quietNames = () => ((gameState.tax_quiet || {})[mySeat] || []);
    const isBotSeat = seat => !!(((gameState.bot || {}).seats || {})[seat]);
    let taxBox = null, taxMore = null, taxFold = false, taxAt = '';
    let taxAuto = false, taxAsked = false;      // recolhido por falta de lugar; aberto de novo pela pessoa

    const EFFECTS = {
        draw: (owner, n) => `${owner} compra ${n}`,
        treasure: (owner, n) => `${owner} cria ${n} Tesouro${n === 1 ? '' : 's'}`,
        lose: (owner, n, payer) => `${payer} perde ${n} de vida`,
        other: () => 'aplicar o efeito à mão',
    };

    function taxRow(tax) {
        const payer = tax.payer === mySeat, total = tax.n * (tax.k || 1);
        const what = (tax.what || []).filter(name => name !== 'compra');
        const why = what.length ? what.slice(-2).map(esc).join(', ') : (tax.n > 1 ? `${tax.n} compras` : 'compra');
        const away = !payer && typeof awaySeconds === 'function' ? awaySeconds(tax.payer) : null;
        const cost = UI.mana(`{${esc(tax.cost)}}`);
        const effect = EFFECTS[tax.effect] || EFFECTS.other;
        const many = tax.n > 1;
        const some = many && taxMore && taxMore.id === tax.id;
        const goText = effect(payer ? esc(nickOf(tax.owner)) : 'você', total, payer ? 'você' : esc(nickOf(tax.payer)));
        const actions = some
            ? `<div class="pd-field"><span>Quantas ${payer ? 'você' : esc(nickOf(tax.payer))} pagou</span><button type="button" data-some="-1" aria-label="Menos uma">${UI.icon('minus')}</button><b>${taxMore.paid}</b><button type="button" data-some="1" aria-label="Mais uma">${UI.icon('plus')}</button><button type="button" class="pd-main" data-somego="${tax.id}">Pronto</button></div>`
            : `<div class="pd-acts"><button type="button" class="pd-plain" data-paid="${tax.id}">${payer ? (many ? 'Paguei todas' : 'Paguei') : 'Pagou'}</button>
                <button type="button" class="${payer ? 'pd-plain' : 'pd-main'}" data-go="${tax.id}" title="${goText}">${payer ? 'Pode' : (tax.effect === 'draw' ? `Comprar ${total}` : tax.effect === 'treasure' ? `Criar ${total}` : 'Não pagou')}</button>
                ${many ? `<button type="button" class="pd-plain" data-pick="${tax.id}">Só algumas</button>` : ''}
                ${payer ? `<button type="button" class="pd-x" data-quiet="${esc(tax.src.name)}" title="Não perguntar mais sobre ${esc(tax.src.name)}" aria-label="Não perguntar mais sobre ${esc(tax.src.name)}">${UI.icon('speaker-slash')}</button>` : ''}</div>`;
        const title = payer ? `Pagar ${cost}${many ? ` por ${tax.n}` : ''}?` : `${esc(nickOf(tax.payer))} paga ${cost}${many ? ` por ${tax.n}` : ''}?`;
        return `<li class="pd-taxrow">${thumb(tax.src)}<div class="pd-tx"><p><b>${title}</b></p><span>${esc(tax.src.name)}${payer ? `, de ${esc(nickOf(tax.owner))}` : ''} · ${why}</span><span>${payer ? 'Pode' : 'Se não'}: ${goText}${away !== null && away > 5 ? ' · fora da mesa' : ''}</span></div>${actions}</li>`;
    }

    function paintTax() {
        const mineNow = watching ? [] : taxes().filter(tax => tax.payer === mySeat && !quietNames().includes(tax.src.name));
        const owed = watching ? [] : taxes().filter(tax => tax.owner === mySeat && !isBotSeat(tax.payer));
        const count = mineNow.length + owed.length;
        if (!count) {
            if (taxBox) taxBox.remove();
            taxBox = null;
            taxMore = null;
            if (taxAuto) taxFold = false;
            taxAuto = taxAsked = false;
            return;
        }
        if (!taxBox) {
            taxBox = document.createElement('section');
            taxBox.className = 'pd-box pd-tax';
            taxBox.setAttribute('aria-label', 'Imposto da mesa');
            taxBox.addEventListener('click', onTaxClick);
            document.body.appendChild(taxBox);
        }
        const total = mineNow.concat(owed).reduce((sum, tax) => sum + tax.n, 0);
        const title = mineNow.length ? 'Você paga?' : 'Esperando pagarem';
        // uma pergunta por vez, para nao tapar o campo; a seta mostra a proxima
        const all = mineNow.concat(owed), at = Math.max(0, all.findIndex(tax => tax.id === taxAt));
        taxAt = all[at].id;
        const html = `<div class="pd-bars"><button type="button" class="pd-bar" data-pd="fold" aria-expanded="${!taxFold}">${UI.icon('coins')}<b>${title}</b>${taxFold ? `<em>${total}</em>` : all.length > 1 ? `<em>${at + 1} de ${all.length}</em>` : ''}${UI.icon(taxFold ? 'caret-up' : 'caret-down')}</button>${!taxFold && all.length > 1 ? `<button type="button" class="pd-x" data-pd="next" title="Próxima pergunta" aria-label="Próxima pergunta">${UI.icon('caret-right')}</button>` : ''}</div>
            ${taxFold ? '' : `<ul>${taxRow(all[at])}</ul>`}`;
        if (taxBox.dataset.html === html) return;
        const list = taxBox.querySelector('ul'), top = list ? list.scrollTop : 0;
        taxBox.innerHTML = html;
        taxBox.dataset.html = html;
        const now = taxBox.querySelector('ul');
        if (now) now.scrollTop = top;
    }

    function onTaxClick(e) {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button) return;
        const data = button.dataset;
        const find = id => taxes().find(tax => tax.id === id);
        let ok = null;
        if (data.pd === 'fold') { taxAsked = taxFold; taxAuto = false; taxFold = !taxFold; paintTax(); return arrange(); }
        if (data.pd === 'next') {
            const all = taxes().filter(tax => tax.payer === mySeat && !quietNames().includes(tax.src.name)).concat(taxes().filter(tax => tax.owner === mySeat && !isBotSeat(tax.payer)));
            taxAt = (all[(all.findIndex(tax => tax.id === taxAt) + 1) % all.length] || {}).id;
            taxMore = null;
            paintTax();
            return arrange();
        }
        if (data.pick) { taxMore = { id: data.pick, paid: 1 }; return paintTax(); }
        if (data.some) {
            const tax = find(taxMore.id);
            taxMore.paid = Math.min(tax ? tax.n : 1, Math.max(0, taxMore.paid + Number(data.some)));
            return paintTax();
        }
        if (data.quiet) {
            if (sendAction('tax_quiet', { name: data.quiet })) showToast(`${data.quiet}: a mesa não pergunta mais. Para voltar, use o menu da carta.`, false, 4500);
            return;
        }
        const tax = find(data.paid || data.go || data.somego);
        if (!tax) return paintTax();
        if (data.paid) ok = sendAction('tax_paid', { id: tax.id, n: tax.n });
        else if (data.go) ok = sendAction('tax_go', { id: tax.id, n: tax.n });
        else ok = taxMore.paid >= tax.n ? sendAction('tax_paid', { id: tax.id, n: tax.n }) : sendAction('tax_go', { id: tax.id, n: tax.n, paid: taxMore.paid });
        if (ok) button.closest('li').querySelectorAll('button').forEach(el => { el.disabled = true; });
    }

    // ---------------------------------------------------------------- menu e folha da carta
    let menuCard = null;
    const cardMenuBase = showBattlefieldContextMenu;
    showBattlefieldContextMenu = function (e, card, isMe = false) {
        menuCard = watching || selectedCards.has(card.id) && selectedCards.size > 1 ? null : card;
        try { return cardMenuBase(e, card, isMe); } finally { menuCard = null; }
    };
    const menuBase = showContextMenu;
    showContextMenu = function (e, items, openUpward = false) {
        if (menuCard && Array.isArray(items)) items = items.slice(0, 1).concat(menuItems(menuCard), items.slice(1));
        return menuBase(e, items, openUpward);
    };

    // `short`: a folha do celular so oferece a limpeza de quem limpa; o resto fica em "Mais..."
    function menuItems(card, short = false) {
        const now = inField(card.id);
        if (!now) return [];
        if (now.controller_seat !== mySeat) {
            const items = isSpell(now) ? [] : [{ label: 'Pedir algo nesta carta...', icon: 'crosshair', action: `PD.ask({target:'${now.id}'}); hideContextMenu();` }];
            if (quietNames().includes(now.name)) items.push({ label: 'Voltar a perguntar se eu pago', icon: 'speaker-high', action: `PD.hear('${now.id}'); hideContextMenu();` });
            return items;
        }
        const can = canOf(now.id), items = [];
        // contra a maquina o assistente ja aplica no bot (AS.contra): aqui so quando ha outra pessoa na mesa
        const bots = Object.keys(((gameState.bot || {}).seats) || {}).map(Number);
        const alone = typeof AS !== 'undefined' && AS.on('triggers') && gameState.players.every(player => player.seat_position === mySeat || bots.includes(player.seat_position));
        if (can.includes('a') && !alone) items.push({ label: 'Usar na carta de outro...', icon: 'crosshair', action: `PD.ask({source:'${now.id}'}); hideContextMenu();` });
        if (can.includes('w') || isSpell(now) && !short) items.push({ label: 'Limpar a mesa...', icon: 'broom', action: `PD.wipe('${now.id}'); hideContextMenu();` });
        return items;
    }

    function decorateSheet() {
        const sheet = document.querySelector('.tq-sheet.show[data-kind="card"]');
        if (!sheet || watching || sheet.querySelector('.pd-sheet-row') || typeof TQ === 'undefined' || !TQ.st) return;
        const open = TQ.st.sheet;
        if (!open || open.kind !== 'card' || open.zone !== 'battlefield') return;
        const card = findCardById(open.id), acts = sheet.querySelector('.tq-acts');
        const items = card ? menuItems(card, true) : [];
        if (!items.length || !(acts || sheet.querySelector('.tq-card'))) return;
        const html = `<div class="as-sheet-row pd-sheet-row">${items.map(item => `<button type="button" onclick="${item.action}">${UI.icon(item.icon)}<span>${item.label.replace('...', '')}</span></button>`).join('')}</div>`;
        if (acts) acts.insertAdjacentHTML('beforebegin', html);
        else sheet.querySelector('.tq-card').insertAdjacentHTML('afterend', html);
    }

    let sheetWatched = null;
    function watchSheet() {
        const sheet = document.querySelector('.tq-sheet');
        if (!sheet || sheet === sheetWatched) return;
        sheetWatched = sheet;
        new MutationObserver(() => { try { decorateSheet(); } catch (err) { console.error(err); } })
            .observe(sheet, { childList: true, attributes: true, attributeFilter: ['class', 'data-kind'] });
    }

    // ---------------------------------------------------------------- respostas do servidor e desenho
    const handleMessageBase = handleMessage;
    handleMessage = function (data) {
        // a pergunta do imposto ja mostra ao dono o que o lembrete do assistente diria: um aviso so
        if (data && data.type === 'game_state' && data.state && Array.isArray(data.state.assist_rem) && (data.state.taxes || []).length) {
            const open = new Set(data.state.taxes.filter(tax => tax.owner === mySeat).map(tax => tax.src.id));
            data.state.assist_rem = data.state.assist_rem.filter(item => !(open.has(item.obj) && /\bpays?\b/i.test(item.text || '')));
        }
        handleMessageBase(data);
        try {
            if (!data || data.type !== 'action_result' || !data.result) return;
            const result = data.result;
            if (data.action === 'ask_options') { if (result.success) onOptions(result); else if (comp) { showToast(result.error); closeAsk(); } }
            else if (data.action === 'wipe_options') { if (result.success) onWipeOptions(result); else if (sweep) { showToast(result.error); closeWipe(); } }
            else if (/^wipe_/.test(data.action)) onWipeResult(data.action, result);
            else if (/^tax_/.test(data.action)) { if (!result.success) { showToast(result.error); if (taxBox) { taxBox.dataset.html = ''; paintTax(); } } }
            else if (data.action === 'undo' && result.success) wiped.clear();
            else if (data.action === 'resolve_spell' && result.success) onResolved(result.resolved);
            else if (/^ask_/.test(data.action)) {
                if (!result.success) { showToast(result.error || 'Não deu para fazer isso.'); if (tray) { tray.dataset.html = ''; paintTray(); } }
                else if (data.action === 'ask_send') {
                    closeAsk();
                    const bots = result.answers || [];
                    if (bots.length) showToast(bots.map(item => `${nickOf(item.seat)}: ${item.said}`).join('. ') + '.', false, 4500);
                    else showToast(result.asks.length > 1 ? 'Pedidos enviados.' : 'Pedido enviado.', false);
                }
            }
        } catch (err) { console.error(err); }
    };

    cfAfterRender.push(function () {
        if (!gameState || !gameState.zones_data) return;
        onArrivals();
        news();
        drawTags();
        paintTray();
        paintAsk();
        paintWipe();
        paintMine();
        paintTax();
        watchSheet();
        arrange();
        setTimeout(arrange, 0);     // de novo depois da faixa do Resolver, que e desenhada em seguida
    });
    setInterval(arrange, 400);     // a mao, a faixa e os controles do bot mudam sem a mesa redesenhar
    window.addEventListener('resize', () => setTimeout(() => {
        // girou o aparelho: o que foi recolhido por falta de lugar tenta abrir de novo
        if (trayAuto && tray) { folded = trayAuto = false; paintTray(); }
        if (taxAuto && taxBox) { taxFold = taxAuto = false; paintTax(); }
        arrange();
    }, 0));

    return { ask: openAsk, wipe: openWipe, hear: id => { const card = inField(id); if (card) sendAction('tax_quiet', { name: card.name, on: false }); }, dropTarget: el => dropTarget({ target: el }) };
})();
