/* MEDICO: trocas uma a uma (so o dono), desfazer, copia, imagem das cartas e dica da curva. */
(function () {
    'use strict';
    var source = document.getElementById('mdData');
    if (!source) return;
    var data = JSON.parse(source.textContent);
    var busy = false;
    var count = data.count;

    function post(url, body) {
        return fetch(url, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken() }, body: JSON.stringify(body || {})
        }).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (answer) {
                if (!response.ok) {
                    var error = new Error(answer.error || 'Não deu certo. Tente de novo.');
                    error.reload = answer.reload;
                    throw error;
                }
                return answer;
            });
        }, function () { throw new Error('Sem resposta do servidor. Recarregue para conferir o deck.'); });
    }

    /* Uma chamada por vez: dois cliques nao viram duas trocas */
    function run(button, url, body, then) {
        if (busy) return;
        busy = true;
        if (button) button.disabled = true;
        post(url, body).then(then).catch(function (error) {
            UI.toast(error.message, 'error');
            if (error.reload) setTimeout(function () { location.reload(); }, 1800);
        }).then(function () {
            busy = false;
            if (button) button.disabled = false;
        });
    }

    var panel = document.getElementById('mdDone');

    function describe(entry) {
        var words = entry.out ? 'Saiu ' + entry.out[1] : '';
        if (entry['in']) words += (words ? ', entrou ' : 'Entrou ') + entry['in'][1];
        return words + (entry.qty > 1 ? ' (x' + entry.qty + ')' : '');
    }

    function addDone(entry) {
        var item = document.createElement('li');
        item.dataset.done = entry.id;
        item.innerHTML = '<span>' + UI.escapeHtml(describe(entry)) + '</span><button type="button" class="btn btn-ghost btn-sm" data-undo="' +
            UI.escapeHtml(entry.id) + '">' + UI.icon('arrow-counter-clockwise') + ' Desfazer</button>';
        panel.querySelector('ul').prepend(item);
        panel.hidden = false;
    }

    function paint(row, entry) {
        var button = row.querySelector('.md-do');
        if (entry) {
            button.dataset.label = button.innerHTML;
            button.dataset.undo = entry.id;
            button.innerHTML = UI.icon('arrow-counter-clockwise') + ' Desfazer';
        } else {
            button.innerHTML = button.dataset.label;
            delete button.dataset.undo;
        }
        button.classList.toggle('btn-primary', !entry);
        button.classList.toggle('btn-ghost', !!entry);
        row.classList.toggle('is-done', !!entry);
    }

    function undo(button) {
        var id = button.dataset.undo;
        run(button, data.undo, { id: id }, function (answer) {
            count = answer.count;
            var line = panel.querySelector('[data-done="' + id + '"]');
            if (line) line.remove();
            panel.hidden = !panel.querySelector('li');
            var twin = document.querySelector('.md-do[data-undo="' + id + '"]');
            if (twin) paint(twin.closest('.md-swap'), null);
            UI.toast('Troca desfeita.', 'success');
            /* Troca de uma visita anterior da pagina: a receita na tela ja nao bate com o deck */
            if (!twin) setTimeout(function () { location.reload(); }, 900);
        });
    }

    function apply(button) {
        run(button, data.swap, {
            out: button.dataset.out || null, 'in': button.dataset['in'] || null, qty: Number(button.dataset.qty) || 1, count: count
        }, function (answer) {
            count = answer.count;
            addDone(answer.done);
            paint(button.closest('.md-swap'), answer.done);
            UI.toast('Feito. O deck já está salvo.', 'success', 2200);
        });
    }

    function copy() {
        UI.confirm({
            title: 'Testar numa cópia?', icon: 'copy', ok: 'Criar a cópia', cancel: 'Voltar',
            text: 'Crio um deck novo, igual a este, e abro o médico nele. O original fica como está.'
        }).then(function (yes) {
            if (yes) run(null, data.copy, {}, function (answer) { location.href = answer.url; });
        });
    }

    /* ---------- imagem da carta ---------- */
    var preview = document.getElementById('mdPreview'), zoom = document.getElementById('mdZoom'), back = null;

    function place(event) {
        var x = event.clientX + 22;
        if (x + 260 > window.innerWidth) x = event.clientX - 272;
        preview.style.left = x + 'px';
        preview.style.top = Math.max(10, Math.min(event.clientY - 110, window.innerHeight - 360)) + 'px';
    }

    function closeZoom() {
        zoom.hidden = true;
        if (back) back.focus();
    }

    if (window.matchMedia('(hover: hover)').matches) {
        document.addEventListener('mouseover', function (event) {
            var card = event.target.closest('[data-card]');
            if (!card || !card.dataset.image) { preview.classList.remove('is-visible'); return; }
            preview.querySelector('img').src = card.dataset.image;
            place(event);
            preview.classList.add('is-visible');
        });
        document.addEventListener('mousemove', function (event) { if (preview.classList.contains('is-visible')) place(event); });
    }

    document.addEventListener('click', function (event) {
        var target = event.target.closest('[data-undo], .md-do, #mdCopy, [data-copy], [data-card], #mdZoom');
        if (!target) return;
        if (target.dataset.undo) undo(target);
        else if (target.classList.contains('md-do')) apply(target);
        else if (target.id === 'mdCopy' || target.hasAttribute('data-copy')) copy();
        else if (target === zoom) closeZoom();
        else if (target.dataset.image) {
            preview.classList.remove('is-visible');
            zoom.querySelector('img').src = target.dataset.image;
            zoom.querySelector('img').alt = target.dataset.name || '';
            back = target;
            zoom.hidden = false;
            zoom.querySelector('button').focus();
        }
    });
    document.addEventListener('keydown', function (event) { if (event.key === 'Escape' && !zoom.hidden) closeZoom(); });

    /* ---------- dica da curva ---------- */
    var tip = document.getElementById('mdTip');
    document.querySelectorAll('[data-tip]').forEach(function (bar) {
        function show() {
            var box = bar.getBoundingClientRect();
            tip.textContent = bar.dataset.tip;
            tip.hidden = false;
            var left = box.left + box.width / 2 - tip.offsetWidth / 2;
            tip.style.left = Math.max(8, Math.min(left, window.innerWidth - tip.offsetWidth - 8)) + 'px';
            tip.style.top = Math.max(8, box.top - tip.offsetHeight - 26) + 'px';
        }
        function hide() { tip.hidden = true; }
        bar.addEventListener('mouseenter', show);
        bar.addEventListener('focus', show);
        bar.addEventListener('mouseleave', hide);
        bar.addEventListener('blur', hide);
    });
    window.addEventListener('scroll', function () { tip.hidden = true; }, { passive: true });

    var filters = document.getElementById('mdFilters');
    if (filters) filters.addEventListener('change', function () {
        filters.action = location.pathname + '#receita';
        filters.submit();
    });

    /* ---------- dados do comandante chegando ---------- */
    if (data.pending) {
        var tries = 0;
        (function ask() {
            if (++tries > 20) return;
            setTimeout(function () {
                fetch(data.ready, { credentials: 'same-origin' }).then(function (response) { return response.json(); }).then(function (answer) {
                    /* Nao recarrega por cima de quem ja esta trocando cartas */
                    if (!answer.ready) ask();
                    else if (!busy && !document.querySelector('.md-swap.is-done')) location.reload();
                }).catch(ask);
            }, 3000);
        })();
    }
})();
