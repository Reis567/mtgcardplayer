/* MEDICO: trocas uma a uma ou juntas (so o dono), desfazer, copia, imagem das cartas, dica da curva,
   e o ritmo do deck: as partidas simuladas de medico-sim.js, jogadas num Worker. */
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
        var button = row.querySelector('.md-do'), mark = row.querySelector('.md-mark');
        if (!button) return;
        if (mark) { mark.checked = false; mark.disabled = !!entry; }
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
        drawBar();
    }

    /* Tira a troca da lista das feitas; devolve a linha da receita que voltou a valer, se estiver na tela */
    function clear(id) {
        var line = panel.querySelector('[data-done="' + id + '"]');
        if (line) line.remove();
        panel.hidden = !panel.querySelector('li');
        var twin = document.querySelector('.md-do[data-undo="' + id + '"]');
        if (twin) paint(twin.closest('.md-swap'), null);
        return twin;
    }

    function undoAll(button) {
        var total = panel.querySelectorAll('li').length;
        UI.confirm({ title: 'Desfazer todas?', icon: 'arrow-counter-clockwise', ok: 'Desfazer ' + total, cancel: 'Voltar',
                     text: 'As ' + total + ' trocas desta lista voltam e o deck fica como estava antes delas.' }).then(function (yes) {
            if (!yes) return;
            run(button, data.undo, { all: true }, function (answer) {
                count = answer.count;
                var strange = answer.ids.map(clear).some(function (twin) { return !twin; });
                UI.toast('Tudo desfeito.', 'success');
                if (strange) setTimeout(function () { location.reload(); }, 900);
            });
        });
    }

    function undo(button) {
        var id = button.dataset.undo;
        run(button, data.undo, { id: id }, function (answer) {
            count = answer.count;
            var twin = clear(id);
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
        var target = event.target.closest('[data-undo], .md-do, #mdUndoAll, #mdSimulate, #mdApplyAll, #mdOpenAll, a[href^="#ex-"], #mdCopy, [data-copy], [data-card], #mdZoom');
        if (!target) return;
        if (target.dataset.undo) undo(target);
        else if (target.classList.contains('md-do')) apply(target);
        else if (target.id === 'mdUndoAll') undoAll(target);
        else if (target.id === 'mdSimulate') simulate(target);
        else if (target.id === 'mdApplyAll') applyAll(target);
        else if (target.id === 'mdOpenAll') openAll(target);
        else if (target.hash) { var exam = document.querySelector(target.hash); if (exam) exam.open = true; }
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

    var pastPick = document.getElementById('mdPastPick');
    if (pastPick) pastPick.addEventListener('change', function () { pastPick.form.submit(); });

    function openAll(button) {
        var open = button.getAttribute('aria-expanded') !== 'true';
        document.querySelectorAll('.md-exam').forEach(function (exam) { exam.open = open; });
        button.setAttribute('aria-expanded', String(open));
        button.querySelector('span').textContent = open ? 'Fechar todos' : 'Abrir todos';
    }
    /* Veio com o endereco de um exame: ele chega aberto */
    if (/^#ex-/.test(location.hash)) { var landed = document.querySelector(location.hash); if (landed) { landed.open = true; landed.scrollIntoView(); } }

    /* ---------- partidas simuladas ---------- */
    var GAMES = 3000, esc = UI.escapeHtml;
    var modelText = document.getElementById('mdModel');
    var model = modelText ? JSON.parse(modelText.textContent) : null;
    var worker = null, jobs = {}, serial = 0;

    function play(deck, options) {
        options = Object.assign({ games: GAMES }, options || {});
        return new Promise(function (resolve, reject) {
            function here() {
                /* Navegador sem Worker: joga aqui mesmo, com menos partidas para nao travar a tela */
                setTimeout(function () {
                    try { resolve(MedicoSim.run(deck, Object.assign({}, options, { games: 800 }))); } catch (error) { reject(error); }
                }, 30);
            }
            if (worker === false || !window.Worker) return here();
            try {
                if (!worker) {
                    worker = new Worker(data.worker);
                    worker.onmessage = function (event) {
                        var job = jobs[event.data.id];
                        delete jobs[event.data.id];
                        if (job) job.resolve(event.data.result);
                    };
                    worker.onerror = function () {
                        var waiting = jobs;
                        jobs = {};
                        worker = false;
                        Object.keys(waiting).forEach(function (id) { waiting[id].here(); });
                    };
                }
                var id = ++serial;
                jobs[id] = { resolve: resolve, here: here };
                worker.postMessage({ id: id, model: deck, options: options });
            } catch (error) { worker = false; here(); }
        });
    }

    function num(value, digits) { return value.toFixed(digits === undefined ? 1 : digits).replace('.', ','); }
    function percent(part, whole) {
        var value = whole ? 100 * part / whole : 0, shown = Math.round(value);
        return shown === 0 && value > 0 ? 'menos de 1%' : shown + '%';
    }
    function cardButton(id) {
        return '<button type="button" class="md-card" data-card data-image="' + esc(data.images[id] || '') + '" data-name="' + esc(data.names[id] || '') + '">' + esc(data.names[id] || '') + '</button>';
    }
    function tile(key, value, note) {
        var box = document.querySelector('[data-tile="' + key + '"]'), line = document.querySelector('[data-note="' + key + '"]');
        if (box) { box.textContent = value; line.textContent = note; }
    }

    var LATE = 0.8, STILL = 0.8;            // turnos: a partir daqui o ritmo pede atencao

    function drawPace(result) {
        var games = result.games, sum = MedicoSim.digest(result), leaders = model.commanders;
        var html = '', late = [];
        leaders.forEach(function (card, index) {
            var cost = card.g + card.s.length, row = result.leaders[index], mean = sum.leaders[index], peak = Math.max.apply(null, row) || 1, onTime = 0;
            for (var turn = 1; turn <= Math.min(cost, 10); turn++) onTime += row[turn];
            if (cost <= 9 && mean.mean - cost >= LATE) late.push(card.n);
            var bars = '';
            for (turn = 1; turn <= 10; turn++) bars += bar(row[turn], String(turn));
            bars += bar(row[0], 'não');
            function bar(count, label) {
                return '<div class="md-col" role="img" aria-label="' + (label === 'não' ? 'Não desceu em 10 turnos' : 'Turno ' + label) + ': ' + percent(count, games) + '"><div class="md-plot"><i style="height:' + (100 * count / peak).toFixed(1) + '%"></i><span style="bottom:' +
                    (100 * count / peak).toFixed(1) + '%">' + (count ? Math.max(1, Math.round(100 * count / games)) + '%' : '') + '</span></div><small>' + label + '</small></div>';
            }
            html += '<h4>Quando ' + esc(card.n) + ' desce</h4><p class="md-lead">Turno <b>' + num(mean.mean) + '</b> em média (± ' + num(mean.error, 2) + '), com custo ' + cost + '. No turno ' + Math.min(cost, 10) +
                ' ou antes em <b>' + percent(onTime, games) + '</b> das partidas.</p><div class="md-curve md-when">' + bars + '</div>';
        });
        var shown = result.turns.slice(0, 8);
        function line(name, value) {
            return '<tr><th scope="row">' + name + '</th>' + shown.map(function (row) { return '<td>' + value(row) + '</td>'; }).join('') + '</tr>';
        }
        html += '<h4>Turno a turno, em média</h4><div class="md-scroll"><table class="md-table md-pace-table"><thead><tr><th scope="col">Turno</th>' +
            shown.map(function (_row, index) { return '<th scope="col">' + (index + 1) + '</th>'; }).join('') + '</tr></thead><tbody>' +
            line('Terrenos na mesa', function (row) { return num(row.lands / games); }) +
            line('Mana disponível', function (row) { return num(row.mana / games); }) +
            line('Mana gasta', function (row) { return '<b>' + num(row.spent / games) + '</b>'; }) +
            line('Sem nada para fazer', function (row) { return Math.round(100 * row.silent / games) + '%'; });
        html += '</tbody></table></div><p class="md-small">Sem nada para fazer: não jogou nada nem tinha resposta pagável na mão. Mulligan em ' + percent(games - result.mulligans[0], games) + ' das partidas.</p>';

        var kinds = {};
        model.cards.forEach(function (row) { kinds[row[2]] = row[0]; });
        function worst(value, floor) {
            return Object.keys(result.seen).filter(function (id) { return kinds[id] && kinds[id].k !== 'l' && result.seen[id] >= games * 0.05; })
                .map(function (id) { return { id: id, share: value(id) / result.seen[id] }; })
                .filter(function (row) { return row.share >= floor; }).sort(function (a, b) { return b.share - a.share; }).slice(0, 6);
        }
        function list(title, note, rows) {
            if (!rows.length) return '';
            return '<div><h4>' + title + '</h4><p class="md-small">' + note + '</p><ul class="md-hard">' + rows.map(function (row) {
                return '<li>' + cardButton(row.id) + '<span class="md-meter"><i style="width:' + Math.round(100 * row.share) + '%"></i></span><b>' + Math.round(100 * row.share) + '%</b></li>';
            }).join('') + '</ul></div>';
        }
        var locked = worst(function (id) { return result.locked[id] || 0; }, 0.15);
        var stuck = worst(function (id) { return kinds[id].w ? 0 : result.seen[id] - (result.cast[id] || 0); }, 0.3);
        html += '<div class="md-cols">' + list('Presas pela cor', 'Partidas em que a carta veio, havia mana para ela, e faltou a cor por um turno ou mais.', locked) +
            list('Compradas e não jogadas', 'Partidas em que a carta veio até o turno 10 e continuou na mão.', stuck) + '</div>';
        document.getElementById('mdPace').innerHTML = html;

        var still = sum.idle.mean >= STILL, words = [];
        if (late.length) words.push(late.join(' e ') + ' atrasa');
        if (still) words.push('turnos parados demais');
        document.getElementById('mdPaceHead').textContent = leaders.map(function (card, index) { return card.n + ' no turno ' + num(sum.leaders[index].mean); }).join(', ') +
            '; ' + num(sum.idle.mean) + ' turno parado do 2 ao 7';
        var state = document.getElementById('mdPaceState');
        state.className = 'md-state is-' + (words.length ? 'atencao' : 'bom');
        state.innerHTML = UI.icon(words.length ? 'warning' : 'check-circle', 'icon-sm') + ' <span>' + (words.length ? 'Atenção' : 'Em dia') + '</span>';
        state.title = words.length ? words.join('; ') : '';
        html = document.createElement('p');
        html.className = 'md-small';
        html.textContent = 'Pede atenção quando o comandante desce em média ' + num(LATE) + ' turno ou mais depois do custo dele, ou quando há ' + num(STILL) + ' turno parado ou mais do 2 ao 7. O corte é sugestão nossa.';
        document.getElementById('mdPace').appendChild(html);

        var mana = 0;
        result.turns.slice(0, 7).forEach(function (row) { mana += row.mana / games; });
        if (leaders.length) tile('leader', num(sum.leader.mean), (leaders.length > 1 ? leaders[0].n + ', ' : '') + 'em média, custo ' + (leaders[0].g + leaders[0].s.length));
        tile('spent', num(sum.spent.mean), 'de ' + num(mana) + ' disponíveis, ' + Math.round(100 * sum.spent.mean / mana) + '%');
        tile('idle', num(sum.idle.mean), 'em média, de 6 turnos');
    }

    function drawKill(plain, killed) {
        var box = document.getElementById('mdKill');
        if (!box || !model.commanders.length) return;
        var card = model.commanders[0], cost = card.g + card.s.length, backs = [], never = 0;
        killed.each.forEach(function (row) {
            if (row.leader > 6) return;
            if (row.second > 10) never++; else backs.push(row.second - row.leader);
        });
        var total = backs.length + never;
        if (!total) { box.innerHTML = '<p class="md-small">Ele quase nunca desce até o turno 6, então não há o que medir aqui.</p>'; return; }
        var wait = backs.reduce(function (sum, value) { return sum + value; }, 0) / (backs.length || 1);
        box.innerHTML = '<p class="md-lead">Se tirarem ' + esc(card.n) + ' assim que ele desce, ele volta <b>' + num(wait) + ' turnos depois</b> em média, custando ' + (cost + 2) + '.</p><p class="md-small">' +
            'Medido em ' + total.toLocaleString('pt-BR') + ' partidas simuladas em que ele desceu até o turno 6' + (never ? '; em ' + percent(never, total) + ' delas ele não voltou até o turno 10' : '') + '.</p>';
    }

    var base = null;                        // a rodada da lista de agora: as comparacoes usam as mesmas partidas
    if (model) {
        base = play(model);
        base.then(function (result) {
            drawPace(result);
            return play(model, { kill: true }).then(function (killed) { drawKill(result, killed); });
        }).then(function () { if (data.past) return comparePast(); }).catch(function () {
            document.getElementById('mdPace').innerHTML = '<p class="md-small">Este navegador não conseguiu rodar a simulação. Os outros exames não dependem dela.</p>';
            document.getElementById('mdPaceHead').textContent = 'simulação indisponível neste navegador';
            document.getElementById('mdPaceState').hidden = true;
            ['leader', 'spent', 'idle'].forEach(function (key) { tile(key, '-', 'sem simulação neste navegador'); });
        });
    }

    /* Diferenca entre duas versoes, partida a partida: so vira "melhor" ou "pior" quando passa da margem de erro */
    function paceChanges(before, after) {
        var gap = MedicoSim.compare(before, after), old = MedicoSim.digest(before), now = MedicoSim.digest(after);
        return [['leader', 'Comandante desce no turno', -1], ['spent', 'Mana gasta até o turno 7', 1], ['idle', 'Turnos parados, do 2 ao 7', -1]].map(function (row) {
            var change = gap[row[0]], clear = Math.abs(change.mean) > change.error && Math.abs(change.mean) >= 0.03;
            return { name: row[1], way: !clear ? '' : change.mean * row[2] > 0 ? 'up' : 'down', before: num(old[row[0]].mean, 2), after: num(now[row[0]].mean, 2),
                     note: clear ? '± ' + num(change.error, 2) : Math.abs(change.mean) > change.error ? 'quase igual' : 'dentro da margem de erro (± ' + num(change.error, 2) + ')' };
        });
    }

    function changeHtml(row) {
        return '<p class="md-change is-' + row.way + '">' + UI.icon(row.way === 'up' ? 'trend-up' : row.way === 'down' ? 'trend-down' : 'arrow-right', 'icon-sm') + '<span>' + esc(row.name) + '</span><b>' +
            esc(row.before) + ' para ' + esc(row.after) + '</b><small>' + [row.way === 'up' ? 'melhora' : row.way === 'down' ? 'piora' : '', row.note || ''].filter(Boolean).join(', ') + '</small></p>';
    }

    function comparePast() {
        return post(data.preview, { consulta: data.past }).then(function (answer) {
            return play(answer.model).then(function (old) {
                return base.then(function (now) {
                    var rows = paceChanges(old, now);
                    document.getElementById('mdPastChanges').insertAdjacentHTML('beforeend', rows.map(changeHtml).join(''));
                });
            });
        }).catch(function () { /* a comparacao exata ja esta na tela */ });
    }

    /* ---------- marcar varias trocas ---------- */
    var strip = document.getElementById('mdBar'), result = document.getElementById('mdResult');

    function marked() { return Array.prototype.slice.call(document.querySelectorAll('.md-mark:checked')).map(function (mark) { return mark.closest('.md-swap'); }); }
    function wanted(rows) {
        return rows.map(function (row) { return { out: row.dataset.out || null, 'in': row.dataset['in'] || null, qty: Number(row.dataset.qty) || 1 }; });
    }

    function drawBar() {
        if (!strip) return;
        var rows = marked(), cost = 0;
        rows.forEach(function (row) { cost += (Number(row.dataset.price) || 0) * (Number(row.dataset.qty) || 1); });
        strip.hidden = !rows.length;
        document.getElementById('mdBarText').innerHTML = '<b>' + rows.length + '</b> marcada' + (rows.length === 1 ? '' : 's') + (cost ? ' <small>US$ ' + num(cost, 2) + '</small>' : '');
    }
    document.addEventListener('change', function (event) {
        if (!event.target.classList.contains('md-mark')) return;
        event.target.closest('.md-swap').classList.toggle('is-marked', event.target.checked);
        if (result) result.hidden = true;
        drawBar();
    });

    function simulate(button) {
        var rows = marked(), total = rows.length;
        run(button, data.preview, { swaps: wanted(rows) }, function (answer) {
            result.hidden = false;
            result.innerHTML = '<p class="md-small">Jogando as mesmas 3.000 partidas com a lista nova.</p>';
            return Promise.all([base, play(answer.model)]).then(function (both) {
                var changes = answer.changes, pace = paceChanges(both[0], both[1]);
                result.innerHTML = '<h3>' + UI.icon('flask') + ' As ' + total + ' juntas, antes de aplicar</h3>' +
                    '<p class="md-small">Nada foi gravado. O deck fica com ' + answer.count + ' cartas' + (answer.count === answer.size ? '' : ', e o certo são ' + answer.size) + '.</p>' +
                    '<div class="md-cols"><div><h4>Na lista, conta exata</h4>' + (changes.map(changeHtml).join('') || '<p class="md-small">Nenhum número muda o bastante para contar.</p>') +
                    '</div><div><h4>Em ' + both[1].games.toLocaleString('pt-BR') + ' partidas simuladas</h4>' + pace.map(changeHtml).join('') +
                    '<p class="md-small">As duas listas jogam com a mesma ordem de compra. A simulação não vê o que as cartas fazem na mesa, só o ritmo.</p></div></div>';
                result.scrollIntoView({ block: 'nearest' });
                result.focus({ preventScroll: true });
            });
        });
    }

    function applyAll(button) {
        var rows = marked();
        UI.confirm({ title: 'Aplicar ' + rows.length + (rows.length === 1 ? ' troca?' : ' trocas?'), icon: 'swap', ok: 'Aplicar', cancel: 'Voltar',
                     text: 'Entram todas de uma vez no deck. Dá para desfazer uma por uma ou todas.' }).then(function (yes) {
            if (!yes) return;
            run(button, data.swap, { swaps: wanted(rows), count: count }, function (answer) {
                count = answer.count;
                answer.all.forEach(function (entry, index) { addDone(entry); rows[index].classList.remove('is-marked'); paint(rows[index], entry); });
                if (result) result.hidden = true;
                UI.toast('Feito. O deck já está salvo.', 'success', 2200);
                panel.scrollIntoView({ block: 'center' });
            });
        });
    }
    drawBar();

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
