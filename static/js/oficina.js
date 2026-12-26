/* OFICINA: marcar mudancas, trancar cartas, mandar testar, aplicar ou copiar (medico/oficina_views.py). */
(function () {
    'use strict';
    var source = document.getElementById('ofData');
    if (!source) return;
    var data = JSON.parse(source.textContent), busy = false;
    var $ = function (id) { return document.getElementById(id); };
    var all = function (selector, root) { return Array.prototype.slice.call((root || document).querySelectorAll(selector)); };
    var rows = {};
    data.rows.forEach(function (row) { rows[row.number] = row; });

    function post(url, body) {
        return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken() }, body: JSON.stringify(body) })
            .then(function (response) {
                return response.json().catch(function () { return {}; }).then(function (answer) {
                    if (!response.ok) throw new Error(answer.error || 'Não deu certo. Tente de novo.');
                    return answer;
                });
            }, function () { throw new Error('Sem resposta do servidor. Confira a conexão.'); });
    }
    function run(button, url, body, then) {
        if (busy) return;
        busy = true;
        if (button) button.disabled = true;
        post(url, body).then(then).catch(function (error) {
            busy = false;
            if (button) button.disabled = false;
            UI.toast(error.message, 'error');
        });
    }

    /* ---- marcadas, na ordem da tela */
    var boxes = all('.of-pick input'), bar = $('ofBar');
    function numberOf(box) { return +box.closest('.of-row').dataset.number; }
    function picked() { return boxes.filter(function (box) { return box.checked; }).map(function (box) { return rows[numberOf(box)]; }); }
    function pairs(list) { return list.map(function (row) { return [row.out.id, row.in.id]; }); }
    function plural(count, one, many) { return count + ' ' + (count === 1 ? one : many); }
    function money(value) { return 'US$ ' + value.toFixed(2).replace('.', ','); }
    function betsIn(list) { return list.filter(function (row) { return row.level === 'aposta'; }).length; }
    /* Aposta marcada: diz antes de mexer que aquilo nao e melhoria */
    function betWarning(list) { var bets = betsIn(list); return bets ? plural(bets, 'delas é aposta', 'delas são apostas') + ': o app não espera que ajudem, e podem piorar o deck. ' : ''; }
    /* Sem nada marcado, o teste usa as que ajudam, na ordem. As apostas so entram quando nao ha outra coisa */
    var sure = data.rows.filter(function (row) { return row.level !== 'aposta'; });
    function forTest() { var list = picked(); return list.length ? list : sure.length ? sure : data.rows; }

    function draw() {
        var list = picked(), bets = betsIn(list), total = list.reduce(function (sum, row) { return sum + (row.price_value || 0); }, 0);
        if (bar) {
            $('ofBarText').textContent = list.length ? plural(list.length, 'troca marcada', 'trocas marcadas') + (bets ? ', ' + (bets === list.length ? (bets === 1 ? 'é aposta' : 'todas apostas') : plural(bets, 'é aposta', 'são apostas')) : '') + (total ? ', perto de ' + money(total) : '') : 'Nenhuma troca marcada';
            ['ofCopy', 'ofApply'].forEach(function (id) { if ($(id)) $(id).disabled = busy || !list.length; });
        }
        all('[data-first]').forEach(function (button) {
            var many = +button.dataset.first;
            button.classList.toggle('is-on', many > 0 && list.length === many && boxes.every(function (box, i) { return box.checked === (i < many); }));
        });
        times();
    }
    boxes.forEach(function (box) { box.addEventListener('change', draw); });
    all('[data-first]').forEach(function (button) {
        button.addEventListener('click', function () { boxes.forEach(function (box, i) { box.checked = i < +button.dataset.first; }); draw(); });
    });

    /* ---- abas: uma parte por vez. O endereco guarda qual (#testar), entao voltar e mandar o link funcionam */
    var tabs = all('#ofTabs a'), parts = all('[data-tab]');
    function tab(name, jump) {
        if (!parts.some(function (part) { return part.id === name; })) name = 'mudancas';
        parts.forEach(function (part) { part.hidden = part.id !== name; });
        tabs.forEach(function (link) {
            var on = link.hash === '#' + name;
            link.classList.toggle('is-on', on);
            if (on) link.setAttribute('aria-current', 'true'); else link.removeAttribute('aria-current');
        });
        if ($('ofGoTest')) $('ofGoTest').hidden = name === 'testar';
        /* a barra das abas gruda no topo: a posicao de verdade dela e o fim do que vem antes */
        var top = $('ofTabs').previousElementSibling.getBoundingClientRect().bottom + window.scrollY - 80;
        if (jump && window.scrollY > top) window.scrollTo(0, top);
    }
    function go(name) { history.pushState(null, '', '#' + name); tab(name, true); }
    if (parts.length) {
        document.addEventListener('click', function (event) {
            var link = event.target.closest('#ofTabs a, #ofGoTest');
            if (link) { event.preventDefault(); go(link.hash.slice(1)); }
        });
        window.addEventListener('popstate', function () { tab(location.hash.slice(1), true); });
        tab(location.hash.slice(1));
    }

    /* ---- comparar de perto */
    var zoom = $('ofZoom'), at = 0, back = null;
    function boxOf(number) { return document.querySelector('.of-row[data-number="' + number + '"] .of-pick input'); }
    function compare(number) {
        var row = rows[number];
        if (!row) return;
        at = number;
        $('ofZoomOut').src = row.out.image; $('ofZoomOut').alt = row.out.name;
        $('ofZoomIn').src = row.in.image; $('ofZoomIn').alt = row.in.name;
        $('ofZoomWhere').textContent = 'Troca ' + number + ' de ' + data.rows.length + ' (' + row.price + ')';
        $('ofZoomText').textContent = row.reason + (row.against ? ' ' + row.against : '');
        $('ofZoomPick').innerHTML = UI.icon(boxOf(number).checked ? 'x' : 'check') + '<span>' + (boxOf(number).checked ? 'Desmarcar' : 'Marcar esta troca') + '</span>';
        all('[data-step]', zoom).forEach(function (button) { button.disabled = !rows[number + +button.dataset.step]; });
        if (zoom.hidden) { back = document.activeElement; zoom.hidden = false; document.documentElement.style.overflow = 'hidden'; $('ofZoomPick').focus(); }
    }
    function shut() { if (zoom.hidden) return; zoom.hidden = true; document.documentElement.style.overflow = ''; if (back) back.focus({ preventScroll: true }); }
    zoom.addEventListener('click', function (event) {
        var step = event.target.closest('[data-step]');
        if (step) return compare(at + +step.dataset.step);
        if (event.target.closest('#ofZoomPick')) { boxOf(at).checked = !boxOf(at).checked; draw(); return compare(at); }
        if (event.target === zoom || event.target.closest('[data-close]')) shut();
    });
    document.addEventListener('keydown', function (event) {
        if (zoom.hidden) return;
        if (event.key === 'Escape') shut();
        else if (event.key === 'ArrowLeft') compare(at - 1);
        else if (event.key === 'ArrowRight') compare(at + 1);
        else if (event.key === 'Tab') {        // o foco nao sai do comparador
            var stops = all('button:not(:disabled)', zoom), first = stops[0], last = stops[stops.length - 1];
            if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
            else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
        }
    });

    /* ---- os testes e quanto tempo cada um leva */
    function sizesOf(card, most) {
        var found = [];
        all('[data-size]', card).forEach(function (input) {
            var size = Math.min(Math.max(parseInt(input.value, 10) || 0, 0), most);
            if (size && found.indexOf(size) < 0) found.push(size);
        });
        return found.sort(function (a, b) { return a - b; });
    }
    function spell(minutes) { return minutes < 1 ? 'menos de 1 minuto' : minutes < 90 ? Math.round(minutes) + ' min' : String(Math.round(minutes / 30) / 2).replace('.', ',') + ' h'; }
    function gamesOf(card) { var on = card.querySelector('.seg input:checked'); return on ? +on.value : 0; }
    function times() {
        var many = forTest().length;
        all('.of-test').forEach(function (card) {
            var what = card.dataset.test, games = gamesOf(card), mode = 'duel', text = '', sizes = sizesOf(card, many);
            if (what === 'mesao' || what === 'caminhos') mode = ['', 'duel', 'duel', 'trio', 'table'][what === 'caminhos' ? 4 : sizes.length + 1];
            if (what === 'mesao' || what === 'grupo') text = sizes.length ? 'Agora, ' + sizes.map(function (size) { return 'com ' + size; }).join(', ') + '. ' : 'Escolha quantas mudanças. ';
            if (what === 'grupo') games *= sizes.length + 1;
            if (what === 'direcoes') { mode = ['duel', 'duel', 'trio', 'table'][Math.min(all('input[name="grupo"]:checked').length, 3)]; games *= 4; }
            if (what === 'evoluir') { var use = Math.min(many, data.maxOut); text = plural(use, 'mudança em disputa. ', 'mudanças em disputa. '); games += 2 * use + 2 * data.screens[games]; }
            var seconds = data.pace[mode + '-bom'] || data.fallback[mode];
            card.querySelector('[data-time]').textContent = text + (what === 'mesao' || what === 'caminhos' ? games : 'Até ' + games) + ' partidas, cerca de ' + spell(games * seconds / 60) + '.';
        });
    }
    all('.of-test').forEach(function (card) {
        card.addEventListener('input', times);
        card.querySelector('[data-go]').addEventListener('click', function (event) {
            var list = forTest(), what = card.dataset.test, sizes = sizesOf(card, list.length);
            var foes = all('input[name="grupo"]:checked').map(function (box) { return box.value; });
            if ((what === 'mesao' || what === 'grupo') && !sizes.length) return UI.toast('Diga quantas mudanças cada versão leva.', 'error');
            run(event.currentTarget, data.test, { what: what, changes: pairs(list), sizes: sizes, foes: foes, games: gamesOf(card), level: 'bom' }, function (answer) { location.href = answer.url; });
        });
    });

    /* ---- rodadas: o original e as copias no mesmo teste */
    if ($('ofRounds')) (function () {
        var button = $('ofRounds'), versions = all('[data-version]');
        function chosen() { return versions.filter(function (box) { return box.checked; }).map(function (box) { return box.dataset.version; }); }
        function together() { return document.querySelector('[name="gRodadas"]:checked').value === 'mesa'; }
        function foesOf() { return all('input[name="grupo"]:checked').map(function (box) { return box.value; }).filter(function (key) { return chosen().indexOf(key) < 0; }); }
        function games() { return together() ? data.tables[0] : data.blocks[0]; }
        function show() {
            var many = chosen().length, right = many >= 2 && many <= 4, table = together(), seats = table ? many : Math.min(foesOf().length + 1, 4);
            var mode = ['', '', 'duel', 'trio', 'table'][seats] || 'duel', total = table ? games() : games() * many;
            button.disabled = !right;
            button.lastElementChild.textContent = right ? 'Testar as ' + many + ' juntas' : 'Testar juntas';
            $('ofRoundsTime').textContent = !right ? 'Marque de 2 a 4 versões.' : (table ? games() + ' partidas, uma contra a outra' : games() + ' mesas iguais para cada uma') + ', cerca de ' + spell(total * (data.pace[mode + '-bom'] || data.fallback[mode]) / 60) + '.';
        }
        versions.concat(all('[name="gRodadas"]')).forEach(function (input) { input.addEventListener('change', show); });
        button.addEventListener('click', function () {
            run(button, data.test, { what: 'rodadas', decks: chosen(), table: together(), foes: foesOf(), games: games(), level: 'bom' }, function (answer) { location.href = answer.url; });
        });
        show();
    })();

    /* ---- aplicar e copiar */
    if ($('ofApply')) $('ofApply').addEventListener('click', function (event) {
        var button = event.currentTarget, list = picked();
        UI.confirm({ title: 'Aplicar ' + plural(list.length, 'troca', 'trocas') + '?', ok: 'Aplicar', cancel: 'Voltar',
                     text: betWarning(list) + 'As cartas do deck mudam agora. A lista de antes fica guardada em Versões, e o Médico tem o botão de desfazer.' }).then(function (yes) {
            if (yes) run(button, data.apply, { swaps: list.map(function (row) { return { out: row.out.id, in: row.in.id, qty: 1 }; }), count: data.count }, function () { location.href = data.doctor + '#receita'; });
        });
    });
    if ($('ofCopy')) $('ofCopy').addEventListener('click', function (event) {
        var button = event.currentTarget, list = picked(), bets = betWarning(list);
        (bets ? UI.confirm({ title: 'Gerar cópia com ' + plural(list.length, 'troca', 'trocas') + '?', ok: 'Gerar assim', cancel: 'Voltar', text: bets + 'O deck original não muda.' }) : Promise.resolve(true)).then(function (yes) {
            if (yes) run(button, data.copy, { changes: pairs(list) }, function (answer) { location.href = answer.url; });
        });
    });

    /* ---- intocaveis: a lista de propostas muda, entao a pagina se refaz */
    function lock(button, key, on) { run(button, data.lock, { key: key, on: on }, function () { location.reload(); }); }
    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-lock]');
        if (button) return lock(button, button.dataset.lock, true);
        button = event.target.closest('[data-unlock]');
        if (button) return lock(button, button.dataset.unlock, false);
        button = event.target.closest('[data-show]');
        if (button) {
            var row = document.querySelector('.of-row[data-number="' + button.dataset.show + '"]');
            go('mudancas');
            all('.of-row.is-shown').forEach(function (old) { old.classList.remove('is-shown'); });
            row.classList.add('is-shown');
            row.scrollIntoView({ block: 'center', behavior: 'smooth' });
            return;
        }
        button = event.target.closest('[data-compare]');
        if (button) compare(+button.dataset.compare);
    });
    if ($('ofLockPick')) $('ofLockPick').addEventListener('change', function () { if (this.value) lock(null, this.value, true); });

    /* ---- filtros: escolher ja refaz */
    var filters = $('ofFilters');
    function count() { var box = $('ofGroupCount'); if (box) box.textContent = plural(all('input[name="grupo"]:checked').length, 'deck do grupo', 'decks do grupo'); }
    if (filters) {
        filters.addEventListener('change', function (event) {
            if (event.target.name === 'grupo') return count();
            slim();
            filters.submit();
        });
        filters.addEventListener('submit', slim);
    }
    /* So o que foi escolhido vai para o endereco. O grupo so importa quando afina contra ele */
    function slim() {
        all('select', filters).forEach(function (select) { if (!select.value || select.value === '0' || select.value === 'ajuda') select.disabled = true; });
        var meta = filters.querySelector('[name=meta]');
        if (meta && !meta.checked) all('[name=grupo]', filters).forEach(function (box) { box.disabled = true; });
    }

    if (data.pending) (function wait(tries) {
        setTimeout(function () {
            fetch(data.ready, { credentials: 'same-origin' }).then(function (a) { return a.json(); }).then(function (answer) {
                if (answer.ready) location.reload(); else if (tries < 40) wait(tries + 1);
            }).catch(function () { if (tries < 40) wait(tries + 1); });
        }, 2500);
    })(0);
    window.addEventListener('pageshow', function () { all('#ofFilters :disabled').forEach(function (field) { field.disabled = false; }); draw(); });
    count();
    draw();
})();
