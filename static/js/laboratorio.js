/* LABORATORIO: formulario do teste, resultado chegando ao vivo e a dica dos graficos. */
(function () {
    'use strict';

    /* ---- formulario */
    var form = document.getElementById('labForm');
    if (form) {
        var max = Number(form.dataset.max);
        var boxes = Array.prototype.slice.call(form.querySelectorAll('input[name="foes"]'));
        var usable = function () { return boxes.filter(function (box) { return box.value !== form.deck.value; }); };
        var refresh = function () {
            boxes.forEach(function (box) { box.closest('.lb-foe').classList.toggle('is-self', box.value === form.deck.value); });
            var count = usable().filter(function (box) { return box.checked; }).length;
            document.getElementById('labCount').textContent = '(' + count + ' de no máximo ' + max + ')';
            usable().forEach(function (box) { box.disabled = !box.checked && count >= max; });
            var level = form.querySelector('input[name="level"]:checked');
            document.getElementById('labLevelNote').textContent = level ? level.dataset.note : '';
            var games = form.querySelector('input[name="games"]:checked');
            var table = form.querySelector('input[name="mode"]:checked').value === 'table';
            var each = games && count ? Math.floor(Number(games.value) * (table ? Math.min(3, count) : 1) / count) : 0;
            var note = '';
            if (table && count < 3) note = 'A mesa de quatro precisa de pelo menos três adversários.';
            else if (each) note = 'Cerca de ' + each + ' contra cada adversário.' + (each < 15 ? ' É pouco para concluir algo de cada um; o total diz mais.' : '');
            var pace = Number(table ? form.dataset.paceTable : form.dataset.paceDuel), minutes = games ? Number(games.value) * pace / 60 : 0;
            if (minutes) note += (note ? ' ' : '') + 'Costuma levar cerca de ' + (minutes < 90 ? Math.max(1, Math.round(minutes)) + ' min' : String(Math.round(minutes / 30) / 2).replace('.', ',') + ' h') + ', mais a fila.';
            document.getElementById('labGamesNote').textContent = note;
        };
        form.addEventListener('change', refresh);
        document.getElementById('labAll').addEventListener('click', function () {
            usable().forEach(function (box, index) { box.checked = index < max; });
            refresh();
        });
        document.getElementById('labNone').addEventListener('click', function () {
            boxes.forEach(function (box) { box.checked = false; });
            refresh();
        });
        form.addEventListener('submit', function () {
            var button = form.querySelector('button[type="submit"]');
            setTimeout(function () { button.disabled = true; }, 0);
        });
        window.addEventListener('pageshow', function () { form.querySelector('button[type="submit"]').disabled = false; refresh(); });
        refresh();
    }

    /* ---- resultado ao vivo */
    var live = document.getElementById('labLive');
    if (live && live.dataset.open === '1') {
        var wait = 4000, timer = null, busy = false;
        var swap = function (html) {
            var open = Array.prototype.map.call(live.querySelectorAll('details[open][data-keep]'), function (el) { return el.dataset.keep; });
            hideTip();
            live.innerHTML = html;
            live.querySelectorAll('details[data-keep]').forEach(function (el) { el.open = open.indexOf(el.dataset.keep) !== -1; });
        };
        var ask = function () {
            clearTimeout(timer);
            if (document.hidden || busy) return;
            busy = true;
            fetch(live.dataset.url + '?rev=' + encodeURIComponent(live.dataset.rev), { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
                .then(function (answer) {
                    if (answer.status === 404 || answer.status === 401) { window.location.reload(); return null; }
                    if (!answer.ok) throw new Error('falhou');
                    return answer.json();
                })
                .then(function (data) {
                    busy = false;
                    if (!data) return;
                    wait = 4000;
                    live.style.opacity = '';
                    if (data.html) { swap(data.html); live.dataset.rev = data.rev; }
                    if (data.open) { timer = setTimeout(ask, wait); return; }
                    document.querySelectorAll('[data-when="open"]').forEach(function (el) { el.hidden = true; });
                    if (data.rev.indexOf('done') === 0) document.querySelectorAll('[data-when="closed"]').forEach(function (el) { el.hidden = false; });
                    else window.location.reload();
                })
                .catch(function () {
                    busy = false;
                    live.style.opacity = '.6';           // sem conexao: segura o ultimo resultado e tenta de novo
                    wait = Math.min(wait * 2, 60000);
                    timer = setTimeout(ask, wait);
                });
        };
        document.addEventListener('visibilitychange', function () { if (!document.hidden) ask(); });
        timer = setTimeout(ask, wait);
    }

    /* ---- dica dos graficos: passar o mouse, tocar ou chegar com o teclado */
    var tip = null;
    function hideTip() { if (tip) { tip.remove(); tip = null; } }
    function showTip(target) {
        hideTip();
        tip = document.createElement('div');
        tip.className = 'lb-tip';
        tip.setAttribute('role', 'tooltip');
        tip.textContent = target.dataset.tip;
        document.body.appendChild(tip);
        var at = target.getBoundingClientRect(), box = tip.getBoundingClientRect();
        var left = Math.max(8, Math.min(window.innerWidth - box.width - 8, at.left + at.width / 2 - box.width / 2));
        var top = at.top - box.height - 8;
        tip.style.left = left + 'px';
        tip.style.top = (top < 8 ? at.bottom + 8 : top) + 'px';
    }
    ['pointerover', 'focusin'].forEach(function (name) {
        document.addEventListener(name, function (event) {
            var target = event.target.closest && event.target.closest('[data-tip]');
            if (target) showTip(target); else hideTip();
        });
    });
    document.addEventListener('focusout', hideTip);
    window.addEventListener('scroll', hideTip, true);
})();
