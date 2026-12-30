/* DRAFT-TELA: criar um draft. Todo tipo ja comeca com uma escolha boa: o botao de criar vale desde o primeiro segundo. */
(function () {
    'use strict';
    const D = window.Draft, esc = D.esc, icon = D.icon, put = D.put;
    const form = document.getElementById('draft-new');
    if (!form) return;
    const options = JSON.parse(document.getElementById('draft-options').textContent);
    if (!(options.kinds || []).length || options.ready === false) {
        // Primeira vez no servidor: o catalogo (colecoes, anos, tribos) ainda esta sendo montado
        const waiting = document.getElementById('draft-preparing');
        const look = () => fetch('/draft/api/options/', { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(r => r.json())
            .then(data => { if (data.ready !== false && (data.kinds || []).length) location.reload(); else setTimeout(look, 5000); }).catch(() => setTimeout(look, 8000));
        form.hidden = true;
        waiting.hidden = false;
        setTimeout(look, 4000);
        return;
    }
    const $ = selector => form.querySelector(selector);
    const sets = options.sets || [], years = (options.years || []).slice().sort((a, b) => a.year - b.year), tribes = options.tribes || [];

    const pick = { sets: sets.length ? [sets[0].code] : [], slot: 0, split: false, search: '', from: 0, to: 0, tribes: [], random: 4, tribeSearch: '', theme: 'legends', colors: ['U', 'B'], eras: {}, mix: 'normal', strong: false };
    const firstYear = (years[0] || {}).year, lastYear = (years[years.length - 1] || {}).year;
    // Carta antiga e bem mais fraca: onde a epoca nao e o assunto, comeca em 2003
    const era = () => pick.eras[kind()] || (pick.eras[kind()] = { from: ['general', 'chaos'].indexOf(kind()) !== -1 ? firstYear : Math.max(firstYear, Math.min(2003, lastYear)), to: lastYear });
    const FILTERED = ['general', 'theme', 'tribal', 'colors', 'pauper', 'year', 'chaos'];
    if (years.length) {
        const best = years.filter(y => y.year >= 1996 && y.year <= 1999);
        pick.from = (best[0] || years[0]).year; pick.to = (best[best.length - 1] || years[0]).year;
    }
    const kind = () => mode() === 'halves' ? 'general' : (form.elements.kind && form.elements.kind.value) || 'general';
    const cubes = D.cubes(options, () => panel());
    const kindInfo = () => (options.kinds || []).find(k => k.kind === kind()) || { kind: kind(), label: 'Draft', hint: '' };
    const mode = () => form.elements.mode.value, among = list => list.indexOf(mode()) !== -1;
    const sealed = () => among(['sealed', 'mirror', 'league', 'halves', 'cmdsealed']), pod = () => among(['commander', 'cmdsealed']), two = () => among(['piles', 'winston']);
    const turns = () => among(['piles', 'winston', 'grid', 'open']);               // cartas no meio da mesa, um por vez
    const mostSeats = () => two() ? 2 : among(['grid', 'open']) ? 4 : pod() ? 6 : 8;
    const seatsNow = () => two() ? 2 : Math.min(Number(form.elements.seats.value), mostSeats());
    // Carta queimada e grade deixam carta pelo caminho: precisam de mais pacotes para a mesma pilha
    const packsOf = n => mode() === 'burn' ? n * 2 : mode() === 'grid' ? n * 2 - 1 : n;
    const packs = () => mode() === 'halves' ? 4 : sealed() ? Number(form.elements.sealed_packs.value) : packsOf(Number(form.elements.packs.value));
    const sized = () => among(['draft', 'double', 'burn', 'open']), size = () => sized() ? Number(form.elements.size.value) : 0;
    const mixes = () => sealed() ? 2 : among(['burn', 'grid']) ? 0 : packs();       // quantas colecoes da para misturar
    const kept = () => packs() * (mode() === 'burn' ? Math.ceil((size() || 15) / 2) : size() || 15);
    const setOf = code => sets.find(s => s.code === code);
    const tribeOf = key => tribes.find(t => t.key === key);
    const plain = text => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const number = n => Number(n || 0).toLocaleString('pt-BR');

    function tile(attr, id, on, art, name, left, right) {
        return '<button type="button" class="dn-tile" ' + attr + '="' + esc(id) + '" aria-pressed="' + on + '"><span class="dn-tile-art">' + (art ? '<img src="' + esc(UI.art(art)) + '" alt="" loading="lazy" onerror="this.remove()">' : icon('cards-three', 'icon-lg')) +
            '</span><span class="dn-tile-text"><b>' + esc(name) + '</b><small><span>' + left + '</span><span>' + (right || '') + '</span></small></span></button>';
    }

    const PANELS = {
        set: () => '<h2>Qual coleção?</h2><div class="dn-bar"><label class="input-icon">' + icon('magnifying-glass') + '<input type="search" class="input" data-search="sets" placeholder="Nome, código ou ano" aria-label="Buscar coleção" value="' + esc(pick.search) + '"></label></div>' +
            (!mixes() ? '' : '<label class="switch" style="margin-bottom:14px"><input type="checkbox" data-split' + (pick.split ? ' checked' : '') + '><span class="switch-track"></span><span class="switch-text">' + (sealed() ? 'Misturar duas coleções<small>Metade dos pacotes de cada uma</small>' : 'Uma coleção diferente em cada pacote') + '</span></label>') +
            '<div data-r="slots"></div><div class="dn-tiles" data-r="tiles"></div>',
        year: () => '<h2>De que época?</h2><div class="dn-bar"><span class="dn-big" data-r="span"></span><span class="muted" data-r="spancount"></span></div>' +
            '<div class="dn-years" data-r="years"></div><div class="dn-axis"><span>' + (years[0] || {}).year + '</span><span>Toque num ano ou arraste para pegar vários</span><span>' + (years[years.length - 1] || {}).year + '</span></div>' +
            '<div class="dn-bar">' + ['from', 'to'].map(side => '<label class="row"><b>' + (side === 'from' ? 'De' : 'até') + '</b><select class="select" data-year="' + side + '">' + years.map(y => '<option value="' + y.year + '">' + y.year + '</option>').join('') + '</select></label>').join('') + '</div>' +
            '<div class="row row-wrap">' + [[1993, 1995, 'Os primeiros anos'], [1996, 1999, 'Fim dos anos 90'], [2000, 2009, 'Anos 2000'], [2010, 2019, 'Anos 2010'], [2020, 2099, 'De 2020 para cá']].map(p => '<button type="button" class="chip" data-span="' + p[0] + '-' + p[1] + '">' + p[2] + '</button>').join('') + '</div>' +
            '<p class="hint" style="margin-top:14px">Vale o ano em que a carta foi lançada pela primeira vez. Reimpressão não conta.</p>',
        tribal: () => '<h2>Quais tribos?</h2><div class="dn-bar"><label class="input-icon">' + icon('magnifying-glass') + '<input type="search" class="input" data-search="tribes" placeholder="Elfos, dragões, zumbis" aria-label="Buscar tribo" value="' + esc(pick.tribeSearch) + '"></label>' +
            '<label class="row"><b>Quantas</b><select class="select" data-random>' + [2, 3, 4, 5, 6].map(n => '<option' + (n === pick.random ? ' selected' : '') + '>' + n + '</option>').join('') + '</select></label><button type="button" class="btn" data-draw>' + icon('dice-five') + ' Sortear para mim</button></div><p class="muted" data-r="tribeline"></p><div class="dn-tiles" data-r="tiles"></div>',
        general: () => '<div class="dn-any">' + icon('globe') + '<div><h2>Cartas de toda a história do jogo</h2><p>Cada pacote mistura épocas e coleções, com as cores equilibradas. É só criar.</p></div></div>',
    };
    PANELS.cube = () => cubes.panel(packs(), pod(), mode() === 'mirror');
    PANELS.theme = () => '<h2>Qual tema?</h2><div class="dn-themes">' + (options.themes || []).map(t => '<button type="button" class="dn-theme" data-theme="' + t.key + '" aria-pressed="' + (pick.theme === t.key) + '">' + icon(t.icon) + '<span><b>' + esc(t.label) + '</b><small>' + esc(t.hint) + '</small></span></button>').join('') + '</div>';
    PANELS.colors = () => '<h2>Quais cores?</h2><div class="dn-colors" role="group" aria-label="Cores">' + D.COLORS.map(c => '<button type="button" class="dn-color" data-mana="' + c + '" aria-pressed="' + (pick.colors.indexOf(c) !== -1) + '">' + UI.mana('{' + c + '}') + '<b>' + COLOR_NAMES[c] + '</b></button>').join('') + '</div><p class="hint">Marque duas ou três. Cartas sem cor também entram.</p>';
    const COLOR_NAMES = { W: 'Branco', U: 'Azul', B: 'Preto', R: 'Vermelho', G: 'Verde' };
    const SPANS = () => [['Desde sempre', firstYear, lastYear], ['De 2003 para cá', 2003, lastYear], ['Últimos 10 anos', lastYear - 9, lastYear], ['Últimos 5 anos', lastYear - 4, lastYear], ['Anos 90', 1993, 1999]];
    /* Epoca, raridade e forca: o mesmo bloco em todo tipo montado por nos */
    function refine() {
        const k = kind();
        if (FILTERED.indexOf(k) === -1 || !years.length) return '';
        const e = era(), sel = side => '<select class="select" data-era="' + side + '" aria-label="' + (side === 'from' ? 'Do ano' : 'Até o ano') + '">' + years.map(y => '<option' + (y.year === e[side] ? ' selected' : '') + '>' + y.year + '</option>').join('') + '</select>';
        const mix = (options.mixes || []).find(m => m.key === pick.mix) || {};
        return '<div class="dn-refine">' + (k === 'year' ? '' : '<div class="dn-line"><h3>' + (k === 'chaos' ? 'Coleções de que época' : 'Cartas de que época') + '</h3><div class="row row-wrap">' + SPANS().map(s => '<button type="button" class="chip' + (e.from === s[1] && e.to === s[2] ? ' is-on' : '') + '" data-eras="' + s[1] + '-' + s[2] + '">' + s[0] + '</button>').join('') +
            '<span class="row dn-from">' + sel('from') + '<b>até</b>' + sel('to') + '</span></div>' + (k === 'chaos' ? '' : '<p class="hint">Vale o ano em que a carta saiu pela primeira vez. As antigas são bem mais fracas.</p>') + '</div>') +
            (k === 'pauper' || k === 'chaos' ? '' : '<div class="dn-line"><h3>Raridades</h3><div class="row row-wrap">' + (options.mixes || []).map(m => '<button type="button" class="chip' + (pick.mix === m.key ? ' is-on' : '') + '" data-mix="' + m.key + '">' + esc(m.label) + '</button>').join('') + '</div><p class="hint">' + esc(mix.hint || '') + '</p></div>') +
            (k === 'chaos' ? '' : '<label class="switch"><input type="checkbox" data-strong' + (pick.strong ? ' checked' : '') + '><span class="switch-track"></span><span class="switch-text">Só cartas fortes<small>Tira as que quase ninguém poria no deck. É a nossa conta com o texto e o custo.</small></span></label>') + '</div>';
    }
    function panel() {
        const make = PANELS[kind()];
        const info = kindInfo();
        put($('[data-r="choice"]'), make ? make() : '<div class="dn-any">' + icon(D.KIND_ICONS[kind()] || 'cards-three') + '<div><h2>' + esc(info.label) + '</h2><p>' + esc(info.hint) + '</p></div></div>');
        paint();
    }

    function paint() {
        put($('[data-r="refine"]'), refine());
        form.querySelectorAll('[data-theme]').forEach(el => el.setAttribute('aria-pressed', el.dataset.theme === pick.theme));
        form.querySelectorAll('[data-mana]').forEach(el => el.setAttribute('aria-pressed', pick.colors.indexOf(el.dataset.mana) !== -1));
        const k = kind(), tiles = $('[data-r="tiles"]');
        const top = tiles ? tiles.scrollTop : 0;
        if (k === 'set') {
            if (!mixes()) pick.split = false;
            if (pick.split) while (pick.sets.length < mixes()) pick.sets.push(pick.sets[pick.sets.length - 1]);
            pick.sets.length = pick.split ? mixes() : 1;
            pick.slot = Math.min(pick.slot, pick.sets.length - 1);
            put($('[data-r="slots"]'), pick.split ? '<div class="dn-slots">' + pick.sets.map((code, i) => '<button type="button" data-slot="' + i + '" aria-pressed="' + (i === pick.slot) + '">' + (sealed() ? 'Coleção ' : 'Pacote ') + (i + 1) + ': ' + esc((setOf(code) || {}).name || 'escolher') + '</button>').join('') + '</div>' : '');
            const words = plain(pick.search).split(/\s+/).filter(Boolean);
            const found = sets.filter(s => { const hay = plain(s.name + ' ' + s.code + ' ' + s.released); return words.every(w => hay.indexOf(w) !== -1); });
            put(tiles, found.length ? found.map(s => tile('data-set', s.code, pick.sets[pick.slot] === s.code, s.art, s.name, String(s.released || '').slice(0, 4), number(s.cards) + ' cartas')).join('') : '<p class="muted">Nenhuma coleção com esse nome.</p>');
        } else if (k === 'year' && years.length) {
            const top2 = Math.max(...years.map(y => y.cards));
            const inside = years.filter(y => y.year >= pick.from && y.year <= pick.to);
            $('[data-r="span"]').textContent = pick.from === pick.to ? pick.from : pick.from + ' a ' + pick.to;
            $('[data-r="spancount"]').textContent = number(inside.reduce((sum, y) => sum + y.cards, 0)) + ' cartas lançadas';
            if (!put($('[data-r="years"]'), years.map(y => '<span class="dn-year" data-y="' + y.year + '" title="' + y.year + ': ' + number(y.cards) + ' cartas"><i style="height:' + Math.max(3, Math.round(y.cards / top2 * 100)) + '%"></i></span>').join(''))) { /* ja desenhado */ }
            form.querySelectorAll('.dn-year').forEach(el => el.classList.toggle('is-on', +el.dataset.y >= pick.from && +el.dataset.y <= pick.to));
            form.querySelectorAll('[data-year]').forEach(el => { el.value = pick[el.dataset.year]; });
        } else if (k === 'tribal') {
            const n = pick.tribes.length;
            $('[data-r="tribeline"]').textContent = !n ? 'Sem escolher nada, ' + pick.random + ' tribos são sorteadas na hora de criar.' : n === 1 ? '1 escolhida. Marque pelo menos mais uma.' : n + ' escolhidas, de até 8.';
            const word = plain(pick.tribeSearch);
            const found = tribes.filter(t => plain(t.label + ' ' + t.key).indexOf(word) !== -1);
            put(tiles, found.length ? found.map(t => tile('data-tribe', t.key, pick.tribes.indexOf(t.key) !== -1, t.art, t.label, number(t.cards) + ' cartas', UI.pips(t.colors))).join('') : '<p class="muted">Nenhuma tribo com esse nome.</p>');
        }
        if (tiles) tiles.scrollTop = top;
        summary();
    }

    function config() {
        const k = kind(), out = base(), e = era();
        if (FILTERED.indexOf(k) !== -1) {
            if (k !== 'year' && (e.from !== firstYear || e.to !== lastYear)) { out.from = e.from; out.to = e.to; }
            if (k !== 'chaos') { if (k !== 'pauper' && pick.mix !== 'normal') out.mix = pick.mix; if (pick.strong) out.strong = true; }
        }
        if (size()) out.size = size();
        if (among(['burn', 'league', 'halves'])) out[mode()] = true;
        const rounds = pod() || two() ? '' : form.elements.rounds.value, extra = surprises();
        if (extra.length) { out.surprises = extra; out.chance = chance(); }
        if (mode() === 'double') out.double = true;
        if (mode() === 'mirror') out.same = true;
        if (pod()) out.commander = true;
        if (rounds) out.rounds = rounds;
        return out;
    }
    /* ---------- Surpresas ---------- */
    const SURPRISES = options.surprises || [];
    const chance = () => Number((form.elements.chance && form.elements.chance.value) || 25);
    function blocked(key) {
        if (key === 'blind' && sealed()) return 'Só funciona no draft: no selado ninguém escolhe carta.';
        if (mode() === 'halves' && key === 'golden') return 'Nas duas metades não há pacotes para dourar.';
        if (mode() === 'halves' && key === 'gift') return 'Nas duas metades o deck já vem pronto.';
        if (mode() === 'league' && (key === 'swap' || key === 'rematch')) return 'Na liga o deck é seu até o fim: ele cresce a cada derrota.';
        if (turns() && (key === 'golden' || key === 'blind')) return 'Não funciona com as cartas no meio da mesa.';
        if (pod() && key === 'gift') return 'No Commander a carta podia não caber nas cores do seu comandante.';
        if (pod() && key === 'rematch') return 'No Commander é uma partida só.';
        if (key === 'rematch' && form.elements.best_of.value !== '3') return 'Precisa de melhor de 3, no passo 3.';
        if (key === 'golden' && pick.mix === 'rares' && FILTERED.indexOf(kind()) !== -1 && kind() !== 'pauper' && kind() !== 'chaos') return 'Neste draft todos os pacotes já são só de raras.';
        return '';
    }
    const surprises = () => [...form.querySelectorAll('[name="surprise"]:checked')].map(el => el.value).filter(key => !blocked(key));
    function base() {
        const k = kind();
        if (k === 'cube') return cubes.config();
        if (k === 'theme') return { theme: pick.theme };
        if (k === 'colors') return { colors: pick.colors.slice() };
        if (k === 'set') return { sets: sealed() && pick.split ? Array.from({ length: packs() }, (_, i) => pick.sets[i % 2]) : pick.sets.slice() };
        if (k === 'year') return { from: pick.from, to: pick.to };
        if (k === 'tribal') return pick.tribes.length ? { tribes: pick.tribes.slice() } : { random: pick.random };
        return {};
    }
    function label() {
        const k = kind();
        if (mode() === 'halves') return 'Metades sorteadas';
        if (k === 'set') return pick.sets.filter((c, i, all) => all.indexOf(c) === i).map(c => (setOf(c) || {}).name || '').join(', ');
        if (k === 'year') return pick.from === pick.to ? String(pick.from) : pick.from + ' a ' + pick.to;
        if (k === 'tribal') return pick.tribes.length ? pick.tribes.map(t => (tribeOf(t) || {}).label).join(', ') : 'Tribos sorteadas';
        if (k === 'theme') return ((options.themes || []).find(t => t.key === pick.theme) || {}).label || 'Por tema';
        if (k === 'colors') return pick.colors.map(c => COLOR_NAMES[c]).join(', ') || 'Por cores';
        if (k === 'chaos') return 'Coleções sorteadas';
        if (k === 'cube') return cubes.label();
        return k === 'general' ? 'Toda a história' : kindInfo().label;
    }
    function art() {
        const k = kind();
        if (k === 'cube') return cubes.art() ? UI.art(cubes.art()) : '';
        const from = k === 'set' ? setOf(pick.sets[0]) : k === 'tribal' && pick.tribes.length ? tribeOf(pick.tribes[0]) : null;
        return from && from.art ? UI.art(from.art) : '';
    }
    function problem() {
        const k = kind();
        if (sized() && kept() < 36) return 'Com pacotes de ' + size() + ' cartas, aumente os pacotes por jogador no passo 3.';
        if (mode() === 'league' && seatsNow() === 2 && form.elements.best_of.value === '1') return 'Na liga de dois, escolha melhor de 3 no passo 3: com uma partida só ninguém chega a abrir pacote novo.';
        if (k === 'set' && !pick.sets[0]) return 'Escolha uma coleção.';
        if (k === 'tribal' && pick.tribes.length === 1) return 'Escolha pelo menos duas tribos.';
        if (k === 'colors' && (pick.colors.length < 2 || pick.colors.length > 3)) return 'Marque duas ou três cores.';
        return k === 'cube' ? cubes.problem(seatsNow(), packs(), mode() === 'mirror') : '';
    }
    const MODES = { commander: 'Draft de Commander', piles: 'Draft para dois', draft: 'Draft', double: 'Escolha dupla', sealed: 'Selado', mirror: 'Selado espelho',
        burn: 'Carta queimada', winston: 'Winston', grid: 'Grade', open: 'Mesa aberta', league: 'Selado em liga', halves: 'Duas metades', cmdsealed: 'Selado de Commander' };
    const amount = () => two() ? packs() * 30 + ' cartas' : mode() === 'grid' ? Math.floor(packs() * 15 * seatsNow() / 9 / seatsNow()) * seatsNow() + ' grades' : mode() === 'halves' ? '4 metades' : packs() + ' pacotes';
    function fineLine() {
        const e = era(), k = kind(), out = [];
        if (k !== 'year') out.push(e.from === firstYear && e.to === lastYear ? 'toda época' : e.to === lastYear ? 'de ' + e.from + ' para cá' : e.from + ' a ' + e.to);
        if (k !== 'pauper' && k !== 'chaos') out.push(((options.mixes || []).find(m => m.key === pick.mix) || {}).label || '');
        if (k !== 'chaos' && pick.strong) out.push('só cartas fortes');
        const text = out.filter(Boolean).join(', ');
        return text.charAt(0).toUpperCase() + text.slice(1);
    }
    /* O que esta valendo em cada passo: no titulo do passo fechado e no resumo ao lado */
    function steps() {
        const f = form.elements, filtered = FILTERED.indexOf(kind()) !== -1 && years.length, on = surprises(), names = SURPRISES.filter(s => on.indexOf(s.key) !== -1).map(s => s.label);
        const time = form.querySelector('[name="pick_seconds"]:checked').nextElementSibling.textContent;
        const now = {
            mode: MODES[f.mode.value],
            cards: mode() === 'halves' ? 'Metades sorteadas, ' + fineLine().toLowerCase() : kindInfo().label + (label() && label() !== kindInfo().label ? ': ' + label() : ''),
            table: (two() ? 'Dois jogadores, ' : seatsNow() + ' lugares, ') + amount() + (size() ? ' de ' + size() : '') + ', ' + (sealed() ? '' : 'tempo ' + time.toLowerCase() + ', ') + (pod() ? 'uma mesa só' : f.best_of.value === '3' ? 'melhor de 3' : 'uma partida') + (f.test.checked ? ', só teste' : ''),
            extra: names.length ? names.join(', ') : 'Nenhuma',
        };
        Object.keys(now).forEach(key => { form.querySelector('[data-now="' + key + '"]').textContent = now[key]; });
        const titles = { mode: 'Formato', cards: 'Cartas', table: 'Mesa', extra: 'Surpresas' };
        put($('[data-r="sum"]'), Object.keys(now).map(key => '<li><button type="button" data-open="' + key + '"><small>' + titles[key] + '</small><b>' + esc(now[key]) + '</b></button></li>').join(''));
        $('[data-r="fine"]').hidden = !filtered;
        if (filtered) $('[data-r="fineline"]').textContent = fineLine();
        form.querySelectorAll('[data-surprise]').forEach(el => {
            const why = blocked(el.dataset.surprise), note = el.querySelector('.dn-why');
            el.classList.toggle('is-off', !!why);
            el.querySelector('input').disabled = !!why;
            note.hidden = !why;
            note.textContent = why;
        });
        $('[data-r="chance"]').hidden = !on.length;
        $('[data-r="chanceline"]').textContent = chance() === 100 ? 'Todas as marcadas acontecem.' : on.length > 2 ? 'Cada uma é sorteada à parte. Saem no máximo duas por draft.' : 'Pode ser que não saia nenhuma.';
        $('[data-r="timename"]').textContent = sealed() ? 'Tempo para montar' : turns() ? 'Tempo por vez' : 'Tempo para escolher';
        const family = sealed() ? 'sealed' : 'draft';
        form.querySelectorAll('[data-family]').forEach(el => { el.hidden = el.dataset.family !== family; });
        f.family.value = family;
        $('.dn-kinds').hidden = $('[data-r="choice"]').hidden = mode() === 'halves';
        $('[data-r="halfnote"]').hidden = mode() !== 'halves';
        $('[data-r="leagueline"]').hidden = mode() !== 'league';
        $('[data-r="size"]').hidden = !sized();
        $('[data-r="seats"]').hidden = two();
        $('[data-r="twoline"]').hidden = !two();
        form.querySelectorAll('[name="seats"]').forEach(el => { el.parentElement.hidden = Number(el.value) > mostSeats(); });
        if (!two() && Number(f.seats.value) > mostSeats()) form.querySelector('[name="seats"][value="' + mostSeats() + '"]').checked = true;
        $('[data-r="cup"]').hidden = pod();
        $('[data-r="podnote"]').hidden = !pod();
        $('[data-r="cuprounds"]').hidden = two();
        $('[data-r="cupname"]').textContent = two() ? 'As partidas' : 'O torneio';
        $('[data-r="packshead"]').textContent = two() ? 'O monte' : mode() === 'halves' ? 'A montagem' : 'Os pacotes';
        form.querySelectorAll('[data-r="submit"]').forEach(el => { el.textContent = sealed() ? 'Criar selado' : 'Criar draft'; });
        $('[data-r="packsname"]').textContent = two() ? 'Cartas em disputa' : 'Pacotes por jogador';
        form.querySelectorAll('[name="packs"]').forEach(el => { el.nextElementSibling.textContent = two() ? Number(el.value) * 30 : packsOf(Number(el.value)); });
    }
    let step = 'mode';
    function go(name, still) {
        step = step === name && !still ? '' : name;
        form.querySelectorAll('[data-step]').forEach(el => {
            const on = el.dataset.step === step;
            el.classList.toggle('is-open', on);
            el.querySelector('h2 button').setAttribute('aria-expanded', on);
        });
        const el = step && form.querySelector('[data-step="' + step + '"]');
        if (!el) return;
        const top = el.getBoundingClientRect().top;
        if (top < 70 || top > window.innerHeight * .6) window.scrollTo({ top: window.scrollY + top - 84, behavior: D.calm.matches ? 'auto' : 'smooth' });
    }

    function summary() {
        put($('[data-r="pack"]'), '<div class="dpack"><div class="dpack-top"></div><div class="dpack-body">' + (art() ? '<img src="' + esc(art()) + '" alt="">' : '<span class="dpack-mark">' + icon(D.KIND_ICONS[kind()] || 'cards-three') + '</span>') +
            '<div class="dpack-label"><small>' + esc(kindInfo().label) + '</small><b>' + esc(label()) + '</b></div></div><div class="dpack-foot">' + amount() + '</div></div>');
        put($('[data-r="problem"]'), problem() ? '<p class="small muted m0">' + problem() + '</p>' : '');
        form.querySelectorAll('[type="submit"]').forEach(el => { el.disabled = !!problem(); });
        steps();
        const seconds = Number(form.elements.pick_seconds.value), seg = form.querySelector('[name="pick_seconds"]:checked');
        // Teto do tempo das escolhas: 15 cartas por pacote, com o prazo caindo ate um terco
        let most = 0;
        const whole = pod() ? 20 : size() || 15;
        for (let left = whole; left > 1; left--) most += Math.max(8, Math.round(seconds * (.3 + .7 * (left - 1) / (whole - 1))));
        $('[data-r="time"]').textContent = sealed() ? (seconds ? 'Cada um tem ' + (mode() === 'halves' ? 15 : 25) + ' minutos para montar o deck.' : 'Sem limite para montar o deck.') :
            turns() ? (seconds ? 'Até ' + (seconds >= 120 ? seconds / 60 + ' minutos' : seconds + ' segundos') + ' na vez de cada um.' : 'Sem limite.') :
            seg.parentElement.title + (seconds ? ' As escolhas levam no máximo ' + Math.round(most * packs() / 60) + ' minutos.' : '');
        $('[data-r="packs"]').hidden = sealed();
        $('[data-r="sealedpacks"]').hidden = !sealed() || mode() === 'halves';
        const many = seatsNow(), way = form.elements.rounds.value;
        $('[data-r="rounds"]').textContent = way === 'one' || many === 2 ? 'Uma rodada.' : way === 'all' ? (many - 1 + many % 2) + ' rodadas com a mesa cheia.' : '3 rodadas' + (many <= 4 ? ', todos contra todos.' : '.');
        $('[data-r="level"]').hidden = !form.elements.fill_bots.checked;
        $('[data-r="barname"]').textContent = label();
        $('[data-r="barline"]').textContent = MODES[mode()] + (two() ? '' : ', ' + seatsNow() + ' lugares');
    }

    form.addEventListener('change', event => {
        const el = event.target;
        if (el.name === 'kind' || (kind() === 'cube' && /packs$/.test(el.name))) panel();
        else if (el.matches('[data-split]')) { pick.split = el.checked; pick.slot = 0; paint(); }
        else if (el.name === 'family') { form.querySelector('[name="mode"][value="' + el.value + '"]').checked = true; panel(); }
        else if (el.name === 'mode') panel();
        else if (el.matches('[data-strong]')) { pick.strong = el.checked; paint(); }
        else if (el.dataset.era) { const e = era(); e[el.dataset.era] = Number(el.value); if (e.from > e.to) { if (el.dataset.era === 'from') e.to = e.from; else e.from = e.to; } paint(); }
        else if (el.matches('[data-random]')) { pick.random = Number(el.value); paint(); }
        else if (el.dataset.year) { pick[el.dataset.year] = Number(el.value); if (pick.from > pick.to) { if (el.dataset.year === 'from') pick.to = pick.from; else pick.from = pick.to; } paint(); }
        else paint();
    });
    form.addEventListener('input', event => {
        const el = event.target;
        if (el.dataset.search === 'sets') { pick.search = el.value; paint(); }
        if (el.dataset.search === 'tribes') { pick.tribeSearch = el.value; paint(); }
    });
    form.addEventListener('keydown', event => { if (event.key === 'Enter' && event.target.matches('[data-search]')) event.preventDefault(); });
    form.addEventListener('click', event => {
        const opener = event.target.closest('[data-open]');
        if (opener) { go(opener.dataset.open, !opener.closest('h2')); return; }
        if (kind() === 'cube' && cubes.click(event)) return;
        const el = event.target.closest('[data-set],[data-slot],[data-tribe],[data-draw],[data-span],[data-theme],[data-mana],[data-eras],[data-mix]');
        if (!el) return;
        const d = el.dataset;
        if (d.theme) pick.theme = d.theme;
        else if (d.mana) { const at = pick.colors.indexOf(d.mana); if (at === -1) pick.colors.push(d.mana); else pick.colors.splice(at, 1); pick.colors.sort((a, b) => D.COLORS.indexOf(a) - D.COLORS.indexOf(b)); }
        else if (d.eras) { const span = d.eras.split('-').map(Number); pick.eras[kind()] = { from: Math.max(firstYear, span[0]), to: Math.min(lastYear, span[1]) }; }
        else if (d.mix) pick.mix = d.mix;
        else if (d.set) { pick.sets[pick.slot] = d.set; if (pick.split && pick.slot < pick.sets.length - 1) pick.slot++; }
        else if (d.slot) pick.slot = Number(d.slot);
        else if (d.tribe) {
            const at = pick.tribes.indexOf(d.tribe);
            if (at !== -1) pick.tribes.splice(at, 1);
            else if (pick.tribes.length >= 8) { UI.toast('São no máximo 8 tribos.', 'info'); return; }
            else pick.tribes.push(d.tribe);
        } else if (d.span) {
            const span = d.span.split('-').map(Number);
            const inside = years.filter(y => y.year >= span[0] && y.year <= span[1]);
            if (inside.length) { pick.from = inside[0].year; pick.to = inside[inside.length - 1].year; }
        } else {
            // Vinte sorteios e fica o que espalha melhor as cores: tribos da mesma cor disputariam as mesmas cartas
            let best = null;
            for (let turn = 0; turn < 20; turn++) {
                const bag = tribes.slice(), hand = [];
                while (bag.length && hand.length < pick.random) hand.push(bag.splice(Math.floor(Math.random() * bag.length), 1)[0]);
                const spread = new Set(hand.map(t => t.colors || '').join('')).size;
                if (!best || spread > best.spread) best = { spread: spread, keys: hand.map(t => t.key) };
            }
            pick.tribes = best.keys;
            pick.tribeSearch = '';
            $('[data-search="tribes"]').value = '';
            // As sorteadas primeiro, para dar para ver quem saiu
            tribes.sort((a, b) => (pick.tribes.indexOf(b.key) !== -1) - (pick.tribes.indexOf(a.key) !== -1));
            $('[data-r="tiles"]').scrollTop = 0;
        }
        paint();
    });

    // Linha do tempo: toque escolhe um ano, arrastar pega a faixa
    let start = 0;
    const yearAt = x => {
        const host = $('.dn-years');
        if (!host) return 0;
        const r = host.getBoundingClientRect();
        return years[Math.max(0, Math.min(years.length - 1, Math.floor((x - r.left) / r.width * years.length)))].year;
    };
    form.addEventListener('pointerdown', event => { if (!event.target.closest('.dn-years')) return; event.preventDefault(); start = yearAt(event.clientX); pick.from = pick.to = start; paint(); });
    window.addEventListener('pointermove', event => { if (!start) return; const y = yearAt(event.clientX); pick.from = Math.min(start, y); pick.to = Math.max(start, y); paint(); });
    ['pointerup', 'pointercancel'].forEach(name => window.addEventListener(name, () => { start = 0; }));

    let busy = false;
    form.addEventListener('submit', event => {
        event.preventDefault();
        if (busy || problem()) return;
        busy = true;
        const button = event.submitter || $('[type="submit"]'), before = button.innerHTML;
        button.disabled = true;
        button.innerHTML = icon('circle-notch', 'icon-spin') + ' Preparando a mesa';
        const f = form.elements;
        fetch(form.action, {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
            body: JSON.stringify({
                name: f.name.value, kind: kind(), config: config(), seats: seatsNow(), packs: packs(),
                pick_seconds: Number(f.pick_seconds.value), best_of: Number(f.best_of.value), fill_bots: f.fill_bots.checked, mode: sealed() ? 'sealed' : turns() ? mode() : 'draft', bot_level: f.bot_level.value, test: f.test.checked,
            }),
        }).then(r => r.json().catch(() => ({}))).then(data => {
            if (data.url) { location.href = data.url; return; }
            throw new Error(data.error || 'Não deu para criar o draft agora. Tente de novo.');
        }).catch(error => {
            busy = false;
            button.innerHTML = before;
            button.disabled = false;
            UI.toast(error instanceof TypeError ? 'Sem conexão agora. Tente de novo em instantes.' : error.message, 'error', 4500);
        });
    });
    window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
    panel();
    if (form.dataset.start) go(form.dataset.start, true);       // veio do menu "Cube draft": direto na escolha do cubo
})();
