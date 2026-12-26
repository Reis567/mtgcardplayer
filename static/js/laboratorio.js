/* LABORATORIO: formularios dos testes, resultado chegando ao vivo e a dica dos graficos. A de Mao e ritmo tem arquivo proprio. */
(function () {
    'use strict';

    /* ---- formulario (views.NewView) */
    var form = document.getElementById('labForm');
    if (form) setup(JSON.parse(document.getElementById('labFormData').textContent));

    function setup(data) {
        var escape = window.UI.escapeHtml, icon = window.UI.icon, get = function (id) { return document.getElementById(id); };
        var boxes = Array.prototype.slice.call(form.querySelectorAll('input[name="foes"]'));
        var select = get('labDeck'), pickers = [], library = null, ask = 0;
        var deckId = function () { return select ? select.value : ''; };
        var value = function (name) { var on = form.querySelector('input[name="' + name + '"]:checked'); return on ? on.value : ''; };
        var usable = function () { return boxes.filter(function (box) { return data.slug === 'todos' || box.value !== deckId(); }); };
        var BOT = { none: 'o bot não joga', part: 'o bot joga em parte' };

        function getJson(url) { return fetch(url, { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(function (a) { if (!a.ok) throw new Error('falhou'); return a.json(); }); }

        /* Um seletor de cartas: do deck (lista com filtro) ou qualquer carta (busca do catalogo) */
        function picker(box, kind, name, max) {
            var self = { name: name, kind: kind, chosen: [], box: box };
            var chosen = document.createElement('div'), hold = document.createElement('div'), input = document.createElement('input'), list = document.createElement('div');
            var hidden = document.createElement('input');
            hidden.type = 'hidden'; hidden.name = name;
            chosen.className = 'lb-chosen'; list.className = 'lb-cards'; hold.className = kind === 'deck' ? '' : 'lb-found';
            input.className = 'input'; input.type = 'search'; input.autocomplete = 'off';
            input.placeholder = kind === 'deck' ? 'Filtrar as cartas do deck' : 'Buscar uma carta pelo nome';
            input.setAttribute('aria-label', input.placeholder);
            hold.append(input, list);
            box.append(hidden, chosen, hold);
            var timer = null, turn = 0;

            function draw() {
                hidden.value = self.chosen.map(function (card) { return card.id; }).join(',');
                chosen.innerHTML = self.chosen.map(function (card, i) {
                    var note = card.problem || (kind === 'any' && card.here && data.slug !== 'dupla' ? 'Já está no deck' : BOT[card.bot] || '');
                    return '<span class="lb-chip' + (card.problem || card.bot === 'none' ? ' is-bad' : '') + '">' + (card.image ? '<img src="' + escape(card.image) + '" alt="">' : '') +
                        '<span>' + escape(card.name) + (note ? '<small>' + escape(note) + '</small>' : '') + '</span><button type="button" data-off="' + i + '" aria-label="Tirar ' + escape(card.name) + '">' + icon('x') + '</button></span>';
                }).join('');
                if (kind === 'deck') rows();
                refresh();
            }
            function rows() {
                if (!library) { list.innerHTML = '<p>Carregando o deck...</p>'; return; }
                var wanted = input.value.trim().toLowerCase(), ids = self.chosen.map(function (card) { return card.id; });
                var shown = library.cards.filter(function (card) { return !wanted || card.name.toLowerCase().indexOf(wanted) !== -1 || card.type.toLowerCase().indexOf(wanted) !== -1; });
                list.innerHTML = shown.map(function (card) {
                    var on = ids.indexOf(card.id) !== -1;
                    return '<button type="button" data-id="' + card.id + '" aria-pressed="' + on + '"' + (on ? ' class="is-on"' : '') + '><span>' + escape(card.name) + (card.quantity > 1 ? ' (' + card.quantity + ')' : '') + '</span><small>' + escape(BOT[card.bot] || (card.bot === 'land' ? 'terreno' : 'custo ' + card.cmc)) + '</small></button>';
                }).join('') || '<p>Nenhuma carta com esse nome.</p>';
            }
            function full() {
                if (self.chosen.length < max) return false;
                window.UI.toast('No máximo ' + max + (max === 1 ? ' carta.' : ' cartas.'), 'error');
                return true;
            }
            self.add = function (cards) { cards.forEach(function (card) { if (self.chosen.length < max && !self.chosen.some(function (c) { return c.id === card.id; })) self.chosen.push(card); }); draw(); };
            self.check = function () {                  // cabe neste deck? o bot joga?
                if (kind !== 'any' || !self.chosen.length) return draw();
                getJson(data.cardApi + '?deck=' + deckId() + '&ids=' + self.chosen.map(function (c) { return c.id; }).join(',')).then(function (made) {
                    var by = {};
                    made.cards.forEach(function (card) { by[card.id] = card; });
                    self.chosen = self.chosen.map(function (card) { return by[card.id] || card; });
                    draw();
                }).catch(draw);
            };
            self.reset = function () { if (kind === 'deck') { self.chosen = []; draw(); } else self.check(); };
            self.max = max;
            self.draw = draw;
            chosen.addEventListener('click', function (event) {
                var button = event.target.closest('[data-off]');
                if (button) { self.chosen.splice(Number(button.dataset.off), 1); draw(); }
            });
            list.addEventListener('click', function (event) {
                var button = event.target.closest('button[data-id]');
                if (!button) return;
                var id = Number(button.dataset.id);
                if (kind === 'deck') {
                    var at = self.chosen.findIndex(function (card) { return card.id === id; });
                    if (at !== -1) self.chosen.splice(at, 1);
                    else if (!full()) self.chosen.push(library.cards.find(function (card) { return card.id === id; }));
                    var top = list.scrollTop;
                    draw();
                    list.scrollTop = top;
                    return;
                }
                list.innerHTML = '';
                input.value = '';
                if (full() || self.chosen.some(function (card) { return card.id === id; })) return;
                self.chosen.push({ id: id, name: button.dataset.name, image: button.dataset.image, bot: 'full' });
                self.check();
                input.focus();
            });
            input.addEventListener('input', function () {
                if (kind === 'deck') return rows();
                clearTimeout(timer);
                var mine = ++turn, text = input.value.trim();
                if (text.length < 2) { list.innerHTML = ''; return; }
                timer = setTimeout(function () {
                    getJson('/cards/api/autocomplete/?q=' + encodeURIComponent(text)).then(function (made) {
                        if (mine !== turn) return;
                        list.innerHTML = made.results.map(function (card) {
                            return '<button type="button" data-id="' + card.id + '" data-name="' + escape(card.name) + '" data-image="' + escape(card.image_small || '') + '"><span>' + escape(card.name) + '</span><small>' + escape((card.type_line || '').split(' // ')[0]) + '</small></button>';
                        }).join('') || '<p>Nenhuma carta com esse nome.</p>';
                    }).catch(function () { if (mine === turn) list.innerHTML = '<p>A busca falhou. Tente de novo.</p>'; });
                }, 220);
            });
            input.addEventListener('keydown', function (event) {
                if (event.key === 'Enter') { event.preventDefault(); var first = list.querySelector('button'); if (first && input.value.trim()) first.click(); }
                if (event.key === 'Escape' && kind === 'any') list.innerHTML = '';
            });
            if (kind === 'any') document.addEventListener('click', function (event) { if (!hold.contains(event.target)) list.innerHTML = ''; });
            pickers.push(self);
            return self;
        }

        /* Troca: ate 4 opcoes no lugar das mesmas cartas */
        var options = [];
        function addOption(without, cards) {
            if (options.length >= data.maxOptions) return;
            var box = document.createElement('div');
            box.className = 'lb-option';
            box.innerHTML = '<div class="lb-option-head"><span></span><button type="button" class="btn btn-ghost btn-sm">Tirar</button></div>';
            get('labOptionList').append(box);
            var option = { box: box, without: without, picker: null };
            if (without) box.insertAdjacentHTML('beforeend', '<input type="hidden" name="option" value=""><span class="muted">O deck joga com essas cartas a menos.</span>');
            else { option.picker = picker(box, 'any', 'option', data.maxIn); if (cards) { option.picker.add(cards); option.picker.check(); } }
            options.push(option);
            box.querySelector('.lb-option-head button').addEventListener('click', function () {
                options.splice(options.indexOf(option), 1);
                if (option.picker) pickers.splice(pickers.indexOf(option.picker), 1);
                box.remove();
                refresh();
            });
            refresh();
        }

        function loadDeck() {
            library = null;
            var mine = ++ask, needs = pickers.some(function (p) { return p.kind === 'deck'; }) || data.slug === 'quantidade';
            pickers.forEach(function (p) { p.reset(); });
            if (!needs || !deckId()) return Promise.resolve();
            return getJson(data.deckApi + '?deck=' + deckId()).then(function (made) {
                if (mine !== ask) return;
                library = made;
                pickers.forEach(function (p) { p.draw(); });
                refresh();
            }).catch(function () { if (mine === ask) problem('Não deu para carregar o deck. Recarregue a página.'); });
        }

        function problem(text) {
            var box = get('labProblem');
            box.hidden = !text;
            box.querySelector('span').textContent = text || '';
            if (text) box.scrollIntoView({ block: 'center', behavior: 'smooth' });
        }

        function total(size, count) {
            if (data.slug === 'todos') return size * count * (count - 1) / 2;
            if (data.slug === 'troca') return size * (1 + Math.max(1, options.length));
            if (data.slug === 'versao') return size * 2;
            if (data.slug === 'dupla') return size * 4;
            if (data.slug === 'quantidade') return size * (get('labSpread').value === '1' || get('labSpread').value === '2' ? 5 : 3);
            if (data.slug === 'combinacoes') return size + 2 * data.screens[size];
            return size;
        }
        function spell(minutes) {
            return minutes < 1 ? 'menos de 1 minuto' : minutes < 90 ? Math.round(minutes) + ' min' : String(Math.round(minutes / 30) / 2).replace('.', ',') + ' h';
        }
        function choose(n, k) { var out = 1; for (var i = 1; i <= k; i++) out = out * (n - k + i) / i; return Math.round(out); }

        function refresh() {
            boxes.forEach(function (box) { box.closest('.lb-foe').classList.toggle('is-self', data.slug !== 'todos' && box.value === deckId()); });
            var count = usable().filter(function (box) { return box.checked; }).length, mode = value('mode') || 'duel', size = Number(value('games'));
            get('labCount').textContent = '(' + count + ' de no máximo ' + data.max + ')';
            usable().forEach(function (box) { box.disabled = !box.checked && count >= data.max; });
            var level = form.querySelector('input[name="level"]:checked');
            get('labLevelNote').textContent = level ? level.dataset.note : '';
            var note = '', around = function (k) { return Math.round(k / Math.sqrt(size)); };
            if ((data.slug === 'confronto' || data.slug === 'prova') && count) {
                var each = Math.floor(size * Math.min(data.seats[mode] - 1, count) / count);
                note = 'Cerca de ' + each + ' contra cada adversário. No total, a margem é de uns ' + around(98) + ' pontos para mais ou para menos.';
            } else if (data.slug === 'todos') note = 'Cada dupla joga ' + size + ' partidas, metade começando.';
            else if (data.slug === 'combinacoes') note = 'Depois, até ' + data.screens[size] + ' partidas novas com cada lista para confirmar a melhor.';
            else note = 'As mesmas partidas com cada lista. Costuma enxergar diferenças a partir de uns ' + around(data.slug === 'dupla' ? 250 : 170) + ' pontos.';
            if (count < data.seats[mode] - 1) note = 'A mesa de ' + (mode === 'trio' ? 'três precisa de pelo menos dois' : 'quatro precisa de pelo menos três') + ' adversários.';
            get('labGamesNote').textContent = note;
            var games = total(size, count), key = mode + '-' + value('level'), pace = data.pace[key] || data.fallback[mode], minutes = games * pace / 60;
            get('labTime').textContent = games ? 'Até ' + games + ' partidas, ' + (minutes < 1 ? '' : 'cerca de ') + spell(minutes) + (data.pace[key] ? '' : ' (estimativa)') + '.' +
                ((data.slug === 'confronto' || data.slug === 'prova') || data.slug === 'todos' ? '' : ' Para antes se já der para concluir.') + (data.people ? ' Há mais gente na fila: pode demorar ' + (data.people > 1 ? 'algumas vezes mais' : 'o dobro') + '.' : '') : '';
            options.forEach(function (option, i) { option.box.querySelector('.lb-option-head span').textContent = option.without ? 'Jogar sem elas' : options.length > 1 ? 'Opção ' + (i + 1) : 'Entra'; });
            if (get('labAddOption')) {
                get('labAddOption').disabled = options.length >= data.maxOptions;
                get('labWithout').disabled = options.length >= data.maxOptions || options.some(function (option) { return option.without; });
            }
            var find = function (name) { return pickers.find(function (p) { return p.name === name; }); };
            if (get('labCombos')) {
                var leave = find('out') ? find('out').chosen.length : 0, enter = find('into') ? find('into').chosen.length : 0;
                get('labCombos').textContent = leave && enter ? choose(leave + enter, leave) + ' combinações possíveis: ficam as ' + leave + ' melhores entre as ' + (leave + enter) + '. O laboratório não joga todas; elimina as piores no caminho.' : 'Marque de 1 a ' + data.maxOut + ' que podem sair e de 1 a ' + data.maxIn + ' candidatas.';
            }
            if (get('labPairOut') && find('pair')) {
                var missing = find('pair').chosen.filter(function (card) { return !card.here; }).length;
                get('labPairOut').hidden = !missing;
            }
            if (get('labWhatNote') && library) {
                var now = library.counts[get('labWhat').value];
                get('labWhatNote').textContent = 'O deck tem ' + now + ' hoje, pela leitura do bot.';
            }
            var before = get('labBefore');
            if (before) Array.prototype.forEach.call(before.options, function (option) { if (option.dataset.deck) option.hidden = option.dataset.deck !== deckId(); if (option.dataset.boss) option.hidden = option.value === deckId(); });
        }

        form.querySelectorAll('[data-pick]').forEach(function (box) {
            picker(box, box.dataset.pick, box.dataset.name, box.dataset.name === 'out' ? data.maxOut : data.maxIn);
        });
        if (data.slug === 'troca') {
            addOption(false, data.into);
            get('labAddOption').addEventListener('click', function () { addOption(false); });
            get('labWithout').addEventListener('click', function () { addOption(true); });
        }
        form.addEventListener('change', function (event) { if (event.target === select) loadDeck(); refresh(); });
        get('labAll').addEventListener('click', function () { usable().forEach(function (box, index) { box.checked = index < data.max; }); refresh(); });
        var foeFind = get('labFoeFind');           // PROVA: 180 decks de loja pedem um filtro
        if (foeFind) foeFind.addEventListener('input', function () {
            var text = foeFind.value.trim().toLowerCase();
            boxes.forEach(function (box) { var row = box.closest('.lb-foe'); row.hidden = !!text && !box.checked && row.textContent.toLowerCase().indexOf(text) === -1; });
        });
        get('labNone').addEventListener('click', function () { boxes.forEach(function (box) { box.checked = false; }); refresh(); });
        var button = form.querySelector('button[type="submit"]');
        form.addEventListener('submit', function (event) {
            event.preventDefault();
            problem('');
            if (options.some(function (option) { return !option.without && !option.picker.chosen.length; })) {
                problem('Escolha o que entra no lugar, ou use "Comparar com jogar sem" e tire a opção vazia.');
                return;
            }
            button.disabled = true;
            var sent = new FormData(form);
            if (select) sent.delete('foes');
            if (select) usable().forEach(function (box) { if (box.checked) sent.append('foes', box.value); });
            if (get('labPairOut') && get('labPairOut').hidden) sent.set('out', '');
            fetch(form.action, { method: 'POST', body: sent, headers: { 'X-Requested-With': 'XMLHttpRequest' } })
                .then(function (answer) { return answer.json(); })
                .then(function (made) { if (made.url) { window.location.href = made.url; return; } button.disabled = false; problem(made.error || 'Não deu certo. Tente de novo.'); })
                .catch(function () { button.disabled = false; problem('Sem conexão. Tente de novo.'); });
        });
        window.addEventListener('pageshow', function () { button.disabled = false; });
        loadDeck().then(function () {
            pickers.forEach(function (p) {
                if (p.name === 'out' && data.out.length) p.add(data.out);
                if ((p.name === 'into' || p.name === 'pair') && data.into.length) { p.add(data.into); p.check(); }
            });
            refresh();
        });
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
                    window.location.reload();             // terminou: os botoes do dono mudam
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
    var zoom = document.getElementById('labZoom');
    if (zoom && zoom.showModal) {
        document.addEventListener('click', function (event) {
            var card = event.target.closest('[data-big]');
            if (card && card.dataset.big) {
                var image = zoom.querySelector('img');
                image.src = card.dataset.big;
                image.alt = card.dataset.name;
                zoom.showModal();
            } else if (zoom.open && event.target.closest('#labZoom')) zoom.close();
        });
    }
    document.addEventListener('focusout', hideTip);
    window.addEventListener('scroll', hideTip, true);
})();

/* OFICINA: aplicar ou copiar uma das listas do teste (_levar.html). O bloco chega ao vivo, entao o clique e do documento. */
(function () {
    'use strict';
    var busy = false;
    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-take] [data-how]');
        if (!button || busy) return;
        var row = button.closest('[data-take]'), how = button.dataset.how;
        var sure = how === 'copiar' ? Promise.resolve(true) : UI.confirm({ title: 'Aplicar no deck?', ok: 'Aplicar', cancel: 'Voltar',
            text: 'O deck passa a ser "' + row.dataset.name + '". A lista de antes fica guardada em Versões.' });
        sure.then(function (yes) {
            if (!yes) return;
            busy = button.disabled = true;
            fetch(row.dataset.take, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken() }, body: JSON.stringify({ how: how }) })
                .then(function (response) { return response.json().then(function (answer) { if (!response.ok) throw new Error(answer.error); return answer; }); })
                .then(function (answer) { location.href = answer.url; })
                .catch(function (error) { busy = button.disabled = false; UI.toast(error.message || 'Não deu certo. Tente de novo.', 'error'); });
        });
    });
})();
