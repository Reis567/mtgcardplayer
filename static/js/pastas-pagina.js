/* PASTAS: a estante (Minhas pastas) e a pagina de uma pasta. */
(function () {
    'use strict';

    const boot = JSON.parse(document.getElementById('pastaDados').textContent);
    const esc = UI.escapeHtml, icon = UI.icon, call = Pastas.call, say = Pastas.say;
    const $ = id => document.getElementById(id);
    const fail = error => say(error.message, null, 'error');
    const short = name => String(name || '').split(' // ')[0];
    const cards = n => n + (n === 1 ? ' carta' : ' cartas');

    /* ---------- janela ---------- */
    let modal = null;
    function open(title, body, foot, wide) {
        shut();
        const before = document.activeElement;
        modal = document.createElement('div');
        modal.className = 'modal is-open pt-dialog';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.setAttribute('aria-label', title);
        modal.innerHTML = '<div class="modal-box' + (wide ? ' modal-wide' : '') + '"><div class="modal-head"><h3>' + esc(title) + '</h3><button type="button" class="btn btn-quiet btn-sm btn-icon" data-shut aria-label="Fechar">' + icon('x') + '</button></div>' +
            '<div class="modal-body">' + body + '</div>' + (foot ? '<div class="modal-foot">' + foot + '</div>' : '') + '</div>';
        modal._before = before;
        let pressed = null;
        modal.addEventListener('pointerdown', event => { pressed = event.target; });
        modal.addEventListener('click', event => { if (event.target.closest('[data-shut]') || (event.target === modal && pressed === modal)) shut(); });
        document.body.appendChild(modal);
        const first = modal.querySelector('.modal-body input:not([type=checkbox]):not([type=radio]), .modal-body textarea, .modal-body button') || modal.querySelector('button');
        if (first && window.matchMedia('(hover: hover)').matches) first.focus({ preventScroll: true });
        return modal;
    }
    function shut() {
        if (!modal) return;
        const before = modal._before;
        if (modal._closing) modal._closing();
        modal.remove();
        modal = null;
        if (before && before.focus && document.contains(before)) before.focus({ preventScroll: true });
    }
    document.addEventListener('keydown', event => {
        if (!modal) return;
        if (event.key === 'Escape') { event.preventDefault(); shut(); }
        if (event.key === 'Tab') {
            const items = [...modal.querySelectorAll('button, input, textarea, select, a[href]')].filter(el => !el.disabled && el.offsetParent);
            const first = items[0], last = items[items.length - 1];
            if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
            else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
        }
    });

    /* Um clique, um pedido */
    function once(button, work) {
        if (button.disabled) return;
        button.disabled = true;
        work().catch(fail).finally(() => { button.disabled = false; });
    }

    /* ---------- criar e editar ---------- */
    function folderForm(folder) {
        const f = folder || { name: '', note: '', shared: false, commander: null, deck: '' };
        let commander = f.commander;
        const known = boot.decks.some(deck => deck.id === f.deck);
        const box = open(folder ? 'Editar a pasta' : 'Nova pasta',
            '<form class="pt-form" id="ptForm">' +
            '<label class="field"><span class="label">Nome</span><input class="input" name="name" maxlength="60" value="' + esc(f.name) + '" placeholder="Remoções boas" required autocomplete="off"></label>' +
            '<label class="field"><span class="label">Anotação</span><textarea class="textarea" name="note" maxlength="500" placeholder="Opcional">' + esc(f.note) + '</textarea></label>' +
            '<div class="field"><label class="label" for="ptCommander">Comandante</label><div class="pt-find"><input class="input" id="ptCommander" value="' + esc(commander ? commander.name : '') + '" placeholder="Opcional. Digite o nome" autocomplete="off"><div class="pt-find-list" hidden></div></div></div>' +
            (f.review ? '' : '<label class="field"><span class="label">Deck</span><select class="select" name="deck"><option value="">Nenhum</option>' + (f.deck && !known ? '<option value="' + esc(f.deck) + '" selected>Deck atual</option>' : '') +
            boot.decks.map(deck => '<option value="' + esc(deck.id) + '"' + (deck.id === f.deck ? ' selected' : '') + '>' + esc(deck.name) + '</option>').join('') + '</select></label>' +
            '<label class="switch"><input type="checkbox" name="shared"' + (f.shared ? ' checked' : '') + '><span class="switch-track"></span><span class="switch-text">Mostrar ao grupo<small>Os outros veem e copiam as cartas; só você muda</small></span></label>') +
            '<p class="pt-error" role="alert" hidden></p></form>',
            '<button type="button" class="btn btn-ghost" data-shut>Cancelar</button><button type="submit" form="ptForm" class="btn btn-primary">' + (folder ? 'Salvar' : 'Criar pasta') + '</button>');
        const form = box.querySelector('form'), field = box.querySelector('#ptCommander'), list = box.querySelector('.pt-find-list'), error = box.querySelector('.pt-error');
        let timer = 0, turn = 0;
        field.addEventListener('input', () => {
            commander = null;
            clearTimeout(timer);
            const text = field.value.trim(), mine = ++turn;
            if (text.length < 2) { list.hidden = true; return; }
            timer = setTimeout(() => fetch('/decks/api/cards/?commander=1&q=' + encodeURIComponent(text), { credentials: 'same-origin' }).then(r => r.json()).then(data => {
                if (mine !== turn) return;
                const found = (data.results || []).slice(0, 8);
                list.innerHTML = found.length ? found.map(card => '<button type="button" data-id="' + card.id + '">' + esc(card.name) + '</button>').join('') : '<button type="button" disabled>Nenhum comandante com esse nome</button>';
                list.hidden = false;
            }).catch(() => { list.hidden = true; }), 220);
        });
        list.addEventListener('click', event => {
            const hit = event.target.closest('[data-id]');
            if (!hit) return;
            commander = { id: Number(hit.dataset.id), name: hit.textContent };
            field.value = commander.name;
            list.hidden = true;
        });
        form.addEventListener('submit', event => {
            event.preventDefault();
            error.hidden = true;
            if (field.value.trim() && !commander) { error.textContent = 'Escolha o comandante na lista, ou deixe o campo vazio.'; error.hidden = false; return; }
            const button = box.querySelector('[type=submit]');
            button.disabled = true;
            call(folder ? folder.id + '/editar/' : 'criar/', {
                name: form.elements.name.value, note: form.elements.note.value, deck: f.review ? f.deck : form.elements.deck.value,
                shared: !f.review && form.elements.shared.checked, commander: commander ? commander.id : null
            }).then(answer => { if (folder) location.reload(); else location.href = answer.url; })
                .catch(problem => { button.disabled = false; error.textContent = problem.message; error.hidden = false; });
        });
    }

    /* ---------- a estante ---------- */
    if (boot.page === 'list') {
        $('ptNew').addEventListener('click', () => folderForm(null));
        const gone = new URLSearchParams(location.search).get('apagada');
        if (gone) {
            history.replaceState(null, '', location.pathname);
            say('Pasta apagada', [{ label: 'Desfazer', run: () => call(encodeURIComponent(gone) + '/restaurar/').then(answer => { location.href = answer.url; }).catch(fail) }]);
        }
        return;
    }

    /* ---------- uma pasta ---------- */
    const folder = boot.folder, path = action => folder.id + '/' + action + '/';
    const grid = $('ptGrid'), bar = $('ptBar'), none = $('ptNone');
    const GROUPS = [['creature', 'Criaturas'], ['instant', 'Instantâneas'], ['sorcery', 'Feitiços'], ['enchantment', 'Encantamentos'], ['artifact', 'Artefatos'], ['planeswalker', 'Planeswalkers'], ['land', 'Terrenos'], ['other', 'Outras']];
    const ORDERS = [['mine', boot.mine ? 'Minha ordem' : 'Ordem da pasta'], ['new', 'Guardadas por último'], ['name', 'Nome'], ['cost', 'Custo'], ['color', 'Cor'], ['use', 'Mais usadas']];
    const st = { cards: boot.cards, text: '', colors: '', type: '', cost: '', order: 'mine', picking: false, picked: new Set() };
    const byId = id => st.cards.find(card => card.id === Number(id));

    const options = (list, first) => (first ? '<option value="">' + first + '</option>' : '') + list.map(([key, name]) => '<option value="' + key + '">' + name + '</option>').join('');
    $('ptColors').innerHTML = 'WUBRGC'.split('').map((c, i) => '<button type="button" data-color="' + c + '" aria-pressed="false" title="' + ['Branco', 'Azul', 'Preto', 'Vermelho', 'Verde', 'Sem cor'][i] + '">' + UI.mana('{' + c + '}') + '</button>').join('');
    $('ptType').innerHTML = options(GROUPS, 'Tipo');
    $('ptCost').innerHTML = options([0, 1, 2, 3, 4, 5, 6].map(n => [n, 'Custo ' + n]).concat([[7, 'Custo 7 ou mais']]), 'Custo');
    $('ptOrder').innerHTML = options(ORDERS);

    const colorRank = card => !card.identity ? 6 : card.identity.length > 1 ? 5 : 'WUBRG'.indexOf(card.identity);
    const SORT = {
        new: (a, b) => b.added - a.added, name: (a, b) => a.name.localeCompare(b.name), cost: (a, b) => a.cmc - b.cmc || a.name.localeCompare(b.name),
        color: (a, b) => colorRank(a) - colorRank(b) || a.cmc - b.cmc || a.name.localeCompare(b.name), use: (a, b) => (a.rank || 1e9) - (b.rank || 1e9),
    };
    const plain = text => String(text).normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    const filtered = () => !!(st.text || st.colors || st.type || st.cost);

    function shown() {
        const text = plain(st.text);
        let list = st.cards.filter(card =>
            (!text || plain(card.name + ' ' + card.type + ' ' + card.note).includes(text)) &&
            (!st.colors || (card.identity ? [...card.identity].some(c => st.colors.includes(c)) : st.colors.includes('C'))) &&
            (!st.type || card.group === st.type) &&
            (!st.cost || (st.cost === '7' ? card.cmc >= 7 : Math.floor(card.cmc) === Number(st.cost) && card.group !== 'land')));
        if (SORT[st.order]) list = list.slice().sort(SORT[st.order]);
        return list;
    }

    function tile(card) {
        const on = st.picked.has(card.id);
        return '<button type="button" class="pt-card' + (on ? ' is-picked' : '') + '" data-id="' + card.id + '"' + (st.picking ? ' aria-pressed="' + on + '"' : '') +
            (boot.mine && st.order === 'mine' && !filtered() && !st.picking ? ' draggable="true"' : '') + '><span class="card-art">' +
            (card.image ? '<img src="' + esc(card.image) + '" alt="" loading="lazy" draggable="false">' : '<span class="pt-blank">' + esc(card.name) + '</span>') + '</span><span class="pt-tick">' + icon('check') + '</span>' +
            '<b class="truncate">' + esc(short(card.name)) + '</b>' + (card.note ? '<small>' + esc(card.note) + '</small>' : '') + '</button>';
    }

    function draw() {
        const list = shown(), total = st.cards.length;
        [...st.picked].forEach(id => { if (!byId(id)) st.picked.delete(id); });
        $('ptCount').textContent = cards(total);
        $('ptTools').hidden = !total;
        $('ptHits').textContent = filtered() ? 'Mostrando ' + list.length + ' de ' + total : '';
        grid.classList.toggle('is-picking', st.picking);
        grid.innerHTML = list.map(tile).join('');
        none.innerHTML = total ? (list.length ? '' : '<div class="empty">' + icon('funnel') + '<h3>Nenhuma carta com esse filtro</h3><button type="button" class="btn btn-ghost" data-do="clear">Limpar o filtro</button></div>')
            : '<div class="panel empty">' + icon('folder') + '<h3>Pasta vazia</h3>' + (boot.mine ? '<p>Guarde cartas pelo botão ' + icon('folder') + ' em qualquer tela, ou cole uma lista.</p><a class="btn btn-ghost" href="/cards/">' + icon('cards') + ' Abrir o catálogo</a>' : '') + '</div>';
        $('ptBuilder').hidden = !total;
        document.querySelectorAll('.pt-head [data-do="deck"], .pt-head [data-do="export"]').forEach(button => { button.hidden = !total; });
        $('ptSelect').setAttribute('aria-pressed', st.picking);
        $('ptSelect').querySelector('span').textContent = st.picking ? 'Pronto' : 'Selecionar';
        drawBar(list);
    }

    function drawBar(list) {
        bar.hidden = !st.picking;
        if (st.picking) {
            const n = st.picked.size, off = n ? '' : ' disabled', all = list.length && list.every(card => st.picked.has(card.id));
            bar.innerHTML = '<b>' + (n ? cards(n) + (n === 1 ? ' escolhida' : ' escolhidas') : 'Toque nas cartas') + '</b>' +
                '<button type="button" class="btn btn-ghost btn-sm" data-do="all">' + (all ? 'Nenhuma' : 'Todas') + '</button>' +
                (boot.mine ? '<button type="button" class="btn btn-ghost btn-sm" data-do="move"' + off + '>Mover</button>' : '') +
                '<button type="button" class="btn btn-ghost btn-sm" data-do="copy"' + off + '>Copiar</button>' +
                '<button type="button" class="btn btn-ghost btn-sm" data-do="deck-picked"' + off + '>Pôr num deck</button>' +
                (boot.mine ? '<button type="button" class="btn btn-danger btn-sm" data-do="take"' + off + '>Tirar</button>' : '');
        }
    }

    function stopPicking() { st.picking = false; st.picked.clear(); }

    /* ---------- tirar, mover, copiar ---------- */
    function takeOut(ids) {
        return call(path('tirar'), { cards: ids }).then(answer => {
            shut();
            st.cards = st.cards.filter(card => !ids.includes(card.id));
            stopPicking();
            draw();
            say(answer.taken.length === 1 ? 'Carta tirada' : cards(answer.taken.length) + ' tiradas', [{ label: 'Desfazer', run: () => putBack(answer.taken) }]);
        });
    }
    function putBack(items) {
        return call(path('devolver'), { items: items }).then(answer => { st.cards = answer.cards; draw(); say('De volta na pasta'); }).catch(fail);
    }

    function carry(ids, move) {
        call('estado/', { cards: [] }).then(answer => {
            const others = answer.folders.filter(item => item.id !== folder.id);
            const box = open((move ? 'Mover ' : 'Copiar ') + cards(ids.length) + ' para',
                '<div class="pt-choices">' + others.map(item => '<button type="button" class="pt-choice" data-to="' + esc(item.id) + '">' + icon('folder') + '<span>' + esc(item.name) + '<small>' + cards(item.count) + '</small></span></button>').join('') +
                (others.length ? '' : '<p class="muted">Crie outra pasta para receber as cartas.</p>') + '</div>' +
                '<form class="pasta-nova"><input maxlength="60" placeholder="Nova pasta" aria-label="Nome da nova pasta" autocomplete="off"><button type="submit">' + icon('plus') + '<span>Criar</span></button></form>');
            const send = to => call(path(move ? 'mover' : 'copiar'), { cards: ids, to: to }).then(result => {
                shut();
                if (move) st.cards = st.cards.filter(card => !ids.includes(card.id));
                stopPicking();
                draw();
                say(result.message, [{ label: 'Desfazer', run: () => {
                    const back = result.added.length ? call(result.to + '/tirar/', { cards: result.added }) : Promise.resolve();
                    back.then(() => move ? putBack(result.taken) : say('Cópia desfeita')).catch(fail);
                } }]);
            });
            let sent = false;
            const go = work => { if (sent) return; sent = true; work().catch(error => { sent = false; fail(error); }); };
            box.addEventListener('click', event => { const hit = event.target.closest('[data-to]'); if (hit) go(() => send(hit.dataset.to)); });
            box.querySelector('form').addEventListener('submit', event => {
                event.preventDefault();
                const name = event.target.querySelector('input').value.trim();
                if (name) go(() => call('criar/', { name: name }).then(made => send(made.id)));
            });
        }).catch(fail);
    }

    /* ---------- ordem ---------- */
    function saveOrder() { return call(path('ordenar'), { cards: st.cards.map(card => card.id) }).catch(fail); }
    function moveTo(id, index) {
        const from = st.cards.findIndex(card => card.id === id);
        index = Math.max(0, Math.min(index, st.cards.length - 1));
        if (from < 0 || from === index) return;
        st.cards.splice(index, 0, st.cards.splice(from, 1)[0]);
        draw();
        saveOrder();
    }
    let dragged = 0;
    grid.addEventListener('dragstart', event => { const el = event.target.closest('.pt-card'); if (!el) return; dragged = Number(el.dataset.id); event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', el.dataset.id); });
    grid.addEventListener('dragover', event => {
        const el = event.target.closest('.pt-card');
        if (!dragged) return;
        event.preventDefault();
        grid.querySelectorAll('.is-over').forEach(other => { if (other !== el) other.classList.remove('is-over'); });
        if (el && Number(el.dataset.id) !== dragged) el.classList.add('is-over');
    });
    grid.addEventListener('drop', event => {
        const el = event.target.closest('.pt-card');
        if (!dragged) return;
        event.preventDefault();
        if (el) moveTo(dragged, st.cards.findIndex(card => card.id === Number(el.dataset.id)));
    });
    grid.addEventListener('dragend', () => { dragged = 0; grid.querySelectorAll('.is-over').forEach(el => el.classList.remove('is-over')); });

    /* ---------- a carta aberta ---------- */
    function look(id) {
        const card = byId(id);
        if (!card) return;
        const orderable = boot.mine && st.order === 'mine' && !filtered() && st.cards.length > 1;
        const box = open(short(card.name),
            '<div class="pt-zoom"><span class="card-art">' + (card.image ? '<img src="' + esc(card.image) + '" alt="' + esc(card.name) + '">' : '<span class="pt-blank">' + esc(card.name) + '</span>') + '</span><div>' +
            '<div><span class="mana-row">' + UI.mana(card.cost) + '</span> <span class="muted">' + esc(card.type) + '</span></div>' +
            (boot.mine ? '<label class="field"><span class="label">Anotação</span><textarea class="textarea" maxlength="200" placeholder="Por que guardou esta carta">' + esc(card.note) + '</textarea></label>' : card.note ? '<p>' + esc(card.note) + '</p>' : '') +
            (orderable ? '<div class="field"><span class="label">Lugar na pasta</span><div class="pt-zoom-order"><button type="button" class="btn btn-ghost btn-sm" data-go="first">Primeira</button><button type="button" class="btn btn-ghost btn-sm" data-go="-1">' + icon('caret-left') + ' Antes</button><button type="button" class="btn btn-ghost btn-sm" data-go="1">Depois ' + icon('caret-right') + '</button><button type="button" class="btn btn-ghost btn-sm" data-go="last">Última</button></div></div>' : '') +
            '<div class="pt-zoom-order"><a class="btn btn-ghost btn-sm" href="/cards/card/' + card.id + '/">' + icon('cards') + ' Página da carta</a>' +
            (boot.mine ? '<button type="button" class="btn btn-ghost btn-sm" data-carry="1">Mover</button><button type="button" class="btn btn-ghost btn-sm" data-carry="0">Copiar</button><button type="button" class="btn btn-danger btn-sm" data-take>Tirar da pasta</button>' : Pastas.button(card.id, 'texto')) + '</div>' +
            '</div></div>', '', true);
        const note = box.querySelector('textarea');
        const keep = () => {
            if (!note) return;
            const text = note.value.replace(/\s+/g, ' ').trim();
            if (text === card.note) return;
            const old = card.note;
            card.note = text;
            draw();
            call(path('anotar'), { card: card.id, note: text }).catch(error => { card.note = old; draw(); fail(error); });
        };
        if (note) note.addEventListener('change', keep);
        box._closing = keep;
        box.addEventListener('click', event => {
            const go = event.target.closest('[data-go]'), hit = event.target.closest('[data-carry], [data-take]');
            if (go) {
                const at = st.cards.indexOf(card), where = go.dataset.go;
                moveTo(card.id, where === 'first' ? 0 : where === 'last' ? st.cards.length - 1 : at + Number(where));
            } else if (hit) {
                if (hit.hasAttribute('data-take')) once(hit, () => takeOut([card.id]));
                else carry([card.id], hit.dataset.carry === '1');
            }
        });
    }

    /* ---------- colar e exportar ---------- */
    function paste(text) {
        const box = open('Colar lista', '<form class="pt-form" id="ptPaste"><label class="field"><span class="label">Uma carta por linha</span><textarea class="textarea is-list" placeholder="1 Sol Ring&#10;Swords to Plowshares">' + esc(text || '') + '</textarea></label><div class="pt-result" role="status"></div></form>',
            '<button type="button" class="btn btn-ghost" data-shut>Fechar</button><button type="submit" form="ptPaste" class="btn btn-primary">Guardar na pasta</button>');
        const form = box.querySelector('form'), field = form.querySelector('textarea'), result = form.querySelector('.pt-result');
        const send = value => call(path('colar'), { text: value }).then(answer => {
            st.cards = answer.cards;
            draw();
            return answer;
        });
        form.addEventListener('submit', event => {
            event.preventDefault();
            once(box.querySelector('[type=submit]'), () => send(field.value).then(answer => {
                const done = (answer.added ? cards(answer.added) + (answer.added === 1 ? ' guardada' : ' guardadas') : 'Nenhuma carta nova') +
                    (answer.repeated.length ? '; ' + answer.repeated.length + ' já ' + (answer.repeated.length === 1 ? 'estava' : 'estavam') + ' na pasta' : '');
                if (!answer.missing.length) { shut(); say(done); return; }
                field.value = answer.missing.map(item => item.line).join('\n');
                result.innerHTML = '<p><b>' + esc(done) + '.</b> Não encontrei:</p><ul class="pt-miss">' + answer.missing.map(item => '<li><span>' + esc(item.line) + '</span>' +
                    item.near.map(name => '<button type="button" class="chip" data-near="' + esc(name) + '" data-line="' + esc(item.line) + '">' + esc(name) + '</button>').join('') + '</li>').join('') + '</ul>';
            }));
        });
        result.addEventListener('click', event => {
            const hit = event.target.closest('[data-near]');
            if (!hit) return;
            once(hit, () => send(hit.dataset.near).then(() => {
                field.value = field.value.split('\n').filter(line => line !== hit.dataset.line).join('\n');
                hit.closest('li').remove();
                if (!result.querySelector('li')) { shut(); say('Lista guardada'); }
            }));
        });
    }

    function share() {
        const text = st.cards.map(card => '1 ' + card.name).join('\n');
        const box = open('Exportar', '<div class="pt-form"><textarea class="textarea is-list" readonly aria-label="Lista de cartas">' + esc(text) + '</textarea></div>',
            '<a class="btn btn-ghost" href="/pastas/' + folder.id + '/exportar/?baixar=1">' + icon('download-simple') + ' Baixar</a><button type="button" class="btn btn-primary" data-copy>' + icon('copy') + ' Copiar</button>');
        box.querySelector('[data-copy]').addEventListener('click', () => {
            const field = box.querySelector('textarea');
            const old = () => { field.select(); if (document.execCommand('copy')) say('Lista copiada'); else say('Selecione o texto e copie', null, 'error'); };
            if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(() => say('Lista copiada'), old); else old();
        });
    }

    /* ---------- levar para um deck ---------- */
    function pickDeck(ids) {
        if (!boot.decks.length) {
            open('Adicionar a um deck', '<p>Você ainda não tem deck salvo.</p>', '<a class="btn btn-primary" href="' + esc($('ptBuilder').getAttribute('href')) + '">Abrir no construtor</a>');
            return;
        }
        const list = boot.decks.slice().sort((a, b) => (b.id === folder.deck) - (a.id === folder.deck));
        const box = open('Adicionar a qual deck?', '<div class="pt-choices">' + list.map(deck => '<button type="button" class="pt-choice" data-deck="' + esc(deck.id) + '">' + (deck.image ? '<img src="' + esc(deck.image) + '" alt="" loading="lazy">' : icon('stack')) +
            '<span>' + esc(deck.name) + '<small>' + esc(deck.commander) + (deck.id === folder.deck ? ', deck desta pasta' : '') + '</small></span></button>').join('') + '</div>');
        box.addEventListener('click', event => {
            const hit = event.target.closest('[data-deck]');
            if (hit) once(hit, () => checkDeck(boot.decks.find(deck => deck.id === hit.dataset.deck), ids));
        });
    }

    function checkDeck(deck, ids) {
        const url = folder.id + '/deck/' + deck.id + '/';
        return call(url, { action: 'conferir' }).then(plan => {
            const all = st.cards.filter(card => plan.items[card.id]), asked = card => !ids || ids.includes(card.id);
            let board = 'main';
            const blocked = card => board === 'main' ? !!plan.items[card.id].problem : plan.items[card.id].maybe;
            const reason = card => board === 'main' ? plan.items[card.id].note : plan.items[card.id].maybe ? 'Já está no talvez deste deck' : plan.items[card.id].note;
            // Entra marcada a que cabe e que o deck ainda nao tem; o resto a pessoa decide
            const start = () => new Set(all.filter(card => asked(card) && !blocked(card) && !plan.items[card.id].problem && !/^O deck já tem/.test(plan.items[card.id].note)).map(card => card.id));
            let chosen = start(), sure = false;
            const box = open('Adicionar a ' + deck.name, '<div class="pt-where" role="radiogroup" aria-label="Para onde vão"><label><input type="radio" name="ptBoard" value="main" checked> No deck</label><label><input type="radio" name="ptBoard" value="maybeboard"> No talvez, fora das 100</label></div><div class="pt-rows"></div>',
                '<div class="pt-sum"></div><button type="button" class="btn btn-ghost" data-shut>Cancelar</button><button type="button" class="btn btn-primary" data-add></button>', true);
            const rows = box.querySelector('.pt-rows'), sum = box.querySelector('.pt-sum'), add = box.querySelector('[data-add]');
            const row = card => {
                const off = blocked(card), why = reason(card);
                return '<label class="pt-row' + (off ? ' is-off' : '') + '"><input type="checkbox" value="' + card.id + '"' + (off ? ' disabled' : '') + (chosen.has(card.id) ? ' checked' : '') + '><span>' + esc(short(card.name)) + (why ? '<small>' + esc(why) + '</small>' : '') + '</span><span class="mana-row">' + UI.mana(card.cost) + '</span></label>';
            };
            const total = () => {
                const n = chosen.size, after = plan.count + n, over = board === 'main' && n > 0 && after > plan.size;
                sum.className = 'pt-sum' + (over ? ' is-over' : '');
                sum.innerHTML = board === 'main' ? 'O deck tem ' + plan.count + ' e fica com <b>' + after + (over ? ', ' + (after - plan.size) + ' além de ' + plan.size : ' de ' + plan.size) + '</b>.' +
                    (over ? '<label class="pt-over"><input type="checkbox" data-sure' + (sure ? ' checked' : '') + '> Adicionar mesmo assim</label>' : '') : 'As 100 do deck não mudam.';
                add.textContent = n ? 'Adicionar ' + cards(n) : 'Escolha as cartas';
                add.disabled = !n || (over && !sure);
            };
            const paint = () => {
                const free = all.filter(card => !blocked(card)), out = all.filter(blocked);
                rows.innerHTML = (free.length ? '<div class="pt-group">Podem entrar: ' + free.length + '<button type="button" class="btn btn-quiet btn-sm" data-flip>' + (free.every(card => chosen.has(card.id)) ? 'Nenhuma' : 'Todas') + '</button></div>' + free.map(row).join('') : '<p class="muted">Nenhuma carta desta pasta pode entrar aqui.</p>') +
                    (out.length ? '<div class="pt-group">Não entram: ' + out.length + '</div>' + out.map(row).join('') : '');
                total();
            };
            paint();
            box.addEventListener('change', event => {
                const field = event.target;
                if (field.name === 'ptBoard') { board = field.value; chosen = start(); sure = false; paint(); }
                else if (field.hasAttribute('data-sure')) { sure = field.checked; add.disabled = !sure; }
                else { if (field.checked) chosen.add(Number(field.value)); else chosen.delete(Number(field.value)); sure = false; total(); }
            });
            box.addEventListener('click', event => {
                if (event.target.closest('[data-flip]')) {
                    const free = all.filter(card => !blocked(card)), every = free.every(card => chosen.has(card.id));
                    chosen = every ? new Set() : new Set(free.map(card => card.id));
                    sure = false;
                    paint();
                }
            });
            add.addEventListener('click', () => {
                add.disabled = true;
                call(url, { action: 'adicionar', cards: [...chosen], board: board, count: plan.count, over: sure }).then(answer => {
                    shut();
                    stopPicking();
                    draw();
                    say(answer.message, [
                        { label: 'Ver o deck', run: () => { location.href = answer.url; } },
                        { label: 'Desfazer', run: () => call(url, { action: 'desfazer', cards: answer.cards, board: board }).then(result => say(result.message)).catch(fail) },
                    ]);
                }).catch(error => { total(); fail(error); });
            });
        });
    }

    /* ---------- cliques ---------- */
    const DO = {
        edit: () => folderForm(folder),
        paste: () => paste(''),
        export: share,
        deck: () => pickDeck(null),
        'deck-picked': () => pickDeck([...st.picked]),
        move: () => carry([...st.picked], true),
        copy: () => carry([...st.picked], false),
        take: button => once(button, () => takeOut([...st.picked])),
        all: () => { const list = shown(), every = list.every(card => st.picked.has(card.id)); list.forEach(card => every ? st.picked.delete(card.id) : st.picked.add(card.id)); draw(); },
        clear: () => { Object.assign(st, { text: '', colors: '', type: '', cost: '' }); $('ptText').value = $('ptType').value = $('ptCost').value = ''; document.querySelectorAll('#ptColors button').forEach(b => b.setAttribute('aria-pressed', 'false')); draw(); },
        delete: button => once(button, () => call(path('apagar')).then(answer => { location.href = answer.url; })),
    };
    document.addEventListener('click', event => {
        const hit = event.target.closest('[data-do]'), card = event.target.closest('.pt-card'), color = event.target.closest('[data-color]');
        if (hit && DO[hit.dataset.do]) DO[hit.dataset.do](hit);
        else if (card) {
            const id = Number(card.dataset.id);
            if (!st.picking) { look(id); return; }
            if (st.picked.has(id)) st.picked.delete(id); else st.picked.add(id);
            card.classList.toggle('is-picked', st.picked.has(id));
            card.setAttribute('aria-pressed', st.picked.has(id));
            drawBar(shown());
        } else if (color) {
            const c = color.dataset.color, on = !st.colors.includes(c);
            st.colors = on ? st.colors + c : st.colors.replace(c, '');
            color.setAttribute('aria-pressed', on);
            draw();
        }
    });
    $('ptSelect').addEventListener('click', () => { if (st.picking) stopPicking(); else st.picking = true; draw(); });
    $('ptText').addEventListener('input', event => { st.text = event.target.value.trim(); draw(); });
    [['ptType', 'type'], ['ptCost', 'cost'], ['ptOrder', 'order']].forEach(([id, key]) => $(id).addEventListener('change', event => { st[key] = event.target.value; draw(); }));

    draw();
})();
