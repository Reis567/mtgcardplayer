/* MAGICA: instantanea e feitico que esperam no campo o "Resolver" de quem jogou.

   O servidor diz quais sao e para onde cada uma vai (gameState.resolving, de game/magica.py). Aqui: o botao
   na propria carta, a faixa com o nome (na faixa da mao; no celular, acima das zonas) e os outros destinos.
   Nada sai sozinho: so com o toque de quem jogou. Todos veem o selo "Resolvendo". */
const MG = (function () {
    'use strict';

    const LABELS = {
        graveyard: ['Cemitério', 'skull'], exile: ['Exílio', 'prohibit'], hand: ['Minha mão', 'hand'],
        library: ['Embaralhar na biblioteca', 'shuffle'], command: ['Zona de comando', 'crown'],
        gone: ['A cópia deixa de existir', 'x'], stay: ['Deixar no campo', 'push-pin'],
    };
    const sent = new Map();   // id -> quando mandei resolver (o botao espera a mesa responder)
    let bar = null;

    function all() {
        return (gameState && gameState.status !== 'finished' && gameState.resolving) || {};
    }

    function mineList() {
        if (IS_SPECTATOR) return [];
        const spells = all();
        const field = ((gameState.zones_data || {})[mySeat] || {}).battlefield || [];
        // a ultima que entrou fica na frente
        return field.filter(card => spells[card.id]).map(card => Object.assign({ id: card.id, name: card.name }, spells[card.id])).reverse();
    }

    function busy(id) {
        return Date.now() - (sent.get(id) || 0) < 4000;
    }

    function resolve(id, zone) {
        if (busy(id)) return;
        if (!sendAction('resolve_spell', zone ? { object_id: id, zone } : { object_id: id })) return;
        sent.set(id, Date.now());
        if (typeof hideContextMenu === 'function') hideContextMenu();
        paint();
        setTimeout(paint, 4100);
    }

    function where(spell) {
        return (LABELS[spell.to] || LABELS.graveyard)[0].toLowerCase();
    }

    // Os destinos, para o menu da carta e para a seta da faixa
    function options(id) {
        const spell = all()[id];
        if (!spell) return [];
        return spell.can.map((zone, index) => ({
            label: zone === 'stay' ? LABELS.stay[0] : `${index ? 'Resolver: ' : 'Resolver ('}${LABELS[zone][0].toLowerCase()}${index ? '' : ')'}`,
            icon: LABELS[zone][1], action: `MG.resolve('${id}', '${zone === 'gone' ? '' : zone}'); hideContextMenu();`,
        }));
    }

    // No menu da carta: a magica, ou a outra metade de uma criatura (aventura, presagio)
    function menuItems(card, isMe) {
        if (!isMe) return [];
        const found = options(card.id);
        if (found.length) return found.concat({ divider: true });
        if (card.layout !== 'adventure' || card.is_face_down || !/\b(Adventure|Omen)\b/.test(card.type_line || '')) return [];
        const omen = /\bOmen\b/.test(card.type_line);
        const other = escapeHtml(String(card.full_name || card.name).split(' // ')[1] || 'a mágica');
        return [{ label: `Resolver ${other} (${card.is_token ? 'cópia some' : omen ? 'embaralhar' : 'exílio'})`, icon: 'check',
            action: `MG.resolve('${card.id}'); hideContextMenu();` }, { divider: true }];
    }

    function openMenu(e, id) {
        e.stopPropagation();
        const at = { clientX: e.clientX || window.innerWidth / 2, clientY: e.clientY || window.innerHeight / 2, preventDefault() {} };
        setTimeout(() => showContextMenu(at, options(id), true), 0);
    }

    // ---- o selo e o botao na carta
    function paintCards() {
        const spells = all();
        document.querySelectorAll('.card .mg-tag').forEach(tag => {
            const card = tag.closest('.card');
            if (!card || !spells[card.dataset.id]) { if (card) card.classList.remove('mg-on'); tag.remove(); }
        });
        document.querySelectorAll('.card.mg-on').forEach(el => { if (!spells[el.dataset.id]) el.classList.remove('mg-on'); });
        Object.entries(spells).forEach(([id, spell]) => {
            const el = fieldCardEl(id);
            if (!el) return;
            const mine = !IS_SPECTATOR && spell.seat === mySeat;
            const tiny = el.offsetWidth > 0 && el.offsetWidth < 74;   // carta pequena: so o icone
            const sig = `${mine}|${busy(id)}|${spell.to}|${tiny}`;
            let tag = el.querySelector('.mg-tag');
            el.classList.add('mg-on');
            if (tag && tag.dataset.sig === sig) return;
            if (tag) tag.remove();
            tag = document.createElement(mine ? 'button' : 'span');
            tag.className = 'mg-tag' + (mine ? ' is-mine' : '') + (tiny ? ' is-tiny' : '');
            tag.dataset.sig = sig;
            if (mine) {
                tag.type = 'button';
                tag.disabled = busy(id);
                tag.setAttribute('aria-label', 'Resolver');
                tag.title = `A mágica resolveu: vai para ${where(spell)}${spell.why ? ` (${spell.why})` : ''}`;
                tag.innerHTML = UI.icon('check') + `<span>${busy(id) ? 'Indo' : 'Resolver'}</span>`;
                // a carta e arrastavel e clicavel: o botao nao pode virar, selecionar nem arrastar
                ['mousedown', 'pointerdown', 'touchstart', 'dblclick'].forEach(kind => tag.addEventListener(kind, e => e.stopPropagation(), { passive: true }));
                tag.addEventListener('click', e => { e.stopPropagation(); e.preventDefault(); resolve(id); });
            } else {
                tag.innerHTML = UI.icon('hourglass') + '<span>Resolvendo</span>';
            }
            el.appendChild(tag);
        });
    }

    // ---- a faixa: nome da magica, Resolver e outros destinos
    function place() {
        if (!bar) return;
        const header = document.querySelector('#myHandContainer.show .my-hand-header');
        const inHand = !!header && header.getClientRects().length > 0;
        const parent = inHand ? header : document.body;
        if (bar.parentNode !== parent) {
            if (inHand) header.insertBefore(bar, header.querySelector('h3').nextSibling); else document.body.appendChild(bar);
        }
        bar.classList.toggle('is-hand', inHand);
        bar.classList.toggle('is-float', !inHand);
        if (inHand) { bar.style.bottom = ''; return; }
        // acima das zonas e do que ja flutua ali (Respondo, controles)
        const zones = document.querySelector('.my-zones-row');
        let top = zones && zones.getClientRects().length ? zones.getBoundingClientRect().top : window.innerHeight;
        document.querySelectorAll('.cf-respond-float, .bt-dock.is-float').forEach(node => {
            const rect = node.getBoundingClientRect();
            if (rect.height > 10 && rect.top > window.innerHeight / 2) top = Math.min(top, rect.top);
        });
        bar.style.bottom = Math.max(8, Math.round(window.innerHeight - top) + 8) + 'px';
    }

    function paintBar() {
        const list = mineList();
        if (!list.length) { if (bar) bar.remove(); bar = null; return; }
        if (!bar) {
            bar = document.createElement('div');
            bar.id = 'mgBar';
            bar.className = 'mg-bar';
            bar.setAttribute('role', 'status');
            bar.addEventListener('click', e => {
                const el = e.target.closest('[data-mg]');
                if (!el || el.disabled) return;
                if (el.dataset.mg === 'more') openMenu(e, el.dataset.id); else { e.stopPropagation(); resolve(el.dataset.id); }
            });
        }
        const spell = list[0];
        const html = `<span class="mg-name"><b>${escapeHtml(spell.name)}</b><small>${list.length > 1 ? `e mais ${list.length - 1} resolvendo` : 'resolvendo'}</small></span>
            <button type="button" class="mg-go" data-mg="go" data-id="${spell.id}" ${busy(spell.id) ? 'disabled' : ''} title="${escapeHtml(spell.why ? `Vai para ${where(spell)}: ${spell.why}` : `Vai para ${where(spell)}`)}">${UI.icon('check')}<span>Resolver</span><small>${escapeHtml(spell.to === 'gone' ? 'some' : spell.to === 'library' ? 'embaralha' : where(spell))}</small></button>
            <button type="button" class="mg-more" data-mg="more" data-id="${spell.id}" aria-label="Outro destino" title="Outro destino, ou deixar no campo">${UI.icon('caret-up')}</button>`;
        if (bar.dataset.sig !== html) { bar.dataset.sig = html; bar.innerHTML = html; }
        place();
    }

    function paint() {
        if (!gameState || !gameState.players) return;
        [...sent.keys()].forEach(id => { if (!all()[id]) sent.delete(id); });
        paintCards();
        paintBar();
    }

    cfAfterRender.push(paint);
    window.addEventListener('resize', place);
    setInterval(place, 500);   // a mao abre e fecha, e o que flutua embaixo muda, sem a mesa redesenhar

    const handleMessageBase = handleMessage;
    handleMessage = function (data) {
        handleMessageBase(data);
        if (data && data.type === 'action_result' && data.action === 'resolve_spell' && data.result && !data.result.success) { sent.clear(); paint(); }
    };

    return { resolve, options, menuItems, mine: mineList, canResolve: id => !!all()[id] && all()[id].seat === mySeat && !IS_SPECTATOR };
})();
