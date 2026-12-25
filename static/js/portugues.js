/* PORTUGUES: o texto da carta em ingles ou em portugues, trocado com um toque.

   A lingua escolhida vale para todas as cartas e fica lembrada neste aparelho. Os dois
   textos ficam na tela e o CSS mostra um deles: trocar nao redesenha nada.

   CardText.slot(card, html)     o bloco de texto de uma carta da mesa (html = o texto em ingles)
   CardText.button()             o botao EN / PT
   CardText.panel(el, card, img) o painel ao lado da carta ampliada
   CardText.finds(card, termo)   o filtro da tela acha a carta pelo texto em portugues? */
(function () {
    'use strict';

    var KEY = 'nx-card-lang';
    var root = document.documentElement;
    var known = new Map();          // chave -> dados do servidor (null = o servidor nao conhece)
    var queue = new Set();
    var asking = new Map();         // chave -> promessa do pedido em andamento
    var timer = null;
    var after = [];
    var failed = new Map();         // chave -> quando o pedido falhou (nao insiste em seguida)

    function saved() { try { return localStorage.getItem(KEY) === 'pt'; } catch (e) { return false; } }

    function setLang(pt) {
        try { localStorage.setItem(KEY, pt ? 'pt' : 'en'); } catch (e) { /* sem armazenamento: vale so nesta pagina */ }
        paintLang(pt);
    }

    function paintLang(pt) {
        root.classList.toggle('ct-pt-on', pt);
        document.querySelectorAll('.ct-switch').forEach(function (button) { button.setAttribute('aria-pressed', String(pt)); });
    }

    root.classList.toggle('ct-pt-on', saved());

    /* O id da carta ou, onde a tela nao recebe o id, o da impressao, que esta no endereco da imagem */
    function keyOf(card) {
        if (!card || card.is_face_down || (card.is_token && !card.is_copy)) return '';
        if (card.card_id) return String(card.card_id);
        var match = /\/([0-9a-f]{8}-[0-9a-f-]{27})\.(?:jpg|png|webp)/i.exec(String(card.image_normal || card.image_small || ''));
        return match ? match[1].toLowerCase() : '';
    }

    function ask(keys) {
        var promise = fetch('/cards/api/texto/?ids=' + keys.join(','), { headers: { 'X-Requested-With': 'XMLHttpRequest' } })
            .then(function (response) { if (!response.ok) throw new Error(response.status); return response.json(); })
            .then(function (data) {
                keys.forEach(function (key) { known.set(key, (data.cards || {})[key] || null); });
            })
            .catch(function () { keys.forEach(function (key) { failed.set(key, Date.now()); }); })
            .then(function () {
                keys.forEach(function (key) { asking.delete(key); fill(key); });
                var waiting = after; after = [];
                waiting.forEach(function (call) { call(); });
            });
        keys.forEach(function (key) { asking.set(key, promise); });
    }

    function flush() {
        timer = null;
        var keys = Array.from(queue);
        queue.clear();
        for (var i = 0; i < keys.length; i += 50) ask(keys.slice(i, i + 50));
    }

    function resting(key) { return Date.now() - (failed.get(key) || 0) < 15000; }

    function want(key) {
        if (!key || resting(key) || known.has(key) || asking.has(key) || queue.has(key)) return;
        queue.add(key);
        if (!timer) timer = setTimeout(flush, 20);
    }

    function lines(text) {
        return String(text || '').split(/\n+/).filter(Boolean)
            .map(function (line) { return '<p>' + UI.mana(UI.escapeHtml(line)) + '</p>'; }).join('');
    }

    function face(data) {
        return '<p class="ct-name">' + UI.escapeHtml(data.name) + (data.type_line ? '<small>' + UI.escapeHtml(data.type_line) + '</small>' : '') + '</p>' + lines(data.text);
    }

    function ptHtml(key, back) {
        if (!known.has(key)) {
            return '<p class="ct-foot">' + (asking.has(key) || queue.has(key) ? 'Buscando o texto em português...' : 'Não consegui buscar o texto em português.') + '</p>';
        }
        var data = known.get(key);
        if (!data || !data.pt) return '<p class="ct-foot">Esta carta não saiu em português. O texto está em inglês.</p>';
        var pt = data.pt;
        if (!hasPt(key)) {
            return '<p class="ct-foot"><b>' + UI.escapeHtml(pt.name + (pt.back ? ' // ' + pt.back.name : '')) + '</b><br>' + UI.escapeHtml(data.note || '') + '</p>';
        }
        var html = back && pt.back ? face(pt.back) : face(pt);
        if (pt.back && !data.flips) html += face(pt.back);           // aventura, dividida: as duas partes estao na mesma face
        return html + '<p class="ct-foot' + (data.level === 'changed' ? ' is-warn' : '') + '">' + UI.escapeHtml(data.note || '') + '</p>';
    }

    function hasPt(key) {
        var data = known.get(key);
        return !!(data && data.pt && (data.pt.text || (data.pt.back && data.pt.back.text) || !data.en.text));
    }

    /* A segunda metade de uma aventura ou carta dividida, que o estado da mesa nao traz */
    function moreEnglish(key) {
        var data = known.get(key);
        return data && data.en.back && !data.flips ? face(data.en.back) : '';
    }

    function slot(card, html) {
        var key = keyOf(card);
        if (!key) return html;
        want(key);
        var back = !!card.is_transformed;
        return '<div class="ct' + (hasPt(key) ? ' ct-has' : '') + '" data-ct="' + UI.escapeHtml(key) + '"' + (back ? ' data-ct-back' : '') + '>' +
            '<div class="ct-en">' + html + '<div class="ct-more">' + moreEnglish(key) + '</div></div>' +
            '<div class="ct-pt" lang="pt-BR">' + ptHtml(key, back) + '</div></div>';
    }

    function fill(key) {
        document.querySelectorAll('.ct[data-ct]').forEach(function (el) {
            if (el.dataset.ct !== key) return;
            el.classList.toggle('ct-has', hasPt(key));
            el.querySelector('.ct-pt').innerHTML = ptHtml(key, el.hasAttribute('data-ct-back'));
            var more = el.querySelector('.ct-more');
            if (more) more.innerHTML = moreEnglish(key);
        });
    }

    function button() {
        return '<button type="button" class="ct-switch" aria-pressed="' + root.classList.contains('ct-pt-on') + '" ' +
            'aria-label="Ler o texto em português" title="Trocar entre inglês e português"><span>EN</span><span>PT</span></button>';
    }

    /* Painel de regras da carta ampliada. Ficha sem carta e carta virada para baixo ficam sem ele. */
    function panel(el, card, image) {
        if (!el) return;
        var from = Object.assign({}, card || {});
        if (!from.image_normal && image) from.image_normal = image;
        if (!keyOf(from) || !from.name) { el.hidden = true; el.innerHTML = ''; return; }
        el.innerHTML = '<div class="ct-head"><b>' + UI.escapeHtml(from.name) + '</b>' + button() + '</div>' +
            '<div class="ct-body">' + slot(from, (from.type_line ? '<p class="ct-name"><small>' + UI.escapeHtml(from.type_line) + '</small></p>' : '') +
                (lines(from.oracle_text) || '<p class="ct-foot">Sem texto.</p>')) + '</div>';
        el.hidden = false;
    }

    function fold(text) {
        return String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    }

    function finds(card, term) {
        var data = known.get(keyOf(card));
        if (!data || !data.pt) return false;
        if (data.find === undefined) {
            data.find = fold([data.pt, data.pt.back || {}].map(function (part) {
                return [part.name, part.type_line, part.text].join('\n');
            }).join('\n'));
        }
        return data.find.indexOf(fold(term)) !== -1;
    }

    /* Pede os textos dessas cartas e chama `done` quando chegarem (nada, se ja estao aqui) */
    function load(cards, done) {
        var missing = cards.map(keyOf).filter(function (key) { return key && !known.has(key) && !resting(key); });
        if (!missing.length) return;
        missing.forEach(want);
        if (done && after.indexOf(done) === -1) after.push(done);
    }

    /* "Voce quis dizer" no filtro de uma pilha da mesa que ficou vazio */
    function maybe(kind, cards, term) {
        var close = UI.near(term, cards.filter(function (card) { return card.name && !card.is_face_down; }).map(function (card) {
            var pt = (known.get(keyOf(card)) || {}).pt;
            return [card.name, pt ? pt.name + (pt.back ? ' // ' + pt.back.name : '') : ''];
        }), 2);
        return tries(close, '#' + kind + 'ViewerTools input[type=search]');
    }

    function tries(names, field) {
        if (!names.length) return '';
        return '<p class="did-you-mean">Você quis dizer ' + names.map(function (name) {
            return '<button type="button" data-ct-try="' + UI.escapeHtml(name) + '" data-ct-field="' + UI.escapeHtml(field) + '">' + UI.escapeHtml(name) + '</button>';
        }).join(' ou ') + '?</p>';
    }

    /* O mesmo na busca de ficha oficial: quem conhece os nomes das fichas e o servidor */
    function maybeToken(box, field, typed) {
        fetch('/cards/api/ficha/?perto=1&q=' + encodeURIComponent(typed))
            .then(function (response) { return response.ok ? response.json() : {}; })
            .then(function (data) { if (data.word && !box.children.length) box.innerHTML = tries([data.word], field); })
            .catch(function () { /* sem sugestao */ });
    }

    // Na captura: a mesa trata toques fora dos paineis e poderia segurar este
    document.addEventListener('click', function (event) {
        var again = event.target.closest && event.target.closest('[data-ct-try]');
        var field = again && document.querySelector(again.dataset.ctField);
        if (field) {
            event.preventDefault();
            event.stopPropagation();
            field.value = again.dataset.ctTry;
            field.dispatchEvent(new Event('input', { bubbles: true }));
            return;
        }
        var target = event.target.closest && event.target.closest('.ct-switch');
        if (!target) return;
        event.preventDefault();
        event.stopPropagation();
        setLang(!root.classList.contains('ct-pt-on'));
    }, true);

    document.addEventListener('DOMContentLoaded', function () { paintLang(saved()); });
    window.addEventListener('storage', function (event) { if (event.key === KEY) paintLang(saved()); });

    window.CardText = { slot: slot, button: button, panel: panel, finds: finds, load: load, keyOf: keyOf, maybe: maybe, maybeToken: maybeToken };
})();
