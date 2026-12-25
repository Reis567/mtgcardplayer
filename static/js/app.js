/* Utilidades comuns a todas as paginas. */
(function () {
    'use strict';

    var ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;', '`': '&#96;' };

    function escapeHtml(value) {
        return String(value == null ? '' : value).replace(/[&<>"'`]/g, function (c) { return ESCAPES[c]; });
    }

    /* Icone solido do sprite: icon('sword') */
    function icon(name, extraClass) {
        return '<svg class="icon ' + (extraClass || '') + '" aria-hidden="true" focusable="false"><use href="' +
            window.ICON_SPRITE + '#i-' + name + '"></use></svg>';
    }

    /* Foto do jogador com o anel da cor dele; sem foto, as iniciais. */
    function initials(name) {
        var parts = String(name || '').trim().split(/\s+/).filter(Boolean);
        if (!parts.length) return '?';
        if (parts.length === 1) return parts[0].charAt(0).toUpperCase();
        return (parts[0].charAt(0) + parts[parts.length - 1].charAt(0)).toUpperCase();
    }

    function safeColor(color) {
        return /^#[0-9a-fA-F]{6}$/.test(color || '') ? color : '#c9a24b';
    }

    function avatar(player, size, extraClass) {
        player = player || {};
        var inner = player.photo_url
            ? '<img src="' + escapeHtml(player.photo_url) + '" alt="">'
            : '<span class="avatar-initials">' + escapeHtml(initials(player.nickname || player.name)) + '</span>';
        return '<span class="avatar avatar-' + (size || 'md') + ' ' + (extraClass || '') +
            '" style="--player: ' + safeColor(player.avatar_color || player.color) + '">' + inner + '</span>';
    }

    /* Custo de mana "{2}{W}{U}" como simbolos */
    function mana(cost, extraClass) {
        if (!cost) return '';
        return String(cost).replace(/\{([^}]+)\}/g, function (_, symbol) {
            var code = symbol.replace(/\//g, '').toUpperCase();
            if (!/^[A-Z0-9½∞]+$/.test(code)) return '';
            return '<img class="mana ' + (extraClass || '') + '" src="https://svgs.scryfall.io/card-symbols/' +
                encodeURIComponent(code) + '.svg" alt="{' + escapeHtml(symbol) + '}" loading="lazy">';
        });
    }

    /* Identidade de cor ("WUB") como simbolos */
    function pips(colorIdentity, extraClass) {
        var text = String(colorIdentity || '').toUpperCase();
        var letters = 'WUBRG'.split('').filter(function (c) { return text.indexOf(c) !== -1; });
        if (!letters.length) letters = ['C'];
        return mana(letters.map(function (c) { return '{' + c + '}'; }).join(''), extraClass);
    }

    /* Recorte so da ilustracao da carta (Scryfall) */
    function art(imageUrl) {
        if (!imageUrl) return '';
        return String(imageUrl).replace(/\/(small|normal|large|png|border_crop)\//, '/art_crop/').replace('.png', '.jpg');
    }

    var TOAST_ICONS = { info: 'info', ok: 'check-circle', error: 'warning-circle' };

    function toast(message, type, duration) {
        type = TOAST_ICONS[type] ? type : 'info';
        var host = document.querySelector('.toasts');
        if (!host) {
            host = document.createElement('div');
            host.className = 'toasts';
            host.setAttribute('role', 'status');
            document.body.appendChild(host);
        }
        var el = document.createElement('div');
        el.className = 'toast toast-' + type;
        el.innerHTML = icon(TOAST_ICONS[type]) + '<span>' + escapeHtml(message) + '</span>';
        host.appendChild(el);
        setTimeout(function () {
            el.classList.add('is-leaving');
            setTimeout(function () { el.remove(); }, 260);
        }, duration || 3200);
    }

    function csrfToken() {
        var field = document.querySelector('[name=csrfmiddlewaretoken]');
        if (field) return field.value;
        var match = document.cookie.match(/(?:^|;\s*)(?:mtg_)?csrftoken=([^;]+)/);
        return match ? decodeURIComponent(match[1]) : '';
    }

    /* PAGINAS: confirmacao na propria tela, no lugar do confirm() do navegador.
       UI.confirm({title, text, ok, cancel, danger, icon}) devolve uma promessa (true/false).
       `text` aceita varias linhas (uma por paragrafo). */
    function confirmDialog(options) {
        options = options || {};
        return new Promise(function (resolve) {
            var before = document.activeElement;
            var modal = document.createElement('div');
            modal.className = 'modal ui-confirm is-open' + (options.danger ? ' is-danger' : '');
            modal.setAttribute('role', 'dialog');
            modal.setAttribute('aria-modal', 'true');
            var paragraphs = String(options.text || '').split('\n').filter(function (line) { return line.trim(); });
            modal.innerHTML =
                '<div class="modal-box">' +
                '<div class="modal-head"><h3>' + icon(options.icon || (options.danger ? 'warning' : 'question')) +
                '<span>' + escapeHtml(options.title || 'Confirmar') + '</span></h3></div>' +
                (paragraphs.length ? '<div class="modal-body">' + paragraphs.map(function (line) {
                    return '<p>' + escapeHtml(line) + '</p>';
                }).join('') + '</div>' : '') +
                '<div class="modal-foot">' +
                '<button type="button" class="btn btn-ghost" data-answer="no">' + escapeHtml(options.cancel || 'Cancelar') + '</button>' +
                '<button type="button" class="btn ' + (options.danger ? 'btn-danger' : 'btn-primary') + '" data-answer="yes">' +
                escapeHtml(options.ok || 'Confirmar') + '</button>' +
                '</div></div>';

            function close(answer) {
                document.removeEventListener('keydown', onKey, true);
                modal.remove();
                if (before && before.focus) { try { before.focus(); } catch (error) { /* o elemento saiu da tela */ } }
                resolve(answer);
            }
            function onKey(event) {
                if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(false); }
                else if (event.key === 'Tab') {
                    // O foco fica dentro da janela
                    var buttons = modal.querySelectorAll('button');
                    var first = buttons[0], last = buttons[buttons.length - 1];
                    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
                    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
                }
            }
            modal.addEventListener('click', function (event) {
                var button = event.target.closest('[data-answer]');
                if (button) close(button.dataset.answer === 'yes');
                else if (event.target === modal) close(false);
            });
            document.addEventListener('keydown', onKey, true);
            document.body.appendChild(modal);
            // Acao que nao tem volta: o foco comeca em "Cancelar"
            modal.querySelector(options.danger ? '[data-answer="no"]' : '[data-answer="yes"]').focus();
        });
    }

    /* Formulario com data-confirm="texto" (e data-confirm-title, -ok, -danger, -icon): so e
       enviado depois da confirmacao na tela. */
    document.addEventListener('submit', function (event) {
        var form = event.target;
        if (!form || !form.hasAttribute || !form.hasAttribute('data-confirm')) return;
        if (form.dataset.confirmed === '1') { form.dataset.confirmed = ''; return; }
        event.preventDefault();
        event.stopPropagation();
        var submitter = event.submitter;
        confirmDialog({
            title: form.dataset.confirmTitle, text: form.dataset.confirm, ok: form.dataset.confirmOk,
            danger: form.hasAttribute('data-confirm-danger'), icon: form.dataset.confirmIcon,
        }).then(function (yes) {
            if (!yes) return;
            form.dataset.confirmed = '1';
            if (form.requestSubmit) form.requestSubmit(submitter && submitter.form === form ? submitter : undefined);
            else form.submit();
        });
    }, true);

    /* Menus <details>: fecha ao clicar fora, ao escolher um item ou com Esc */
    document.addEventListener('click', function (event) {
        document.querySelectorAll('details.menu[open]').forEach(function (menu) {
            if (!menu.contains(event.target) || event.target.closest('.menu-item')) menu.removeAttribute('open');
        });
    });
    document.addEventListener('keydown', function (event) {
        if (event.key !== 'Escape') return;
        document.querySelectorAll('details.menu[open]').forEach(function (menu) { menu.removeAttribute('open'); });
    });

    /* ---- PORTUGUES: "Voce quis dizer", para a busca que nao achou nada ---- */

    /* Titulo das sugestoes de uma lista: o servidor marca com `maybe` as cartas de nome parecido */
    function maybe(results) {
        return results && results[0] && results[0].maybe ? '<div class="maybe-head">Nada com esse nome. Você quis dizer:</div>' : '';
    }

    function plain(text) {
        return String(text || '').normalize('NFD').replace(/[\u0300-\u036f'\u2019]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
    }

    /* Letras trocadas, a mais, a menos ou duas vizinhas invertidas (cards/typo.py faz a mesma conta) */
    function distance(a, b) {
        var before, row = [];
        for (var k = 0; k <= b.length; k++) row.push(k);
        for (var i = 1; i <= a.length; i++) {
            var next = [i];
            for (var j = 1; j <= b.length; j++) {
                var cost = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
                if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) cost = Math.min(cost, before[j - 2] + 1);
                next.push(cost);
            }
            before = row; row = next;
        }
        return row[b.length];
    }

    /* Nomes parecidos com o termo entre os que ja estao na tela. names: [[nome, nome em portugues]] */
    function near(term, names, limit) {
        var words = plain(term).split(' ').filter(Boolean);
        if (!words.length || words.join('').length < 3) return [];
        var found = {};
        names.forEach(function (pair) {
            pair.forEach(function (name) {
                var has = plain(name).split(' ').filter(Boolean);
                if (!has.length) return;
                var total = 0.15 * Math.max(0, has.length - words.length);
                for (var i = 0; i < words.length && total < 9; i++) {
                    var word = words[i];
                    var most = word.length < 3 ? 0 : word.length < 7 ? 1 : 2;
                    var best = 9;
                    has.forEach(function (other) {
                        if (Math.abs(other.length - word.length) > most) return;
                        var cost = distance(word, other);
                        if (cost <= most) best = Math.min(best, cost + (cost && word[0] !== other[0] ? 0.3 : 0));
                    });
                    total += best;
                }
                if (total < 9 && !(found[pair[0]] <= total)) found[pair[0]] = total;
            });
        });
        return Object.keys(found).sort(function (a, b) { return found[a] - found[b]; }).slice(0, limit || 3);
    }

    /* "Voce quis dizer X?" embaixo de um filtro que ficou vazio; tocar no nome refaz o filtro */
    function tryNames(box, input, names) {
        var close = near(input.value, names, 2);
        if (!close.length) return;
        var line = document.createElement('p');
        line.className = 'did-you-mean';
        line.append('Você quis dizer ');
        close.forEach(function (name, i) {
            if (i) line.append(' ou ');
            var button = document.createElement('button');
            button.type = 'button';
            button.textContent = name;
            button.addEventListener('click', function () {
                input.value = name;
                input.dispatchEvent(new Event('input', { bubbles: true }));
            });
            line.append(button);
        });
        line.append('?');
        box.append(line);
    }

    window.UI = { escapeHtml: escapeHtml, icon: icon, avatar: avatar, initials: initials, mana: mana, pips: pips, art: art, toast: toast, csrfToken: csrfToken, confirm: confirmDialog,
                  maybe: maybe, near: near, tryNames: tryNames };
})();
