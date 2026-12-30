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
        if (reanimates(card)) return isCreature(host);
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

    // Enchant "creature card in a graveyard" (Animate Dead, Dance of the Dead): na entrada nao ha criatura em campo para
    // receber; o anexo e sugerido quando a criatura volta. As que encantam outra coisa fora do campo nunca se anexam.
    const reanimates = card => isAura(card) && /^creature card in a graveyard/i.test(enchantLine(card));
    const offField = card => /\b(?:cards?|graveyard|hand|library)\b/i.test(enchantLine(card)) && !reanimates(card);

    const attaches = card => !!card && !card.is_face_down && (isAura(card) ? !onPlayer(card) && !offField(card) : (isEquip(card) || isFort(card)));

    // Aura feita para atrapalhar: as criaturas dos outros vem primeiro na lista
    const HOSTILE = /can't (?:attack|block)|loses all abilities|doesn't untap|gets? [+-]\d+\/-\d|gets? -\d+\/|You control enchanted|is an? .*base power and toughness|deals? .* damage to that (?:creature|player)/i;

    function hostsFor(card) {
        const hostile = isAura(card) && HOSTILE.test(card.oracle_text || '');
        const list = [];
        seats().forEach(seat => fieldOf(seat).forEach(host => { if (fits(card, host)) list.push(host); }));
        const back = returned.get(card.id);
        const rank = host => host.id === back ? -1 : (host.controller_seat === mySeat) === hostile ? 1 : 0;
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
    const returned = new Map();   // Animate Dead e parecidas -> a criatura que acabou de voltar do cemiterio

    // Outra janela aberta (lembretes, Auto-Pay, combate, confirmacao): a pergunta que abre sozinha espera a vez dela.
    // No celular todas usam o mesmo lugar; no computador so importa se uma cobrir a outra.
    const OTHERS = '.ap-panel, .cf-dialog, .bt-panel';
    const boxes = () => [...document.querySelectorAll(OTHERS)].map(el => el.getBoundingClientRect()).filter(box => box.width && box.height);
    const covers = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
    const onePlace = () => document.body.classList.contains('tq-one');
    function busy(root) {
        const open = boxes();
        if (onePlace()) return open.length > 0;
        return !!root && open.some(box => covers(box, root.getBoundingClientRect()));
    }

    // Ceder e reabrir nunca viram um laco: quem cede guarda o lugar e o retrato das janelas abertas, e so tenta de
    // novo quando esse retrato muda e o lugar fica livre: no maximo uma tentativa por mudanca de janela.
    // Quem observa a pagina so fecha; reabrir e sempre depois, num temporizador unico.
    let gave = null;         // { box, seen }
    const picture = () => boxes().map(box => [box.left, box.top, box.width, box.height].map(Math.round).join()).join('|');
    function yieldPlace(root) {
        gave = { box: root.getBoundingClientRect(), seen: picture() };
    }

    function placeFree() {
        if (gave) {
            const now = picture();
            if (now === gave.seen || (!onePlace() && boxes().some(box => covers(box, gave.box)))) return false;
            gave = null;
        }
        return !busy();
    }

    let retry = 0;
    function later(ms = 40) {
        if (retry) return;
        retry = setTimeout(() => {
            retry = 0;
            try { nextInQueue(); nextChoice(); } catch (err) { console.error(err); }
            // alguem na fila: confere de vez em quando, porque uma janela pode fechar sem sair da pagina
            if (!pick && !panel && (queue.length || asked.length)) later(400);
        }, ms);
    }

    function giveWay() {
        if (pick && pick.auto && busy(pick.root)) {
            yieldPlace(pick.root);
            queue.unshift(pick.id);
            closePick(false);
        }
        if (panel && panel.auto && busy(panel.root)) {
            yieldPlace(panel.root);
            asked.unshift(panel.id);
            panel.root.remove();
            panel = null;
        }
        if (!pick && !panel && (queue.length || asked.length)) later();
    }
    new MutationObserver(() => {
        try { giveWay(); } catch (err) { console.error(err); }
    }).observe(document.body, { childList: true });

    function closePick(next = true) {
        if (!pick) return;
        pick.root.remove();
        pick = null;
        document.body.classList.remove('bn-picking', 'attach-mode', 'as-aiming');
        document.querySelectorAll('.card.as-can, .card.bn-can').forEach(el => el.classList.remove('as-can', 'bn-can'));
        if (next) later(0);
    }

    function nextInQueue() {
        while (!pick && !panel && queue.length && placeFree()) {
            const card = myCard(queue.shift());
            if (!card || !attaches(card) || hostOf(card.id) || !hostsFor(card).length) continue;
            openPick(card.id, true);
            return giveWay();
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
    let graves = new Set();  // cartas em cemiterios no estado anterior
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
                if (reanimates(card)) return;
                if ((isAura(card) || selfAttaches(card)) && !queue.includes(card.id)) queue.push(card.id);
            });
            const back = fieldOf(mySeat).find(card => !before.has(card.id) && graves.has(card.id) && isCreature(card));
            const aura = back && fieldOf(mySeat).find(card => reanimates(card) && !links[card.id]);
            if (aura) {
                returned.set(aura.id, back.id);
                if (!queue.includes(aura.id)) queue.push(aura.id);
            }
        }
        graves = new Set(seats().flatMap(seat => ((gameState.zones_data[seat] || {}).graveyard || []).map(card => card.id)));
        if (pick) {
            const card = myCard(pick.id);
            if (!card || (pick.auto && hostOf(card.id))) closePick();
            else paintPick();
        }
        nextInQueue();
        if (before) fieldOf(mySeat).forEach(card => { if (!before.has(card.id) && (ptOf(card.id) || {}).ask && !ptOf(card.id).pick && !asked.includes(card.id)) asked.push(card.id); });
        if (panel) paintPanel();
        nextChoice();
        if (!pick && !panel && (queue.length || asked.length)) later(400);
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

    const COLOR_NAMES = { W: 'branco', U: 'azul', B: 'preto', R: 'vermelho', G: 'verde' };
    const CHOOSE = { type: 'Escolher o tipo de criatura...', color: 'Escolher a cor...' };

    function menuItems(card) {
        const items = [], now = ptOf(card.id);
        if (attaches(card)) items.push({ label: attachLabel(card), icon: 'link', action: `BN.open('${card.id}');` });
        if (now && now.ask) items.push({ label: now.pick ? `Trocar a escolha (${now.ask === 'color' ? COLOR_NAMES[now.pick] || now.pick : now.pick})...` : CHOOSE[now.ask], icon: 'question', action: `BN.choice('${card.id}');` });
        if (isCreature(card) && !(now && now.nc)) items.push({ label: 'Poder e resistência...', icon: 'pencil-simple', action: `BN.size('${card.id}');` });
        return items;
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
        const buttons = [], now = ptOf(card.id), why = whyHtml(card);
        if (typeof AL !== 'undefined' && AL.can(card.id)) buttons.push(`<button type="button" onclick="AL.open('${card.id}')">${UI.icon('sliders')}<span>Alterar</span></button>`);   // ALTERAR
        if (mine && attaches(card)) buttons.push(`<button type="button" onclick="BN.open('${card.id}')">${UI.icon('link')}<span>${attachLabel(card)}</span></button>`);
        if (canAdjust(card) && now && now.ask) buttons.push(`<button type="button" onclick="BN.choice('${card.id}')">${UI.icon('question')}<span>${now.pick ? 'Trocar a escolha' : (now.ask === 'color' ? 'Escolher a cor' : 'Escolher o tipo')}</span></button>`);
        // A conta abre no botao: dentro da folha ela empurrava os botoes de marcador para fora da tela
        if ((why || canAdjust(card)) && isCreature(card) && !(now && now.nc)) buttons.push(`<button type="button" onclick="BN.size('${card.id}')">${UI.icon('pencil-simple')}<span>Poder e resistência</span></button>`);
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

    // ---------------------------------------------------------------- numero na carta
    // A conta e do servidor (engine/stats.py), a mesma do combate: aqui so se mostra gameState.pt.
    const ptOf = id => ((gameState && gameState.pt) || {})[id] || null;
    const sized = now => !!now && now.p !== undefined;
    const signed = value => (value < 0 ? '\u2212' + (-value) : '+' + value);

    function printedSize(card) {
        const has = value => value !== null && value !== undefined && value !== '';
        return has(card.power) && has(card.toughness) ? `${card.power}/${card.toughness}` : '';
    }

    function shownSize(card) {
        const now = ptOf(card.id);
        if (now && now.nc || !isCreature(card)) return '';
        return sized(now) ? `${now.p}/${now.t}${now.un ? '?' : ''}` : (card.is_face_down ? '2/2' : printedSize(card));
    }

    const isBotSeat = seat => !!(((gameState.bot || {}).seats || {})[seat]);
    const canAdjust = card => !watching && !!card && (card.controller_seat === mySeat || card.owner_seat === mySeat || isBotSeat(card.controller_seat));

    // De onde vem o numero: impresso, cada parcela e o que a mesa nao calcula. '' quando nao ha o que explicar.
    function whyHtml(card) {
        const now = card && ptOf(card.id);
        if (!now) return '';
        if (now.nc) return '<div class="bn-why"><p class="bn-why-total"><b>Não é criatura agora</b></p><p class="bn-why-line"><span>Ou o texto dela pede uma condição que ainda não se cumpre, ou alguém mudou o tipo dela.</span></p></div>';
        if (!sized(now) || (!now.parts && !now.un && !now.adj && `${now.p}/${now.t}` === printedSize(card))) return '';
        const base = (now.b || []).join('/');
        const printed = card.is_face_down ? '2/2' : printedSize(card);
        const swapped = (now.parts || []).some(part => part[3] === 'base');
        const line = (what, value, cls) => `<p class="bn-why-line ${cls || ''}"><span>${what}</span><b>${value}</b></p>`;
        const detail = text => text && !['marcador', 'turno', 'mao'].includes(text) ? ` <i>${esc(text)}</i>` : '';
        return `<div class="bn-why"><p class="bn-why-total"><span>Agora</span><b>${now.p}/${now.t}${now.un ? '?' : ''}</b></p>`
            + (base === printed ? line('Impresso', esc(base)) : (swapped ? line('Impresso', esc(printed)) : line(`Pelo texto da carta${printed ? ` <i>impresso ${esc(printed)}</i>` : ''}`, esc(base))))
            + (now.parts || []).map(part => part[3] === 'base' || part[3] === 'troca' ? line(`${esc(part[0])}${part[3] === 'base' ? ' <i>valor de base</i>' : ''}`, `${part[1]}/${part[2]}`)
                : line(esc(part[0]) + detail(part[3]), `${signed(part[1])}/${signed(part[2])}`)).join('')
            + (now.un || []).map(note => line(`${esc(note[0])} <i>${esc(note[1])}</i>`, '?', 'is-open')).join('') + '</div>';
    }

    function drawSizes() {
        document.querySelectorAll('.bn-pt, .bn-ask').forEach(el => el.remove());
        document.querySelectorAll('.card.bn-sized').forEach(el => el.classList.remove('bn-sized'));
        seats().forEach(seat => fieldOf(seat).forEach(card => {
            const now = ptOf(card.id);
            const el = now && fieldCardEl(card.id);
            if (!el) return;
            const act = (tag, run) => {
                tag.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); run(); });
                tag.addEventListener('dblclick', e => e.stopPropagation());
            };
            if (now.ask && !now.pick) {
                const can = canAdjust(card);
                const tag = document.createElement(can ? 'button' : 'span');
                tag.className = 'bn-loose bn-ask';
                tag.innerHTML = `${UI.icon('question')}<span>${now.ask === 'color' ? 'cor?' : 'tipo?'}</span>`;
                tag.title = 'O bônus desta carta só entra na conta depois da escolha';
                if (can) { tag.type = 'button'; act(tag, () => openChoice(card.id)); }
                el.appendChild(tag);
            }
            const plain = sized(now) && !now.un && !now.adj && `${now.p}/${now.t}` === (card.is_face_down ? '' : printedSize(card));
            if (!now.nc && (!sized(now) || plain)) return;
            const tag = document.createElement('span');
            tag.className = 'bn-pt' + (now.nc ? ' is-nc' : '') + (now.un ? ' is-open' : '') + (`${now.p}/${now.t}${now.un ? '?' : ''}`.length > 4 ? ' is-long' : '');
            tag.textContent = now.nc ? 'não é criatura' : `${now.p}/${now.t}${now.un ? '?' : ''}`;
            tag.title = now.nc ? 'Não é criatura agora' : (now.un ? `Falta um bônus que a mesa não calcula: ${now.un.map(note => note[0]).join(', ')}` : 'Poder e resistência de agora: clique para ver a conta');
            if (!now.nc) act(tag, () => openSize(card.id));
            el.classList.add('bn-sized');
            el.appendChild(tag);
        }));
    }

    // ---------------------------------------------------------------- painel da conta e do ajuste a mao
    let panel = null;        // { kind: 'size' | 'choice', id, root, ... }
    let asked = [];          // cartas que entraram e esperam a escolha do tipo

    function closePanel() {
        if (!panel) return;
        panel.root.remove();
        panel = null;
        later(0);
    }

    function openPanel(kind, id, extra) {
        hideContextMenu();
        if (typeof TQ !== 'undefined' && TQ.closeSheet) { try { TQ.closeSheet(); } catch (err) {} }
        if (panel) panel.root.remove();
        const root = document.createElement('div');
        root.className = 'bn-panel';
        root.setAttribute('role', 'dialog');
        document.body.appendChild(root);
        panel = Object.assign({ kind, id, root }, extra);
        root.addEventListener('click', onPanelClick);
        root.addEventListener('input', () => { if (panel && panel.kind === 'size') panel.dirty = true; });
        root.addEventListener('keydown', e => {
            e.stopPropagation();
            if (e.key === 'Escape') closePanel();
            else if (e.key === 'Enter' && e.target.tagName === 'INPUT') { e.preventDefault(); savePanel(); }
        });
        paintPanel();
        placePanel();
    }

    function placePanel() {
        if (!panel || document.body.classList.contains('tq-one')) return;
        const el = fieldCardEl(panel.id), root = panel.root;
        const box = el ? el.getBoundingClientRect() : { left: innerWidth / 2, right: innerWidth / 2, top: innerHeight / 3 };
        const left = box.right + 12 + root.offsetWidth < innerWidth - 8 ? box.right + 12 : box.left - root.offsetWidth - 12;
        root.style.left = Math.max(8, Math.min(left, innerWidth - root.offsetWidth - 8)) + 'px';
        root.style.top = Math.max(8, Math.min(box.top, innerHeight - root.offsetHeight - 8)) + 'px';
    }

    const openSize = id => { const card = findCardById(id); if (card && ptOf(id) || card && isCreature(card)) openPanel('size', id); };
    const openChoice = id => { const card = findCardById(id); if (card && canAdjust(card)) openPanel('choice', id); };

    function paintPanel() {
        const card = panel && findCardById(panel.id);
        if (!card) return closePanel();
        const head = title => `<div class="bn-panel-head"><b>${title}</b><button type="button" class="bn-x" data-bn="close" aria-label="Fechar">${UI.icon('x')}</button></div>`;
        const now = ptOf(card.id);
        if (panel.kind === 'choice') {
            if (!now || !now.ask) return closePanel();
            const sig = JSON.stringify([now.ask, now.pick]);
            if (panel.sig === sig) return;
            panel.sig = sig;
            const options = now.ask === 'color'
                ? [['W', 'Branco'], ['U', 'Azul'], ['B', 'Preto'], ['R', 'Vermelho'], ['G', 'Verde']].map(([key, name]) => [key, `${UI.mana(`{${key}}`)}<span>${name}</span>`])
                : creatureTypes(card).map(name => [name, `<span>${esc(name)}</span>`]);
            panel.root.innerHTML = head(`${now.ask === 'color' ? 'Que cor' : 'Que tipo'} ${esc(card.name)} escolheu?`)
                + `<div class="bn-options">${options.map(([key, html]) => `<button type="button" data-pick="${esc(key)}" class="${now.pick === key ? 'is-on' : ''}">${html}</button>`).join('')}</div>`
                + (now.ask === 'color' ? '' : `<div class="bn-type"><input type="text" maxlength="30" autocomplete="off" spellcheck="false" placeholder="Outro, em inglês" aria-label="Outro tipo de criatura" value="${esc(now.pick || '')}"><button type="button" data-bn="save">Escolher</button></div>`)
                + `<div class="bn-foot">${now.pick ? '<button type="button" data-bn="unpick">Apagar a escolha</button>' : '<button type="button" data-bn="close">Agora não</button>'}</div>`;
            return;
        }
        if (now && now.nc || !isCreature(card) && !sized(now)) return closePanel();
        const sig = JSON.stringify([now, card.power, card.toughness]);
        if (panel.sig === sig) return;
        panel.sig = sig;
        const size = sized(now) ? [now.p, now.t] : (card.is_face_down ? [2, 2] : [parseInt(card.power, 10) || 0, parseInt(card.toughness, 10) || 0]);
        const old = panel.dirty ? [...panel.root.querySelectorAll('input[type=number]')].map(input => input.value) : size;
        const turn = panel.dirty && panel.root.querySelector('[name=turn]').checked;
        const step = (name, label, value) => `<div class="bn-step"><span>${label}</span><button type="button" data-step="${name}:-1" aria-label="Tirar um de ${label}">${UI.icon('minus')}</button><input type="number" name="${name}" value="${esc(String(value))}" aria-label="${label}"><button type="button" data-step="${name}:1" aria-label="Somar um em ${label}">${UI.icon('plus')}</button></div>`;
        panel.root.innerHTML = head(esc(card.name || 'Criatura'))
            + (whyHtml(card) || `<div class="bn-why"><p class="bn-why-total"><span>Agora</span><b>${esc(shownSize(card) || size.join('/'))}</b></p></div>`)
            + (canAdjust(card) ? `<p class="bn-hint">${now && now.un ? 'A mesa não calcula tudo desta carta. Ponha o número certo:' : 'Falta algo na conta? Ponha o número certo:'}</p>
                <div class="bn-steps">${step('power', 'Poder', old[0])}${step('toughness', 'Resistência', old[1])}</div>
                <label class="bn-turn"><input type="checkbox" name="turn" ${turn ? 'checked' : ''}><span>Só neste turno</span></label>
                <div class="bn-foot">${typeof AL !== 'undefined' ? '<button type="button" data-bn="more">Mais mudanças</button>' : ''}${now && now.adj ? '<button type="button" data-bn="clear">Tirar o ajuste</button>' : ''}<button type="button" class="is-main" data-bn="save">Usar este número</button></div>` : '');
    }

    // Os tipos mais provaveis: os das minhas criaturas (campo, mao e comando), do mais comum para o menos
    function creatureTypes(source) {
        const zones = gameState.zones_data[source.controller_seat] || {}, times = {};
        ['battlefield', 'command', 'hand'].forEach(name => (zones[name] || []).forEach(card => {
            const line = typeOf(card);
            if (card.id === source.id || card.is_face_down || !/\bCreature\b/.test(line)) return;
            (line.split('\u2014')[1] || '').trim().split(/\s+/).filter(Boolean).forEach(name => { times[name] = (times[name] || 0) + 1; });
        }));
        return Object.keys(times).sort((a, b) => times[b] - times[a] || a.localeCompare(b)).slice(0, 8);
    }

    function sendChoice(value) {
        if (sendAction('pt_choice', { object_id: panel.id, value })) closePanel();
    }

    function savePanel() {
        if (!panel) return;
        if (panel.kind === 'choice') {
            const value = panel.root.querySelector('input').value.trim();
            return value ? sendChoice(value) : undefined;
        }
        const number = name => parseInt(panel.root.querySelector(`[name=${name}]`).value, 10);
        const power = number('power'), toughness = number('toughness');
        if (Number.isNaN(power) || Number.isNaN(toughness)) return showToast('Escreva os dois números.');
        const turn = panel.root.querySelector('[name=turn]').checked;
        if (sendAction('pt_adjust', { object_id: panel.id, power, toughness, turn })) closePanel();
    }

    function onPanelClick(e) {
        e.stopPropagation();
        const button = e.target.closest('button');
        if (!button || !panel) return;
        if (button.dataset.step) {
            const [name, by] = button.dataset.step.split(':');
            const input = panel.root.querySelector(`[name=${name}]`);
            const value = (parseInt(input.value, 10) || 0) + Number(by);
            input.value = name === 'power' ? Math.max(0, value) : value;
            panel.dirty = true;
        } else if (button.dataset.pick) sendChoice(button.dataset.pick);
        else if (button.dataset.bn === 'unpick') sendChoice('');
        else if (button.dataset.bn === 'save') savePanel();
        else if (button.dataset.bn === 'clear') { if (sendAction('pt_adjust', { object_id: panel.id, clear: true })) closePanel(); }
        else if (button.dataset.bn === 'more') { const id = panel.id; closePanel(); AL.open(id, 'size'); }   // ALTERAR
        else if (button.dataset.bn === 'close') closePanel();
    }

    document.addEventListener('pointerdown', e => { if (panel && !e.target.closest('.bn-panel, .bn-pt, .bn-ask')) closePanel(); }, true);
    window.addEventListener('keydown', e => { if (e.key === 'Escape' && panel) { e.stopPropagation(); closePanel(); } }, true);

    function nextChoice() {
        while (!panel && !pick && asked.length && placeFree()) {
            const id = asked.shift(), now = ptOf(id);
            if (myCard(id) && now && now.ask && !now.pick) { openPanel('choice', id, { auto: true }); return giveWay(); }
        }
    }

    // Zoom do mouse e janela "Ver carta": a conta embaixo da imagem
    const previewBase = showCardHoverPreview;
    const previewMoveBase = updateCardHoverPosition;
    function fitPreview() {
        const preview = document.getElementById('cardHoverPreview');
        const why = preview.querySelector('.bn-why');
        if (!why) return;
        const img = document.getElementById('cardHoverPreviewImg');
        const room = innerHeight - 16 - why.offsetHeight;
        const width = parseInt(img.style.width, 10) || 280;
        if (width * 680 / 488 > room) img.style.width = Math.max(200, Math.floor(room * 488 / 680)) + 'px';
        const height = Math.round(preview.offsetWidth * 680 / 488) + why.offsetHeight;
        const top = parseFloat(preview.style.top) || 0;
        if (top + height > innerHeight - 8) preview.style.top = Math.max(8, innerHeight - height - 8) + 'px';
    }
    showCardHoverPreview = function (e, imageUrl) {
        const preview = document.getElementById('cardHoverPreview');
        const old = preview.querySelector('.bn-why');
        if (old) old.remove();
        previewBase(e, imageUrl);
        try {
            const el = e && e.target && e.target.closest && e.target.closest('.player-battlefield .card[data-id]');
            const html = el ? whyHtml(findCardById(el.dataset.id)) : '';
            if (html) { preview.insertAdjacentHTML('beforeend', html); fitPreview(); }
        } catch (err) { console.error(err); }
    };
    updateCardHoverPosition = function (e) { previewMoveBase(e); fitPreview(); };

    const showCardBase = showCard;
    showCard = function (objId, imageUrl, cardName, zone, isMe, cardData) {
        const result = showCardBase(objId, imageUrl, cardName, zone, isMe, cardData);
        const old = document.getElementById('bnModalWhy');
        if (old) old.remove();
        const card = zone === 'battlefield' ? findCardById(objId) : null;
        const actions = document.getElementById('modalActions');
        const html = card ? whyHtml(card) : '';
        if (html && actions) actions.insertAdjacentHTML('beforebegin', `<div id="bnModalWhy">${html}</div>`);
        return result;
    };

    cfAfterRender.push(function () {
        if (!gameState || !gameState.zones_data) return;
        drawLoose();
        drawSizes();
        onState();
        watchSheet();
    });

    return { open: openPick, size: openSize, choice: openChoice, shownSize, why: whyHtml, dropHost, attaches,
             want: (id, hostId) => wanted.set(id, hostId) };   // PEDIDOS: aura solta na carta do outro
})();
