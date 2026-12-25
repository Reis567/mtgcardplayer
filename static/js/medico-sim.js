/* MEDICO: joga o deck sozinho, sem oponente, milhares de vezes. Roda no navegador (num Worker), sem servidor.

   Entrada: o modelo de medico/modelo.py. Saida: contagens; quem escreve frase e a pagina.
   Regras da simulacao (as mesmas ditas na tela):
   - mao de 7, mulligan de Commander: o primeiro e gratis, os seguintes devolvem uma carta por vez (ate 5);
   - fica com a mao de 3 a 5 terrenos, ou de 2 com aceleracao de custo 2 ou menos, ou de 2 a 5 depois de dois mulligans;
   - compra uma por turno, inclusive no primeiro; um terreno por turno;
   - ordem: aceleracao que adianta, comandante assim que der, depois a carta mais cara que couber;
   - remocao, limpeza, anulacao e protecao ficam na mao: sem oponente nao ha alvo;
   - nao entram: gatilhos, rituais, descontos, custos alternativos e o que depende da mesa. */
(function (root) {
    'use strict';
    var TURNS = 10;

    /* Um sorteio por partida: a mesma partida das duas versoes de um deck usa a mesma ordem de cartas */
    function random(seed) {
        var a = seed >>> 0;
        return function () {
            a = (a + 0x6D2B79F5) | 0;
            var t = Math.imul(a ^ (a >>> 15), 1 | a);
            t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
            return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
        };
    }

    function bits(mask) {
        var count = 0;
        while (mask) { mask &= mask - 1; count++; }
        return count;
    }

    /* Como pagar: indices das unidades de mana usadas, ou null. units: mascaras; slots: mascaras; generic: numero.
       Cada simbolo de cor acha a sua fonte (emparelhamento); o generico leva a que serve para menos cores. */
    function pay(units, slots, generic) {
        if (units.length < slots.length + generic) return null;
        var owner = new Array(units.length).fill(-1);
        function place(slot, tried) {
            for (var i = 0; i < units.length; i++) {
                if (!(units[i] & slots[slot]) || tried[i]) continue;
                tried[i] = true;
                if (owner[i] < 0 || place(owner[i], tried)) { owner[i] = slot; return true; }
            }
            return false;
        }
        for (var s = 0; s < slots.length; s++) if (!place(s, [])) return null;
        var used = [], free = [];
        for (var i = 0; i < units.length; i++) (owner[i] >= 0 ? used : free).push(i);
        free.sort(function (x, y) { return bits(units[x]) - bits(units[y]); });
        return used.concat(free.slice(0, generic));
    }

    function cost(card) { return card.g + card.s.length; }

    function good(hand, mulligans) {
        var lands = 0, help = false;
        hand.forEach(function (card) {
            if (card.k === 'l') lands++;
            else if ((card.k === 'r' || card.k === 'd' || card.k === 'f') && cost(card) <= 2) help = true;
        });
        if (lands >= 3 && lands <= 5) return true;
        return lands === 2 && (help || mulligans >= 2);
    }

    /* Devolve `count` cartas ao fundo: terreno sobrando primeiro, senao a mais cara */
    function bottom(hand, count) {
        for (var n = 0; n < count; n++) {
            var lands = hand.filter(function (card) { return card.k === 'l'; }).length, worst = 0, score = -1;
            hand.forEach(function (card, index) {
                var value = card.k === 'l' ? (lands > 4 ? 50 : 0) : cost(card);
                if (value > score) { score = value; worst = index; }
            });
            hand.splice(worst, 1);
        }
        return hand;
    }

    function deal(deck, rng, free) {
        var order = deck.slice();
        for (var i = order.length - 1; i > 0; i--) {
            var j = Math.floor(rng() * (i + 1)), kept = order[i];
            order[i] = order[j];
            order[j] = kept;
        }
        return { hand: order.slice(0, 7), library: order.slice(7), free: free };
    }

    function start(deck, rng, options) {
        for (var tries = 0; ; tries++) {
            var dealt = deal(deck, rng);
            if (options.mulligan === false || good(dealt.hand, tries) || tries === 3) {
                bottom(dealt.hand, Math.max(0, tries - 1));
                dealt.mulligans = tries;
                return dealt;
            }
        }
    }

    function game(model, seed, options) {
        var rng = random(seed), dealt = start(model.deck, rng, options), hand = dealt.hand, library = dealt.library;
        var turns = options.turns || TURNS, sources = [], engines = 0;
        var leaders = model.commanders.map(function (card) { return { card: card, tax: 0, on: false, casts: [], back: 0 }; });
        var out = { mulligans: dealt.mulligans, turns: [], locked: {}, seen: {}, cast: {}, leaders: leaders };

        function note(card) { out.seen[card.id] = true; }
        hand.forEach(note);

        function draw(count) {
            while (count-- > 0 && library.length) { var card = library.shift(); hand.push(card); note(card); }
        }

        function wantedColors() {
            var need = {};
            hand.concat(leaders.map(function (row) { return row.card; })).forEach(function (card) {
                (card.s || []).forEach(function (slot) { for (var bit = 1; bit <= 32; bit <<= 1) if (slot & bit) need[bit] = (need[bit] || 0) + 1; });
            });
            return need;
        }

        function fetchLand(tapped) {
            /* Basico da cor que mais falta entre as fontes ja na mesa */
            var need = wantedColors(), best = -1, score = -1e9, ties = 0;
            for (var i = 0; i < library.length; i++) {
                var card = library[i];
                if (card.k !== 'l' || !card.u) continue;
                var have = sources.filter(function (row) { return row.m & card.m; }).length;
                var value = (need[card.m] || 0) * (have ? 1 / have : 4);
                /* Entre as iguais, uma qualquer: levar sempre a de cima tiraria terreno das proximas compras */
                if (value > score) { score = value; best = i; ties = 1; } else if (value === score && rng() * ++ties < 1) best = i;
            }
            if (best < 0) return false;
            var land = library.splice(best, 1)[0];
            sources.push({ m: land.m, a: 1, ready: !tapped, land: true });
            return true;
        }

        function units() {
            var list = [];
            sources.forEach(function (row, index) {
                if (row.ready && !row.used) for (var n = 0; n < row.a; n++) list.push({ mask: row.m || 0, source: index });
            });
            return list;
        }

        /* Terreno do turno: um que entre desvirado se isso paga algo agora; senao, o virado; a cor que falta desempata */
        function playLand() {
            var need = wantedColors(), best = -1, score = -1e9, now = units().length;
            var asks = hand.filter(function (card) { return card.k !== 'l' && !card.w; }).concat(leaders.filter(function (row) { return !row.on; }).map(function (row) {
                return { g: row.card.g + row.tax, s: row.card.s };
            }));
            var useful = asks.some(function (card) { return cost(card) === now + 1; });
            var lands = hand.filter(function (card) { return card.k === 'l'; }).length;
            hand.forEach(function (card, index) {
                var back = card.k !== 'l' && card.b !== undefined;
                if (card.k !== 'l' && !(back && !lands)) return;
                var mask = back ? card.b : card.m, value = 0;
                for (var bit = 1; bit <= 32; bit <<= 1) {
                    if (!(mask & bit) || !need[bit]) continue;
                    var have = sources.filter(function (row) { return row.m & bit; }).length;
                    value += have === 0 ? 6 : have === 1 && need[bit] > 1 ? 2 : 0.3;
                }
                var tapped = back || card.t;
                value += tapped ? (useful ? -5 : 3) : 0;
                if (value > score) { score = value; best = index; }
            });
            if (best < 0) return false;
            var land = hand.splice(best, 1)[0];
            if (land.x) { if (!fetchLand(!!land.t)) sources.push({ m: 0, a: 1, ready: false, land: true }); }
            else sources.push({ m: land.k === 'l' ? land.m : land.b, a: land.k === 'l' ? land.a : 1, ready: !(land.t || land.k !== 'l'), land: true });
            return true;
        }

        function spend(slots, generic) {
            var list = units(), chosen = pay(list.map(function (row) { return row.mask; }), slots, generic);
            if (!chosen) return false;
            /* Fonte de duas manas vira inteira: a que sobra fica para a proxima magica do turno */
            var taken = {};
            chosen.forEach(function (index) { taken[list[index].source] = (taken[list[index].source] || 0) + 1; });
            Object.keys(taken).forEach(function (key) {
                var row = sources[key];
                row.used = true;
                if (row.a > taken[key]) extra.push({ m: row.m, a: row.a - taken[key], ready: true, floating: true });
            });
            sources = sources.concat(extra);
            extra = [];
            return true;
        }
        var extra = [];

        function resolve(card) {
            if (card.k === 'r') sources.push({ m: card.m, a: card.a, ready: !card.t });
            else if (card.k === 'd') sources.push({ m: card.m, a: card.a, ready: false });
            else if (card.k === 'f') for (var n = 0; n < card.a; n++) fetchLand(true);
            if (card.d) draw(card.d);
            if (card.e) engines += card.e;
        }

        for (var turn = 1; turn <= turns; turn++) {
            sources = sources.filter(function (row) { return !row.floating; });
            sources.forEach(function (row) { row.ready = true; row.used = false; });
            draw(1 + engines);
            var landed = playLand();
            var total = units().length, spent = 0, played = 0;
            var full = sources.reduce(function (sum, row) { return sum + row.a; }, 0);

            /* Trava por cor: ha mana para a carta, mas nao da cor que ela pede */
            var masks = units().map(function (row) { return row.mask; });
            hand.forEach(function (card) {
                if (card.k === 'l' || cost(card) > masks.length || !card.s.length) return;
                if (!pay(masks, card.s, card.g)) out.locked[card.id] = (out.locked[card.id] || 0) + 1;
            });
            var leaderLocked = leaders.some(function (row) {
                return !row.on && !row.casts.length && cost(row.card) <= masks.length && !pay(masks, row.card.s, row.card.g);
            });
            if (leaderLocked) out.leaderLocked = (out.leaderLocked || 0) + 1;

            for (var guard = 0; guard < 30; guard++) {
                var open = units().length;
                if (!open) {
                    /* So a de custo zero ainda cabe */
                    if (!hand.some(function (card) { return card.k !== 'l' && !card.w && cost(card) === 0; })) break;
                }
                var done = false;
                var rampFirst = leaders.every(function (row) { return row.on || cost(row.card) + row.tax > open; });
                var choices = [];
                leaders.forEach(function (row) {
                    if (!row.on && cost(row.card) + row.tax <= open) choices.push({ leader: row, value: 1000 });
                });
                hand.forEach(function (card, index) {
                    if (card.k === 'l' || card.w || cost(card) > open) return;
                    var ramp = card.k === 'r' || card.k === 'd' || card.k === 'f', value = cost(card) * 10 + (card.d || card.e ? 6 : 0);
                    if (ramp) value += rampFirst && turn <= 6 ? 500 - cost(card) : 0;
                    choices.push({ index: index, value: value });
                });
                choices.sort(function (x, y) { return y.value - x.value; });
                for (var c = 0; c < choices.length && !done; c++) {
                    var choice = choices[c];
                    if (choice.leader) {
                        var row = choice.leader, price = cost(row.card) + row.tax;
                        if (!spend(row.card.s, row.card.g + row.tax)) continue;
                        row.casts.push(turn);
                        row.on = true;
                        spent += price;
                    } else {
                        var card = hand[choice.index];
                        if (!spend(card.s, card.g)) continue;
                        hand.splice(choice.index, 1);
                        spent += cost(card);
                        out.cast[card.id] = turn;
                        resolve(card);
                    }
                    played++;
                    done = true;
                }
                if (!done) break;
            }
            var left = units().map(function (row) { return row.mask; });
            var reply = hand.some(function (card) { return card.w && pay(left, card.s, card.g); });
            out.turns.push({ mana: total, all: full, spent: spent, played: played, reply: reply, hand: hand.length, landed: landed,
                             lands: sources.filter(function (row) { return row.land && !row.floating; }).length });
            /* Cenario em que alguem remove o comandante assim que ele desce: custa 2 a mais para voltar */
            if (options.kill) leaders.forEach(function (row) {
                if (row.on && row.casts.length === 1) { row.on = false; row.tax += 2; }
            });
        }
        out.hand = hand;
        return out;
    }

    /* O modelo em cartas soltas, na ordem da lista: trocar uma carta por outra na mesma posicao mantem o resto do sorteio */
    function prepare(model) {
        var deck = [];
        model.cards.forEach(function (row) {
            var card = Object.assign({ g: 0, s: [], id: row[2] }, row[0]);
            for (var n = 0; n < row[1]; n++) deck.push(card);
        });
        return { deck: deck, commanders: model.commanders, seed: model.seed || 1 };
    }

    function run(raw, options) {
        options = options || {};
        var model = prepare(raw), games = options.games || 3000, turns = options.turns || TURNS;
        var sum = [], n, t;
        for (t = 0; t < turns; t++) sum.push({ mana: 0, spent: 0, idle: 0, silent: 0, lands: 0, hand: 0, drop: 0 });
        var out = { games: games, turns: sum, mulligans: [0, 0, 0, 0], leaders: [], locked: {}, seen: {}, cast: {}, each: [], leaderLocked: 0 };
        /* Por comandante: em quantas partidas desceu em cada turno (posicao 0: nao desceu) */
        model.commanders.forEach(function () { var row = []; for (n = 0; n <= turns; n++) row.push(0); out.leaders.push(row); });
        for (n = 0; n < games; n++) {
            var one = game(model, (model.seed + Math.imul(n + 1, 2654435761)) >>> 0, options);
            out.mulligans[one.mulligans]++;
            var casts = one.leaders.map(function (row) { return row.casts[0] || 99; });
            casts.forEach(function (turn, index) { out.leaders[index][turn <= turns ? turn : 0]++; });
            var spentAll = 0, idle = 0;
            one.turns.forEach(function (row, index) {
                var into = sum[index];
                into.mana += row.mana; into.spent += row.spent; into.lands += row.lands; into.hand += row.hand;
                into.drop += row.lands >= index + 1 ? 1 : 0;
                if (!row.played) { into.idle++; if (!row.reply) into.silent++; }
                if (index < 7) { spentAll += row.spent; if (index && !row.played && !row.reply) idle++; }
            });
            Object.keys(one.locked).forEach(function (id) { out.locked[id] = (out.locked[id] || 0) + 1; });
            Object.keys(one.seen).forEach(function (id) { out.seen[id] = (out.seen[id] || 0) + 1; });
            Object.keys(one.cast).forEach(function (id) { out.cast[id] = (out.cast[id] || 0) + 1; });
            if (one.leaderLocked) out.leaderLocked++;
            out.each.push({ leader: casts.length ? casts[0] : 99, casts: casts, spent: spentAll, idle: idle, four: one.turns[3].lands >= 4 ? 1 : 0, second: one.leaders.length ? one.leaders[0].casts[1] || 99 : 99,
                            mulligans: one.mulligans });
            if (options.tick && n % 250 === 249) options.tick(n + 1);
        }
        return out;
    }

    /* Media e erro de 95% de uma lista de numeros */
    function mean(values) {
        var total = 0, square = 0, count = values.length;
        values.forEach(function (value) { total += value; square += value * value; });
        var average = count ? total / count : 0;
        return { mean: average, error: count > 1 ? 1.96 * Math.sqrt(Math.max(square / count - average * average, 0) / (count - 1)) : 0 };
    }

    /* Resumo de uma rodada. O comandante que nao desceu ate o ultimo turno conta como o turno seguinte. */
    function digest(result, turns) {
        turns = turns || TURNS;
        function late(value) { return value > turns ? turns + 1 : value; }
        return {
            leader: mean(result.each.map(function (row) { return late(row.leader); })),
            leaders: result.leaders.map(function (_row, index) { return mean(result.each.map(function (row) { return late(row.casts[index]); })); }),
            second: mean(result.each.map(function (row) { return late(row.second); })),
            spent: mean(result.each.map(function (row) { return row.spent; })),
            idle: mean(result.each.map(function (row) { return row.idle; })),
            four: mean(result.each.map(function (row) { return row.four; })),
            mulligan: mean(result.each.map(function (row) { return row.mulligans > 0 ? 1 : 0; }))
        };
    }

    /* Duas versoes do deck nas mesmas partidas: a diferenca, partida a partida, com o erro dela */
    function compare(before, after, turns) {
        turns = turns || TURNS;
        function late(value) { return value > turns ? turns + 1 : value; }
        var keys = { leader: late, spent: null, idle: null, four: null }, out = {};
        Object.keys(keys).forEach(function (key) {
            var change = keys[key] || function (value) { return value; };
            out[key] = mean(before.each.map(function (row, index) { return change(after.each[index][key]) - change(row[key]); }));
        });
        return out;
    }

    var api = { run: run, game: game, prepare: prepare, pay: pay, digest: digest, compare: compare, TURNS: TURNS };
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
    else root.MedicoSim = api;

    /* Dentro de um Worker: recebe {id, model, options} e responde {id, result} */
    if (typeof WorkerGlobalScope !== 'undefined' && root instanceof WorkerGlobalScope) {
        root.onmessage = function (event) {
            var job = event.data, options = job.options || {};
            root.postMessage({ id: job.id, result: run(job.model, options) });
        };
    }
})(typeof self !== 'undefined' ? self : this);
