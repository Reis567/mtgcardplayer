/* DUELO: o combate entre pessoas (o servidor e game/duelo.py). Carregado depois do bot.js, que desenha o painel de
   bloqueio e o resumo; aqui ficam o passo do meio (os dois conferem a MESMA conta antes de ela valer), atacar
   planeswalker e batalha, a marca de incitada e a preferencia de cada um.

   Nada muda na mesa ate os dois confirmarem. Quem nao quer usar resolve a mao, e quem espera nunca fica preso. */
const DU = (function () {
    'use strict';
    const esc = escapeHtml;
    const watching = typeof IS_SPECTATOR !== 'undefined' && IS_SPECTATOR;
    const nick = seat => (findPlayerBySeat(Number(seat)) || {}).nickname || 'O outro jogador';
    const state = () => (gameState && gameState.duelo) || {};
    const fieldOf = seat => (((gameState.zones_data || {})[seat] || {}).battlefield || []);
    const shortName = name => String(name || '').split(',')[0];      // "Liliana, Dreadhorde General" -> "Liliana"
    const front = card => String((card && card.type_line) || '').split(' // ')[0];
    const bots = () => Object.keys(((gameState.bot || {}).seats) || {}).map(Number);
    const people = () => gameState.players.filter(player => !bots().includes(player.seat_position));

    // ---------------------------------------------------------------- a preferencia (guardada neste aparelho e na partida)
    const WAYS = [['ask', 'Me perguntar', 'Você confere a conta antes de ela valer'],
        ['quick', 'Aplicar direto', 'Quem defende confirma os bloqueios e a conta já vale, sem esperar você'],
        ['hand', 'Sempre à mão', 'Quando atacarem você, nada de painel: cada um ajusta a vida e as cartas']];
    const myWay = () => ((state().ways || {})[mySeat]) || 'ask';
    let wayAsked = false;

    function setWay(way) {
        if (watching || !WAYS.some(one => one[0] === way)) return;
        try { localStorage.setItem('mesa:duelo', way); } catch (err) { /* vale so nesta partida */ }
        if (myWay() !== way) sendAction('duel_way', { way });
        if (state().ways) state().ways[mySeat] = way;
    }

    function wayHtml() {
        if (watching || people().length < 2) return '';
        const now = myWay();
        return `<div class="bt-way du-way" role="group" aria-label="Combate entre pessoas"><span>Combate entre pessoas</span>${WAYS.map(([key, name]) =>
            `<button type="button" data-act="duel-way" data-to="${key}" aria-pressed="${now === key}" class="${now === key ? 'is-on' : ''}">${name}</button>`).join('')}<small>${WAYS.find(one => one[0] === now)[2]}.</small></div>`;
    }

    // Quem ataca vai conferir a conta? (senao a confirmacao do defensor ja aplica)
    function attackerWaits(combat) {
        return ((state().ways || {})[combat.attacker_seat] || 'ask') === 'ask';
    }

    // ---------------------------------------------------------------- pedacos de texto que o combate com bot nao tem
    // veneno, vida perdida e o que os planeswalkers e batalhas levam. Serve a previa (camelCase) e o resumo do servidor.
    function extraText(out, mine) {
        const said = [];
        if (out.poison) said.push(`${mine ? 'Você recebe' : 'Mais'} <b>${Number(out.poison)}</b> de veneno${out.poison_total ? ` (total ${Number(out.poison_total)})` : ''}.`);
        if (out.drained) said.push(`Mais <b>${Number(out.drained)}</b> de vida perdida.`);
        (out.struck || []).forEach(one => {
            const word = one.kind === 'loyalty' ? 'lealdade' : 'defesa';
            said.push(one.before === null || one.before === undefined ? `<b>${esc(shortName(one.name))}</b> leva ${Number(one.amount)} (sem marcador de ${word}: ajuste à mão).`
                : `<b>${esc(shortName(one.name))}</b>: ${word} ${Number(one.before)} para ${Number(one.left)}${Number(one.left) === 0 ? (one.kind === 'loyalty' ? ', sai do campo' : ', derrotada: exile e use o outro lado') : ''}.`);
        });
        return said.length ? ' ' + said.join(' ') : '';
    }

    // ---------------------------------------------------------------- a doca
    function dock(list) {
        return (list || []).map(one => {
            const mine = BT.kit.inDuel(one), a = Number(one.attacker_seat), d = Number(one.defender_seat), key = esc(one.key || '');
            if (!one.deal) {
                if (mine && d === mySeat) return '';          // o botao "Bloquear" ja chama
                const live = `<span class="bt-live is-wait" title="${esc(nick(d))} ainda não respondeu ao ataque${mine ? '' : ' de ' + esc(nick(a))}">${UI.icon('hourglass')}<span class="bt-live-tx"><b>${esc(nick(d))}</b><small>escolhe bloqueios</small></span></span>`;
                return live + (mine ? `<button type="button" class="bt-btn" data-bt="duel-hand" data-key="${key}" title="Não esperar: o ataque continua marcado e vocês ajustam a vida e as cartas na mesa">${UI.icon('hand-palm')}<span>Seguir à mão</span></button>` : '');
            }
            const ok = one.deal.ok || [];
            if (mine && !ok.includes(mySeat)) return `<button type="button" class="bt-btn is-alert" data-bt="deal" data-key="${key}" title="Ver a conta do combate e confirmar">${UI.icon('sword')}<span>Conferir combate</span></button>`;
            const wait = [a, d].filter(seat => !ok.includes(seat)).map(nick).join(' e ');
            return `<button type="button" class="bt-btn du-wait" data-bt="deal" data-key="${key}" title="Ver a conta do combate">${UI.icon('hourglass')}<span class="bt-live-tx"><b>${esc(wait || nick(a))}</b><small>confere o combate</small></span></button>`;
        }).join('');
    }

    function byHand(key) {
        const one = combats().find(item => item.key === key);
        if (one) sendAction('duel_hand', { combat_id: one.id });
    }

    function combats() {
        return ((gameState.gente && gameState.gente.combats) || []).concat(state().combats || []);
    }

    // ---------------------------------------------------------------- conferir a conta
    const firstSeen = {};     // quando esta tela viu a conta parar de mudar (o relogio do aparelho pode estar errado)

    function waited(fight) {
        const deal = fight.combat.deal, key = fight.key + ':' + deal.at;
        if (!firstSeen[key]) firstSeen[key] = Date.now();
        return Math.max(0, Math.ceil(Number(deal.wait || 30) + 1 - (Date.now() - firstSeen[key]) / 1000));
    }

    const unitsOf = deal => (deal.rows || []).reduce((all, row) => all.concat([row], row.blockers || []), []);

    // O lapis debaixo da linha da criatura que esta sendo ajustada
    function editorFor(row) {
        const fight = BT.state().fight;
        const unit = [row].concat(row.blockers || []).find(one => fight && one.id === fight.editing);
        if (!unit) return '';
        const pt = (fight.sent || {})[unit.id] || [Number(unit.power), Number(unit.toughness)], now = (gameState.pt || {})[unit.id] || {};
        const base = { power: now.p !== undefined ? now.p : unit.power, toughness: now.t !== undefined ? now.t : unit.toughness, ptNote: unit.pt_note || '' };
        return `<div class="du-edit"><b>${esc(unit.name)}</b>${BT.kit.ptEditor({ id: unit.id, power: pt[0], toughness: pt[1], adjusted: !!(fight.combat.deal.pt || {})[unit.id] }, base)}</div>`;
    }

    function dealHtml(fight) {
        const one = fight.combat, deal = one.deal, mine = BT.kit.inDuel(one), ok = deal.ok || [];
        const a = Number(one.attacker_seat), d = Number(one.defender_seat), other = mine && a === mySeat ? d : a;
        const done = mine && ok.includes(mySeat), others = [a, d].filter(seat => !ok.includes(seat) && seat !== mySeat);
        const title = !mine ? `${nick(a)} ataca ${nick(d)}` : a === mySeat ? `Você ataca ${nick(d)}` : `${nick(a)} ataca você`;
        const again = mine && !done && (deal.was_ok || []).includes(mySeat);
        const chips = [a, d].map(seat => `<span class="du-who${ok.includes(seat) ? ' is-ok' : ''}">${UI.icon(ok.includes(seat) ? 'check-circle' : 'hourglass')}${mine && seat === mySeat ? 'Você' : esc(nick(seat))}: ${ok.includes(seat) ? 'confirmou' : 'confere'}</span>`).join('');
        const dead = (deal.dead || []).map(item => item.name);
        const left = done && d === mySeat ? waited(fight) : 0;
        const player = findPlayerBySeat(other);
        return `
            <div class="bt-head">
                ${player ? BT.kit.avatarHtml(player, 'md') : ''}
                <div class="bt-title"><div class="bt-kicker">Conferir o combate</div><h3>${esc(title)}</h3></div>
                ${BT.kit.cornerTools()}
                <button type="button" class="bt-x" data-act="min" aria-label="Recolher para olhar a mesa" title="Recolher para olhar a mesa e jogar (o combate continua esperando)">${UI.icon('minus')}</button>
            </div>
            <div class="bt-body">
                <div class="du-whos">${chips}</div>
                ${again ? `<p class="bt-warn">${UI.icon('warning')}<span>A conta mudou depois da sua confirmação. Confira de novo.</span></p>` : ''}
                ${(deal.rows || []).length ? `<ul class="bt-res du-rows">${BT.kit.resultRowsHtml(deal, true, mine)}</ul>` : `<p class="bt-note">${UI.icon('info')}<span>Nenhum atacante sobrou.</span></p>`}
                ${(deal.rows || []).filter(row => row.warning).map(row => `<p class="bt-warn">${UI.icon('warning')}<span>${esc(String(row.warning).replace(/\.$/, ''))}. ${esc(nick(d))} confirmou o bloqueio assim mesmo.</span></p>`).join('')}
                <p class="bt-fine">${UI.icon('info')}<span>${mine ? 'Nada mudou na mesa ainda. Vai usar um truque? Recolha este painel e jogue: a conta se refaz sozinha. O que a mesa não calcula, acerte no lápis.' : 'Nada mudou na mesa ainda: a conta só vale quando os dois confirmarem.'}</span></p>
                ${mine ? wayHtml() : ''}
            </div>
            <div class="bt-foot">
                ${BT.kit.resultSumHtml(deal, true)}
                ${dead.length ? `<p class="bt-fine">${UI.icon('skull')}<span>Se confirmarem, morrem: <b>${esc(dead.join(', '))}</b>. Cada um manda embora as suas.</span></p>` : ''}
                ${fight.error ? `<p class="bt-warn is-error">${UI.icon('warning-circle')}<span>${esc(fight.error)}</span></p>` : ''}
                ${!mine ? '' : `<div class="bt-acts">
                    <button type="button" class="bt-btn" data-act="deal-hand" ${fight.busy ? 'disabled' : ''} title="Largar a conta: vocês ajustam a vida e as cartas na mesa">${UI.icon('hand-palm')}<span>Resolver à mão</span></button>
                    ${d === mySeat ? `<button type="button" class="bt-btn" data-act="deal-back" ${fight.busy ? 'disabled' : ''}>${UI.icon('shield')}<span>Mudar bloqueios</span></button>` : ''}
                    ${done ? (d === mySeat ? `<button type="button" class="bt-btn is-main" data-act="deal-alone" ${left || fight.busy ? 'disabled' : ''} title="${esc(nick(a))} não respondeu: como quem perde é você, dá para aplicar sozinho">${UI.icon('hourglass')}<span>${left ? `Esperando ${esc(nick(a))} (${left})` : 'Aplicar sem esperar'}</span></button>`
                            : `<button type="button" class="bt-btn is-main" disabled>${UI.icon('hourglass')}<span>Esperando ${esc(others.map(nick).join(', '))}</span></button>`)
                        : `<button type="button" class="bt-btn is-main" data-act="deal-ok" ${fight.busy ? 'disabled' : ''}>${UI.icon('check')}<span>${others.length ? 'Confirmar a conta' : 'Aplicar o combate'}</span><kbd>Enter</kbd></button>`}
                </div>`}
            </div>`;
    }

    function send(fight, action, extra) {
        if (!fight || fight.busy || !sendAction(action, Object.assign({ combat_id: fight.key }, extra))) return false;
        fight.busy = true;
        fight.busyAt = Date.now();
        fight.error = '';
        BT.kit.paintFight();
        return true;
    }

    function confirm(fight) {
        const deal = fight.combat.deal;
        if (!BT.kit.inDuel(fight.combat) || (deal.ok || []).includes(mySeat) || fight.busy) return;
        const go = () => { const now = BT.state().fight; if (now && now.kind === 'deal') { now.wantTuck = true; send(now, 'duel_ok', { sig: deal.sig }); } };
        if (deal.lethal && Number(fight.combat.defender_seat) === mySeat) {
            askConfirm('Esse combate tira você da partida', 'Se a conta valer como está, você perde. Tem resposta? Volte e jogue antes de confirmar.', 'Confirmar mesmo assim', true).then(ok => { if (ok) go(); });
        } else go();
    }

    // Cliques do painel de conferir. true = ja tratei
    function click(act, el, fight) {
        if (act === 'min') return false;
        if (act === 'deal-ok') confirm(fight);
        else if (act === 'deal-alone') send(fight, 'duel_ok', { sig: fight.combat.deal.sig, alone: true });
        else if (act === 'deal-back') send(fight, 'duel_back');
        else if (act === 'deal-hand') send(fight, 'duel_hand');
        else if (act === 'edit') { fight.editing = fight.editing === el.dataset.id ? null : el.dataset.id; BT.kit.paintFight(); }
        else if (act === 'pt' || act === 'pt-keep') {
            const id = act === 'pt' ? el.closest('.bt-edit').dataset.id : el.dataset.id;
            const unit = unitsOf(fight.combat.deal).find(one => one.id === id);
            if (!unit) return true;
            fight.sent = fight.sent || {};
            const now = fight.sent[id] || [Number(unit.power), Number(unit.toughness)], step = act === 'pt' ? Number(el.dataset.step) : 0;
            fight.sent[id] = el.dataset.which === 'p' ? [Math.max(0, now[0] + step), now[1]] : [now[0], now[1] + step];
            clearTimeout(fight.ptTimer);       // varios toques seguidos viram um ajuste so
            fight.ptTimer = setTimeout(() => { sendAction('duel_adjust', { combat_id: fight.key, pt: fight.sent }); }, 350);
            BT.kit.paintFight();
        } else if (act === 'pt-reset') { if (fight.sent) delete fight.sent[el.dataset.id]; sendAction('duel_adjust', { combat_id: fight.key, reset: el.dataset.id }); }
        else return false;
        return true;
    }

    // A mesa mudou com o painel aberto
    function settled(fight) {
        const deal = fight.combat.deal, pt = deal.pt || {};
        Object.keys(fight.sent || {}).forEach(id => { if (String(pt[id]) === String(fight.sent[id])) delete fight.sent[id]; });
        const done = (deal.ok || []).includes(mySeat);
        if (done && fight.wantTuck) { fight.wantTuck = false; BT.kit.minimize(); }      // confirmei: a mesa volta, o botao fica na doca
        fight.busy = false;
        fight.error = '';
    }

    // Respostas do servidor. true = era minha
    function onResult(data) {
        if (data.action === 'declare_attack') {
            const said = (data.result.success && data.result.notices) || [];
            if (said.length) showToast(said.slice(0, 3).join('. ') + '.', false, 5200);
            return true;
        }
        if (!/^duel_(ok|back|hand|adjust|goad|way)$/.test(data.action || '')) return false;
        const fight = BT.state().fight;
        if (fight && fight.kind === 'deal') fight.busy = false;
        if (data.result.success) return true;
        if (fight && fight.kind === 'deal' && data.result.code !== 'gone') {
            fight.wantTuck = false;
            fight.error = data.result.error || 'A mesa recusou. Tente de novo.';
            BT.kit.paintFight();
        } else {
            if (fight && fight.kind === 'deal') BT.kit.closeFight();
            showToast(data.result.error || 'A mesa recusou.', data.result.code !== 'gone');
        }
        return true;
    }

    setInterval(() => {      // a contagem de "Aplicar sem esperar"
        const now = BT.state();
        if (now.fight && now.fight.kind === 'deal' && !now.minimized && (now.fight.combat.deal.ok || []).includes(mySeat)) BT.kit.paintFight();
    }, 1000);

    // ---------------------------------------------------------------- atacar planeswalker e batalha
    // O que da para atacar "em" um jogador: os planeswalkers dele e as batalhas que ele protege (qualquer uma: a mesa nao sabe o protetor)
    function preys(seat) {
        const out = fieldOf(seat).filter(card => !card.is_face_down && /Planeswalker/.test(front(card))).map(card => ({ id: card.id, name: card.name.split(' // ')[0], kind: 'loyalty', seat }));
        gameState.players.forEach(player => fieldOf(player.seat_position).forEach(card => {
            if (!card.is_face_down && /Battle/.test(front(card))) out.push({ id: card.id, name: card.name.split(' // ')[0], kind: 'defense', seat: player.seat_position });
        }));
        return out;
    }

    function declare(cardId, seat, at) {
        hideContextMenu();
        const mine = new Set(fieldOf(mySeat).map(card => card.id));
        const ids = (cardId ? [cardId] : [...selectedCards]).filter(id => mine.has(id));
        if (!ids.length || !sendAction('declare_attack', { object_ids: ids, target_seat: seat, target_object: at })) return;
        if (!cardId) { selectedCards.clear(); updateCardSelectionVisual(); }
    }

    const rivals = () => gameState.players.filter(player => player.seat_position !== mySeat && player.is_alive);
    const attackItemsBase = cfAttackItems;
    cfAttackItems = function (card, isMultiSelect, countLabel) {
        const items = attackItemsBase(card, isMultiSelect, countLabel), foes = rivals();
        // um oponente so, com planeswalker ou batalha na mesa: o item direto vira a lista de alvos
        if (items.length && foes.length === 1 && !items[0].submenu && preys(foes[0].seat_position).length) {
            items[0] = { label: `Atacar${countLabel}`, submenu: true, icon: 'sword', action: `showAttackMenu(event, ${isMultiSelect ? 'null' : `'${card.id}'`});` };
        }
        return items;
    };
    showAttackMenu = function (e, cardId) {
        e.stopPropagation();
        const arg = cardId ? `'${cardId}'` : 'null', items = [];
        rivals().forEach(player => {
            const seat = Number(player.seat_position), name = escapeHtml(player.nickname);
            items.push({ label: `Atacar ${name}`, icon: 'sword', action: `declareAttack(${arg}, ${seat});` });
            preys(seat).filter(one => one.kind === 'loyalty' || one.seat !== seat || rivals().length === 1).forEach(one => {
                items.push({ label: `${escapeHtml(one.name)} (${one.kind === 'loyalty' ? 'de' : 'protege'} ${name})`, icon: 'target', action: `declareAttack(${arg}, ${seat}, '${one.id}');` });
            });
        });
        if (items.length) showContextMenu(e, items);
    };

    // ---------------------------------------------------------------- incitar
    const goaders = id => (state().goad || {})[id] || [];
    const isCreature = card => rowOf(card) === 'creatures' || /creature/i.test(front(card));

    function goad(id, on) {
        hideContextMenu();
        if (typeof TQ !== 'undefined' && TQ.closeSheet && document.querySelector('.tq-sheet.show')) TQ.closeSheet();
        sendAction('duel_goad', { object_id: id, on });
    }

    function menuItems(card) {
        if (watching || !BT.kit.playing()) return [];
        const now = gameState.players.reduce((found, player) => found || fieldOf(player.seat_position).find(one => one.id === card.id), null);
        if (!now) return [];
        const mine = Number(now.controller_seat) === mySeat, by = goaders(now.id);
        if (mine) return by.length ? [{ label: 'Tirar a marca de incitada', icon: 'megaphone', action: `DU.goad('${now.id}', false);` }] : [];
        if (by.includes(mySeat)) return [{ label: 'Tirar a marca de incitada', icon: 'megaphone', action: `DU.goad('${now.id}', false);` }];
        return isCreature(now) ? [{ label: 'Incitar (tem de atacar)', icon: 'megaphone', action: `DU.goad('${now.id}', true);` }] : [];
    }

    let menuCard = null;
    const cardMenuBase = showBattlefieldContextMenu;
    showBattlefieldContextMenu = function (e, card, isMe = false) {
        menuCard = watching || (selectedCards.has(card.id) && selectedCards.size > 1) ? null : card;
        try { return cardMenuBase(e, card, isMe); } finally { menuCard = null; }
    };
    const menuBase = showContextMenu;
    showContextMenu = function (e, items, openUpward = false) {
        if (menuCard && Array.isArray(items)) { const mine = menuItems(menuCard); if (mine.length) items = items.slice(0, 1).concat(mine, items.slice(1)); }
        return menuBase(e, items, openUpward);
    };

    function decorateSheet() {
        const sheet = document.querySelector('.tq-sheet.show[data-kind="card"]');
        if (!sheet || sheet.querySelector('.du-sheet-row') || typeof TQ === 'undefined' || !TQ.st || !TQ.st.sheet || TQ.st.sheet.zone !== 'battlefield') return;
        const card = findCardById(TQ.st.sheet.id), items = card ? menuItems(card) : [], after = sheet.querySelector('.tq-acts') || sheet.querySelector('.tq-card');
        if (!items.length || !after) return;
        after.insertAdjacentHTML(after.classList.contains('tq-acts') ? 'beforebegin' : 'afterend',
            `<div class="as-sheet-row du-sheet-row">${items.map(item => `<button type="button" onclick="${item.action}">${UI.icon(item.icon)}<span>${item.label}</span></button>`).join('')}</div>`);
    }
    let sheetWatched = null;
    function watchSheet() {
        const sheet = document.querySelector('.tq-sheet');
        if (!sheet || sheet === sheetWatched) return;
        sheetWatched = sheet;
        new MutationObserver(() => { try { decorateSheet(); } catch (err) { console.error(err); } }).observe(sheet, { childList: true, attributes: true, attributeFilter: ['class', 'data-kind'] });
    }

    // ---------------------------------------------------------------- na mesa: o selo diz o planeswalker, e a marca de incitada
    function paintCards() {
        document.querySelectorAll('.card .du-goad').forEach(el => el.remove());
        Object.keys(state().goad || {}).forEach(id => {
            const el = fieldCardEl(id), by = goaders(id).map(nick);
            if (!el || !by.length) return;
            const tag = document.createElement('span');
            tag.className = 'du-goad';
            tag.title = `Incitada por ${by.join(' e ')}: tem de atacar, e outro jogador se puder`;
            tag.innerHTML = UI.icon('megaphone') + '<span>Incitada</span>';
            el.appendChild(tag);
        });
        Object.entries(state().at || {}).forEach(([id, prey]) => {
            const el = fieldCardEl(id), text = el && el.querySelector('.cf-atk span');
            if (text) { text.textContent = shortName(prey.name); text.parentNode.title = 'Ataca ' + prey.name; }
        });
    }

    cfAfterRender.push(function () {
        watchSheet();
        paintCards();
        if (!wayAsked && !watching && state().ways && gameState.status !== 'finished') {      // a escolha guardada neste aparelho vale na mesa nova
            wayAsked = true;
            let kept = '';
            try { kept = localStorage.getItem('mesa:duelo') || ''; } catch (err) { /* sem memoria neste aparelho */ }
            if (kept && kept !== myWay() && WAYS.some(one => one[0] === kept)) sendAction('duel_way', { way: kept });
        }
    });

    return { shortName, dock, dealHtml, editorFor, extraText, wayHtml, setWay, attackerWaits, byHand, click, confirm, settled, onResult, preys, declare, goad, menuItems };
})();

// A mesa pode ter chegado entre um script e outro
if (typeof gameState !== 'undefined' && gameState) cfAfterRender.forEach(paint => { try { paint(); } catch (err) { console.error(err); } });
