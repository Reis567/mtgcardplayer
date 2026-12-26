/* PRONTOS: escolha dos decks dos campeonatos mundiais e o convite do duelo. O servidor confere tudo de novo. */
(function () {
    'use strict';
    var esc = UI.escapeHtml, icon = UI.icon;
    var decks = JSON.parse(document.getElementById('chDecks').textContent), byId = {};
    decks.forEach(function (d) { byId[d.id] = d; });

    // ---------- Lista em imagens ----------
    var modal = document.getElementById('chList'), body = document.getElementById('chListBody'), lists = {}, open = '';
    function figure(c, images) {
        return '<figure>' + (images[c.name] ? '<img src="' + esc(images[c.name]) + '" alt="" loading="lazy">' : '') + '<b>' + c.qty + 'x</b><figcaption>' + esc(c.name) + '</figcaption></figure>';
    }
    function paintList(d) {
        var side = d.side.reduce(function (n, c) { return n + c.qty; }, 0);
        body.innerHTML = '<p class="ch-bot">' + icon('robot') + '<span>Um bot sabe jogar ' + d.bot_plays + ' das ' + d.main + ' cartas. Deck de combo ou de controle fica bem mais fraco na mão dele do que na sua.</span></p>' +
            d.groups.map(function (g) { return '<h4>' + esc(g.name) + ' (' + g.count + ')</h4><div class="ch-cards">' + g.cards.map(function (c) { return figure(c, d.images); }).join('') + '</div>'; }).join('') +
            (side ? '<h4>Reserva (' + side + '), para trocar entre as partidas</h4><div class="ch-cards">' + d.side.map(function (c) { return figure(c, d.images); }).join('') + '</div>' : '');
        body.scrollTop = 0;
    }
    function showList(id) {
        open = id;
        document.getElementById('chListTitle').textContent = byId[id] ? byId[id].title + ', ' + byId[id].pilot : 'Lista';
        modal.classList.add('is-open');
        if (lists[id]) { paintList(lists[id]); return; }
        body.innerHTML = '<p>Abrindo a lista</p>';
        fetch('/torneios/campeoes/lista/' + id + '/', { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(function (r) { return r.json(); }).then(function (d) {
            if (d.groups) lists[id] = d;
            if (open !== id) return;
            if (d.groups) paintList(d); else body.textContent = d.error;
        }).catch(function () { if (open === id) body.textContent = 'Não deu para abrir a lista. Tente de novo.'; });
    }
    function closeList() { open = ''; modal.classList.remove('is-open'); }
    modal.addEventListener('mousedown', function (e) { if (e.target === modal || e.target.closest('[data-close-list]')) closeList(); });
    modal.addEventListener('click', function (e) { if (e.target.closest('[data-close-list]')) closeList(); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && open) closeList(); });
    document.addEventListener('click', function (e) { var b = e.target.closest('[data-list]'); if (b) showList(b.dataset.list); });

    // ---------- Escolha ----------
    var form = document.getElementById('chForm');
    if (form) {
        var accept = form.dataset.mode === 'accept', state = { mine: accept ? form.dataset.suggested : '', other: '', slot: 'mine' };
        var years = [];
        decks.forEach(function (d) { if (years.indexOf(d.year) < 0) years.push(d.year); });
        document.getElementById('chGrid').innerHTML = years.map(function (y) {
            return '<h2 class="ch-year">Mundial de ' + y + '</h2><div class="rd-grid">' + decks.filter(function (d) { return d.year === y; }).map(function (d) {
                return '<article class="rd-card ch-card" data-deck="' + d.id + '"><button type="button" class="ch-pick" data-pick="' + d.id + '"><span class="rd-art">' +
                    (d.image ? '<img src="' + esc(UI.art(d.image)) + '" alt="" loading="lazy">' : '') + (d.winner ? '<span class="chip">' + icon('trophy') + ' Campeão</span>' : '') +
                    '<span class="ch-who chip chip-brass" hidden></span><span class="mana-row">' + UI.pips(d.colors) + '</span></span><span class="rd-body" style="display:block"><h3>' + esc(d.title) + '</h3><p>' + esc(d.note) +
                    '</p><span class="ch-meta"><span>' + esc(d.style) + '</span><span>' + esc(d.pilot) + '</span></span></span></button><div class="rd-acts"><button type="button" class="btn btn-ghost btn-sm" data-list="' + d.id + '">' + icon('cards') + ' Ver as cartas</button></div></article>';
            }).join('') + '</div>';
        }).join('');

        var friend = function () { return !accept && form.elements.against.value === 'friend'; };
        var slotHtml = function (which) {
            var d = byId[state[which]], mine = which === 'mine';
            var head = '<small>' + (mine ? 'Seu deck' : friend() ? 'Deck do amigo' : 'Deck do bot') + '</small>';
            if (d) return (d.image ? '<img src="' + esc(UI.art(d.image)) + '" alt="">' : '') + '<span>' + head + '<b>' + esc(d.title) + '</b><small>' + esc(d.style) + ', ' + d.year + '</small></span>';
            return '<span class="ch-none">' + icon(mine ? 'plus' : 'shuffle') + '</span><span>' + head + '<b>' + (mine ? 'Escolha abaixo' : friend() ? 'Ele escolhe' : 'Sorteado') + '</b><small>' +
                (mine ? 'Toque em um dos decks da lista' : friend() ? 'Ou toque em um deck para sugerir' : 'Entre os agressivos, que o bot joga melhor') + '</small></span>';
        };
        var paint = function () {
            document.getElementById('chMine').value = state.mine;
            [].forEach.call(form.querySelectorAll('.ch-slot'), function (slot) {
                slot.innerHTML = slotHtml(slot.dataset.slot);
                slot.classList.toggle('is-active', slot.dataset.slot === state.slot);
                slot.setAttribute('aria-pressed', slot.dataset.slot === state.slot);
            });
            [].forEach.call(form.querySelectorAll('.ch-card'), function (card) {
                var mine = card.dataset.deck === state.mine, other = card.dataset.deck === state.other, tag = card.querySelector('.ch-who');
                card.classList.toggle('is-mine', mine); card.classList.toggle('is-other', other);
                tag.hidden = !mine && !other;
                tag.textContent = mine && other ? 'Os dois' : mine ? 'Você' : friend() ? 'Amigo' : 'Bot';
            });
            var me = byId[state.mine], go = document.getElementById('chGo');
            go.disabled = !me;
            go.closest('.ch-bar').hidden = !me;
            if (accept) { document.getElementById('chSummary').innerHTML = me ? 'Você com ' + esc(me.title) : 'Escolha o seu deck'; return; }
            document.getElementById('chOther').value = state.other;
            document.getElementById('chLevel').hidden = friend();
            var rival = byId[state.other];
            document.getElementById('chSummary').innerHTML = me ? esc(me.title) + ' contra ' + (rival ? esc(rival.title) : friend() ? 'o deck que ele escolher' : 'um deck sorteado') : 'Escolha o seu deck';
            go.querySelector('span').textContent = friend() ? 'Criar convite' : 'Jogar';
            document.getElementById('chHelp').textContent = (friend() ? 'Você recebe um link para mandar. A partida começa quando ele aceitar. ' : 'A partida começa na hora. ') +
                (form.elements.best_of.value === '3' ? 'Entre uma partida e outra, cada um pode trocar cartas com a reserva de 15.' : 'Sem troca de cartas com a reserva.');
        };
        form.addEventListener('click', function (e) {
            var slot = e.target.closest('.ch-slot'), pick = e.target.closest('[data-pick]');
            if (slot) {
                if (slot.dataset.slot === state.slot && slot.dataset.slot === 'other') state.other = '';     // segundo toque volta ao sorteio
                state.slot = slot.dataset.slot; paint();
            } else if (pick) {
                state[accept ? 'mine' : state.slot] = pick.dataset.pick;
                if (!accept && state.slot === 'mine') state.slot = 'other';
                paint();
            }
        });
        form.addEventListener('change', paint);
        form.addEventListener('submit', function (e) {
            if (!state.mine) { e.preventDefault(); return; }
            document.getElementById('chGo').disabled = true;
        });
        window.addEventListener('pageshow', paint);
        paint();
    }

    // ---------- Convite: quem abriu entra na mesa sozinho quando alguem aceita ----------
    var invite = document.getElementById('chInvite');
    if (invite) {
        var copy = document.getElementById('chCopy');
        if (copy) copy.addEventListener('click', function () {
            var field = document.getElementById('chUrl');
            var done = function () { UI.toast('Link copiado.', 'success'); }, hand = function () { field.focus(); field.select(); if (document.execCommand('copy')) done(); };
            if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(field.value).then(done, hand); else hand();
        });
        setInterval(function () {
            fetch(invite.dataset.state, { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(function (r) { return r.json(); }).then(function (d) {
                if (d.url) location.href = d.url; else if (d.gone) location.href = '/torneios/campeoes/';
            }).catch(function () { });
        }, 3000);
    }
})();
