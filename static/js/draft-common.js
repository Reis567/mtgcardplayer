/* DRAFT-TELA: o que as telas do draft dividem: carta, previa grande, agrupamento e curva. */
(function () {
    'use strict';

    const esc = UI.escapeHtml, icon = UI.icon;
    const KIND_ICONS = { set: 'archive', year: 'calendar', general: 'globe', tribal: 'paw-print', cube: 'cube', pauper: 'coins', theme: 'sparkle', colors: 'palette', chaos: 'shuffle' };
    const COLORS = ['W', 'U', 'B', 'R', 'G'];
    const BASICS = { W: 'Planície', U: 'Ilha', B: 'Pântano', R: 'Montanha', G: 'Floresta' };
    const RARITY = { common: 'Comum', uncommon: 'Incomum', rare: 'Rara', mythic: 'Mítica', special: 'Especial', bonus: 'Bônus' };
    const RARITY_ORDER = { mythic: 0, rare: 1, special: 1, bonus: 1, uncommon: 2, common: 3 };

    const cards = new Map();      // toda carta desenhada na tela, pelo token (previa e ampliacao leem daqui)
    const touch = window.matchMedia('(hover: none)');
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)');

    function remember(list) { (list || []).forEach(card => cards.set(String(card.token), card)); return list || []; }

    const isLand = card => /\bLand\b/.test(front(card).type_line);
    const isCreature = card => /\bCreature\b/.test(front(card).type_line) && !isLand(card);
    // Carta de duas faces: conta pela frente, que e como ela sai da mao
    function front(card) { return { type_line: String(card.type_line || '').split(' // ')[0] }; }
    const colorsOf = card => COLORS.filter(c => String(card.colors || '').indexOf(c) !== -1);

    /* A carta desenhada. Sem imagem (ou imagem que nao carregou) fica o nome, o custo e o tipo. */
    function face(card) {
        if (card.blind) return '<span class="dc-blind">' + icon('eye-closed') + '<span>' + (UI.mana(card.mana_cost, 'mana-lg') || 'Sem custo') + '</span></span>';
        const text = '<span class="dc-text"><b>' + esc(card.name) + '</b><span>' + UI.mana(card.mana_cost) + '</span><small>' + esc(card.type_line) + '</small></span>';
        return text + (card.image ? '<img src="' + esc(card.image) + '" alt="' + esc(card.name) + '" draggable="false" onerror="this.remove()">' : '');
    }

    const short = card => String(card.name || '').split(' // ')[0];

    /* ---------- Grupos: por custo, cor, tipo ou ordem de escolha ---------- */
    const GROUPS = {
        cost: {
            label: 'Custo', keys: ['1', '2', '3', '4', '5', '6', 'land'],
            names: { 1: 'Custo 0-1', 2: 'Custo 2', 3: 'Custo 3', 4: 'Custo 4', 5: 'Custo 5', 6: 'Custo 6+', land: 'Terrenos' },
            of: card => isLand(card) ? 'land' : String(Math.min(6, Math.max(1, Math.floor(card.cmc || 0)))),
        },
        color: {
            label: 'Cor', keys: ['W', 'U', 'B', 'R', 'G', 'M', 'C'],
            names: { W: 'Branco', U: 'Azul', B: 'Preto', R: 'Vermelho', G: 'Verde', M: 'Várias cores', C: 'Sem cor' },
            of: card => { const c = colorsOf(card); return c.length > 1 ? 'M' : (c[0] || 'C'); },
        },
        type: {
            label: 'Tipo', keys: ['creature', 'instant', 'sorcery', 'artifact', 'enchantment', 'other', 'land'],
            names: { creature: 'Criaturas', instant: 'Instantâneas', sorcery: 'Feitiços', artifact: 'Artefatos', enchantment: 'Encantamentos', other: 'Outras', land: 'Terrenos' },
            of: card => {
                const t = front(card).type_line;
                return isLand(card) ? 'land' : /Creature/.test(t) ? 'creature' : /Instant/.test(t) ? 'instant' : /Sorcery/.test(t) ? 'sorcery'
                    : /Artifact/.test(t) ? 'artifact' : /Enchantment/.test(t) ? 'enchantment' : 'other';
            },
        },
        rarity: {
            label: 'Raridade', keys: ['mythic', 'rare', 'uncommon', 'common', 'special'],
            names: { mythic: 'Míticas', rare: 'Raras', uncommon: 'Incomuns', common: 'Comuns', special: 'Especiais' },
            of: card => GROUPS.rarity.names[card.rarity] ? card.rarity : 'special',
        },
        // So na montagem: o servidor manda a funcao de cada carta
        role: {
            label: 'Função', keys: ['creature', 'removal', 'trick', 'other', 'fixer', 'land'],
            names: { creature: 'Criaturas', removal: 'Remoção', trick: 'Truques', other: 'Outras', fixer: 'Mana', land: 'Terrenos' },
            of: card => isLand(card) ? 'land' : GROUPS.role.names[card.role] ? card.role : 'other',
        },
    };

    const colorRank = card => { const c = colorsOf(card); return c.length > 1 ? 5 : c.length ? COLORS.indexOf(c[0]) : 6; };
    function byCost(a, b) { return (a.cmc || 0) - (b.cmc || 0) || colorRank(a) - colorRank(b) || String(a.name).localeCompare(b.name); }
    function byRarity(a, b) {
        const rank = card => RARITY_ORDER[card.rarity] == null ? 3 : RARITY_ORDER[card.rarity];
        return rank(a) - rank(b) || colorRank(a) - colorRank(b) || byCost(a, b);
    }

    function group(list, by) {
        const g = GROUPS[by] || GROUPS.cost;
        const out = {};
        g.keys.forEach(key => { out[key] = []; });
        list.forEach(card => out[g.of(card)].push(card));
        return g.keys.map(key => ({ key: key, name: g.names[key], cards: out[key].sort(byCost) }));
    }

    /* Da para pagar esta carta so com estas cores? Hibrido vale por qualquer um dos lados; terreno sempre cabe */
    function castable(card, colors) {
        const symbols = String(card.mana_cost || '').split(' // ')[0].match(/\{[^}]+\}/g) || [];
        return symbols.every(symbol => { const own = COLORS.filter(c => symbol.indexOf(c) !== -1); return !own.length || /[2P]/.test(symbol) || own.some(c => colors.indexOf(c) !== -1); });
    }

    /* ---------- Filtros por carta: o mesmo painel na escolha e na montagem ---------- */
    const typeOf = card => front(card).type_line;
    const subtypes = card => { const t = typeOf(card); return /Creature/.test(t) && t.indexOf('\u2014') !== -1 ? t.split('\u2014')[1].trim().split(/\s+/) : []; };
    const WORDS = { Flying: 'Voar', Trample: 'Atropelar', Haste: 'Ímpeto', Deathtouch: 'Toque mortífero', Lifelink: 'Vínculo com a vida', 'First strike': 'Iniciativa', 'Double strike': 'Golpe duplo', Vigilance: 'Vigilância', Menace: 'Ameaçar', Reach: 'Alcance', Ward: 'Salvaguarda', Flash: 'Lampejo', Defender: 'Defensor', Prowess: 'Destreza', Hexproof: 'Resistência a magia', Indestructible: 'Indestrutível', Kicker: 'Reforçar', Equip: 'Equipar', Cycling: 'Reciclar' };
    const TYPES = { Creature: 'Criatura', Instant: 'Instantânea', Sorcery: 'Feitiço', Artifact: 'Artefato', Enchantment: 'Encantamento', Planeswalker: 'Planeswalker', Battle: 'Batalha', Land: 'Terreno' };
    const FACETS = {
        rarity: { label: 'Raridade', names: RARITY, order: ['mythic', 'rare', 'uncommon', 'common', 'special', 'bonus'], of: card => [card.rarity] },
        type: { label: 'Tipo', names: TYPES, order: Object.keys(TYPES), of: card => Object.keys(TYPES).filter(t => typeOf(card).split('\u2014')[0].indexOf(t) !== -1) },
        super: { label: 'Supertipo', names: { Legendary: 'Lendária', Snow: 'Da neve', Basic: 'Básico', World: 'Mundial' }, order: ['Legendary', 'Snow', 'Basic', 'World'], of: card => typeOf(card).split('\u2014')[0].split(' ') },
        cost: { label: 'Custo', names: { 0: '0', 1: '1', 2: '2', 3: '3', 4: '4', 5: '5', 6: '6 ou mais' }, order: ['0', '1', '2', '3', '4', '5', '6'], of: card => isLand(card) ? [] : [String(Math.min(6, Math.floor(card.cmc || 0)))] },
        tribe: { label: 'Tribo', names: {}, of: subtypes },
        word: { label: 'Habilidade', names: WORDS, of: card => String(card.keywords || '').split(',').map(w => w.trim()).filter(w => WORDS[w]) },
    };
    const passes = (card, facets) => Object.keys(facets).every(key => !facets[key].length || FACETS[key].of(card).some(value => facets[key].indexOf(value) !== -1));
    const facetCount = facets => Object.keys(facets).reduce((sum, key) => sum + facets[key].length, 0);
    /* So o que existe nestas cartas, com a quantidade de cada. names: tribos em portugues */
    function facetPanel(list, facets, names) {
        return Object.keys(FACETS).map(key => {
            const f = FACETS[key], n = {}, label = value => (key === 'tribe' ? (names || {})[value] : f.names[value]) || value;
            list.forEach(card => new Set(f.of(card)).forEach(value => { if (key === 'tribe' || f.names[value]) n[value] = (n[value] || 0) + 1; }));
            (facets[key] || []).forEach(value => { n[value] = n[value] || 0; });
            const values = Object.keys(n).sort((a, b) => f.order ? f.order.indexOf(a) - f.order.indexOf(b) : n[b] - n[a] || label(a).localeCompare(label(b)));
            if (!values.length) return '';
            return '<div class="df-row"><h4>' + f.label + '</h4><div class="df-chips">' + values.map(value => '<button type="button" class="df-chip" data-facet="' + key + '" data-value="' + esc(value) + '" aria-label="' + f.label + ' ' + esc(label(value)) + ', ' + n[value] + (n[value] === 1 ? ' carta' : ' cartas') + '" aria-pressed="' + ((facets[key] || []).indexOf(value) !== -1) + '">' + (key === 'cost' && value !== '6' ? UI.mana('{' + value + '}') : esc(label(value))) + '<span class="num">' + n[value] + '</span></button>').join('') + '</div></div>';
        }).join('');
    }

    /* Curva: quantas magicas de cada custo, sem os terrenos */
    function curve(list) {
        const buckets = group(list.filter(card => !isLand(card)), 'cost').slice(0, 6);
        const top = Math.max(4, ...buckets.map(b => b.cards.length));
        return '<div class="d-curve" role="img" aria-label="Curva de mana: ' + buckets.map(b => b.cards.length + ' de ' + b.name.toLowerCase()).join(', ') + '">' +
            buckets.map(b => '<span class="d-curve-col"><b>' + (b.cards.length || '') + '</b><i style="height:' + Math.round(b.cards.length / top * 100) + '%"></i><small>' +
                (b.key === '1' ? '0-1' : b.key === '6' ? '6+' : b.key) + '</small></span>').join('') + '</div>';
    }

    function counts(list) {
        const creatures = list.filter(isCreature).length, lands = list.filter(isLand).length;
        return { creatures: creatures, lands: lands, spells: list.length - creatures - lands };
    }

    /* Uma linha: criaturas, magicas e terrenos */
    function split(c, lands) {
        const part = (n, one, many) => '<span><b class="num">' + n + '</b> ' + (n === 1 ? one : many) + '</span>';
        return '<p class="d-split">' + part(c.creatures, 'criatura', 'criaturas') + part(c.spells, 'mágica', 'mágicas') + part(lands, 'terreno', 'terrenos') + '</p>';
    }

    /* Quantos basicos de cada cor completam o deck, na proporcao dos simbolos de mana das cartas */
    function suggestBasics(main, size) {
        const need = Math.max(0, (size || 40) - main.length);
        const weight = { W: 0, U: 0, B: 0, R: 0, G: 0 };
        main.forEach(card => {
            if (isLand(card)) return;
            String(card.mana_cost || '').split('//')[0].replace(/\{([^}]+)\}/g, (_, symbol) => {
                const hits = COLORS.filter(c => symbol.toUpperCase().indexOf(c) !== -1);
                hits.forEach(c => { weight[c] += 1 / hits.length; });
                return '';
            });
        });
        const total = COLORS.reduce((sum, c) => sum + weight[c], 0);
        const out = { W: 0, U: 0, B: 0, R: 0, G: 0 };
        if (!need || !total) return out;
        const parts = COLORS.filter(c => weight[c] > 0).map(c => ({ c: c, exact: need * weight[c] / total }));
        // Toda cor usada ganha ao menos um terreno; o resto vai para as maiores sobras
        parts.forEach(p => { out[p.c] = Math.floor(p.exact); });
        let left = need - parts.reduce((sum, p) => sum + out[p.c], 0);
        parts.sort((a, b) => (b.exact % 1) - (a.exact % 1));
        for (let i = 0; left > 0; i = (i + 1) % parts.length, left--) out[parts[i].c]++;
        parts.forEach(p => {
            if (out[p.c]) return;
            const rich = parts.reduce((best, q) => out[q.c] > out[best.c] ? q : best, parts[0]);
            if (out[rich.c] > 1) { out[rich.c]--; out[p.c]++; }
        });
        return out;
    }

    /* ---------- Previa grande ao passar o mouse: qualquer elemento com data-card="token" ---------- */
    let box = null, timer = 0, shown = null;
    function hidePreview() { clearTimeout(timer); shown = null; if (box) box.hidden = true; }
    function sharpen(target, card) {
        if (!target || !card.image_large || card.image_large === card.image) return;
        const big = new Image();
        big.onload = () => { if (document.contains(target)) target.src = big.src; };
        big.src = card.image_large;
    }
    function showPreview(el, card) {
        if (!document.contains(el)) return;
        if (!box) {
            box = document.createElement('div');
            box.className = 'd-preview';
            box.setAttribute('aria-hidden', 'true');
            document.body.appendChild(box);
        }
        const faces = [card.image_large || card.image, card.back_image].filter(Boolean);
        if (!faces.length) return;
        // A imagem que ja esta na tela entra na hora; a grande troca quando chegar
        box.innerHTML = faces.map((src, i) => '<img src="' + esc(i || !card.image ? src : card.image) + '" alt="">').join('');
        sharpen(box.firstChild, card);
        const width = Math.min(340, (window.innerHeight - 40) / 1.394, (window.innerWidth - 40) / faces.length - 10);
        const total = width * faces.length + 12 * (faces.length - 1), height = width * 1.394;
        const r = el.getBoundingClientRect();
        const roomLeft = r.left, roomRight = window.innerWidth - r.right;
        let x = roomRight >= roomLeft ? r.right + 14 : r.left - total - 14;
        x = Math.max(10, Math.min(x, window.innerWidth - total - 10));
        const y = Math.max(10, Math.min(r.top + r.height / 2 - height / 2, window.innerHeight - height - 10));
        box.style.cssText = 'left:' + x + 'px;top:' + y + 'px;--pw:' + width + 'px';
        box.hidden = false;
    }
    let still = { x: -99, y: -99 }, pointer = { x: 0, y: 0 };
    /* A tela trocou as cartas debaixo do mouse: so volta a mostrar a previa quando ele se mexer de verdade */
    function settle() { hidePreview(); still = { x: pointer.x, y: pointer.y }; }
    function hover(event) {
        pointer = { x: event.clientX, y: event.clientY };
        if (event.pointerType !== 'mouse' || Math.abs(pointer.x - still.x) + Math.abs(pointer.y - still.y) < 8) return;
        still = { x: -99, y: -99 };
        const el = event.target.closest && event.target.closest('[data-card]');
        if (el === shown) return;
        hidePreview();
        if (!el || el.closest('.is-dealing')) return;
        const card = cards.get(el.dataset.card);
        if (!card) return;
        shown = el;
        timer = setTimeout(() => showPreview(el, card), 220);
    }
    document.addEventListener('pointerover', hover);
    document.addEventListener('pointermove', event => { if (still.x > -99) hover(event); else pointer = { x: event.clientX, y: event.clientY }; }, { passive: true });
    document.addEventListener('scroll', hidePreview, true);
    document.addEventListener('dragstart', hidePreview, true);
    window.addEventListener('blur', hidePreview);
    document.documentElement.addEventListener('mouseleave', hidePreview);

    /* ---------- Janela simples: titulo, conteudo e o que fazer ao tocar num botao com data-act ---------- */
    let openDialog = null;
    function closeDialog() { if (openDialog) openDialog(); }
    function dialog(title, html, acts, extra) {
        closeDialog();
        hidePreview();
        const before = document.activeElement, el = document.createElement('div');
        el.className = 'modal is-open d-dialog ' + (extra || '');
        el.setAttribute('role', 'dialog');
        el.setAttribute('aria-modal', 'true');
        el.setAttribute('aria-label', title);
        el.innerHTML = '<div class="modal-box"><div class="modal-head"><h3>' + esc(title) + '</h3><button type="button" class="btn btn-quiet btn-icon btn-sm" data-act="close" aria-label="Fechar">' + icon('x') + '</button></div><div class="modal-body">' + html + '</div></div>';
        function close() { document.removeEventListener('keydown', key, true); el.remove(); openDialog = null; if (before && before.focus && document.contains(before)) before.focus({ preventScroll: true }); }
        function key(event) { if (event.key === 'Escape') { event.stopPropagation(); close(); } }
        el.addEventListener('click', event => {
            const button = event.target.closest('[data-act]');
            if (!button) { if (event.target === el) close(); return; }
            if (button.disabled) return;
            close();
            if (button.dataset.act !== 'close') acts[button.dataset.act](button);
        });
        document.addEventListener('keydown', key, true);
        document.body.appendChild(el);
        openDialog = close;
        el.querySelector('.modal-head .btn').focus({ preventScroll: true });
        return { el: el, close: close, body: el.querySelector('.modal-body') };
    }

    /* Quantas cartas de cada cor: a pilha em um olhar */
    function colorBar(list) {
        const spells = list.filter(card => !isLand(card));
        const rows = COLORS.map(c => ({ c: c, n: spells.filter(card => colorsOf(card).indexOf(c) !== -1).length })).filter(r => r.n);
        return rows.length ? '<p class="d-colors" aria-label="Cartas de cada cor">' + rows.map(r => '<span>' + UI.mana('{' + r.c + '}') + '<b class="num">' + r.n + '</b></span>').join('') + '</p>' : '';
    }

    /* ---------- Carta ampliada (toque): imagem grande, verso e as acoes que a tela mandar ---------- */
    let openZoom = null;
    function closeZoom() { if (openZoom) openZoom(); }
    function zoom(card, actions, note) {
        closeZoom();
        hidePreview();
        const before = document.activeElement;
        const el = document.createElement('div');
        el.className = 'modal is-open d-zoom';
        el.setAttribute('role', 'dialog');
        el.setAttribute('aria-modal', 'true');
        el.setAttribute('aria-label', card.name);
        el.innerHTML = '<div class="d-zoom-box"><div class="d-zoom-card dc">' + face(card) + '</div>' + (note ? '<p class="d-zoom-note">' + esc(note) + '</p>' : '') +
            '<div class="d-zoom-actions">' +
            (card.back_image ? '<button type="button" class="btn" data-z="flip">' + icon('arrows-clockwise') + ' Ver o verso</button>' : '') +
            (actions || []).map((a, i) => '<button type="button" class="btn ' + (a.primary ? 'btn-primary' : '') + '" data-z="' + i + '">' + icon(a.icon) + ' ' + esc(a.label) + '</button>').join('') +
            (window.Pastas ? Pastas.button(card.id, 'texto') : '') +   // PASTAS
            '<button type="button" class="btn btn-ghost" data-z="close">' + icon('x') + ' Fechar</button></div></div>';
        let back = false;
        function close() { document.removeEventListener('keydown', key, true); el.remove(); openZoom = null; if (before && before.focus && document.contains(before)) before.focus({ preventScroll: true }); }
        function key(event) { if (event.key === 'Escape') { event.stopPropagation(); close(); } }
        openZoom = close;
        el.addEventListener('click', event => {
            const button = event.target.closest('[data-z]');
            if (!button) { if (!event.target.closest('.d-zoom-card')) close(); return; }
            if (button.dataset.z === 'flip') {
                back = !back;
                el.querySelector('.d-zoom-card').innerHTML = face(back ? { ...card, name: card.back_name || card.name, image: card.back_image } : card);
                if (!back) sharpen(el.querySelector('.d-zoom-card img'), card);
                button.innerHTML = icon('arrows-clockwise') + (back ? ' Ver a frente' : ' Ver o verso');
                return;
            }
            close();
            if (button.dataset.z !== 'close') actions[+button.dataset.z].run();
        });
        document.addEventListener('keydown', key, true);
        document.body.appendChild(el);
        sharpen(el.querySelector('.d-zoom-card img'), card);
        el.querySelector('[data-z="close"]').focus({ preventScroll: true });
        return close;
    }

    /* Troca o conteudo so quando mudou: nao pisca, nao perde foco nem rolagem */
    function put(el, html) {
        if (!el || el._html === html) return false;
        el._html = html;
        el.innerHTML = html;
        return true;
    }

    function kindLine(event) {
        const kind = event.kind_label || 'Draft', own = event.label || '';
        const label = event.kind === 'pauper' ? (kind.indexOf(',') === -1 ? own : kind.split(',')[0] + ': ' + own) : !own ? kind : own.indexOf(kind) === 0 ? own : kind + ': ' + own;
        return icon(KIND_ICONS[event.kind] || 'cards-three') + '<span>' + esc(label) + '</span>';
    }

    /* "De novo com o mesmo grupo": qualquer botao com data-again="<id do draft>" */
    document.addEventListener('click', event => {
        const button = event.target.closest('[data-again]');
        if (!button || button.disabled) return;
        button.disabled = true;
        fetch('/draft/api/' + button.dataset.again + '/action/', {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' }, body: JSON.stringify({ type: 'again' }),
        }).then(r => r.json()).then(answer => {
            if (answer.ok && answer.data) { location.href = '/draft/' + answer.data.id + '/'; return; }
            throw new Error(answer.error || 'Não deu certo. Tente de novo.');
        }).catch(error => { button.disabled = false; UI.toast(error instanceof TypeError ? 'Sem conexão agora. Tente de novo em instantes.' : error.message, 'error', 4500); });
    });

    window.Draft = {
        esc, icon, put, face, zoom, remember, cards, group, castable, passes, facetCount, facetPanel, GROUPS, curve, counts, split, suggestBasics, byCost, byRarity,
        isLand, isCreature, colorsOf, hidePreview, settle, dialog, closeDialog, closeZoom, colorBar, kindLine, KIND_ICONS, short, COLORS, BASICS, RARITY, touch, calm,
    };
})();
