/* HIDEAWAY: a carta escondida (Mosswort Bridge, Watcher for Tomorrow...).

   O servidor diz quem espera escolha e quem ja escondeu (gameState.hideaway, de game/hideaway.py), nunca qual e
   a carta: a face so vem na resposta de "olhar", para quem controla a fonte. Aqui: a janela da escolha (abre
   sozinha, tambem depois de recarregar), o selo na carta fonte, "Ver" e "Jogar a carta escondida". */
const HW = (function () {
    'use strict';

    const later = new Set();   // escolhas que deixei para depois (o selo da carta abre de novo)
    let asked = { key: '', at: 0 };
    let box = null, view = null;   // view = { mode: 'choose' | 'peek', source, data, pick, busy }

    const all = () => (gameState && gameState.status !== 'finished' && gameState.hideaway) || { pending: [], sources: {} };
    const mine = () => IS_SPECTATOR ? [] : all().pending.filter(item => item.seat === mySeat);
    const waiting = id => mine().find(item => item.source === id) || null;
    const keyOf = item => item.source + ':' + item.times;
    function hidden(id) {
        const entry = all().sources[id];
        return entry && !IS_SPECTATOR && entry.seat === mySeat ? entry : null;
    }
    function hasKeyword(card) { return !card.is_face_down && /^hideaway\b/im.test(card.oracle_text || ''); }

    // ---- pedir as cartas ao servidor (resposta so para mim)
    function look(item) {
        if (asked.key === keyOf(item) && Date.now() - asked.at < 4000) return;
        if (sendAction('hideaway_look', { source: item.source })) asked = { key: keyOf(item), at: Date.now() };
    }
    function choose(id) {
        const item = waiting(id);
        if (!item) { sendAction('hideaway_ask', { source: id }); return; }
        later.delete(keyOf(item));
        asked.at = 0;
        look(item);
    }
    function peek(id) { sendAction('hideaway_peek', { source: id }); }
    function play(id) {
        const entry = hidden(id);
        if (!entry) return;
        // Tudo certo e uma carta so: joga ja. Senao, a janela mostra o que falta e pergunta
        if (entry.met === true && entry.cards.length === 1) sendAction('hideaway_play', { source: id, card_id: entry.cards[0] });
        else peek(id);
    }

    // ---- a janela
    function open(mode, data) {
        if (typeof hideContextMenu === 'function') hideContextMenu();
        if (typeof hideCardHoverPreview === 'function') hideCardHoverPreview();
        view = { mode, source: data.source, data, pick: mode === 'peek' && data.cards.length === 1 ? data.cards[0].id : null, busy: false };
        if (!box) {
            box = document.createElement('div');
            box.className = 'hw';
            box.addEventListener('click', onClick);
            box.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'Escape') close(true); });
            box.addEventListener('mouseover', e => {
                const el = e.target.closest('[data-hw-card]');
                const card = el && view && view.data.cards.find(one => one.id === el.dataset.hwCard);
                if (card) showCardHoverPreview(e, card.image_normal || card.image_small);
            });
            box.addEventListener('mousemove', e => { if (e.target.closest('[data-hw-card]')) updateCardHoverPosition(e); });
            box.addEventListener('mouseout', e => { if (e.target.closest('[data-hw-card]')) hideCardHoverPreview(); });
        }
        if (!box.isConnected) document.body.appendChild(box);
        draw();
        const first = box.querySelector('.hw-cards button, footer button');
        if (first) first.focus({ preventScroll: true });
    }

    function close(postpone) {
        if (!view) return;
        const item = view.mode === 'choose' && waiting(view.source);
        if (postpone && item) later.add(keyOf(item));
        view = null;
        if (box) box.remove();
        hideCardHoverPreview();
        paintTags();
    }

    function cardsHtml(cards) {
        return `<div class="hw-cards n${cards.length}" role="group" aria-label="Cartas">${cards.map(card => {
            const image = card.image_normal || card.image_small;
            return `<button type="button" data-hw-card="${card.id}" aria-pressed="${view.pick === card.id}" class="${view.pick === card.id ? 'is-on' : ''}">
                ${image ? `<img src="${escapeHtml(image)}" alt="">` : `<span class="hw-blank">${UI.mana(escapeHtml(card.mana_cost))}<small>${escapeHtml(card.type_line)}</small><small>${UI.mana(escapeHtml(card.oracle_text))}</small></span>`}
                <span>${view.pick === card.id && cards.length > 1 ? UI.icon('check') : ''}${escapeHtml(card.name)}</span></button>`;
        }).join('')}</div>`;
    }

    function ruleHtml(line, entry) {
        if (!line) return '';
        const met = entry ? entry.met : undefined;
        const back = entry && entry.back;
        const say = !entry || back ? '' : met === true ? ['is-ok', 'check', 'Condição cumprida'] : met === false ? ['is-no', 'hourglass', 'Ainda não'] : ['', 'info', 'Confira na carta'];
        return `<div class="hw-rule"><p>${UI.mana(escapeHtml(line))}</p>${say ? `<strong class="${say[0]}">${UI.icon(say[1])}${say[2]}</strong><small>${escapeHtml(entry.why || (met === null ? 'A mesa não tem como saber sozinha.' : ''))}</small>` : ''}</div>`;
    }

    function draw() {
        const { mode, data, pick, busy } = view;
        let title, lead, body, buttons;
        if (mode === 'choose') {
            const cards = data.cards;
            title = 'Esconder uma carta';
            lead = !cards.length ? 'Sua biblioteca está vazia: não há carta para esconder.'
                : `${escapeHtml(data.name)}: escolha uma ${cards.length > 1 ? `das ${cards.length} do topo` : 'carta'}. Só você está vendo. ${cards.length > 1 ? 'As outras vão para o fundo da biblioteca, em ordem aleatória.' : ''}${data.times > 1 ? ' Depois você escolhe mais uma vez.' : ''}`;
            body = cards.length ? cardsHtml(cards) + ruleHtml(data.line) : '';
            buttons = cards.length
                ? `<button type="button" data-hw="later">Decidir depois</button><button type="button" class="is-main" data-hw="hide" ${pick && !busy ? '' : 'disabled'}>${UI.icon('eye-slash')}Esconder esta</button>`
                : `<button type="button" class="is-main" data-hw="skip">Entendi</button>`;
        } else {
            const entry = hidden(view.source) || {};
            title = data.cards.length > 1 ? 'Cartas escondidas' : 'Carta escondida';
            lead = entry.back ? 'Ela vai para a mão do dono quando esta carta sair do campo.' : 'Só você pode ver. Os outros enxergam o verso, no exílio.';
            body = cardsHtml(data.cards) + ruleHtml(entry.line, entry)
                + (entry.back ? '' : '<p class="hw-note">A carta escondida sai de graça. O custo de ativar a habilidade, se houver, você paga na mesa.</p>');
            buttons = `<button type="button" data-hw="close">Fechar</button>` + (entry.back ? ''
                : `<button type="button" class="${entry.met === false ? '' : 'is-main'}" data-hw="play" ${pick && !busy ? '' : 'disabled'}>${UI.icon('sword')}${entry.met === false ? 'Jogar mesmo assim' : 'Jogar sem pagar'}</button>`);
        }
        const scroll = box.querySelector('.hw-box') ? box.querySelector('.hw-box').scrollTop : 0;
        box.innerHTML = `<section class="hw-box" role="dialog" aria-modal="true" aria-labelledby="hwTitle">
            <header><h3 id="hwTitle">${title}</h3><button type="button" data-hw="close" aria-label="Fechar">${UI.icon('x')}</button></header>
            <p class="hw-lead">${lead}</p>${body}<footer>${buttons}</footer></section>`;
        box.querySelector('.hw-box').scrollTop = scroll;
    }

    function onClick(e) {
        e.stopPropagation();
        if (e.target === box) { close(true); return; }
        const card = e.target.closest('[data-hw-card]');
        if (card) {
            view.pick = card.dataset.hwCard;
            hideCardHoverPreview();   // a carta grande cobriria os botoes
            draw();
            const again = box.querySelector(`[data-hw-card="${view.pick}"]`);
            if (again) again.focus({ preventScroll: true });
            return;
        }
        const el = e.target.closest('[data-hw]');
        if (!el || el.disabled) return;
        const { source, pick } = view, what = el.dataset.hw;
        if (what === 'close' || what === 'later') { close(true); return; }
        if (what === 'skip') { if (sendAction('hideaway_skip', { source })) close(false); return; }
        if (!sendAction(what === 'hide' ? 'hideaway_hide' : 'hideaway_play', { source, card_id: pick })) return;
        if (what === 'play') { close(false); return; }
        view.busy = true;   // a mesa responde com o estado novo e a janela fecha (ou pede a segunda carta)
        draw();
    }

    // ---- o selo na carta fonte
    function paintTags() {
        const want = {};
        Object.entries(all().sources).forEach(([id, entry]) => {
            const own = !IS_SPECTATOR && entry.seat === mySeat, ready = own && entry.met === true && !entry.back;
            want[id] = { own, icon: 'eye-slash', label: ready ? 'Pode jogar' : 'Escondida', on: ready, act: () => (ready ? play(id) : peek(id)),
                title: own ? (ready ? 'Jogar a carta escondida' : 'Ver a carta escondida') : 'Tem uma carta escondida no exílio' };
        });
        mine().forEach(item => { want[item.source] = { own: true, icon: 'eye-slash', label: 'Esconder', on: true, act: () => choose(item.source), title: 'Escolher a carta que fica escondida' }; });
        document.querySelectorAll('.card .hw-tag').forEach(tag => {
            const card = tag.closest('.card');
            if (!card || !want[card.dataset.id]) tag.remove();
        });
        Object.entries(want).forEach(([id, spec]) => {
            const el = fieldCardEl(id);
            if (!el) return;
            const tiny = el.offsetWidth > 0 && el.offsetWidth < 84;
            const up = /Creature|Vehicle/.test((findCardById(id) || {}).type_line || '');   // embaixo fica o poder/resistencia
            const sig = [spec.own, spec.label, tiny].join('|');
            let tag = el.querySelector('.hw-tag');
            if (tag && tag.dataset.sig === sig) return;
            if (tag) tag.remove();
            tag = document.createElement(spec.own ? 'button' : 'span');
            tag.className = 'hw-tag' + (spec.on ? ' is-on' : '') + (tiny ? ' is-tiny' : '') + (up ? ' is-up' : '');
            tag.dataset.sig = sig;
            tag.title = spec.title;
            tag.innerHTML = UI.icon(spec.icon) + `<span>${spec.label}</span>`;
            if (spec.own) {
                tag.type = 'button';
                tag.setAttribute('aria-label', spec.title);
                // a carta e arrastavel e clicavel: o botao nao pode virar, selecionar nem arrastar
                ['mousedown', 'pointerdown', 'touchstart', 'dblclick'].forEach(kind => tag.addEventListener(kind, e => e.stopPropagation(), { passive: true }));
                tag.addEventListener('click', e => { e.stopPropagation(); e.preventDefault(); spec.act(); });
            }
            el.appendChild(tag);
        });
    }

    function paint() {
        if (!gameState || !gameState.players) return;
        paintTags();
        if (view) {
            const item = waiting(view.source);
            if (view.mode === 'choose' && (!item || item.times !== view.data.times)) close(false);
            else if (view.mode === 'peek') {
                const entry = hidden(view.source);
                if (!entry || view.data.cards.some(card => !entry.cards.includes(card.id))) close(false); else draw();
            }
        }
        const next = !view && mine().find(item => !later.has(keyOf(item)));
        if (next) look(next);
    }

    // ---- menu da carta no PC e painel dela no celular
    function options(card, isMe) {
        if (!isMe || IS_SPECTATOR) return [];
        const entry = hidden(card.id), many = entry && entry.cards.length > 1;
        const found = [];
        if (waiting(card.id)) found.push(['eye-slash', 'Escolher a carta para esconder', 'choose', 'Esconder carta'], ['x', 'Não esconder carta', 'skip', 'Não esconder']);
        if (entry) {
            found.push(['eye', many ? 'Ver as cartas escondidas' : 'Ver a carta escondida', 'peek', 'Ver escondida']);
            if (!entry.back) found.push(['sword', `Jogar a carta escondida (${entry.met === true ? 'condição cumprida' : entry.met === false ? 'ainda não' : 'confira a condição'})`, 'play', 'Jogar escondida']);
        } else if (!waiting(card.id) && hasKeyword(card)) found.push(['eye-slash', 'Esconder uma carta do topo', 'choose', 'Esconder carta']);
        return found;
    }
    function run(kind, id) {
        if (kind === 'skip') sendAction('hideaway_skip', { source: id });
        else ({ choose, peek, play })[kind](id);
    }
    function menuItems(card, isMe) {
        const found = options(card, isMe).map(([icon, label, kind]) => ({ label, icon, action: `hideContextMenu(); HW.run('${kind}', '${card.id}');` }));
        return found.length ? found.concat({ divider: true }) : [];
    }
    // No exilio: a carta virada para baixo abre pela fonte dela
    function exileItems(cardId) {
        const source = Object.keys(all().sources).find(id => hidden(id) && hidden(id).cards.includes(cardId));
        return source ? [{ label: 'Ver a carta escondida', icon: 'eye', action: `hideContextMenu(); HW.run('peek', '${source}');` }, { divider: true }] : [];
    }

    cfAfterRender.push(paint);

    const handleMessageBase = handleMessage;
    handleMessage = function (data) {
        handleMessageBase(data);
        if (!data) return;
        if (data.type === 'private_action' && data.action === 'hideaway_look') { if (waiting(data.data.source)) open('choose', data.data); }
        else if (data.type === 'private_action' && data.action === 'hideaway_peek') { if (data.data.cards.length) open('peek', data.data); }
        else if (data.type === 'action_result' && data.action === 'hideaway_hide' && data.result && !data.result.success && view) {
            const item = waiting(view.source);
            close(false);
            asked.at = 0;
            if (item) look(item);
        }
    };

    return { run, options, menuItems, exileItems };
})();
