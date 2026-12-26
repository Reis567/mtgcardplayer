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
    /* Sem nada marcado, o teste usa a lista inteira, na ordem */
    function forTest() { var list = picked(); return list.length ? list : data.rows; }

    function draw() {
        var list = picked(), total = list.reduce(function (sum, row) { return sum + (row.price_value || 0); }, 0);
        if (bar) {
            bar.hidden = !list.length;
            $('ofBarText').textContent = plural(list.length, 'mudança marcada', 'mudanças marcadas') + (total ? ', perto de ' + money(total) : '');
        }
        all('input[name="ofFirst"]').forEach(function (radio) {
            var many = +radio.value;
            radio.checked = list.length === many && boxes.every(function (box, i) { return box.checked === (i < many); });
        });
        times();
    }
    boxes.forEach(function (box) { box.addEventListener('change', draw); });
    all('input[name="ofFirst"]').forEach(function (radio) {
        radio.addEventListener('change', function () { boxes.forEach(function (box, i) { box.checked = i < +radio.value; }); draw(); });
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

    /* ---- aplicar e copiar */
    if ($('ofApply')) $('ofApply').addEventListener('click', function (event) {
        var button = event.currentTarget, list = picked();
        UI.confirm({ title: 'Aplicar ' + plural(list.length, 'mudança', 'mudanças') + '?', ok: 'Aplicar', cancel: 'Voltar',
                     text: 'As cartas do deck mudam agora. A lista de antes fica guardada em Versões, e o Médico tem o botão de desfazer.' }).then(function (yes) {
            if (yes) run(button, data.apply, { swaps: list.map(function (row) { return { out: row.out.id, in: row.in.id, qty: 1 }; }), count: data.count }, function () { location.href = data.doctor + '#receita'; });
        });
    });
    if ($('ofCopy')) $('ofCopy').addEventListener('click', function (event) {
        run(event.currentTarget, data.copy, { changes: pairs(picked()) }, function (answer) { location.href = answer.url; });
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
            all('.of-row.is-shown').forEach(function (old) { old.classList.remove('is-shown'); });
            row.classList.add('is-shown');
            row.scrollIntoView({ block: 'center', behavior: 'smooth' });
            return;
        }
        button = event.target.closest('[data-card]');
        if (button && button.dataset.image) {
            zoom.querySelector('img').src = button.dataset.image;
            zoom.querySelector('img').alt = button.dataset.name;
            zoom.hidden = false;
            zoom.querySelector('button').focus();
        } else if (!zoom.hidden && event.target.closest('#ofZoom')) zoom.hidden = true;
    });
    var zoom = $('ofZoom');
    document.addEventListener('keydown', function (event) { if (event.key === 'Escape') zoom.hidden = true; });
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
