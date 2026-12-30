/* ALTERAR: mudar uma ou varias cartas do campo a mao (poder, habilidades, marcadores, tipo, copia, Saga, lealdade,
   portas), com prazo e com volta. Um painel so; cada toque ja vale e entra no desfazer.
   Le gameState.fx / copies / doors / sagas / chapters (realtime/alterar.py). Vem depois do bonus.js e do pedidos.js. */
const AL = (function () {
    'use strict';

    const esc = escapeHtml, icon = UI.icon;
    const watching = typeof IS_SPECTATOR !== 'undefined' && IS_SPECTATOR;
    const WORDS = [['flying', 'Voar'], ['trample', 'Atropelar'], ['haste', 'Ímpeto'], ['vigilance', 'Vigilância'], ['lifelink', 'Vínculo com a vida'],
        ['deathtouch', 'Toque mortífero'], ['first strike', 'Iniciativa'], ['double strike', 'Golpe duplo'], ['reach', 'Alcance'], ['menace', 'Ameaçar'],
        ['hexproof', 'Resistência a magia'], ['shroud', 'Manto'], ['indestructible', 'Indestrutível'], ['infect', 'Infectar'], ['defender', 'Defensor'],
        ['unblockable', 'Não pode ser bloqueada'], ['cant_block', 'Não pode bloquear'], ['locked', 'Não ataca nem bloqueia']];
    const WORD = Object.fromEntries(WORDS);
    // marcadores: [nome na carta, em portugues, o que a mesa faz com ele]
    const COUNTERS = [['+1/+1', '+1/+1'], ['-1/-1', '-1/-1'], ['charge', 'Carga'], ['shield', 'Escudo', 'pergunta antes de mandar ao cemitério'],
        ['stun', 'Atordoamento', 'gasta um em vez de desvirar'], ['finality', 'Finalidade', 'vai para o exílio em vez do cemitério'],
        ['time', 'Tempo'], ['quest', 'Missão'], ['oil', 'Óleo'], ['level', 'Nível'], ['flying', 'Voar', 'dá a habilidade'],
        ['trample', 'Atropelar', 'dá a habilidade'], ['lifelink', 'Vínculo com a vida', 'dá a habilidade'], ['deathtouch', 'Toque mortífero', 'dá a habilidade'],
        ['indestructible', 'Indestrutível', 'dá a habilidade'], ['hexproof', 'Resistência a magia', 'dá a habilidade'], ['first strike', 'Iniciativa', 'dá a habilidade'],
        ['double strike', 'Golpe duplo', 'dá a habilidade'], ['menace', 'Ameaçar', 'dá a habilidade'], ['reach', 'Alcance', 'dá a habilidade'], ['vigilance', 'Vigilância', 'dá a habilidade']];
    const COUNTER = { ...Object.fromEntries(COUNTERS.map(row => [row[0], row[1]])), loyalty: 'Lealdade', defense: 'Defesa', lore: 'Capítulo', age: 'Idade',
        fade: 'Desvanecimento', verse: 'Verso', storage: 'Armazenamento', depletion: 'Esgotamento', spore: 'Esporo', page: 'Página', ice: 'Gelo', bounty: 'Recompensa', brick: 'Tijolo', study: 'Estudo', wish: 'Desejo', egg: 'Ovo', fate: 'Destino', blood: 'Sangue', gold: 'Ouro', divinity: 'Divindade' };
    const ROMAN = ['0', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII', 'IX', 'X'];
    const STATES = { Suspeita: ['ameaçar e não pode bloquear', { kw: ['menace', 'cant_block'], until: 'always' }], Monstruosa: ['', { lab: 1, until: 'always' }], Renomada: ['', { lab: 1, until: 'always' }],
        Selada: ['neste turno', { lab: 1, until: 'turn' }], Exaurida: ['não desvira na próxima vez', { hold: true, until: 'once' }] };
    const COLORS = [['W', 'Branca'], ['U', 'Azul'], ['B', 'Preta'], ['R', 'Vermelha'], ['G', 'Verde']];

    const typeOf = card => String((card && card.type_line) || '').split(' // ')[0];
    const is = (card, word) => new RegExp('\\b' + word + '\\b').test(typeOf(card));
    const field = seat => (((gameState.zones_data || {})[seat] || {}).battlefield || []);
    const isBotSeat = seat => !!(((gameState.bot || {}).seats || {})[seat]);
    const mine = card => !watching && !!card && (card.controller_seat === mySeat || card.owner_seat === mySeat || isBotSeat(card.controller_seat));
    const onField = id => { for (const player of gameState.players || []) { const card = field(player.seat_position).find(item => item.id === id); if (card) return card; } return null; };
    const fx = id => ((gameState.fx || {})[id]) || [];
    const isCreature = card => !!card && (card.is_face_down || is(card, 'Creature'));
    const signed = value => (Number(value) < 0 ? '−' : '+') + Math.abs(Number(value) || 0);
    const counterName = kind => COUNTER[kind] || kind;

    // ---------------------------------------------------------------- estado do painel
    let box = null;      // { ids, scope, tab, until, src, mode, n, p, t, label, pick, root, sig }

    function targets() {
        if (!box) return [];
        const ids = box.scope === 'team' ? field(mySeat).filter(isCreature).map(card => card.id) : box.scope === 'one' ? box.ids.slice(0, 1) : box.ids;
        return ids.map(onField).filter(mine);
    }

    function open(id, tab) {
        const card = onField(id);
        if (!mine(card)) return;
        hideContextMenu();
        if (typeof TQ !== 'undefined' && TQ.closeSheet) { try { TQ.closeSheet(); } catch (err) { /* ja fechada */ } }
        const many = selectedCards.has(id) && selectedCards.size > 1 ? [id, ...[...selectedCards].filter(item => item !== id && mine(onField(item)))] : [id];
        if (box) box.root.remove();
        const root = document.createElement('div');
        root.className = 'al-panel';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Alterar carta');
        document.body.appendChild(root);
        box = { ids: many, scope: many.length > 1 ? 'many' : 'one', tab: '', until: 'turn', src: '', mode: 'kw', n: 1, p: 1, t: 1, bp: 3, bt: 3, label: '', pick: null, root, sig: '' };
        box.tab = tab && tabs(card).some(row => row[0] === tab) ? tab : tabs(card)[0][0];
        root.addEventListener('click', onClick);
        root.addEventListener('input', onInput);
        root.addEventListener('keydown', e => {
            e.stopPropagation();
            if (e.key === 'Escape') { if (box.pick) { box.pick = null; paint(true); } else close(); }
            else if (e.key === 'Enter' && e.target.dataset.enter) { e.preventDefault(); const go = root.querySelector(`[data-al="${e.target.dataset.enter}"]`); if (go) go.click(); }
        });
        paint(true);
        place();
    }

    function openSelected() {
        const ids = [...selectedCards].filter(id => mine(onField(id)));
        if (ids.length) open(ids[0]);
    }

    function close() {
        if (!box) return;
        box.root.remove();
        box = null;
    }

    function place() {
        if (!box || document.body.classList.contains('tq-one')) return;
        const el = fieldCardEl(box.ids[0]), root = box.root;
        const at = el ? el.getBoundingClientRect() : { left: innerWidth / 2, right: innerWidth / 2, top: innerHeight / 3 };
        const left = at.right + 12 + root.offsetWidth < innerWidth - 8 ? at.right + 12 : at.left - root.offsetWidth - 12;
        root.style.left = Math.max(8, Math.min(left, innerWidth - root.offsetWidth - 8)) + 'px';
        root.style.top = Math.max(8, Math.min(at.top, innerHeight - root.offsetHeight - 8)) + 'px';
    }

    // ---------------------------------------------------------------- desenho
    function tabs(card) {
        const out = [];
        if (box && box.ids.length === 1) {
            if ((gameState.sagas || {})[card.id]) out.push(['saga', 'Saga']);
            if (is(card, 'Planeswalker')) out.push(['loyalty', 'Lealdade']);
            if (is(card, 'Battle')) out.push(['defense', 'Defesa']);
            if (is(card, 'Room')) out.push(['room', 'Portas']);
            if (is(card, 'Case')) out.push(['case', 'Caso']);
        }
        const size = ['size', 'Poder'], words = ['words', 'Habilidades'], marks = ['marks', 'Marcadores'], kind = ['kind', 'Tipo e cópia'];
        return out.concat(isCreature(card) || (box && box.ids.length > 1) ? [size, words, marks, kind] : [marks, kind, size, words]);
    }

    const btn = (act, text, cls = '', extra = '') => `<button type="button" data-al="${act}" class="${cls}" ${extra}>${text}</button>`;
    const step = (name, label, value) => `<div class="al-step"><span>${label}</span>${btn('dec', icon('minus'), '', `data-n="${name}" aria-label="Tirar um de ${label}"`)}<input type="number" inputmode="numeric" data-f="${name}" value="${esc(String(value))}" aria-label="${label}">${btn('inc', icon('plus'), '', `data-n="${name}" aria-label="Somar um em ${label}"`)}</div>`;
    const title = (text, hint) => `<h4>${text}${hint ? `<span>${hint}</span>` : ''}</h4>`;

    function untilHtml() {
        const src = box.src && onField(box.src);
        const row = [['turn', 'Fim do turno'], ['next', 'Meu próximo turno'], ['while', src ? `Enquanto ${esc(src.name)}` : 'Enquanto outra carta...'], ['always', 'Sempre']];
        return `<div class="al-until"><span>Vale até</span><div class="al-seg">${row.map(([key, text]) => btn('until', text, box.until === key ? 'is-on' : '', `data-v="${key}" aria-pressed="${box.until === key}"`)).join('')}</div>`
            + `<input type="text" maxlength="40" data-f="label" value="${esc(box.label)}" placeholder="De onde veio (opcional)" aria-label="De onde veio o efeito"></div>`;
    }

    function said(item) {
        const out = [];
        if (item.lab) out.push(esc(item.l || ''));
        if (item.p || item.t) out.push(`${signed(item.p)}/${Number(item.p) < 0 && !item.t ? '−0' : signed(item.t)}`);
        if (item.b) out.push(`base ${item.b.map(part => part === null ? '-' : part).join('/')}`);
        if (item.kw) out.push(item.kw.map(word => (WORD[word] || word).toLowerCase()).join(', '));
        if (item.no) out.push('sem ' + item.no.map(word => (WORD[word] || word).toLowerCase()).join(', '));
        if (item.mute) out.push('sem habilidades');
        if (item.sw) out.push('poder e resistência trocados');
        if (item.add) out.push('também ' + item.add.map(name => ({ creature: 'criatura', artifact: 'artefato', enchantment: 'encantamento', land: 'terreno' })[name]).join(', '));
        if (item.sub) out.push(esc(item.sub));
        if (item.off) out.push('não é criatura');
        if (typeof item.col === 'string') out.push(item.col ? 'cor: ' + [...item.col].map(letter => COLORS.find(row => row[0] === letter)[1].toLowerCase()).join(', ') : 'incolor');
        if (item.hold) out.push('não desvira');
        return out.join(', ');
    }

    function untilSaid(item) {
        const src = item.src && onField(item.src);
        const who = (gameState.players || []).find(player => player.seat_position === item.s);
        return { turn: 'até o fim do turno', next: `até o próximo turno de ${esc(who ? who.nickname : '')}`, while: `enquanto ${esc(src ? src.name : 'a outra carta')} estiver no campo`, once: 'só na próxima vez', always: 'sem prazo' }[item.u] || '';
    }

    function listHtml(card) {
        const rows = fx(card.id), copy = (gameState.copies || {})[card.id];
        if (!rows.length && !copy) return '';
        return `<div class="al-list">${title('Valendo agora', targets().length > 1 ? esc(card.name) : '')}`
            + (copy ? `<p><span><b>É uma cópia</b><i>de verdade é ${esc(copy)}</i></span>${btn('uncopy', icon('x'), 'al-x', 'aria-label="Deixar de ser cópia"')}</p>` : '')
            + rows.map(item => `<p><span><b>${said(item)}</b><i>${item.l && !item.lab ? esc(item.l) + ', ' : ''}${untilSaid(item)}</i></span>${btn('drop', icon('x'), 'al-x', `data-v="${esc(item.i)}" aria-label="Tirar este efeito"`)}</p>`).join('')
            + (rows.length > 1 ? btn('drop', 'Tirar todos', 'al-all', 'data-v="all"') : '') + '</div>';
    }

    const BODY = {
        size(card) {
            const quick = [[1, 0], [0, 1], [1, 1], [2, 2], [3, 3], [-1, 0], [0, -1], [-1, -1], [-2, -2], [-3, -3]];
            const damage = Number((((gameState.assist_eot || {})[card.id]) || {}).dmg) || 0;
            return untilHtml()
                + `<div class="al-quick">${quick.map(([p, t]) => btn('add', `${p < 0 || (p === 0 && t < 0) ? '−' : '+'}${Math.abs(p)}/${t < 0 || (t === 0 && p < 0) ? '−' : '+'}${Math.abs(t)}`, '', `data-p="${p}" data-t="${t}"`)).join('')}</div>`
                + `<div class="al-steps">${step('p', 'Poder', box.p)}${step('t', 'Resistência', box.t)}${btn('custom', 'Somar', 'is-main')}</div>`
                + title('Dobrar ou trocar') + `<div class="al-chips">${btn('dbl', 'Dobrar o poder', '', 'data-v="p"')}${btn('dbl', 'Dobrar os dois', '', 'data-v="pt"')}${btn('switch', 'Trocar poder com resistência')}</div>`
                + title('Passa a ser', 'bônus e marcadores continuam somando') + `<div class="al-steps">${step('bp', 'Poder', box.bp)}${step('bt', 'Resistência', box.bt)}${btn('base', 'Usar', 'is-main')}</div>`
                + title('Dano marcado', 'some no fim do turno') + `<div class="al-row">${btn('hurt', icon('minus'), 'al-sq', 'data-v="-1" aria-label="Tirar um de dano"')}<b class="al-num ${damage ? 'is-hurt' : ''}">${damage}</b>${btn('hurt', icon('plus'), 'al-sq', 'data-v="1" aria-label="Mais um de dano"')}${btn('hurt', '+3', '', 'data-v="3"')}${btn('hurt', '+5', '', 'data-v="5"')}${btn('heal', 'Limpar', '', damage || targets().length > 1 ? '' : 'disabled')}</div>`;
        },
        words(card) {
            const has = new Set(fx(card.id).flatMap(item => item.kw || []));
            return untilHtml()
                + `<div class="al-seg al-mode">${btn('mode', 'Ganha', box.mode === 'kw' ? 'is-on' : '', 'data-v="kw"')}${btn('mode', 'Perde', box.mode === 'no' ? 'is-on' : '', 'data-v="no"')}</div>`
                + `<div class="al-chips">${WORDS.map(([key, name]) => btn('word', name, box.mode === 'kw' && has.has(key) ? 'is-on' : '', `data-v="${key}"`)).join('')}${box.mode === 'no' ? btn('mute', 'Todas as habilidades', 'is-main') : ''}</div>`
                + title('Virada') + `<div class="al-chips">${btn('hold', 'Não desvira na próxima vez', '', 'data-v="once"')}${btn('hold', 'Não desvira pelo prazo de cima', '', 'data-v="until"')}</div>`
                + title('Situação da carta', 'fica marcada até você tirar') + `<div class="al-chips">${Object.entries(STATES).map(([name, [what]]) => btn('state', `${name}${what ? `<small>${what}</small>` : ''}`, '', `data-v="${name}"`)).join('')}</div>`;
        },
        marks(card) {
            const have = Object.entries(card.counters || {}).filter(([kind, amount]) => Number(amount) > 0 && !kind.startsWith('marker-'));
            const many = targets().length > 1;
            return (have.length && !many ? `<div class="al-have">${have.map(([kind, amount]) => `<div class="al-mark"><span>${esc(counterName(kind))}</span>${btn('mk', icon('minus'), 'al-sq', `data-k="${esc(kind)}" data-v="-1" aria-label="Tirar um"`)}<input type="number" inputmode="numeric" min="0" data-mark="${esc(kind)}" value="${Number(amount)}" aria-label="Quantos de ${esc(counterName(kind))}">${btn('mk', icon('plus'), 'al-sq', `data-k="${esc(kind)}" data-v="1" aria-label="Pôr um"`)}${btn('mk2', 'Dobrar', '', `data-k="${esc(kind)}"`)}${btn('mkmove', 'Passar', '', `data-k="${esc(kind)}"`)}</div>`).join('')}</div>` : '')
                + `<div class="al-steps al-one">${step('n', 'Quantos de cada vez', box.n)}</div>`
                + `<div class="al-seg al-mode">${btn('sign', 'Pôr', box.take ? '' : 'is-on', 'data-v=""')}${btn('sign', 'Tirar', box.take ? 'is-on' : '', 'data-v="1"')}${many ? btn('dblall', 'Dobrar os +1/+1') : ''}</div>`
                + `<div class="al-chips">${COUNTERS.map(([kind, name, what]) => btn('put', `${name}${what ? `<small>${what}</small>` : ''}`, '', `data-k="${esc(kind)}"`)).join('')}</div>`
                + `<div class="al-line"><input type="text" maxlength="30" data-f="other" data-enter="putother" value="${esc(box.other || '')}" placeholder="Outro marcador" aria-label="Nome de outro marcador">${btn('putother', box.take ? 'Tirar' : 'Pôr')}</div>`;
        },
        kind(card) {
            const copy = (gameState.copies || {})[card.id];
            return untilHtml()
                + title('Vira criatura', 'e continua sendo o que era') + `<div class="al-steps">${step('bp', 'Poder', box.bp)}${step('bt', 'Resistência', box.bt)}${btn('animate', 'Virar criatura', 'is-main')}</div>`
                + `<div class="al-line"><input type="text" maxlength="60" data-f="sub" data-enter="subtype" value="${esc(box.sub || '')}" placeholder="Tipo a mais, em inglês (Elemental)" aria-label="Tipo de criatura a mais">${btn('subtype', 'Dar o tipo')}</div>`
                + `<div class="al-chips">${btn('type', 'Também artefato', '', 'data-v="artifact"')}${btn('type', 'Também encantamento', '', 'data-v="enchantment"')}${btn('type', 'Também terreno', '', 'data-v="land"')}${isCreature(card) ? btn('off', 'Deixa de ser criatura') : ''}</div>`
                + title('Cor') + `<div class="al-chips">${COLORS.map(([key, name]) => btn('color', `${UI.mana(`{${key}}`)}${name}`, '', `data-v="${key}"`)).join('')}${btn('color', 'Incolor', '', 'data-v=""')}</div>`
                + title('Cópia', 'volta a ser ela mesma quando sair do campo') + `<div class="al-chips">${btn('copy', `${icon('copy')}Virar cópia de outra carta...`)}${copy ? btn('uncopy', 'Deixar de ser cópia') : ''}</div>`;
        },
        saga(card) {
            const now = gameState.sagas[card.id] || { c: 0, last: 1 };
            const rows = [];
            String(card.oracle_text || '').split('\n').forEach(line => {
                const found = line.match(/^((?:[IVX]+(?:, )?)+) (?:\u2014|-) (.+)$/);
                if (found) rows.push([found[1].split(', ').map(name => ROMAN.indexOf(name)), found[1], found[2]]);
            });
            return `<ol class="al-saga">${rows.map(([numbers, names, text]) => `<li class="${numbers.includes(now.c) ? 'is-on' : Math.max(...numbers) < now.c ? 'is-past' : ''}"><b>${names}</b><span>${UI.mana(esc(text))}</span></li>`).join('')}</ol>`
                + `<div class="al-row">${btn('lore', 'Voltar um', '', `data-v="${now.c - 1}" ${now.c < 1 ? 'disabled' : ''}`)}${btn('lore', now.c ? 'Próximo capítulo' : 'Começar no I', 'is-main', `data-v="${now.c + 1}" ${now.c >= now.last ? 'disabled' : ''}`)}</div>`
                + `<p class="al-hint">${now.c >= now.last ? 'Último capítulo. Depois que ele resolver, a Saga é sacrificada.' : 'A Saga anda sozinha no começo de cada turno seu.'}</p>`
                + (now.c >= now.last ? `<div class="al-row">${btn('bury', `${icon('skull')}Sacrificar a Saga`)}</div>` : '');
        },
        loyalty(card) {
            const now = Number((card.counters || {}).loyalty) || 0, lines = [];
            String(card.oracle_text || '').split('\n').forEach(line => {
                const found = line.match(/^\[?([+\u2212-]?)(\d+|X)\]?: (.+)$/);
                if (found) lines.push([found[1] === '+' ? 1 : -1, found[2], found[3]]);
            });
            return `<div class="al-row al-big">${btn('mk', icon('minus'), 'al-sq', 'data-k="loyalty" data-v="-1" aria-label="Tirar um de lealdade"')}<b class="al-num">${now}</b>${btn('mk', icon('plus'), 'al-sq', 'data-k="loyalty" data-v="1" aria-label="Mais um de lealdade"')}<span>de lealdade</span></div>`
                + (lines.length ? title('Usar uma habilidade', 'a lealdade muda; o efeito você aplica') + `<div class="al-use">${lines.map(([sign, amount, text], index) => btn('use', `<b>${amount === '0' ? '0' : (sign > 0 ? '+' : '−') + amount}</b><span>${UI.mana(esc(text))}</span>`, '', `data-v="${index}" ${sign < 0 && amount !== 'X' && Number(amount) > now ? 'disabled' : ''}`)).join('')}</div>` : '')
                + (now ? '' : `<p class="al-hint">Sem lealdade, ela vai para o cemitério.</p><div class="al-row">${btn('bury', `${icon('skull')}Mandar ao cemitério`)}</div>`);
        },
        defense(card) {
            const now = Number((card.counters || {}).defense) || 0;
            return `<div class="al-row al-big">${btn('mk', icon('minus'), 'al-sq', 'data-k="defense" data-v="-1" aria-label="Tirar um de defesa"')}<b class="al-num">${now}</b>${btn('mk', icon('plus'), 'al-sq', 'data-k="defense" data-v="1" aria-label="Mais um de defesa"')}<span>de defesa</span></div>`
                + `<p class="al-hint">${now ? 'Dano na batalha tira marcadores de defesa.' : 'Sem defesa: exile a batalha e jogue o outro lado, se ela tiver.'}</p>`;
        },
        room(card) {
            const names = String(card.full_name || card.name || '').split(' // '), open = (((gameState.doors || {})[card.id]) || {}).d || [];
            const texts = String(card.oracle_text || '').split(/\n?\s*\/\/\s*\n?/);
            return `<div class="al-doors">${names.map((name, index) => btn('door', `${icon(open.includes(index) ? 'lock-open' : 'lock')}<b>${esc(name)}</b><small>${open.includes(index) ? 'Aberta' : 'Trancada'}</small>${texts.length === names.length ? `<span>${UI.mana(esc(texts[index]))}</span>` : ''}`, open.includes(index) ? 'is-on' : '', `data-v="${index}" aria-pressed="${open.includes(index)}"`)).join('')}</div><p class="al-hint">Toque na porta para abrir ou trancar.</p>`;
        },
        case(card) {
            const solved = !!((((gameState.doors || {})[card.id]) || {}).s);
            const lines = String(card.oracle_text || '').split('\n').filter(line => /^(?:To solve|Solved) \u2014/.test(line));
            return `<div class="al-case">${lines.map(line => `<p>${UI.mana(esc(line.replace(/\([^)]*\)/g, '').replace(/^To solve/, 'Para resolver').replace(/^Solved/, 'Resolvido')))}</p>`).join('')}</div><div class="al-row">${btn('solve', `${icon(solved ? 'seal-check' : 'detective')}${solved ? 'Caso resolvido: desmarcar' : 'Marcar como resolvido'}`, solved ? 'is-on' : 'is-main', `data-v="${solved ? '' : 1}"`)}</div>`;
        },
    };

    function pickHtml() {
        const seats = [mySeat, ...(gameState.players || []).map(player => player.seat_position).filter(seat => seat !== mySeat)];
        const find = (box.find || '').toLowerCase();
        const list = seats.flatMap(field).filter(card => box.pick.fits(card));
        const shown = list.filter(card => !find || (card.name || '').toLowerCase().includes(find));
        return `<div class="al-pick-head">${btn('back', icon('arrow-left'), 'al-x', 'aria-label="Voltar"')}<b>${box.pick.title}</b></div>`
            + (list.length > 12 ? `<input type="text" data-f="find" value="${esc(box.find || '')}" placeholder="Procurar no campo" aria-label="Procurar no campo">` : '')
            + `<div class="al-hosts">${shown.slice(0, 80).map(card => {
                const src = card.image_small || '', size = typeof BN !== 'undefined' ? BN.shownSize(card) : '', who = (gameState.players || []).find(player => player.seat_position === card.controller_seat);
                return `<button type="button" data-al="picked" data-v="${card.id}"><span class="al-pic">${src ? `<img src="${esc(src)}" alt="" loading="lazy">` : icon('sparkle')}${size ? `<b>${esc(size)}</b>` : ''}</span><i>${esc(card.name || 'Carta')}</i>${card.controller_seat === mySeat ? '' : `<em>${esc(who ? who.nickname : '')}</em>`}</button>`;
            }).join('') || '<p class="al-hint">Nenhuma carta serve.</p>'}</div>`;
    }

    function paint(force) {
        if (!box) return;
        box.ids = box.ids.filter(id => mine(onField(id)));
        const card = box.ids.length && onField(box.ids[0]);
        if (!card) return close();
        if (box.src && !onField(box.src)) { box.src = ''; if (box.until === 'while') box.until = 'turn'; }
        const now = targets(), rows = tabs(card);
        if (!rows.some(row => row[0] === box.tab)) box.tab = rows[0][0];
        const sig = JSON.stringify([box.ids, box.scope, now.map(item => [item.id, item.counters, item.type_line]), fx(card.id), (gameState.pt || {})[card.id], (gameState.copies || {})[card.id], (gameState.doors || {})[card.id], (gameState.sagas || {})[card.id], (gameState.assist_eot || {})[card.id], card.name]);
        if (!force && sig === box.sig) return;
        // a mesa muda enquanto alguem digita: o que esta no campo com o cursor nao se perde
        const typing = !force && document.activeElement && box.root.contains(document.activeElement) && document.activeElement.tagName === 'INPUT';
        if (typing) return;
        box.sig = sig;
        const body = box.root.querySelector('.al-body'), top = body ? body.scrollTop : 0;
        if (box.pick) { box.root.innerHTML = `<div class="al-body">${pickHtml()}</div>`; return; }
        const team = field(mySeat).filter(isCreature).length, size = typeof BN !== 'undefined' ? BN.shownSize(card) : '';
        const scopes = [['one', esc(card.name || 'Carta')]];
        if (box.ids.length > 1) scopes.push(['many', `Selecionadas (${box.ids.length})`]);
        if (team > 1) scopes.push(['team', `Minhas criaturas (${team})`]);
        const single = ['saga', 'loyalty', 'defense', 'room', 'case'].includes(box.tab);
        box.root.innerHTML = `<div class="al-head"><b>${now.length > 1 ? `Alterar ${now.length} cartas` : esc(card.name || 'Carta')}</b>${size && now.length === 1 ? `<span>${esc(size)}</span>` : ''}${btn('close', icon('x'), 'al-x', 'aria-label="Fechar"')}</div>`
            + `<div class="al-tabs" role="tablist">${rows.map(([key, text]) => btn('tab', text, box.tab === key ? 'is-on' : '', `role="tab" aria-selected="${box.tab === key}" data-v="${key}"`)).join('')}</div>`
            + (scopes.length > 1 && !single ? `<div class="al-scope"><span>Em quem</span><div class="al-seg">${scopes.map(([key, text]) => btn('scope', text, box.scope === key ? 'is-on' : '', `data-v="${key}" aria-pressed="${box.scope === key}"`)).join('')}</div></div>` : '')
            + `<div class="al-body">${BODY[box.tab](card)}${listHtml(card)}</div>`;
        box.root.querySelector('.al-body').scrollTop = top;
        const on = box.root.querySelector('.al-tabs .is-on');
        if (on && on.scrollIntoView) on.parentNode.scrollLeft = Math.max(0, on.offsetLeft - 60);
    }

    // ---------------------------------------------------------------- toques
    function onInput(e) {
        const input = e.target;
        if (input.dataset.f === 'find') { box.find = input.value; const list = box.root.querySelector('.al-hosts'); const next = document.createElement('div'); next.innerHTML = pickHtml(); list.replaceWith(next.querySelector('.al-hosts')); return; }
        if (input.dataset.f) box[input.dataset.f] = input.type === 'number' ? parseInt(input.value, 10) || 0 : input.value;
    }

    document.addEventListener('change', e => {
        const input = e.target.closest && e.target.closest('.al-panel [data-mark]');
        if (!input || !box) return;
        const value = Math.max(0, parseInt(input.value, 10) || 0);
        input.blur();
        sendAction('card_counters', { ids: [box.ids[0]], counter: input.dataset.mark, value });
    });

    function effect(data) {
        const ids = targets().map(card => card.id);
        if (!ids.length) return showToast('Nenhuma carta sua para mudar.');
        sendAction('card_effect', { ids, until: box.until, src: box.src || undefined, label: box.label || undefined, ...data });
    }

    function counters(kind, data) {
        sendAction('card_counters', { ids: targets().map(card => card.id), counter: kind, ...data });
    }

    const only = data => sendAction('card_counters', { ids: [box.ids[0]], ...data });

    function choose(text, fits, done) {
        box.pick = { title: text, fits, done };
        box.find = '';
        paint(true);
    }

    function onClick(e) {
        e.stopPropagation();
        const button = e.target.closest('[data-al]');
        if (!button || !box) return;
        const { al, v } = button.dataset, card = onField(box.ids[0]);
        if (!card) return close();
        const run = {
            close, back() { box.pick = null; paint(true); }, picked() { const pick = box.pick; box.pick = null; pick.done(v); paint(true); },
            tab() { box.tab = v; paint(true); box.root.querySelector('.al-body').scrollTop = 0; place(); }, scope() { box.scope = v; paint(true); },
            until() {
                if (v !== 'while') { box.until = v; return paint(true); }
                choose('Vale enquanto esta carta estiver no campo', item => !box.ids.includes(item.id), id => { box.src = id; box.until = 'while'; });
            },
            dec: () => bump(button.dataset.n, -1), inc: () => bump(button.dataset.n, 1),
            add: () => effect({ p: Number(button.dataset.p), t: Number(button.dataset.t) }),
            custom() { if (box.p || box.t) effect({ p: box.p, t: box.t }); else showToast('Escolha quanto somar.'); },
            base: () => effect({ bp: Math.max(0, box.bp), bt: Math.max(0, box.bt) }), dbl: () => effect({ dbl: v }), switch: () => effect({ sw: true }),
            hurt: () => sendAction('card_damage', { ids: targets().map(item => item.id), delta: Number(v) }), heal: () => sendAction('card_damage', { ids: targets().map(item => item.id), value: 0 }),
            mode() { box.mode = v; paint(true); },
            word() {
                const mineNow = box.mode === 'kw' && targets().length === 1 && fx(card.id).find(item => (item.kw || []).length === 1 && item.kw[0] === v && !item.p && !item.t && !item.add);
                if (mineNow) return sendAction('card_effect_drop', { object_id: card.id, effect: mineNow.i });
                effect({ [box.mode]: [v] });
            },
            mute: () => effect({ mute: true }), hold: () => effect({ hold: true, until: v === 'once' || box.until === 'turn' ? 'once' : box.until }),
            state: () => effect({ ...STATES[v][1], label: v }),
            sign() { box.take = !!v; paint(true); },
            mk: () => only({ counter: button.dataset.k, delta: Number(v) }), mk2: () => only({ counter: button.dataset.k, double: true }), dblall: () => counters('+1/+1', { double: true }),
            mkmove() {
                const kind = button.dataset.k, amount = Math.min(Number(card.counters[kind]) || 0, Math.max(1, box.n));
                choose(`Passar ${amount} de ${esc(counterName(kind))} para`, item => item.id !== card.id && mine(item), id => sendAction('counter_move', { from: card.id, to: id, counter: kind, n: amount }));
            },
            put: () => counters(button.dataset.k, { delta: Math.max(1, box.n) * (box.take ? -1 : 1) }),
            putother() { const name = (box.other || '').trim(); if (!name) return showToast('Escreva o nome do marcador.'); counters(name, { delta: Math.max(1, box.n) * (box.take ? -1 : 1) }); box.other = ''; paint(true); },
            animate: () => effect({ add: ['creature'], bp: Math.max(0, box.bp), bt: Math.max(0, box.bt), sub: (box.sub || '').trim() || undefined }),
            subtype() { const name = (box.sub || '').trim(); if (!name) return showToast('Escreva o tipo.'); effect({ sub: name }); box.sub = ''; paint(true); },
            type: () => effect({ add: [v] }), off: () => effect({ off: true }), color: () => effect({ col: v }),
            copy: () => choose(`${esc(card.name)} vira cópia de`, item => item.id !== card.id && !item.is_face_down && (item.card_id || card.is_token), id => sendAction('card_copy', { object_id: card.id, source: id, until: box.until, src: box.src || undefined })),
            uncopy: () => sendAction('card_copy', { object_id: card.id, undo: true }),
            drop: () => sendAction('card_effect_drop', { object_id: card.id, effect: v }),
            lore: () => only({ counter: 'lore', value: Number(v) }), bury() { close(); moveCard(card.id, 'graveyard'); },
            async use() {
                const line = String(card.oracle_text || '').split('\n').map(text => text.match(/^\[?([+\u2212-]?)(\d+|X)\]?: (.+)$/)).filter(Boolean)[Number(v)];
                const amount = line[2] === 'X' ? await askNumber('Quanto vale o X?', '', { value: 1, min: 0, max: Number((card.counters || {}).loyalty) || 0 }) : Number(line[2]);
                if (amount === null || !box) return;
                if (amount) only({ counter: 'loyalty', delta: line[1] === '+' ? amount : -amount, say: line[3] });
                else only({ counter: 'loyalty', delta: 0, say: line[3] });
            },
            door() { const open = ((((gameState.doors || {})[card.id]) || {}).d || []).slice(), at = Number(v); sendAction('card_doors', { object_id: card.id, doors: open.includes(at) ? open.filter(item => item !== at) : [...open, at] }); },
            solve: () => sendAction('card_doors', { object_id: card.id, solved: !!v }),
        }[al];
        if (run) run();
    }

    function bump(name, by) {
        box[name] = (Number(box[name]) || 0) + by;
        if (['bp', 'bt'].includes(name)) box[name] = Math.max(0, box[name]);
        if (name === 'n') box.n = Math.max(1, box.n);
        const input = box.root.querySelector(`[data-f="${name}"]`);
        if (input) input.value = box[name];
    }

    document.addEventListener('pointerdown', e => {
        if (box && !e.target.closest('.al-panel, .cf-dialog, .al-tag, .toast, .undo-toast')) close();
    }, true);
    window.addEventListener('keydown', e => { if (e.key === 'Escape' && box && !e.target.closest('.al-panel')) { e.stopPropagation(); close(); } }, true);

    // ---------------------------------------------------------------- o que aparece em cima das cartas
    function drawTags() {
        document.querySelectorAll('.al-tags').forEach(el => el.remove());
        (gameState.players || []).forEach(player => field(player.seat_position).forEach(card => {
            const tags = [], can = mine(card);
            const add = (html, tip, tab, cls = '') => tags.push(`<${can ? 'button type="button"' : 'span'} class="al-tag ${cls}" data-tab="${tab}" title="${esc(tip)}">${html}</${can ? 'button' : 'span'}>`);
            const saga = (gameState.sagas || {})[card.id];
            if (saga) add(saga.c ? `<b>${ROMAN[saga.c] || saga.c}</b><i>de ${ROMAN[saga.last] || saga.last}</i>` : 'capítulo?', saga.c ? `Capítulo ${ROMAN[saga.c]}: ${saga.text}` : 'Em que capítulo a Saga começa?', 'saga', saga.c >= saga.last ? 'is-last' : '');
            if (is(card, 'Room') && !card.is_face_down) {
                const open = (((gameState.doors || {})[card.id]) || {}).d || [], names = String(card.full_name || card.name || '').split(' // ');
                add(open.length ? open.map(index => icon('lock-open') + esc(names[index] || '')).join(' ') : `${icon('lock')}porta?`, open.length ? 'Portas abertas' : 'Que porta foi aberta?', 'room');
            }
            if ((((gameState.doors || {})[card.id]) || {}).s) add(`${icon('seal-check')}resolvido`, 'Caso resolvido', 'case');
            if ((gameState.copies || {})[card.id]) add(`${icon('copy')}cópia`, `De verdade é ${gameState.copies[card.id]}`, 'kind');
            const words = [];
            fx(card.id).forEach(item => {
                if (item.lab || item.hold && item.l) words.push(item.l);
                if (item.l === 'Suspeita') return words.push('Suspeita');
                (item.kw || []).forEach(word => words.push(WORD[word] || word));
                (item.no || []).forEach(word => words.push('sem ' + (WORD[word] || word).toLowerCase()));
                if (item.mute) words.push('sem habilidades');
                if (item.hold && !item.l) words.push('não desvira');
                if (item.off) words.push('não é criatura');
                if (typeof item.col === 'string') words.push(item.col ? [...item.col].map(letter => COLORS.find(row => row[0] === letter)[1].toLowerCase()).join('/') : 'incolor');
            });
            const uniq = [...new Set(words)];
            if (uniq.length) add(esc(uniq.slice(0, 2).join(', ').toLowerCase()) + (uniq.length > 2 ? ` +${uniq.length - 2}` : ''), uniq.join(', '), 'words');
            const el = tags.length && fieldCardEl(card.id);
            if (!el) return;
            const holder = document.createElement('div');
            holder.className = 'al-tags';
            holder.innerHTML = tags.join('');
            holder.querySelectorAll('button').forEach(tag => {
                tag.addEventListener('click', e => { e.preventDefault(); e.stopPropagation(); open(card.id, tag.dataset.tab); });
                ['dblclick', 'mousedown', 'pointerdown', 'touchstart'].forEach(kind => tag.addEventListener(kind, e => e.stopPropagation(), { passive: true }));
            });
            el.appendChild(holder);
        }));
        // o nome do marcador em portugues, como o resto da mesa
        document.querySelectorAll('.player-battlefield .card .counter-badge.generic[data-counter]:not(.as-loyalty):not(.al-named)').forEach(badge => {
            const kind = badge.dataset.counter;
            if (kind === 'lore') return badge.remove();
            if (!COUNTER[kind]) return;
            badge.classList.add('al-named');
            badge.textContent = badge.textContent.replace(kind, counterName(kind));
        });
    }

    // ---------------------------------------------------------------- aviso do capitulo novo
    let note = null;
    function drawChapter() {
        const id = ((gameState.chapters || {})[mySeat] || []).find(item => onField(item) && (gameState.sagas || {})[item]);
        const saga = id && gameState.sagas[id], sig = id ? `${id}:${saga.c}` : '';
        if (watching || !id) { if (note) { note.remove(); note = null; } return; }
        if (note && note.dataset.sig === sig) return;
        if (!note) { note = document.createElement('div'); note.className = 'al-note'; note.setAttribute('role', 'status'); document.body.appendChild(note); }
        note.dataset.sig = sig;
        const card = onField(id), done = saga.c >= saga.last;
        note.innerHTML = `${icon('book-open')}<div><b>${esc(card.name)}: capítulo ${ROMAN[saga.c]}</b><p>${UI.mana(esc(saga.text || ''))}</p>${done ? '<p class="al-hint">Último capítulo: depois que resolver, sacrifique a Saga.</p>' : ''}<div class="al-row"><button type="button" data-n="ok" class="is-main">Entendi</button>${done ? '<button type="button" data-n="bury">Sacrificar</button>' : ''}<button type="button" data-n="open">Ver a Saga</button></div></div>`;
        note.onclick = e => {
            const kind = (e.target.closest('[data-n]') || { dataset: {} }).dataset.n;
            if (!kind) return;
            sendAction('saga_seen', { object_id: id });
            if (kind === 'bury') moveCard(id, 'graveyard');
            if (kind === 'open') open(id, 'saga');
        };
    }

    // ---------------------------------------------------------------- escudo: pergunta antes do cemiterio
    const sendBase = sendAction;
    sendAction = function (action, data = {}) {
        if (action === 'move_card' && data && data.zone === 'graveyard' && !data.shield_told) {
            const card = onField(data.object_id);
            if (card && mine(card) && Number((card.counters || {}).shield) > 0) {
                askConfirm(`${card.name} tem marcador de escudo`, 'Se ela seria destruída, tire um escudo e ela fica no campo. Se foi sacrificada ou morreu sem resistência, vai para o cemitério.', 'Gastar o escudo').then(ok => {
                    if (ok) return sendBase('card_counters', { ids: [card.id], counter: 'shield', delta: -1 });
                    askConfirm(`Mandar ${card.name} para o cemitério?`, '', 'Mandar').then(go => { if (go) sendBase(action, { ...data, shield_told: 1 }); });
                });
                return true;
            }
        }
        return sendBase(action, data);
    };

    // ---------------------------------------------------------------- por onde se abre
    const LABEL = 'Alterar: poder, marcadores, tipo...';
    const menuBase = showBattlefieldContextMenu;
    let menuFor = null;
    showBattlefieldContextMenu = function (e, card, isMe = false) {
        menuFor = mine(card) ? card : null;
        try { return menuBase(e, card, isMe); } finally { menuFor = null; }
    };
    const itemsBase = showContextMenu;
    showContextMenu = function (e, items, openUpward = false) {
        if (menuFor && Array.isArray(items)) {
            const many = selectedCards.has(menuFor.id) && selectedCards.size > 1 ? ` (${selectedCards.size})` : '';
            items = items.slice(0, 1).concat({ label: LABEL + many, icon: 'sliders', action: `AL.open('${menuFor.id}');` }, items.slice(1));
        }
        return itemsBase(e, items, openUpward);
    };

    cfAfterRender.push(function () {
        if (!gameState || !gameState.zones_data) return;
        drawTags();
        drawChapter();
        paint();
    });

    return { open, openSelected, close, name: counterName, can: id => mine(onField(id)) };
})();
