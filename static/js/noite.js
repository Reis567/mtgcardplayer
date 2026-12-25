/* NOITE: copiar textos, formulario e atualizacao sozinha do cartao do inicio e da pagina da noite. */
(function () {
    'use strict';
    var EVERY = 45000;

    // ---------- Copiar (com saida para o navegador que nao deixa) ----------
    function showText(text) {
        var modal = document.createElement('div');
        modal.className = 'modal is-open';
        modal.innerHTML = '<div class="modal-box"><div class="modal-head"><h3>Copie o texto</h3></div><div class="modal-body">' +
            '<textarea class="textarea night-copy" readonly></textarea></div><div class="modal-foot">' +
            '<button type="button" class="btn btn-ghost">Fechar</button></div></div>';
        document.body.appendChild(modal);
        var area = modal.querySelector('textarea');
        area.value = text;
        area.focus();
        area.select();
        modal.addEventListener('click', function (event) {
            if (event.target === modal || event.target.closest('.btn')) modal.remove();
        });
    }

    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-copy]');
        if (!button) return;
        var text = document.querySelector(button.dataset.copy).value;
        if (!navigator.clipboard) { showText(text); return; }
        navigator.clipboard.writeText(text).then(function () { UI.toast(button.dataset.copied, 'ok'); }, function () { showText(text); });
    });

    // ---------- Formularios ----------
    document.addEventListener('change', function (event) {
        if (event.target.matches('[data-autosubmit]')) event.target.form.submit();
    });
    var form = document.getElementById('nightForm');
    if (form) {
        var adjust = function () {
            var draft = form.kind.value === 'draft';
            var most = draft ? 8 : 6;
            Array.prototype.forEach.call(form.seats.options, function (option) { option.hidden = option.disabled = +option.value > most; });
            if (+form.seats.value > most || !form.seats.value) form.seats.value = String(most);
            var box = document.getElementById('nightDraft');
            if (!box) return;
            box.hidden = !draft;
            document.getElementById('draftSetField').hidden = form.draft_kind.value !== 'set';
        };
        form.addEventListener('change', adjust);
        adjust();
    }

    // ---------- Atualizar sozinho: alguem respondeu, mudou o horario ou chegou a hora ----------
    var live = document.querySelector('[data-noite-live]');
    if (!live) return;
    var busy = false, last = Date.now();

    // O token de cada formulario muda a cada pedido: fora ele, o que esta na tela mudou?
    function plain(html) { return html.replace(/name="csrfmiddlewaretoken" value="[^"]*"/g, '').replace(/data-opens-in="\d+"/g, '').replace(/\s+/g, ' ').trim(); }
    var shown = plain(live.innerHTML);

    function refresh() {
        var typing = live.contains(document.activeElement) && document.activeElement.matches('select, input, button');
        if (busy || typing || document.hidden || document.querySelector('.modal.is-open')) return;
        busy = true;
        last = Date.now();
        fetch(live.dataset.noiteLive, { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(function (response) {
            if (!response.ok || response.redirected) throw new Error('sem resposta');
            return response.text();
        }).then(function (html) {
            var part = live.dataset.noitePart;
            if (part) {
                var found = new DOMParser().parseFromString(html, 'text/html').getElementById(part);
                if (!found) return;
                html = found.innerHTML;
            }
            var box = document.createElement('div');
            box.innerHTML = html;
            if (plain(box.innerHTML) === shown) return;
            shown = plain(box.innerHTML);
            live.innerHTML = box.innerHTML;
            alarm();
        }).catch(function () { /* sem rede agora: tenta de novo no proximo minuto */ }).then(function () { busy = false; });
    }

    var timer = null;
    function alarm() {
        var holder = live.matches('[data-opens-in]') ? live : live.querySelector('[data-opens-in]');
        var seconds = holder ? +holder.dataset.opensIn : 0;
        clearTimeout(timer);
        if (seconds > 0 && seconds < 86400) timer = setTimeout(refresh, seconds * 1000 + 1500);
    }
    alarm();
    setInterval(refresh, EVERY);
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden && Date.now() - last > 5000) refresh();
    });
}());
