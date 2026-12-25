/* BONUS: anexar sem esforco (auras e equipamentos) e o poder/resistencia de agora na carta.

   Carregado depois do script da partida (game.html) e do assistentes.js; usa o que eles ja tem:
   gameState, mySeat, sendAction, findCardById, fieldCardEl, stackCards, cfAfterRender, UI...
   O vinculo e o de sempre (acao 'attach', gameState.attachments): aqui a mesa so passa a pedir. */
const BN = (function () {
    'use strict';

    const esc = escapeHtml;
    const watching = typeof IS_SPECTATOR !== 'undefined' && IS_SPECTATOR;

    // ---------------------------------------------------------------- leitura da carta
    const typeOf = card => String((card && card.type_line) || '').split(' // ')[0];
    const isAura = card => /\bAura\b/.test(typeOf(card));
    const isEquip = card => /\bEquipment\b/.test(typeOf(card));
    const isFort = card => /\bFortification\b/.test(typeOf(card));
    const isCreature = card => !!card && (!!card.is_face_down || /\bCreature\b/i.test(typeOf(card)));
    const hostOf = id => ((gameState && gameState.attachments) || {})[id] || null;
    const seats = () => (gameState.players || []).map(player => player.seat_position);
    const fieldOf = seat => ((gameState.zones_data[seat] || {}).battlefield || []);
    const myCard = id => fieldOf(mySeat).find(card => card.id === id) || null;
    const nickOf = seat => ((gameState.players || []).find(player => player.seat_position === seat) || {}).nickname || '';

    function enchantLine(card) {
        const line = String(card.oracle_text || '').split('\n').find(text => /^Enchant /.test(text.trim()));
        return line ? line.replace(/\([^)]*\)/g, '').trim().slice(8) : '';
    }

    // Aura presa a um jogador (Curses): nao ha carta para anexar
    const onPlayer = card => /^(player|opponent)\b/i.test(enchantLine(card));

    const TYPE_WORDS = { creature: 'Creature', artifact: 'Artifact', enchantment: 'Enchantment', land: 'Land', planeswalker: 'Planeswalker' };

    // Quem pode receber esta carta, pelo que ela diz. Condicao que a mesa nao le ("with flying") nao tira ninguem.
    function fits(card, host) {
        if (!host || host.id === card.id || hostOf(host.id) === card.id) return false;
        const mine = host.controller_seat === card.controller_seat;
        if (isFort(card)) return mine && /\bLand\b/.test(typeOf(host));
        if (isEquip(card)) return mine && isCreature(host);
        if (!isAura(card)) return true;
        const line = enchantLine(card);
        if (/\byou control\b/i.test(line) && !mine) return false;
        if (/\b(?:an )?opponents? controls?\b/i.test(line) && mine) return false;
        const what = line.split(/ (?:you|an opponent|with|without|that|named)\b/i)[0];
        if (!what) return isCreature(host);
        if (/\bnonland\b/i.test(what) && /\bLand\b/.test(typeOf(host))) return false;
        if (/\bpermanent\b/i.test(what)) return true;
        const kinds = Object.keys(TYPE_WORDS).filter(word => new RegExp('(^|[^a-z])' + word, 'i').test(what));
        if (!kinds.length) return new RegExp('\\b' + what.replace(/[^A-Za-z' -]/g, '') + '\\b').test(typeOf(host));
        return kinds.some(word => word === 'creature' ? isCreature(host) : !host.is_face_down && typeOf(host).includes(TYPE_WORDS[word]));
    }

    const attaches = card => !!card && !card.is_face_down && (isAura(card) ? !onPlayer(card) : (isEquip(card) || isFort(card)));

    // Aura feita para atrapalhar: as criaturas dos outros vem primeiro na lista
    const HOSTILE = /can't (?:attack|block)|loses all abilities|doesn't untap|gets? [+-]\d+\/-\d|gets? -\d+\/|You control enchanted|is an? .*base power and toughness|deals? .* damage to that (?:creature|player)/i;

    function hostsFor(card) {
        const hostile = isAura(card) && HOSTILE.test(card.oracle_text || '');
        const list = [];
        seats().forEach(seat => fieldOf(seat).forEach(host => { if (fits(card, host)) list.push(host); }));
        const rank = host => (host.controller_seat === mySeat) === hostile ? 1 : 0;
        const creature = host => isCreature(host) ? 0 : 1;
        return list.sort((a, b) => rank(a) - rank(b) || creature(a) - creature(b));
    }

    function equipCost(card) {
        const line = String(card.oracle_text || '').split('\n').map(text => text.replace(/\([^)]*\)/g, '').trim())
            .find(text => /^(?:Equip|Reconfigure|Fortify)\b/.test(text));
        return line ? line.replace(/\.$/, '') : '';
    }

    // ---------------------------------------------------------------- escolher quem recebe
    let pick = null;         // { id, auto, table, root } carta esperando a escolha
    let queue = [];          // auras que entraram juntas: uma pergunta de cada vez

    function closePick(next = true) {
        if (!pick) return;
        pick.root.remove();
        pick = null;
        document.body.classList.remove('bn-picking', 'attach-mode', 'as-aiming');
        document.querySelectorAll('.card.as-can, .card.bn-can').forEach(el => el.classList.remove('as-can', 'bn-can'));
        if (next) setTimeout(nextInQueue, 0);
    }

    function nextInQueue() {
        while (!pick && queue.length) {
            const card = myCard(queue.shift());
            if (card && attaches(card) && !hostOf(card.id) && hostsFor(card).length) openPick(card.id, true);
        }
    }

    function openPick(id, auto = false) {
        const card = myCard(id);
        if (!card || watching) return;
        hideContextMenu();
        cancelAttachBase();
        if (typeof TQ !== 'undefined' && TQ.closeSheet) { try { TQ.closeSheet(); } catch (err) {} }
        closePick(false);
        const root = document.createElement('div');
        root.className = 'bn-pick';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Escolher a carta que recebe ' + card.name);
        document.body.appendChild(root);
        pick = { id, auto, table: false, root };
        document.body.classList.add('bn-picking');
        root.addEventListener('click', onPickClick);
        paintPick();
    }

    function paintPick() {
        const card = pick && myCard(pick.id);
        if (!card) return closePick();
        const hosts = hostsFor(card);
        const cost = isAura(card) ? '' : equipCost(card);
        const verb = isAura(card) || !(isEquip(card) || isFort(card)) ? 'Anexar' : 'Equipar';
        const sig = JSON.stringify([pick.table, hosts.map(host => [host.id, host.image_small, shownSize(host), hostOf(card.id) === host.id])]);
        document.body.classList.toggle('attach-mode', !pick.auto || pick.table);
        document.body.classList.toggle('as-aiming', !pick.auto || pick.table);
        document.querySelectorAll('.card.bn-can').forEach(el => el.classList.remove('bn-can', 'as-can'));
        hosts.forEach(host => { const el = fieldCardEl(host.id); if (el) el.classList.add('bn-can', 'as-can'); });
        if (pick.sig === sig) return;
        pick.sig = sig;
        const list = pick.root.querySelector('.bn-hosts');
        const left = list ? list.scrollLeft : 0;
        pick.root.classList.toggle('is-table', pick.table);
        const items = hosts.map(host => {
            const token = host.is_token && !host.is_copy;
            const who = host.controller_seat === mySeat ? '' : nickOf(host.controller_seat);
            const size = shownSize(host);
            const now = hostOf(card.id) === host.id;
            return `<button type="button" class="bn-host" data-host="${esc(host.id)}" ${now ? 'disabled' : ''} title="${esc(host.name || 'Carta')}${who ? ' (de ' + esc(who) + ')' : ''}">
                <span class="bn-host-pic">${host.image_small && !token ? `<img src="${esc(host.image_small)}" alt="">` : UI.icon(host.is_face_down ? 'eye-slash' : 'sparkle')}${size ? `<b>${esc(size)}</b>` : ''}</span>
                <span class="bn-host-name">${esc(host.name || 'Carta')}</span>
                ${now ? '<em>já está nela</em>' : (who ? `<em>de ${esc(who)}</em>` : '')}</button>`;
        }).join('');
        const tip = cost ? `${UI.mana(esc(cost))}: o custo é por sua conta.` : (hosts.length ? 'Toque na miniatura ou na carta na mesa.' : 'Nenhuma carta na mesa pode receber esta agora.');
        pick.root.innerHTML = `<div class="bn-pick-head">${UI.icon('link')}<div><b>${verb} ${esc(card.name)} a qual?</b><span>${tip}</span></div>
                <button type="button" class="bn-later" data-bn="close">${pick.auto ? 'Agora não' : 'Cancelar'}</button></div>
            <div class="bn-hosts">${items}</div>
            <button type="button" class="bn-table" data-bn="table">${UI.icon('hand-tap')}<span>${pick.table ? 'Ver as miniaturas' : 'Escolher na mesa'}</span></button>`;
        const now = pick.root.querySelector('.bn-hosts');
        if (now) now.scrollLeft = left;
    }

    function onPickClick(e) {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button || !pick) return;
        if (button.dataset.host) choose(button.dataset.host);
        else if (button.dataset.bn === 'close') closePick();
        else if (button.dataset.bn === 'table') { pick.table = !pick.table; paintPick(); }
    }

    function choose(hostId) {
        const id = pick.id;
        closePick();
        attachTo(id, hostId);
    }

    // Prende a carta e a poe atras de quem recebe (no meu campo), sem desmontar a pilha que ja existir
    function attachTo(id, hostId) {
        const card = findCardById(id), host = findCardById(hostId);
        if (!card || !host || id === hostId) return false;
        if (!sendAction('attach', { object_id: id, target_id: hostId, tuck: true })) return false;
        if (card.controller_seat === mySeat && host.controller_seat === mySeat) {
            try { tuck(id, hostId); } catch (err) { console.error(err); }
        } else if (getStackForCard(id)) unstackCard(id);
        return true;
    }

    function tuck(id, hostId) {
        const held = getStackForCard(hostId);
        if (!held) return stackCards(id, hostId);
        if (held.stack.cards.includes(id)) {
            const cards = held.stack.cards;
            cards.splice(cards.indexOf(id), 1);
            cards.splice(cards.indexOf(hostId), 0, id);
            held.stack.topCardId = cards[cards.length - 1];
        } else {
            unstackCard(id);
            const data = getMyStackData();
            held.stack.cards.splice(held.stack.cards.indexOf(hostId), 0, id);
            data.cardToStack.set(id, held.stackId);
        }
        syncStacksToServer();
        renderPlayersGrid(true);
    }

    // Na mesa: clique numa carta destacada escolhe. A pergunta que abriu sozinha nunca prende o jogador:
    // o clique em qualquer outro lugar segue como sempre.
    window.addEventListener('click', function (e) {
        if (!pick || !e.target.closest || e.target.closest('.bn-pick')) return;
        const el = e.target.closest('.player-battlefield .card[data-id]');
        const free = !pick.auto || pick.table;
        if (!el) return;
        const card = myCard(pick.id), host = findCardById(el.dataset.id);
        const good = card && host && fits(card, host);
        if (!good && !free) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        if (!good) return showToast(host && host.id === pick.id ? 'Escolha outra carta.' : `${card ? card.name : 'Essa carta'} não pode ficar nesta carta.`);
        choose(host.id);
    }, true);
    window.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && pick && !document.querySelector('.cf-dialog')) { e.stopPropagation(); closePick(); }
    }, true);

    // O anexar de sempre (menu e passo 'attach' das habilidades) passa por aqui quando a carta e aura ou equipamento
    const startAttachBase = startAttach;
    const cancelAttachBase = cancelAttach;
    startAttach = function (id) {
        const card = myCard(id);
        if (attaches(card) && hostsFor(card).length) return openPick(id);
        closePick();
        return startAttachBase(id);
    };

    // ---------------------------------------------------------------- aura que acabou de entrar
    let known = null;        // cartas do meu campo no estado anterior (null = primeira carga: nao pergunta)
    let links = {};
    const wanted = new Map();  // carta solta da mao em cima de uma criatura -> quem recebe

    // "When this Equipment enters, attach it to target creature you control": tambem pergunta na entrada
    const selfAttaches = card => isEquip(card) && /\benters\b[^.\n]*\battach (?:it|this Equipment|[A-Z][^.\n]*) to\b/.test(card.oracle_text || '');

    function onState() {
        if (watching) return;
        const now = new Set(fieldOf(mySeat).map(card => card.id));
        const before = known, oldLinks = links;
        known = now;
        links = Object.assign({}, gameState.attachments || {});
        // Solta por outro caminho (desfazer, quem a segurava saiu): deixa de ficar atras da carta
        Object.keys(oldLinks).forEach(id => { if (!links[id] && now.has(id) && getStackForCard(id)) { unstackCard(id); renderPlayersGrid(true); } });
        if (before) {
            fieldOf(mySeat).forEach(card => {
                if (before.has(card.id) || links[card.id] || !attaches(card)) return;
                const host = wanted.get(card.id);
                wanted.delete(card.id);
                if (host && findCardById(host) && fits(card, findCardById(host))) return void attachTo(card.id, host);
                if ((isAura(card) || selfAttaches(card)) && !queue.includes(card.id)) queue.push(card.id);
            });
        }
        if (pick) {
            const card = myCard(pick.id);
            if (!card || (pick.auto && hostOf(card.id))) closePick();
            else paintPick();
        }
        nextInQueue();
    }

    // Aura sem ninguem: marca discreta; a minha abre a escolha com um toque
    function drawLoose() {
        document.querySelectorAll('.bn-loose').forEach(el => el.remove());
        seats().forEach(seat => fieldOf(seat).forEach(card => {
            if (!isAura(card) || !attaches(card) || hostOf(card.id) || isCreature(card)) return;
            const el = fieldCardEl(card.id);
            if (!el) return;
            const mine = seat === mySeat && !watching;
            const tag = document.createElement(mine ? 'button' : 'span');
            tag.className = 'bn-loose';
            tag.innerHTML = `${UI.icon('link')}<span>sem alvo</span>`;
            tag.title = mine ? 'Esta aura não está em nenhuma carta: toque para escolher' : 'Esta aura não está em nenhuma carta';
            if (mine) {
                tag.type = 'button';
                tag.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); openPick(card.id); });
                tag.addEventListener('dblclick', e => e.stopPropagation());
            }
            el.appendChild(tag);
        }));
    }

    // ---------------------------------------------------------------- menu e folha da carta
    let menuCard = null;
    const cardMenuBase = showBattlefieldContextMenu;
    showBattlefieldContextMenu = function (e, card, isMe = false) {
        menuCard = isMe && !watching && !(selectedCards.has(card.id) && selectedCards.size > 1) ? card : null;
        try { return cardMenuBase(e, card, isMe); } finally { menuCard = null; }
    };
    // Carta empilhada tinha um menu curto, sem marcador nem anexar: passa a ser o mesmo das outras
    const stackMenuBase = showStackCardContextMenu;
    showStackCardContextMenu = function (e, card, isMe, stackId) {
        if (!isMe) return stackMenuBase(e, card, isMe, stackId);
        e.preventDefault();
        e.stopPropagation();
        return showBattlefieldContextMenu(e, myCard(card.id) || card, isMe);
    };

    const menuBase = showContextMenu;
    showContextMenu = function (e, items, openUpward = false) {
        try {
            const card = menuCard && (myCard(menuCard.id) || menuCard);
            if (card && Array.isArray(items)) items = withItems(items, menuItems(card));
        } catch (err) { console.error(err); }
        return menuBase(e, items, openUpward);
    };

    function withItems(items, extra) {
        const list = items.filter(item => !(extra.length && item.label === 'Anexar a uma carta...'));
        return list.slice(0, 1).concat(extra, list.slice(1));
    }

    function attachLabel(card) {
        if (isEquip(card) || isFort(card)) return hostOf(card.id) ? 'Equipar em outra...' : 'Equipar';
        return hostOf(card.id) ? 'Anexar a outra carta...' : 'Anexar a uma carta';
    }

    function menuItems(card) {
        if (!attaches(card)) return [];
        return [{ label: attachLabel(card), icon: 'link', action: `BN.open('${card.id}');` }];
    }

    function decorateSheet() {
        const sheet = document.querySelector('.tq-sheet.show[data-kind="card"]');
        if (!sheet || sheet.querySelector('.bn-sheet-row') || typeof TQ === 'undefined' || !TQ.st) return;
        const open = TQ.st.sheet;
        if (!open || open.kind !== 'card' || open.zone !== 'battlefield') return;
        const card = findCardById(open.id);
        const acts = sheet.querySelector('.tq-acts');
        if (!card || !acts) return;
        const mine = !!myCard(card.id) && !watching;
        const buttons = [];
        if (mine && attaches(card)) buttons.push(`<button type="button" onclick="BN.open('${card.id}')">${UI.icon('link')}<span>${attachLabel(card)}</span></button>`);
        if (buttons.length) acts.insertAdjacentHTML('beforebegin', `<div class="as-sheet-row bn-sheet-row">${buttons.join('')}</div>`);
    }

    let sheetWatched = null;
    function watchSheet() {
        const sheet = document.querySelector('.tq-sheet');
        if (!sheet || sheet === sheetWatched) return;
        sheetWatched = sheet;
        new MutationObserver(() => { try { decorateSheet(); } catch (err) { console.error(err); } })
            .observe(sheet, { childList: true, attributes: true, attributeFilter: ['class', 'data-kind'] });
    }

    // ---------------------------------------------------------------- arrastar para cima de uma carta
    // Aura ou equipamento em cima de quem pode recebe-lo: anexa. Outra carta: empilha, como sempre.
    function dropHost(hostId) {
        if (!draggedCard || draggedCard === hostId || draggedCards.size > 1) return null;
        const card = findCardById(draggedCard), host = myCard(hostId);
        return card && host && attaches(card) && fits(Object.assign({}, card, { controller_seat: mySeat }), host) ? card : null;
    }

    const dropBase = handleBattlefieldCardDrop;
    handleBattlefieldCardDrop = function (e, hostId) {
        const from = draggedCardData && draggedCardData.zone;
        const card = dropHost(hostId);
        if (from && from !== 'battlefield') {
            // Da mao em cima de uma carta: entra no campo pela fileira (que trata o soltar) e, se couber, ja anexada
            document.querySelectorAll('.stack-drop-target').forEach(el => el.classList.remove('stack-drop-target'));
            if (card) wanted.set(card.id, hostId);
            return;
        }
        if (!card) return dropBase(e, hostId);
        e.preventDefault();
        e.stopPropagation();
        document.querySelectorAll('.stack-drop-target').forEach(el => el.classList.remove('stack-drop-target'));
        document.querySelectorAll('.dragging').forEach(el => el.classList.remove('dragging'));
        const id = draggedCard;
        selectedCards.clear();
        updateCardSelectionVisual();
        draggedCard = null;
        draggedCardData = null;
        draggedCards.clear();
        if (hostOf(id) === hostId) return tuck(id, hostId);
        if (attachTo(id, hostId) && !isAura(card)) {
            const cost = equipCost(card);
            if (cost) showToast(`${card.name}: ${cost}. O custo é por sua conta.`, false);
        }
    };
    const overBase = handleBattlefieldCardDragOver;
    handleBattlefieldCardDragOver = function (e, hostId) {
        if (draggedCardData && draggedCardData.zone !== 'battlefield' && dropHost(hostId)) {
            document.querySelectorAll('.stack-drop-target').forEach(el => el.classList.remove('stack-drop-target'));
            e.currentTarget.classList.add('stack-drop-target');
            return;
        }
        return overBase(e, hostId);
    };

    // ---------------------------------------------------------------- numero na carta (parte 2)
    function shownSize(card) {
        if (!isCreature(card)) return '';
        return card.power !== null && card.power !== undefined && card.power !== '' ? `${card.power}/${card.toughness}` : '';
    }

    cfAfterRender.push(function () {
        if (!gameState || !gameState.zones_data) return;
        drawLoose();
        onState();
        watchSheet();
    });

    return { open: openPick, dropHost, attaches };
})();
