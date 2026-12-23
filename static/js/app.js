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

    window.UI = { escapeHtml: escapeHtml, icon: icon, avatar: avatar, initials: initials, mana: mana, pips: pips, art: art, toast: toast, csrfToken: csrfToken };
})();
