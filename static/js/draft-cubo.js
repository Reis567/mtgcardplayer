/* DRAFT-TELA: os cubos. A escolha no passo "Quais cartas", a janela que mostra as cartas e a que monta um cubo proprio. */
(function () {
    'use strict';
    const D = window.Draft, esc = D.esc, icon = D.icon, put = D.put;
    const GROUP = 'group';
    const number = n => Number(n || 0).toLocaleString('pt-BR');
    const cards = n => number(n) + (n === 1 ? ' carta' : ' cartas');

    function call(url, body) {
        return fetch('/draft/cubos/' + url, body === undefined ? { headers: { 'X-Requested-With': 'XMLHttpRequest' } } : {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' }, body: JSON.stringify(body),
        }).then(r => r.json().catch(() => ({})).then(data => {
            if (!r.ok || data.error) throw new Error(data.error || 'Não deu certo agora. Tente de novo.');
            return data;
        }), () => { throw new Error('Sem conexão agora. Tente de novo em instantes.'); });
    }
    const fail = error => UI.toast(error.message, 'error', 5000);
    const site = cube => cube.url ? '<a href="' + esc(cube.url) + '" target="_blank" rel="noopener noreferrer">Ver no CubeCobra</a>' : '';

    /* ---------- As cartas de um cubo ---------- */
    function view(cube) {
        const box = D.dialog(cube.name, '<p class="muted loading">' + icon('circle-notch', 'icon-spin') + ' Buscando as cartas</p>', {}, 'dq-view');
        call(encodeURIComponent(cube.key) + '/').then(data => {
            const all = D.remember(data.cards);
            const out = data.missing.map(m => m.name).concat(data.left_out);
            box.body.innerHTML = '<div class="dq-tools"><label class="input-icon">' + icon('magnifying-glass') + '<input type="search" class="input" placeholder="Nome, tipo ou habilidade" aria-label="Buscar no cubo"></label>' +
                '<div class="seg" role="radiogroup" aria-label="Agrupar por">' + ['color', 'type', 'cost'].map((by, i) => '<label><input type="radio" name="dq-by" value="' + by + '"' + (i ? '' : ' checked') + '><span>' + D.GROUPS[by].label + '</span></label>').join('') + '</div></div>' +
                '<p class="muted small" data-q="line"></p>' + (out.length ? '<details class="dn-how"><summary>' + icon('question') + ' ' + cards(out.length) + ' da lista original de fora</summary><p class="small">Não estão no nosso catálogo ou não funcionam nesta mesa: ' + esc(out.join(', ')) + '.</p></details>' : '') + '<div data-q="cards"></div>';
            const find = box.body.querySelector('input[type="search"]'), plain = text => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
            const draw = () => {
                const words = plain(find.value).split(/\s+/).filter(Boolean), by = box.body.querySelector('[name="dq-by"]:checked').value;
                const found = all.filter(card => { const hay = plain(card.name + ' ' + card.type_line + ' ' + card.keywords); return words.every(w => hay.indexOf(w) !== -1); });
                box.body.querySelector('[data-q="line"]').textContent = words.length ? cards(found.length) + ' de ' + number(all.length) : cards(data.total) + '. Toque numa carta para ampliar.';
                put(box.body.querySelector('[data-q="cards"]'), D.group(found, by).filter(g => g.cards.length).map(g => '<h4 class="dq-group">' + esc(g.name) + ' <span class="muted num">' + g.cards.reduce((sum, card) => sum + card.qty, 0) + '</span></h4><div class="dq-cards">' +
                    g.cards.map(card => '<button type="button" class="dc" data-card="' + card.token + '" data-look="' + card.token + '" aria-label="' + esc(card.name) + '">' + D.face(card).replace('<img ', '<img loading="lazy" ') + (card.qty > 1 ? '<b class="dq-qty">' + card.qty + 'x</b>' : '') + '</button>').join('') + '</div>').join('') || '<p class="muted">Nenhuma carta com esse texto.</p>');
            };
            find.addEventListener('input', draw);
            box.body.addEventListener('change', draw);
            box.body.addEventListener('click', event => { const el = event.target.closest('[data-look]'); if (el) D.zoom(D.cards.get(el.dataset.look)); });
            draw();
        }).catch(error => { box.body.innerHTML = '<p>' + esc(error.message) + '</p>'; });
    }

    /* ---------- Montar ou mudar um cubo ---------- */
    let kept = { name: '', text: '', link: '' };       // fechou sem querer: a lista digitada volta ao reabrir
    function edit(cube, saved) {
        const start = cube ? { name: cube.name, text: cube.text || '', link: '' } : kept;
        const box = D.dialog(cube ? 'Mudar o cubo' : 'Criar um cubo', '<form class="dq-form">' +
            '<label class="field"><b>Nome do cubo</b><input class="input" name="name" maxlength="60" required placeholder="Cubo da turma" value="' + esc(start.name) + '"></label>' +
            '<div class="field"><b>Trazer do CubeCobra</b><small class="muted">Opcional. O cubo precisa ser público. A lista vem para o campo abaixo.</small><div class="dq-link"><input class="input" name="link" inputmode="url" aria-label="Endereço do cubo no CubeCobra" placeholder="cubecobra.com/cube/overview/..." value="' + esc(start.link) + '"><button type="button" class="btn" data-q="fetch">' + icon('download-simple') + ' Trazer</button></div></div>' +
            '<label class="field"><b>Lista de cartas</b><small class="muted">Um nome por linha, em inglês ou português. Aceita quantidade e coleção, como "2 Grizzly Bears (LEA) 12". Linha que começa com # é comentário.</small><textarea class="input" name="text" rows="11" spellcheck="false" placeholder="Lightning Bolt&#10;Counterspell&#10;Llanowar Elves">' + esc(start.text) + '</textarea></label>' +
            '<div class="dq-result" data-q="result" aria-live="polite"></div>' +
            '<div class="dq-foot"><button type="button" class="btn btn-ghost" data-act="close">Cancelar</button><button type="submit" class="btn btn-primary" data-q="save" disabled>' + icon('check') + ' Salvar cubo</button></div></form>', {}, 'dq-edit');
        const form = box.body.querySelector('form'), f = form.elements, result = form.querySelector('[data-q="result"]'), save = form.querySelector('[data-q="save"]');
        let timer = 0, turn = 0, good = false, busy = false;
        const keep = () => { if (!cube) kept = { name: f.name.value, text: f.text.value, link: f.link.value }; };
        const ready = () => { save.disabled = busy || !good || !f.name.value.trim(); };
        // Toque fora da janela nao joga a lista fora
        box.el.addEventListener('click', event => { if (event.target === box.el) event.stopImmediatePropagation(); }, true);
        function show(data) {
            good = data.total >= data.least;
            const few = data.least - data.total;
            put(result, '<div class="dq-found"><b class="num">' + number(data.total) + '</b><span>' + (data.total === 1 ? 'carta achada' : 'cartas achadas') + '<small>' + (data.seats ? 'Dá para até ' + data.seats + ' jogadores, com 3 pacotes cada.' : 'Faltam ' + number(few) + ' para o mínimo de ' + data.least + ' (dois jogadores).') + '</small></span></div>' +
                (data.missing.length ? '<div class="dq-miss"><h4>' + icon('warning') + ' ' + (data.missing.length === 1 ? '1 nome não foi achado' : number(data.missing.length) + ' nomes não foram achados') + '</h4><p class="small muted">Dá para salvar assim mesmo: eles ficam de fora.</p><ul>' + data.missing.slice(0, 60).map(m => '<li><span>' + esc(m.name) + '</span>' + m.maybe.map(name => '<button type="button" class="chip" data-from="' + esc(m.name) + '" data-to="' + esc(name) + '">Trocar por ' + esc(name) + '</button>').join('') + '</li>').join('') + '</ul>' + (data.missing.length > 60 ? '<p class="small muted">E mais ' + (data.missing.length - 60) + '.</p>' : '') + '</div>' : '') +
                (data.left_out.length ? '<p class="small muted">Não entram no pacote: ' + esc(data.left_out.join(', ')) + '. Terreno básico já é grátis na montagem, e algumas cartas não funcionam nesta mesa.</p>' : ''));
            ready();
        }
        function check(wait) {
            keep();
            clearTimeout(timer);
            good = false;
            ready();
            const mine = ++turn;
            if (!f.text.value.trim()) { put(result, ''); return; }
            timer = setTimeout(() => {
                put(result, '<p class="muted small">' + icon('circle-notch', 'icon-spin') + ' Conferindo a lista</p>');
                call('conferir/', { text: f.text.value }).then(data => { if (mine === turn) show(data); }).catch(error => { if (mine === turn) put(result, '<p>' + esc(error.message) + '</p>'); });
            }, wait);
        }
        form.addEventListener('input', event => { if (event.target === f.text) check(800); else { keep(); ready(); } });
        f.link.addEventListener('keydown', event => { if (event.key === 'Enter') { event.preventDefault(); form.querySelector('[data-q="fetch"]').click(); } });
        form.addEventListener('click', event => {
            const swap = event.target.closest('[data-from]'), get = event.target.closest('[data-q="fetch"]');
            if (swap) {
                f.text.value = f.text.value.split('\n').map(line => line.indexOf(swap.dataset.from) === -1 ? line : line.replace(swap.dataset.from, () => swap.dataset.to)).join('\n');
                check(0);
            } else if (get && !get.disabled) {
                const bring = () => {
                    get.disabled = true;
                    call('buscar/', { link: f.link.value }).then(data => { clearTimeout(timer); turn++; f.text.value = data.text; f.link.value = data.link; keep(); show(data); }).catch(fail).then(() => { get.disabled = false; });
                };
                if (!f.text.value.trim()) bring();
                else UI.confirm({ title: 'Trocar a lista?', text: 'A lista que está no campo sai e entra a do CubeCobra.', ok: 'Trocar' }).then(yes => { if (yes) bring(); });
            }
        });
        form.addEventListener('submit', event => {
            event.preventDefault();
            if (busy || !good) return;
            busy = true;
            ready();
            call('salvar/', { key: cube ? cube.key : '', name: f.name.value, text: f.text.value, link: f.link.value }).then(data => {
                if (!cube) kept = { name: '', text: '', link: '' };
                box.close();
                UI.toast('Cubo salvo. Todo o grupo pode usar.', 'success');
                saved(data.cube);
            }).catch(error => { busy = false; ready(); fail(error); });
        });
        if (start.text.trim()) check(0);
        if (!D.touch.matches) f.name.focus({ preventScroll: true });
    }

    /* ---------- A escolha, dentro de "Quais cartas" ---------- */
    D.cubes = function (options, changed) {
        const list = [{ key: GROUP, name: 'Cubo do grupo', hint: 'As cartas que estão nos decks de vocês, uma de cada. Muda junto com os decks.', by: '', url: '', cards: options.cube.cards, art: '', own: true, group: true }].concat(options.cubes || []);
        let mirror = false;               // selado espelho: todos abrem as mesmas cartas, entao uma pilha basta
        const fits = (cube, packs) => mirror && !cube.group ? (cube.cards >= 15 * packs ? 8 : 0) : Math.min(8, Math.floor(cube.cards / (15 * packs)));
        let chosen = fits(list[0], 3) >= 2 ? GROUP : (list[1] || list[0]).key;
        const now = () => list.find(cube => cube.key === chosen) || list[0];
        const by = cube => cube.group ? '' : cube.own ? 'De ' + cube.by : 'Lista de ' + cube.by;
        function tile(cube, packs) {
            const n = fits(cube, packs);
            return '<button type="button" class="dq-tile" data-cube="' + esc(cube.key) + '" aria-pressed="' + (cube.key === chosen) + '"><span class="dq-art">' + (cube.art ? '<img src="' + esc(UI.art(cube.art)) + '" alt="" loading="lazy" onerror="this.remove()">' : icon('cube')) + '</span><span class="dq-text"><b>' + esc(cube.name) + '</b><small>' + esc(cube.hint || by(cube)) + '</small><em>' + cards(cube.cards) + ', ' + (n >= 2 ? 'até ' + n + ' jogadores' : 'pouco para dois') + '</em></span></button>';
        }
        function detail(packs, pod) {
            const cube = now(), n = fits(cube, packs);
            return '<div class="dq-now"><div><h3>' + esc(cube.name) + '</h3><p>' + esc(cube.hint || by(cube)) + '</p><p class="muted">' + cards(cube.cards) + '. Com ' + packs + ' pacotes por pessoa, ' + (n >= 2 ? 'dá para até ' + n + ' jogadores.' : 'não dá nem para dois.') + '</p>' +
                (cube.own ? (cube.url ? '<p class="small muted">Veio do CubeCobra. ' + site(cube) + '</p>' : '') : '<p class="small muted">Lista pública de ' + esc(cube.by) + ' no CubeCobra, copiada em ' + esc(cube.copied.split('-').reverse().join('/')) + '. ' + site(cube) + '</p>') +
                (pod ? '<p class="small muted">No Draft de Commander, cada pacote ganha também 5 cartas de fora do cubo: lendas e mana.</p>' : '') +
                '</div><div class="dq-acts"><button type="button" class="btn" data-cube-act="view">' + icon('eye') + ' Ver as cartas</button>' + (cube.mine ? '<button type="button" class="btn" data-cube-act="edit">' + icon('pencil-simple') + ' Mudar a lista</button><button type="button" class="btn btn-ghost" data-cube-act="remove">' + icon('trash') + ' Apagar</button>' : '') + '</div></div>';
        }
        function panel(packs, pod, same) {
            mirror = same;
            return '<h2>Qual cubo?</h2><p class="hint">Um cubo é uma lista fixa de cartas, com uma cópia de cada. Todos disputam as mesmas, e dá para jogar o mesmo cubo muitas vezes.</p>' + detail(packs, pod) +
                '<h3 class="dq-head">Do grupo</h3><div class="dq-tiles">' + list.filter(c => c.own).map(c => tile(c, packs)).join('') +
                '<button type="button" class="dq-tile dq-new" data-cube-act="new"><span class="dq-art">' + icon('plus') + '</span><span class="dq-text"><b>Criar um cubo</b><small>Cole uma lista de cartas ou traga um cubo do CubeCobra pelo endereço.</small></span></button></div>' +
                '<h3 class="dq-head">Cubos famosos</h3><div class="dq-tiles">' + list.filter(c => !c.own).map(c => tile(c, packs)).join('') + '</div>';
        }
        const landed = cube => { const at = list.findIndex(c => c.key === cube.key); if (at === -1) list.splice(1, 0, cube); else list[at] = cube; chosen = cube.key; changed(); };
        function click(event) {
            const el = event.target.closest('[data-cube],[data-cube-act]');
            if (!el) return false;
            const cube = now(), act = el.dataset.cubeAct;
            if (el.dataset.cube) {
                chosen = el.dataset.cube;
                changed();
                const top = document.querySelector('.dq-now');      // no celular o cubo escolhido fica acima da lista
                if (top && top.getBoundingClientRect().bottom < 90) top.scrollIntoView({ block: 'center', behavior: D.calm.matches ? 'auto' : 'smooth' });
            }
            else if (act === 'view') view(cube);
            else if (act === 'new') edit(null, landed);
            else if (act === 'edit') { el.disabled = true; call(cube.key + '/').then(data => edit({ key: cube.key, name: cube.name, text: data.text }, landed)).catch(fail).then(() => { el.disabled = false; }); }
            else if (act === 'remove') UI.confirm({ title: 'Apagar ' + cube.name + '?', text: 'O cubo some para todo o grupo. Os drafts já criados com ele continuam.', ok: 'Apagar cubo', danger: true }).then(yes => {
                if (yes) call(cube.key + '/apagar/', {}).then(() => { list.splice(list.indexOf(cube), 1); chosen = GROUP; changed(); UI.toast('Cubo apagado.', 'success'); }).catch(fail);
            });
            return true;
        }
        return {
            now, panel, click, config: () => ({ cube: chosen }), label: () => now().group ? 'Cartas do grupo' : now().name, art: () => now().art,
            problem(seats, packs, same) {
                mirror = same;
                const cube = now(), n = fits(cube, packs);
                return n >= seats ? '' : n >= 2 ? 'Este cubo tem cartas para até ' + n + ' lugares com ' + packs + ' pacotes. Diminua os lugares ou os pacotes no passo 3.' : 'Este cubo tem poucas cartas para ' + packs + ' pacotes por pessoa. Escolha outro ou diminua os pacotes no passo 3.';
            },
        };
    };
})();
