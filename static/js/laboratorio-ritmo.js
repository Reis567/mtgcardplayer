/* LABORATORIO: Mao e ritmo. O deck joga sozinho, milhares de vezes, sem oponente.
   O mesmo arquivo e o motor (roda num Worker e no node, para os testes) e a tela.

   Regras da conta: mulligan do Commander (o primeiro e gratis; guarda mao de 7 com 2 a 5 terrenos), um terreno
   por turno, mana gasta do jeito que mais gasta entre jogar primeiro a aceleracao, o comandante ou a mais cara.
   Compra extra, terreno extra e desconto NAO contam: por isso o resultado e um piso, igual para as duas pontas. */
(function (root) {
    'use strict';
    var TURNS = 10, KEEP = [2, 5];

    /* ---- sorteio com semente (mulberry32): o mesmo pedido da sempre o mesmo numero */
    function rng(seed) {
        var a = seed >>> 0;
        return function () {
            a = (a + 0x6D2B79F5) >>> 0;
            var t = a;
            t = Math.imul(t ^ (t >>> 15), t | 1);
            t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
            return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
        };
    }

    function spread(deck) {
        var list = [];
        deck.cards.forEach(function (card, id) { for (var n = 0; n < card.q; n++) list.push(Object.assign({ id: id }, card)); });
        return list;
    }

    /* Da para pagar? Teorema de Hall: para cada conjunto de cores, os simbolos que so aceitam essas cores nao
       podem passar das fontes que geram alguma delas. Exato para fontes de uma mana (as de mais contam o total). */
    function payable(card, sources, total) {
        if (card.c > total) return false;
        if (!card.p.length) return true;
        for (var set = 1; set < 32; set++) {
            var need = 0, have = 0, i;
            for (i = 0; i < card.p.length; i++) if ((card.p[i] & ~set) === 0) need++;
            if (!need) continue;
            for (i = 0; i < sources.length; i++) if (sources[i].m & set) have += sources[i].a;
            if (have < need) return false;
        }
        return true;
    }

    /* Tira das fontes as que pagam a carta: primeiro as cores mais raras de cobrir, com a fonte menos flexivel. */
    function bits(mask) { var n = 0; while (mask) { n += mask & 1; mask >>= 1; } return n; }
    function pay(card, sources) {
        var left = sources.map(function (s) { return { m: s.m, a: s.a }; });
        var pips = card.p.slice().sort(function (x, y) { return bits(x) - bits(y); });
        function use(pip, rest) {
            if (!rest.length && pip === null) return true;
            var options = left.filter(function (s) { return s.a > 0 && (s.m & pip); }).sort(function (x, y) { return bits(x.m) - bits(y.m); });
            for (var i = 0; i < options.length; i++) {
                options[i].a--;
                if (!rest.length || use(rest[0], rest.slice(1))) return true;
                options[i].a++;
            }
            return false;
        }
        if (pips.length && !use(pips[0], pips.slice(1))) return null;
        var generic = card.c - pips.length;
        left.sort(function (x, y) { return bits(x.m) - bits(y.m) || y.a - x.a; });
        for (var i = 0; i < left.length && generic > 0; i++) {
            var take = Math.min(left[i].a, generic);
            left[i].a -= take;
            generic -= take;
        }
        return generic > 0 ? null : left.filter(function (s) { return s.a > 0; });
    }

    function total(sources) { var sum = 0; for (var i = 0; i < sources.length; i++) sum += sources[i].a; return sum; }

    function deal(list, random) {
        var order = list.slice(), size = order.length, i, j, swap;
        for (i = size - 1; i > 0; i--) { j = Math.floor(random() * (i + 1)); swap = order[i]; order[i] = order[j]; order[j] = swap; }
        return order;
    }

    function landsIn(cards, upto) { var n = 0; for (var i = 0; i < upto; i++) if (cards[i].k === 'land') n++; return n; }

    /* Uma partida sozinho. Devolve o que aconteceu em cada turno. */
    function play(list, commanders, random, turns) {
        var order = deal(list, random), first = landsIn(order, 7), mulls = 0, size = 7, i;
        while (mulls < 3) {
            var n = landsIn(order, 7);
            if (n >= KEEP[0] && n <= KEEP[1]) break;
            order = deal(list, random);
            mulls++;
        }
        size = 7 - Math.max(0, mulls - 1);
        var hand = order.slice(0, 7), library = order.slice(7);
        while (hand.length > size) {             // devolve: terreno se sobra, senao a mais cara
            var many = hand.filter(function (c) { return c.k === 'land'; }).length;
            hand.sort(function (x, y) { return many > 3 ? (y.k === 'land') - (x.k === 'land') : y.c - x.c; });
            library.push(hand.shift());
        }
        var kept = hand.filter(function (c) { return c.k === 'land'; }).length;
        var field = [], waiting = commanders.slice(), out = { first: first, mulls: mulls, kept: kept, turns: [], command: 0, waits: [] };
        hand = hand.map(function (card) { return { card: card, since: 1, stuck: 0, color: 0 }; });
        for (var turn = 1; turn <= turns; turn++) {
            if (library.length) hand.push({ card: library.shift(), since: turn, stuck: 0, color: 0 });
            var covered = 0;
            for (i = 0; i < field.length; i++) covered |= field[i].m;
            // Terreno da vez: o que traz cor nova; o que entra virado, so quando nao faz falta
            var choice = -1, best = -1;
            for (i = 0; i < hand.length; i++) {
                if (hand[i].card.k !== 'land') continue;
                var land = hand[i].card, value = 10 * bits(land.m & ~covered) + bits(land.m) + 2 * land.a + (turn < 3 ? 3 * land.t : -4 * land.t) + 1;
                if (value > best) { best = value; choice = i; }
            }
            var made = false, now = field.map(function (s) { return { m: s.m, a: s.a }; });
            if (choice >= 0) {
                var put = hand.splice(choice, 1)[0].card;
                field.push({ m: put.m, a: put.a, land: 1 });
                if (!put.t) now.push({ m: put.m, a: put.a });
                made = true;
            }
            var lands = 0;
            var ready = total(now), spent = 0, useful = 0, plays = 0, going = true;
            while (going) {
                going = false;
                var able = [], power = total(now);
                hand.forEach(function (item, place) { if (item.card.k !== 'land' && payable(item.card, now, power)) able.push({ place: place, card: item.card }); });
                waiting.forEach(function (card, place) { if (payable(card, now, power)) able.push({ place: place, card: card, boss: 1 }); });
                able.sort(function (x, y) {
                    var speed = function (e) { return e.card.k !== 'spell' && e.card.c <= 4 && turn < 6 ? 2 : e.boss ? 1 : 0; };
                    return speed(y) - speed(x) || y.card.c - x.card.c;
                });
                for (i = 0; i < able.length; i++) {
                    var left = pay(able[i].card, now);
                    if (!left) continue;
                    var card = able[i].card;
                    now = left;
                    spent += card.c;
                    if (card.k === 'spell') useful += card.c;       // aceleracao e meio, nao fim
                    plays++;
                    if (able[i].boss) { waiting.splice(able[i].place, 1); if (!out.command) out.command = turn; } else hand.splice(able[i].place, 1);
                    if (card.k === 'source') { field.push({ m: card.m, a: card.a }); if (!card.t) { now.push({ m: card.m, a: card.a }); ready += card.a; } }
                    if (card.k === 'fetch') {
                        for (var f = 0; f < card.f + (card.h || 0); f++) {
                            var at = library.findIndex(function (c) { return c.k === 'land'; });
                            if (at < 0) break;
                            var got = library.splice(at, 1)[0];
                            if (f < card.f) { field.push({ m: card.m, a: 1, land: 1 }); if (!card.t) { now.push({ m: card.m, a: 1 }); ready++; } }
                            else hand.push({ card: got, since: turn, stuck: 0, color: 0 });
                        }
                    }
                    going = true;
                    break;
                }
            }
            for (i = 0; i < field.length; i++) lands += field[i].land || 0;
            var sources = field, whole = total(field);
            hand.forEach(function (item) {
                if (item.card.k === 'land') return;
                if (!payable(item.card, sources, whole)) { item.stuck++; if (item.card.c <= whole) item.color++; }
            });
            out.turns.push({ lands: lands, ready: ready, spent: spent, useful: useful, plays: plays, made: made });
        }
        hand.forEach(function (item) { if (item.card.k !== 'land') out.waits.push(item); });
        return out;
    }

    /* Muitas partidas -> os numeros da tela. */
    function simulate(deck, options) {
        var list = options.list || spread(deck), games = options.games || 10000, turns = options.turns || TURNS;
        var stats = { games: games, first: [0, 0, 0, 0, 0, 0, 0, 0], mulls: [0, 0, 0, 0], turns: [], command: [], nothing: 0, never: 0, seven: 0, sevenSquare: 0,
                      screw: 0, flood: 0, seen: {}, stuck: {}, color: {} };
        for (var t = 0; t < turns; t++) { stats.turns.push({ lands: 0, ready: 0, spent: 0, onCurve: 0 }); stats.command.push(0); }
        for (var g = 0; g < games; g++) {
            var random = rng((options.seed || 1) * 100003 + g), one = play(list, deck.commanders, random, turns), sum = 0;
            stats.first[one.first]++;
            stats.mulls[Math.min(3, one.mulls)]++;
            for (t = 0; t < turns; t++) {
                var row = one.turns[t];
                stats.turns[t].lands += row.lands;
                stats.turns[t].ready += row.ready;
                stats.turns[t].spent += row.spent;
                if (row.lands >= t + 1) stats.turns[t].onCurve++;
                if (t < 7) sum += row.useful;
            }
            if (one.turns[0].plays + one.turns[1].plays + one.turns[2].plays === 0) stats.nothing++;
            if (one.turns[3].lands <= 2) stats.screw++;
            if (one.command) for (t = one.command - 1; t < turns; t++) stats.command[t]++; else stats.never++;
            stats.seven += sum;
            stats.sevenSquare += sum * sum;
            one.waits.forEach(function (item) {
                var id = item.card.id;
                stats.stuck[id] = (stats.stuck[id] || 0) + (item.stuck >= 3 ? 1 : 0);
                stats.color[id] = (stats.color[id] || 0) + (item.color >= 3 ? 1 : 0);
            });
        }
        stats.mean = stats.seven / games;
        stats.error = Math.sqrt(Math.max(0, stats.sevenSquare / games - stats.mean * stats.mean) / games);
        return stats;
    }

    /* Quantidades: as MESMAS posicoes do baralho viram outra carta, e as sementes sao as mesmas. */
    function changed(deck, what, step, seed) {
        var list = spread(deck), random = rng(seed * 7919 + 13), basics = deck.basics;
        var isWhat = function (card) { return what === 'lands' ? card.k === 'land' : card.k === 'source' || card.k === 'fetch'; };
        var from = [];
        list.forEach(function (card, place) { if (step > 0 ? card.k === 'spell' : isWhat(card)) from.push(place); });
        for (var i = from.length - 1; i > 0; i--) { var j = Math.floor(random() * (i + 1)), s = from[i]; from[i] = from[j]; from[j] = s; }
        // Tira de qualquer parte da curva: a carta que entra no lugar de um terreno e uma magica do proprio deck
        var spells = list.filter(function (card) { return card.k === 'spell'; }), whole = basics.reduce(function (m, b) { return m | b.m; }, 0);
        if (Math.abs(step) > from.length || (step < 0 && !spells.length)) return null;
        for (i = 0; i < Math.abs(step); i++) {
            list[from[i]] = step < 0 ? spells[Math.floor(random() * spells.length)]
                : what === 'lands' ? Object.assign({ id: -1 }, basics[i % basics.length])
                    : { id: -1, k: 'source', n: 'Pedra de custo 2', c: 2, p: [], m: whole, a: 1, t: 0 };
        }
        return list;
    }

    function sweep(deck, what, steps, options) {
        var parts = 8, out = [];
        steps.forEach(function (step) {
            var mean = 0, error = 0, screw = 0, good = 0;
            for (var part = 0; part < parts; part++) {         // varios sorteios de quais cartas saem: a media, nao uma carta so
                var list = changed(deck, what, step, part + 1);
                if (!list) return;
                var made = simulate(deck, { list: list, games: Math.ceil(options.games / parts), seed: 50 + part, turns: 7 });
                mean += made.mean / parts;
                error += made.error * made.error / parts / parts;
                screw += made.screw / made.games / parts;
                good += (made.mulls[0]) / made.games / parts;
            }
            out.push({ step: step, mean: mean, error: Math.sqrt(error), screw: screw, keep: good });
        });
        return out;
    }

    var engine = { simulate: simulate, sweep: sweep, payable: payable, pay: pay, spread: spread, play: play, rng: rng, changed: changed };
    if (typeof module !== 'undefined' && module.exports) { module.exports = engine; return; }

    if (typeof document === 'undefined') {          // dentro do Worker
        root.onmessage = function (event) {
            var ask = event.data;
            root.postMessage({ part: 'main', data: simulate(ask.deck, { games: ask.games, seed: 1 }) });
            root.postMessage({ part: 'lands', data: sweep(ask.deck, 'lands', [-5, -4, -3, -2, -1, 0, 1, 2, 3, 4, 5], { games: ask.sweep }) });
            root.postMessage({ part: 'ramp', data: sweep(ask.deck, 'ramp', [-4, -3, -2, -1, 0, 1, 2, 3, 4], { games: ask.sweep }) });
        };
        return;
    }

    /* ---- a tela */
    var holder = document.getElementById('labRhythm');
    if (!holder) return;
    var deck = JSON.parse(document.getElementById('labRhythmData').textContent), GAMES = 10000, SWEEP = 4000;
    var escape = window.UI.escapeHtml, get = function (id) { return document.getElementById(id); };
    var pct = function (part, whole) { return Math.round(100 * part / whole) + '%'; };
    var dec = function (value, digits) { return value.toFixed(digits === undefined ? 1 : digits).replace('.', ','); };

    function columns(rows, best) {
        var top = Math.max.apply(null, rows.map(function (row) { return row.value; })) || 1;
        return '<div class="lb-cols">' + rows.map(function (row, i) {
            return '<div class="lb-col' + (best && !best(row, i) ? ' is-dim' : '') + '" tabindex="0" data-tip="' + escape(row.tip) + '"><b>' + escape(row.text) + '</b><i style="height:' + (76 * row.value / top).toFixed(1) + '%"></i></div>';
        }).join('') + '</div><div class="lb-ticks" aria-hidden="true">' + rows.map(function (row) { return '<span>' + escape(String(row.label)) + '</span>'; }).join('') + '</div>';
    }

    function fact(value, text, small) { return '<div class="lb-fact"><b>' + value + '</b><span>' + text + '<small>' + small + '</small></span></div>'; }

    function main(r) {
        var keep = r.mulls[0] + r.mulls[1];
        get('ritmoHand').innerHTML = columns(r.first.map(function (n, lands) {
            return { value: n, label: lands, text: pct(n, r.games), tip: lands + ' terrenos: ' + pct(n, r.games) + ' das mãos de 7' };
        }), function (row, i) { return i >= KEEP[0] && i <= KEEP[1]; }) + '<p class="lb-axis">Terrenos na primeira mão de 7</p>'
            + fact(pct(r.mulls[0], r.games), 'Primeira mão boa', 'de 2 a 5 terrenos') + fact(pct(keep, r.games), 'Boa até o mulligan grátis', 'primeira ou segunda mão');
        var at = function (turn) { return r.turns[turn - 1]; };
        get('ritmoMana').innerHTML = '<div class="lb-scroll"><table class="table"><thead><tr><th>Turno</th><th>Terrenos em campo</th><th>Terreno em todos os turnos</th><th>Mana disponível</th><th>Mana gasta</th></tr></thead><tbody>'
            + r.turns.slice(0, 8).map(function (row, i) {
                return '<tr><td>' + (i + 1) + '</td><td>' + dec(row.lands / r.games) + '</td><td>' + pct(row.onCurve, r.games) + '</td><td>' + dec(row.ready / r.games) + '</td><td>' + dec(row.spent / r.games) + '</td></tr>';
            }).join('') + '</tbody></table></div>';
        var middle = r.command.findIndex(function (n) { return n >= r.games / 2; }) + 1, boss = deck.commanders[0];
        get('ritmoBoss').innerHTML = columns(r.command.map(function (n, i) {
            return { value: n, label: i + 1, text: pct(n, r.games), tip: 'Até o turno ' + (i + 1) + ': ' + pct(n, r.games) };
        })) + '<p class="lb-axis">Chance de já ter jogado até o turno</p>';
        get('ritmoBossSay').textContent = middle ? 'Metade das vezes até o turno ' + middle + '.' : 'Em menos da metade das vezes até o turno 10.';
        get('ritmoSay').textContent = 'Em ' + pct(r.nothing, r.games) + ' das vezes o deck não joga nada até o turno 3, e em ' + pct(r.screw, r.games) + ' fica com 2 terrenos ou menos no turno 4. '
            + (boss ? boss.n + (middle ? ' sai até o turno ' + middle + ' em metade das vezes.' : ' quase não sai até o turno 10.') : '');
        var rows = Object.keys(r.stuck).map(function (id) { return { id: id, n: r.stuck[id], color: r.color[id] || 0 }; }).filter(function (row) { return Number(row.id) >= 0 && deck.cards[row.id]; });
        rows.sort(function (x, y) { return y.n / deck.cards[y.id].q - x.n / deck.cards[x.id].q; });
        rows = rows.slice(0, 8).filter(function (row) { return row.n / r.games > 0.005; });
        get('ritmoStuck').innerHTML = rows.length ? rows.map(function (row) {
            var card = deck.cards[row.id], share = row.n ? row.color / row.n : 0;
            return '<div class="lb-fact"><b>' + dec(100 * row.n / r.games / card.q) + '%</b><span>' + escape(card.n) + '<small>custo ' + card.c + ', ' + (share > 0.5 ? 'quase sempre por falta de cor' : share > 0.2 ? 'por falta de mana, às vezes de cor' : 'por falta de mana') + '</small></span></div>';
        }).join('') : '<p class="lb-hero-say">Nenhuma carta fica presa com frequência.</p>';
        holder.querySelectorAll('[data-wait="main"]').forEach(function (el) { el.hidden = true; });
        holder.querySelectorAll('[data-main]').forEach(function (el) { el.hidden = false; });
    }

    /* O ponto bom: todas as quantidades cuja media nao da para separar da melhor. */
    function curve(id, rows, now, names) {
        var best = rows.reduce(function (x, y) { return y.mean > x.mean ? y : x; });
        var close = rows.filter(function (row) { return best.mean - row.mean <= Math.max(0.01 * best.mean, 2.6 * Math.sqrt(best.error * best.error + row.error * row.error)); });
        var low = now + close[0].step, high = now + close[close.length - 1].step, inside = now >= low && now <= high;
        var floor = Math.min.apply(null, rows.map(function (row) { return row.mean; })) * 0.92;
        get(id).innerHTML = columns(rows.map(function (row) {
            return { value: row.mean - floor, label: now + row.step, text: dec(row.mean), step: row.step,
                     tip: (now + row.step) + ' ' + names + (row.step ? '' : ' (agora)') + ': ' + dec(row.mean) + ' de mana em cartas até o turno 7; travou em ' + Math.round(100 * row.screw) + '%' };
        }), function (row) { return close.some(function (item) { return item.step === row.step; }); }) + '<p class="lb-axis">Quantidade de ' + names + ' (agora: ' + now + '). A altura começa em ' + dec(floor) + '</p>';
        get(id + 'Say').textContent = (inside ? 'Está no ponto: ' : now < low ? 'Dá para subir: ' : 'Dá para baixar: ')
            + (low === high ? 'o deck joga mais com ' + low : 'o deck joga mais com ' + low + ' a ' + high) + ' ' + names + (inside ? ', e hoje tem ' + now + '.' : '. Hoje tem ' + now + '.')
            + (close[0] === rows[0] || close[close.length - 1] === rows[rows.length - 1] ? ' O melhor pode estar além do que foi testado.' : '');
        var box = get(id).closest('[data-sweep]');
        box.querySelector('[data-wait]').hidden = true;
        box.querySelector('[data-body]').hidden = false;
    }

    var worker = new Worker(holder.dataset.src);
    worker.onmessage = function (event) {
        var made = event.data;
        if (made.part === 'main') main(made.data);
        else if (made.data.length > 1) curve(made.part === 'lands' ? 'ritmoLands' : 'ritmoRamp', made.data, made.part === 'lands' ? deck.lands : deck.ramp, made.part === 'lands' ? 'terrenos' : 'acelerações');
        else holder.querySelector('[data-sweep="' + made.part + '"]').hidden = true;
        if (made.part === 'ramp') { holder.dataset.ready = '1'; worker.terminate(); }
    };
    worker.onerror = function () { get('ritmoFail').hidden = false; };
    worker.postMessage({ deck: deck, games: GAMES, sweep: SWEEP });
})(typeof self !== 'undefined' ? self : this);
