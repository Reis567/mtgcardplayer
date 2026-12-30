/* TORNEIO: pagina ao vivo do mini torneio (torneio/state.py manda o estado; aqui so desenha e pede acoes). */
(function () {
    'use strict';

    var root = document.getElementById('torneio');
    if (!root) return;
    var esc = UI.escapeHtml, icon = UI.icon;
    var api = '/torneios/api/' + root.dataset.id + '/';
    var state = JSON.parse(document.getElementById('tnState').textContent);
    var offset = state.now - Date.now();
    var socket = null, tries = 0, polling = null, lastWord = 0, closed = false;
    var waiting = {}, serial = 0;
    var editor = null;          // troca com o sideboard aberta: {match, next, cards, basics, dirty}
    var modal = null;
    var openRounds = {};        // rodadas do historico que a pessoa abriu ou fechou

    // ---------- Pecas ----------

    function who(id) { return state.entrants[id] || { name: '?' }; }
    function plural(n, one, many) { return n + ' ' + (n === 1 ? one : many); }

    function face(id, size) {
        var e = who(id);
        return UI.avatar({ nickname: e.nickname, photo_url: e.photo_url, avatar_color: e.avatar_color }, size || 'sm');
    }

    function score(match) {
        return match.a_wins + ' a ' + match.b_wins + (match.draws ? ' (' + plural(match.draws, 'empate', 'empates') + ')' : '');
    }

    function clock(until) {
        return '<b class="tn-clock num" data-until="' + until + '"></b>';
    }

    function left(until) {
        var seconds = Math.max(0, Math.ceil((until - Date.now() - offset) / 1000));
        return Math.floor(seconds / 60) + ':' + ('0' + seconds % 60).slice(-2);
    }

    function runClocks() {
        root.querySelectorAll('[data-until]').forEach(function (el) { el.textContent = left(+el.dataset.until); });
    }

    function button(action, label, options) {
        options = options || {};
        return '<button type="button" class="btn ' + (options.kind || '') + '" data-do="' + action + '"' +
            (options.value !== undefined ? ' data-value="' + esc(options.value) + '"' : '') +
            (options.pressed !== undefined ? ' aria-pressed="' + options.pressed + '"' : '') + '>' +
            (options.icon ? icon(options.icon) : '') + '<span>' + esc(label) + '</span></button>';
    }

    var HOW = {
        bye: 'Folga', sim: 'Jogado pelos bots', random: 'Sorteado', absence: 'Ausência', drop: 'Desistência',
        agreed: 'Empate combinado', corrected: 'Definido pelo anfitrião', 'void': 'Não valeu'
    };
    var HOW_HINT = {
        random: 'O servidor não conseguiu jogar esta partida entre bots a tempo: o resultado foi sorteado, com mais chance para o deck mais forte.',
        sim: 'Os dois bots jogaram esta partida no servidor.'
    };

    // ---------- Topo ----------

    function header() {
        var steps = '';
        for (var n = 1; n <= state.rounds_total; n++) {
            var css = state.status === 'finished' ? (n <= state.round ? 'is-done' : '') : n < state.round ? 'is-done' : n === state.round ? 'is-now' : '';
            steps += '<li class="' + css + '"' + (css === 'is-now' ? ' aria-current="step"' : '') + '>' +
                (state.rounds_total === 1 ? 'Rodada única' : 'Rodada ' + n) + '</li>';
        }
        return '<header class="tn-top"><div class="grow"><h1>' + esc(state.name) + '</h1><p class="tn-sub">' +
            plural(Object.keys(state.entrants).length, 'jogador', 'jogadores') + ', melhor de ' + state.best_of +
            (state.host ? '. Anfitrião: ' + esc(state.host) : '') + '</p></div>' +
            '<ol class="tn-steps">' + steps + '</ol></header>';
    }

    // ---------- Sua mesa ----------

    function versus(match, big) {
        function side(id, wins, align) {
            var e = who(id);
            return '<div class="tn-side ' + align + '">' + face(id, big ? 'lg' : 'md') + '<div><strong>' + esc(e.name) + '</strong>' +
                '<small>' + (e.bot ? 'Bot' : e.online ? '<i class="dot dot-on"></i> aqui' : '<i class="dot"></i> fora desta página') + '</small></div>' +
                '<span class="tn-wins num">' + wins + '</span></div>';
        }
        return '<div class="tn-versus">' + side(match.a, match.a_wins, 'is-left') + '<span class="tn-x">x</span>' +
            side(match.b, match.b_wins, 'is-right') + '</div>';
    }

    function absenceNote(match) {
        if (!match.absence) return '';
        var side = state.mine && state.mine.id === match.id ? state.mine.side : '';
        if (side && match.absence.seats.indexOf(side) >= 0) return '';
        var names = match.absence.seats.map(function (s) { return who(match[s]).name; }).join(' e ');
        return '<p class="tn-alert">' + icon('hourglass') + '<span>' + esc(names) + ' ' + (match.absence.seats.length > 1 ? 'estão' : 'está') +
            ' fora do ar. Sem voltar em ' + clock(match.absence.until) + ', perde o confronto.</span></p>';
    }

    function mine() {
        var m = state.mine;
        if (state.status !== 'active' || !state.me) return '';
        if (state.dropped) return '<section class="tn-hero"><h2>Você saiu do torneio</h2><p>Seus resultados continuam na classificação, e você pode assistir às mesas.</p></section>';
        if (!m) return '';
        var opponent = who(m.opponent).name;
        if (m.how === 'bye') {
            return '<section class="tn-hero"><h2>Você folga nesta rodada</h2><p>O número de jogadores é ímpar. A folga vale como vitória: 3 pontos.' +
                (watchable() ? ' Enquanto isso, dá para assistir às outras mesas.' : '') + '</p></section>';
        }
        if (m.status === 'done') {
            var won = m.winner === m.side, tie = m.winner === 'draw';
            var last = state.round >= state.rounds_total;
            return '<section class="tn-hero"><h2>' + (won ? 'Você venceu ' + esc(opponent) : tie ? 'Você e ' + esc(opponent) + ' empataram' : m.winner === 'none' ? 'Você e ' + esc(opponent) + ' perderam por ausência' : 'Você perdeu para ' + esc(opponent)) +
                '</h2>' + versus(m) + '<p>' + (won ? 'São 3 pontos na classificação.' : tie ? 'É 1 ponto para cada um.' : last ? 'Foi a última rodada.' : 'Ninguém é eliminado: você joga a próxima rodada.') +
                (m.how !== 'played' ? ' ' + esc(HOW[m.how] || '') + '.' : '') + '</p></section>';
        }
        return '<section class="tn-hero is-mine"><h2>' + (m.status === 'between' ? 'Jogo ' + m.number + ' contra ' + esc(opponent) : 'Sua mesa: contra ' + esc(opponent)) + '</h2>' +
            versus(m, true) + (m.status === 'playing' ? (m.rematch ? '<p class="tn-lead">' + icon('arrows-left-right') + ' Revanche trocada: nesta partida você joga com o deck de ' + esc(opponent) + '.</p>' : '') + playing(m) : between(m, opponent)) + absenceNote(m) + minor(m, opponent) + '</section>';
    }

    function playing(m) {
        var game = m.games[m.games.length - 1] || {};
        if (game.ending) return '<p class="tn-lead">O jogo ' + m.number + ' acabou. O golpe final ainda pode ser desfeito por alguns segundos; depois o resultado vale.</p>' +
            '<div class="tn-cta"><a class="btn btn-lg" id="tnEnter" href="/game/' + m.game + '/">Voltar para a mesa</a></div>';
        if (!m.game) return '<p class="tn-lead">' + icon('circle-notch', 'icon-spin') + ' Abrindo a mesa do jogo ' + m.number + '.</p>';
        return '<div class="tn-cta"><a class="btn btn-primary btn-lg" id="tnEnter" href="/game/' + m.game + '/">' + icon('door-open') +
            (state.best_of > 1 ? 'Entrar no jogo ' + m.number : 'Entrar na mesa') + '</a></div>';
    }

    function between(m, opponent) {
        var ready = m.ready[m.side], other = m.ready[m.side === 'a' ? 'b' : 'a'], html = '';
        html = m.rematch ? '<p class="tn-lead"><b>' + icon('arrows-left-right') + ' Revanche trocada.</b> Está 1 a 1: vocês decidem com o deck do outro. Os decks vão como estavam no jogo 2, sem troca de cartas. Começa quando os dois estiverem prontos, ou em ' + clock(m.deadline) + '.</p>'
            : '<p class="tn-lead">Troque cartas com a reserva, se quiser. O jogo ' + m.number + ' começa quando os dois estiverem prontos, ou em ' + clock(m.deadline) + '.</p>';
        if (m.league && m.league.packs) {
            html += '<p class="tn-lead tn-pack">' + icon('archive') + ' ' + (m.league.fresh ? '<b>Você ganhou um pacote novo.</b> Quem perde um jogo na liga abre mais um. Veja se alguma carta entra no deck.'
                : 'Você já abriu ' + plural(m.league.packs, 'pacote extra', 'pacotes extras') + ' nesta liga. As cartas estão na reserva.') + '</p>';
        }
        if (m.chooser) {
            html += '<div class="tn-choice" role="group" aria-label="Quem começa o jogo ' + m.number + '"><span>Você escolhe quem começa:</span>' +
                button('choice', 'Eu começo', { value: 'play', pressed: m.choice !== 'draw', kind: 'btn-sm' }) +
                button('choice', opponent + ' começa', { value: 'draw', pressed: m.choice === 'draw', kind: 'btn-sm' }) + '</div>';
        } else {
            html += '<p class="tn-lead">' + (m.choice === 'play' ? esc(opponent) + ' começa.' : m.choice === 'draw' ? 'Você começa.' : esc(opponent) + ' escolhe quem começa.') + '</p>';
        }
        return html + '<div class="tn-cta">' +
            (ready ? button('unready', 'Ainda não estou pronto', { kind: 'btn-lg' }) :
                button('ready', 'Estou pronto', { icon: 'check', kind: 'btn-primary btn-lg' }) + button('swap', m.rematch ? (editor ? 'Fechar o deck' : 'Ver o deck de ' + opponent) : editor ? 'Fechar a troca' : m.league && m.league.fresh ? 'Ver o pacote novo' : 'Trocar cartas', { icon: m.rematch ? 'cards-three' : 'swap', kind: 'btn-lg' })) +
            '</div>' + (other ? '<p>' + esc(opponent) + ' está pronto.</p>' : ready ? '<p>Você está pronto. Esperando ' + esc(opponent) + '.</p>' : '');
    }

    function minor(m, opponent) {
        if (who(m.opponent).bot) return '';
        var items = '', away = (m.away || {})[m.side === 'a' ? 'b' : 'a'] || 0;
        if (!m.absence && away >= 60) items += button('absent', opponent + ' sumiu', { icon: 'hourglass', kind: 'btn-sm' });
        if (m.offer === 'theirs') {
            items += '<span>' + esc(opponent) + ' propõe empate no confronto inteiro.</span>' +
                button('offer_draw', 'Aceitar empate', { kind: 'btn-sm', value: 1 }) + button('offer_draw', 'Recusar', { kind: 'btn-sm', value: 0 });
        } else if (m.offer === 'mine') {
            items += button('offer_draw', 'Retirar proposta de empate', { kind: 'btn-sm', value: 0 });
        } else {
            items += button('offer_draw', 'Propor empate no confronto', { kind: 'btn-sm btn-quiet', value: 1 });
        }
        return '<div class="tn-minor">' + items + '</div>';
    }

    function watchable() {
        var now = round(state.round);
        return !!now && now.matches.some(function (m) { return m.game; });
    }

    // ---------- Rodada ----------

    function round(number) { return state.rounds.filter(function (r) { return r.number === number; })[0]; }

    function statusOf(m) {
        if (m.b === null) return 'Folga: 3 pontos';
        if (m.status === 'playing') return 'Jogo ' + m.number + (m.games.length && m.games[m.games.length - 1].ending ? ' acabando' : m.now && m.now.turn ? ', turno ' + m.now.turn : ' em andamento');
        if (m.status === 'between') return 'Preparando o jogo ' + m.number;
        if (m.status === 'sim') return m.sim === 'running' ? (state.best_of > 1 ? 'Os bots estão no jogo ' + m.sim_game : 'Os bots estão jogando') : m.sim === 'waiting' ? 'Esperando para jogar' : 'Bots na fila para jogar';
        if (m.winner === 'draw') return 'Empate' + (m.draws ? ', com ' + plural(m.draws, 'jogo empatado', 'jogos empatados') : '');
        if (m.winner === 'none') return 'Derrota dos dois';
        if (m.winner === 'void') return 'Interrompido: não valeu';
        return who(m[m.winner]).name + ' venceu';
    }

    function matchRow(m, live) {
        var bye = m.b === null, mineRow = !!state.me && (m.a === state.me || m.b === state.me);
        function side(s) {
            var lost = m.status === 'done' && m.winner !== s && m.winner !== 'draw' && m.winner !== 'void';
            return '<div class="tn-p' + (lost ? ' is-lost' : '') + '">' + face(m[s], 'sm') + '<span class="truncate">' + esc(who(m[s]).name) + '</span>' +
                (live && m.now && m.now[s] !== null && m.now[s] !== undefined ? '<span class="tn-life" title="Vida agora">' + icon('heart') + '<span class="num">' + m.now[s] + '</span></span>' : '') +
                '<b class="num" title="Jogos vencidos">' + (m.winner === 'void' || bye ? '' : m[s + '_wins']) + '</b></div>';
        }
        var note = m.status === 'done' && !bye && HOW[m.how] && m.winner !== 'void' ? '<span class="chip' + (m.how === 'random' ? ' chip-kind' : '') + '"' +
            (HOW_HINT[m.how] ? ' title="' + esc(HOW_HINT[m.how]) + '"' : '') + '>' + (m.how === 'random' ? icon('dice-five') : '') + esc(HOW[m.how]) + '</span>' : '';
        var actions = '';
        if (live && m.game && !mineRow) actions += '<a class="btn btn-sm" href="/game/' + m.game + '/">' + icon('eye') + 'Assistir</a>';
        if (m.status === 'done') {
            m.games.forEach(function (g) {
                if (g.game && g.winner) actions += '<a class="btn btn-sm btn-quiet" href="/game/' + g.game + '/resumo/">Jogo ' + g.number + '</a>';
            });
        }
        if (live && state.is_host && !bye) actions += '<button type="button" class="btn btn-sm btn-icon btn-quiet" data-do="edit" data-value="' + m.id +
            '" aria-label="Definir o resultado de ' + esc(who(m.a).name) + ' contra ' + esc(who(m.b).name) + '" title="Definir o resultado">' + icon('gavel') + '</button>';
        return '<li class="tn-match' + (mineRow ? ' is-me' : '') + '"><div class="tn-pair">' + side('a') + (bye ? '' : side('b')) + '</div>' +
            '<div class="tn-info"><span>' + esc(statusOf(m)) + '</span>' + note + (actions ? '<span class="tn-acts">' + actions + '</span>' : '') + '</div>' +
            (mineRow || !live ? '' : absenceNote(m)) + '</li>';
    }

    function roundNow() {
        var now = state.status === 'active' && round(state.round);
        if (!now) return '';
        var last = state.round >= state.rounds_total;
        var html = '<section class="tn-block"><h2 class="tn-h">' + (state.rounds_total === 1 ? 'O confronto' : 'Rodada ' + state.round) + '</h2>';
        if (state.next_at) {
            html += '<div class="tn-next"><span>' + (last ? 'Classificação final em ' : 'A rodada ' + (state.round + 1) + ' começa em ') + clock(state.next_at) + '</span>' +
                (state.is_host ? button('next_round', last ? 'Encerrar agora' : 'Começar agora', { kind: 'btn-sm btn-primary' }) : '') + '</div>';
        }
        html += '<ul class="tn-matches">' + now.matches.map(function (m) { return matchRow(m, true); }).join('') + '</ul>';
        var open = now.matches.filter(function (m) { return m.status !== 'done'; });
        if (open.length && open.every(function (m) { return m.status === 'sim'; })) {
            var moving = open.some(function (m) { return m.sim === 'running' || m.sim === 'busy'; });
            html += '<div class="tn-next is-plain"><span>' + (moving ? 'Só faltam os bots, que ainda estão jogando. A rodada segue sozinha quando eles acabarem.' :
                'Só faltam os bots, e o servidor não está conseguindo jogar por eles. Se não voltar em alguns minutos, o resultado é sorteado e aparece marcado.') + '</span>' +
                (state.is_host ? button('sort_bots', 'Sortear agora', { kind: 'btn-sm', icon: 'dice-five' }) : '') + '</div>';
        }
        return html + '</section>';
    }

    // ---------- Classificacao ----------

    function standings() {
        var rows = state.standings.map(function (r) {
            var e = who(r.entrant);
            return '<tr class="' + (r.entrant === state.me ? 'is-me' : '') + (e.dropped ? ' is-out' : '') + '"><td class="num">' + r.rank + 'º</td>' +
                '<td class="tn-name">' + face(r.entrant, 'xs') + '<span class="truncate" title="' + esc(e.name) + '">' + esc(e.name) + '</span>' + (e.dropped ? '<small>saiu</small>' : '') + '</td>' +
                '<td class="num tn-pts">' + r.points + '</td><td class="num">' + r.wins + '-' + r.losses + '-' + r.draws + '</td>' +
                [r.omw, r.gw, r.ogw].map(function (value) { return '<td class="num tn-tb">' + (r.played ? value : '') + '</td>'; }).join('') + '</tr>';
        }).join('');
        return '<section class="tn-block"><h2 class="tn-h">Classificação</h2><div class="tn-tablebox"><table class="tn-table"><thead><tr>' +
            '<th><span class="tn-sr">Posição</span></th><th>Jogador</th><th>Pontos</th><th title="Vitórias, derrotas e empates">V-D-E</th>' +
            '<th title="Aproveitamento dos adversários nos confrontos">OMW%</th><th title="Aproveitamento do jogador nos jogos">GW%</th>' +
            '<th title="Aproveitamento dos adversários nos jogos">OGW%</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
            '<p class="tn-help">Vitória vale 3 pontos e empate vale 1. Com pontos iguais, fica na frente quem enfrentou adversários com campanha melhor (OMW%), depois quem ganhou mais jogos (GW%) e, por fim, quem enfrentou gente que ganhou mais jogos (OGW%). ' +
            'Nenhuma dessas contas desce de 33%, e a folga não conta como adversário.</p></section>';
    }

    // ---------- Historico, final e registro ----------

    function pastRounds() {
        var list = state.rounds.filter(function (r) { return state.status === 'finished' || r.number < state.round; });
        if (!list.length) return '';
        return '<section class="tn-block"><h2 class="tn-h">Rodadas jogadas</h2>' + list.slice().reverse().map(function (r, index) {
            var open = r.number in openRounds ? openRounds[r.number] : index === 0;
            return '<details class="tn-round" data-round="' + r.number + '"' + (open ? ' open' : '') + '><summary>Rodada ' + r.number + icon('caret-down') +
                '</summary><ul class="tn-matches">' + r.matches.map(function (m) { return matchRow(m, false); }).join('') + '</ul></details>';
        }).join('') + '</section>';
    }

    function podium() {
        if (state.status !== 'finished') return '';
        var top = state.standings.filter(function (r) { return r.rank <= 3; });
        var names = top.filter(function (r) { return r.rank === 1; }).map(function (r) { return who(r.entrant).name; });
        var mineRow = state.standings.filter(function (r) { return r.entrant === state.me; })[0];
        var clean = top.length === 3 && !top.some(function (r) { return r.tied; });
        var order = clean ? [top[1], top[0], top[2]] : top.slice(0, 4);
        return '<section class="tn-final"><h2>' + esc(names.length === 1 ? names[0] + ' venceu o torneio' : names.length > 3 ? 'Primeiro lugar dividido por ' + names.length : names.join(', ').replace(/, ([^,]*)$/, ' e $1') + ' dividem o primeiro lugar') + '</h2>' +
            '<ol class="tn-podium">' + order.map(function (r) {
                var e = who(r.entrant);
                return '<li class="is-' + r.rank + '">' + face(r.entrant, r.rank === 1 ? 'xl' : 'lg') + '<strong>' + esc(e.name) + '</strong>' +
                    '<span class="tn-pcolors">' + (e.colors ? UI.pips(e.colors) : '') + '</span><span class="tn-ppts">' + plural(r.points, 'ponto', 'pontos') + '</span><div class="tn-step num">' + (r.rank === 1 ? icon('trophy') : '') + r.rank + 'º</div></li>';
            }).join('') + '</ol>' +
            '<p>' + (mineRow && mineRow.rank > 1 ? 'Você ficou em ' + mineRow.rank + 'º, com ' + plural(mineRow.points, 'ponto', 'pontos') + '. ' : '') +
            (state.ended_early ? 'O torneio terminou antes de todas as rodadas.' : '') + '</p>' +
            '<div class="tn-cta">' + (state.draft_url ? '<a class="btn btn-primary" href="' + esc(state.draft_url) + '">' + icon('cards-three') + 'Ver escolhas e decks do draft</a>' : '') +
            (state.duel ? '<a class="btn btn-primary" href="/torneios/campeoes/">' + icon('sword') + 'Outro duelo</a>' : '') +
            (state.draft_id && state.me ? button('again', 'De novo com o mesmo grupo', { icon: 'arrows-clockwise' }) + '<a class="btn" href="/draft/decks/">' + icon('books') + 'Meus decks de draft</a>' : '') +
            '<a class="btn" href="/torneios/">Outros torneios</a></div></section>';
    }

    function logBook() {
        if (!state.log.length) return '';
        return '<details class="tn-round tn-log" data-round="log"' + (openRounds.log ? ' open' : '') + '><summary>O que aconteceu' + icon('caret-down') + '</summary><ul>' +
            state.log.map(function (entry) {
                var at = new Date(entry.at);
                return '<li><time>' + ('0' + at.getHours()).slice(-2) + ':' + ('0' + at.getMinutes()).slice(-2) + '</time><span>' + esc(entry.text) + '</span></li>';
            }).join('') + '</ul></details>';
    }

    function footer() {
        if (state.status !== 'active') return '';
        var items = '';
        if (state.can_take_host) items += '<span>O anfitrião está fora do ar.</span>' + button('take_host', 'Assumir o torneio', { kind: 'btn-sm', icon: 'crown' });
        if (state.me && !state.dropped) items += button('drop', 'Sair do torneio', { kind: 'btn-sm btn-quiet', icon: 'sign-out' });
        if (state.is_host) items += button('finish', 'Encerrar o torneio', { kind: 'btn-sm btn-quiet', icon: 'stop' });
        return items ? '<footer class="tn-foot">' + items + '</footer>' : '';
    }

    // ---------- Desenho ----------

    var painted = '';
    function render() {
        syncEditor();
        var html = header() + '<p class="tn-off notice" id="tnOff" hidden>' + icon('wifi-slash') + '<span>Sem conexão ao vivo. A página continua se atualizando, um pouco mais devagar.</span></p>' +
            podium() + mine() + '<div id="tnEditor"></div>' +
            '<div class="tn-cols"><div>' + roundNow() + pastRounds() + '</div><div>' + standings() + logBook() + '</div></div>' + footer();
        if (html !== painted) {
            var focus = document.activeElement && root.contains(document.activeElement) ? document.activeElement : null;
            var key = !focus ? '' : focus.dataset.do ? '[data-do="' + focus.dataset.do + '"]' + (focus.dataset.value !== undefined ? '[data-value="' + CSS.escape(focus.dataset.value) + '"]' : '') : focus.id ? '#' + focus.id : '';
            var keep = document.getElementById('tnEditor');
            if (keep) keep.remove();       // a troca em curso nao e redesenhada
            painted = html;
            root.innerHTML = html;
            if (keep && editor) document.getElementById('tnEditor').replaceWith(keep);
            if (key) { var again = root.querySelector(key); if (again) again.focus({ preventScroll: true }); }
        }
        runClocks();
        document.getElementById('tnOff').hidden = !offline();
        document.title = titleNow() + state.name + ' - New XMagé';
    }

    function titleNow() {
        var m = state.mine;
        if (!m || m.status === 'done') return '';
        return m.status === 'between' ? '(Troca) ' : m.game ? '(Sua mesa) ' : '';
    }

    function offline() { return tries > 1 && !(socket && socket.readyState === 1); }

    setInterval(runClocks, 500);

    function take(next) {
        if (next.version < state.version) return;      // resposta atrasada
        var before = state;
        offset = next.now - Date.now();
        state = next;
        render();
        announce(before);
    }

    function announce(before) {
        var m = state.mine;
        if (!m) return;
        if (state.round > before.round) UI.toast('Rodada ' + state.round + ': ' + (m.how === 'bye' ? 'você folga.' : 'sua mesa está pronta.'), 'ok');
        else if (before.mine && m.game && m.game !== before.mine.game && m.number > 1) UI.toast('O jogo ' + m.number + ' começou.', 'ok');
    }

    // ---------- Troca com o sideboard ----------

    var COLORS = [['W', 'Planície'], ['U', 'Ilha'], ['B', 'Pântano'], ['R', 'Montanha'], ['G', 'Floresta']];

    function syncEditor() {
        var m = state.mine;
        if (editor && (!m || m.status !== 'between' || m.id !== editor.match || m.number !== editor.next || m.ready[m.side])) closeEditor();
    }

    function closeEditor() {
        if (!editor) return;
        clearTimeout(editor.timer);
        if (editor.dirty && deckTotal() >= 40) act('build', buildData());
        editor = null;
        var box = document.getElementById('tnEditor');
        if (box) box.innerHTML = '';
    }

    function openEditor() {
        fetch(api + 'sideboard/', { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(function (r) { return r.json(); }).then(function (data) {
            if (data.error) { UI.toast(data.error, 'error'); return; }
            editor = data;
            render();
            paintEditor();
            document.getElementById('tnEditor').scrollIntoView({ block: 'start', behavior: 'smooth' });
        }).catch(function () { UI.toast('Não consegui abrir a troca. Tente de novo.', 'error'); });
    }

    /* Basicos: de graca no draft; no deck pronto, so os que vieram nele */
    function mostOf(color) { return editor.most ? editor.most[color] || 0 : 40; }

    function deckTotal() {
        return editor.cards.reduce(function (sum, c) { return sum + c.main; }, 0) +
            COLORS.reduce(function (sum, c) { return sum + (editor.basics[c[0]] || 0); }, 0);
    }

    /* Revanche trocada: o deck do outro, so para olhar */
    function paintBorrowed() {
        document.getElementById('tnEditor').innerHTML = '<section class="tn-editor"><div class="tn-editor-head"><h2>O deck que você vai usar</h2><b class="num">' + plural(deckTotal(), 'carta', 'cartas') + '</b></div>' +
            '<div class="tn-basics">' + COLORS.filter(function (c) { return editor.basics[c[0]]; }).map(function (c) { return '<div>' + UI.mana('{' + c[0] + '}', 'mana-lg') + '<b class="num">' + editor.basics[c[0]] + '</b></div>'; }).join('') + '</div>' +
            '<div class="tn-lists is-one"><div><ul>' + editor.cards.map(function (c) {
                return '<li><b class="num">' + c.main + '</b><button type="button" class="tn-cardname truncate" data-card="' + c.id + '">' + esc(c.name) + '</button><span class="mana-row">' + UI.mana(c.cost) + '</span></li>';
            }).join('') + '</ul></div></div></section>';
    }

    function cardList(which) {
        var rows = editor.cards.filter(function (c) { return which === 'main' ? c.main : c.count - c.main; });
        if (!rows.length) return '<p class="tn-empty">Nenhuma carta aqui.</p>';
        return '<ul>' + rows.map(function (c) {
            return '<li' + (c.main !== c.original ? ' class="is-changed"' : '') + '><b class="num">' + (which === 'main' ? c.main : c.count - c.main) +
                '</b><button type="button" class="tn-cardname truncate" data-card="' + c.id + '">' + esc(c.name) + '</button><span class="mana-row">' + UI.mana(c.cost) + '</span>' +
                '<button type="button" class="btn btn-sm btn-icon" data-move="' + c.id + '" data-to="' + (which === 'main' ? 'side' : 'main') +
                '" aria-label="' + (which === 'main' ? 'Tirar ' : 'Colocar ') + esc(c.name) + '">' + icon(which === 'main' ? 'minus' : 'plus') + '</button></li>';
        }).join('') + '</ul>';
    }

    /* Liga: as cartas do ultimo pacote ganho, com imagem. Tocar poe no deck ou tira */
    function freshPack() {
        var fresh = editor.cards.filter(function (c) { return c.fresh; });
        if (!fresh.length) return '';
        return '<h3 class="tn-fresh-title">Pacote ganho na derrota</h3><p class="tn-help">Toque numa carta para pôr no deck. Toque de novo para tirar.</p><div class="tn-fresh">' + fresh.map(function (c) {
            return '<button type="button" data-move="' + c.id + '" data-to="' + (c.main ? 'side' : 'main') + '" aria-pressed="' + !!c.main + '" aria-label="' + (c.main ? 'Tirar ' : 'Colocar ') + esc(c.name) + '">' +
                (c.image ? '<img src="' + esc(c.image) + '" alt="' + esc(c.name) + '" loading="lazy">' : '<span>' + esc(c.name) + '</span>') + (c.main ? '<i>' + icon('check') + 'No deck</i>' : '') + '</button>';
        }).join('') + '</div>';
    }

    function paintEditor() {
        if (editor.swapped) { paintBorrowed(); return; }
        var total = deckTotal(), missing = (editor.least || 40) - total;
        var focus = document.activeElement, again = '';
        if (focus && focus.dataset && focus.dataset.land) again = '[data-land="' + focus.dataset.land + '"][data-step="' + focus.dataset.step + '"]';
        if (focus && focus.dataset && focus.dataset.move) again = '[data-move="' + focus.dataset.move + '"][data-to="' + focus.dataset.to + '"]';
        document.getElementById('tnEditor').innerHTML = '<section class="tn-editor"><div class="tn-editor-head"><h2>Troca de cartas</h2><b class="num' + (missing > 0 ? ' is-bad' : '') + '">' +
            plural(total, 'carta', 'cartas') + (missing > 0 ? ': ' + (missing === 1 ? 'falta 1' : 'faltam ' + missing) : '') + '</b><span class="tn-saved" id="tnSaved">' +
            (missing > 0 ? 'Só é guardado com ' + (editor.least || 40) + ' ou mais' : editor.saved ? 'Guardado' : '') + '</span>' +
            '<button type="button" class="btn btn-sm btn-quiet" data-reset>' + icon('arrow-counter-clockwise') + 'Voltar ao deck original</button></div>' +
            freshPack() + '<div class="tn-basics">' + COLORS.filter(function (c) { return mostOf(c[0]); }).map(function (c) {
                var amount = editor.basics[c[0]] || 0;
                return '<div>' + UI.mana('{' + c[0] + '}', 'mana-lg') + '<button type="button" class="btn btn-sm btn-icon" data-land="' + c[0] + '" data-step="-1"' + (amount ? '' : ' disabled') + ' aria-label="Tirar ' + c[1] + '">' + icon('minus') +
                    '</button><b class="num">' + amount + '</b><button type="button" class="btn btn-sm btn-icon" data-land="' + c[0] + '" data-step="1"' + (amount < mostOf(c[0]) ? '' : ' disabled') + ' aria-label="Colocar ' + c[1] + '">' + icon('plus') + '</button></div>';
            }).join('') + '</div>' +
            '<div class="tn-lists"><div><h3>No deck</h3>' + cardList('main') + '</div><div><h3>Reserva</h3>' + cardList('side') + '</div></div>' +
            '<p class="tn-help">' + (editor.league ? 'O deck fica como você deixar até o fim da liga.' : 'A troca vale para este confronto.') + (state.rounds_total > 1 && !editor.league ? ' Na rodada seguinte você volta ao deck original.' : '') + '</p></section>';
        var target = again && root.querySelector(again);
        if (target) target.focus({ preventScroll: true });
    }

    function buildData() {
        var main = {};
        editor.cards.forEach(function (c) { if (c.main) main[c.id] = c.main; });
        return { match: editor.match, next: editor.next, main: main, basics: editor.basics };
    }

    function edited() {
        var current = editor;
        current.saved = false;
        current.dirty = true;
        paintEditor();
        clearTimeout(current.timer);
        if (deckTotal() < 40) return;
        current.timer = setTimeout(function () {
            if (editor !== current) return;
            current.dirty = false;
            act('build', buildData()).then(function (ok) {
                if (!ok) { current.dirty = true; return; }
                if (editor === current && !current.dirty) {
                    current.saved = true;
                    var label = document.getElementById('tnSaved');
                    if (label) label.textContent = 'Guardado';
                }
            });
        }, 700);
    }

    // ---------- Janelas ----------

    function closeModal() { if (modal) { modal.remove(); modal = null; } }

    function openModal(title, body) {
        closeModal();
        modal = document.createElement('div');
        modal.className = 'modal is-open tn-modal';
        modal.setAttribute('role', 'dialog');
        modal.setAttribute('aria-modal', 'true');
        modal.innerHTML = '<div class="modal-box"><div class="modal-head"><h3>' + esc(title) + '</h3><button type="button" class="btn btn-sm btn-icon btn-quiet" data-close aria-label="Fechar">' + icon('x') +
            '</button></div><div class="modal-body">' + body + '</div></div>';
        document.body.appendChild(modal);
        modal.addEventListener('click', function (event) { if (event.target === modal || event.target.closest('[data-close]')) closeModal(); });
        modal.querySelector('button').focus();
        return modal;
    }
    document.addEventListener('keydown', function (event) { if (event.key === 'Escape') closeModal(); });

    function editMatch(id) {
        var m = round(state.round).matches.filter(function (x) { return x.id === id; })[0];
        if (!m) return;
        var a = who(m.a), b = who(m.b), needed = state.wins_needed, options = [], lost;
        for (lost = 0; lost < needed; lost++) options.push([needed, lost, 0, a.name + ' venceu por ' + needed + ' a ' + lost]);
        for (lost = 0; lost < needed; lost++) options.push([lost, needed, 0, b.name + ' venceu por ' + needed + ' a ' + lost]);
        options.push(state.best_of === 1 ? [0, 0, 1, 'Empate'] : [1, 1, 1, 'Empate por 1 a 1']);
        var body = '<p>' + (m.status === 'done' ? 'Placar atual: ' + esc(a.name) + ' ' + score(m) + ' ' + esc(b.name) + '.' : 'O confronto ainda está em jogo. Escolher um resultado encerra a mesa.') +
            ' Dá para mudar até a próxima rodada começar, e todos veem a mudança.</p><div class="tn-options">' +
            options.map(function (o, i) { return '<button type="button" class="btn" data-result="' + i + '">' + esc(o[3]) + '</button>'; }).join('') + '</div>';
        if (m.status === 'playing' || m.status === 'between') {
            body += '<h4>Alguém não apareceu?</h4><div class="tn-options">' + ['a', 'b'].filter(function (s) { return !who(m[s]).bot; }).map(function (s) {
                return '<button type="button" class="btn btn-danger" data-forfeit="' + s + '">' + esc(who(m[s]).name) + ' perde por ausência</button>';
            }).join('') + '</div>';
        }
        openModal(a.name + ' x ' + b.name, body).addEventListener('click', function (event) {
            var pick = event.target.closest('[data-result]'), forfeit = event.target.closest('[data-forfeit]');
            if (pick) {
                var o = options[+pick.dataset.result];
                closeModal();
                act('set_result', { match: m.id, a_wins: o[0], b_wins: o[1], draws: o[2] });
            } else if (forfeit) {
                closeModal();
                act('forfeit', { match: m.id, side: forfeit.dataset.forfeit });
            }
        });
    }

    // ---------- Cliques ----------

    var ASK = {
        drop: { title: 'Sair do torneio?', text: 'Você perde o confronto em andamento e não joga as próximas rodadas. Não dá para voltar.', ok: 'Sair do torneio', danger: true },
        finish: { title: 'Encerrar o torneio agora?', text: 'Os confrontos em andamento não contam, e a classificação de agora vira a final.', ok: 'Encerrar', danger: true },
        sort_bots: { title: 'Sortear os jogos dos bots?', text: 'O deck mais forte tem mais chance. O resultado aparece marcado como sorteado.', ok: 'Sortear' }
    };

    function clickEditor(target) {
        var move = target.closest('[data-move]'), land = target.closest('[data-land]'), card = target.closest('[data-card]');
        function find(id) { return editor.cards.filter(function (c) { return c.id === +id; })[0]; }
        if (card) {
            var shown = find(card.dataset.card);
            openModal(shown.name, (shown.image ? '<img class="tn-preview" src="' + esc(shown.image) + '" alt="' + esc(shown.name) + '">' : '<p>' + esc(shown.type) + '</p>') +
                (window.Pastas ? '<p class="center">' + Pastas.button(shown.id, 'texto') + '</p>' : ''));   // PASTAS
            return;
        }
        if (move) {
            var item = find(move.dataset.move);
            item.main = Math.max(0, Math.min(item.count, item.main + (move.dataset.to === 'main' ? 1 : -1)));
        } else if (land) {
            editor.basics[land.dataset.land] = Math.max(0, Math.min(mostOf(land.dataset.land), (editor.basics[land.dataset.land] || 0) + (+land.dataset.step)));
        } else if (target.closest('[data-reset]')) {
            editor.cards.forEach(function (c) { c.main = c.original; });
            editor.basics = Object.assign({}, editor.original_basics);
        } else return;
        edited();
    }

    root.addEventListener('click', function (event) {
        if (editor && event.target.closest('#tnEditor')) { clickEditor(event.target); return; }
        var target = event.target.closest('[data-do]');
        if (!target || target.disabled) return;
        var action = target.dataset.do, m = state.mine, data = {};
        if (action === 'again') { again(target); return; }
        if (action === 'edit') { editMatch(+target.dataset.value); return; }
        if (action === 'swap') { if (editor) { closeEditor(); render(); } else openEditor(); return; }
        if (m) data = { match: m.id, next: m.number };
        if (action === 'choice') data.choice = target.dataset.value;
        if (action === 'offer_draw') data.offer = target.dataset.value === '1';
        if (action === 'unready') { action = 'ready'; data.ready = false; }
        else if (action === 'ready' && editor) {
            if (deckTotal() < 40) { UI.toast('O deck precisa de pelo menos 40 cartas.', 'error'); return; }
            data = buildData();
            clearTimeout(editor.timer);
            editor.dirty = false;
        }
        if (action === 'next_round' || action === 'sort_bots') data = { round: state.round };
        if (ASK[action]) UI.confirm(ASK[action]).then(function (yes) { if (yes) act(action, data, target); });
        else act(action, data, target);
    });
    root.addEventListener('toggle', function (event) {
        if (event.target.dataset && event.target.dataset.round) openRounds[event.target.dataset.round] = event.target.open;
    }, true);

    /* Outro draft igual a este: o primeiro que pede cria, os outros sentam no mesmo */
    function again(target) {
        if (target.dataset.busy) return;
        target.dataset.busy = '1';
        fetch('/draft/api/' + state.draft_id + '/action/', {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' }, body: JSON.stringify({ type: 'again' })
        }).then(function (r) { return r.json(); }).then(function (answer) {
            if (answer.ok && answer.data) { location.href = '/draft/' + answer.data.id + '/'; return; }
            delete target.dataset.busy;
            UI.toast(answer.error || 'Não deu certo. Tente de novo.', 'error', 4500);
        }, function () { delete target.dataset.busy; UI.toast('Sem conexão. Tente de novo.', 'error'); });
    }

    // ---------- Conversa com o servidor ----------

    function act(action, data, target) {
        if (target) { if (target.dataset.busy) return Promise.resolve(false); target.dataset.busy = '1'; }
        return send(action, data).then(function (result) {
            if (!result.ok) UI.toast(result.error || 'Não deu certo. Tente de novo.', 'error', 4500);
            return result.ok;
        }, function () {
            UI.toast('Sem conexão. Tente de novo.', 'error');
            return false;
        }).then(function (ok) { if (target) delete target.dataset.busy; return ok; });
    }

    function send(action, data) {
        if (socket && socket.readyState === 1) {
            return new Promise(function (resolve, reject) {
                var id = ++serial;
                var timer = setTimeout(function () { delete waiting[id]; reject(); if (socket) socket.close(); }, 9000);
                waiting[id] = function (result) { clearTimeout(timer); delete waiting[id]; resolve(result); };
                socket.send(JSON.stringify({ type: 'act', id: id, action: action, data: data }));
            });
        }
        return fetch(api + 'act/', {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
            body: JSON.stringify({ action: action, data: data })
        }).then(function (r) { return r.json(); }).then(function (result) { if (result.state) take(result.state); return result; });
    }

    function poll() {
        fetch(api + 'state/', { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(function (r) { return r.json(); })
            .then(function (data) { if (data.state) take(data.state); }).catch(function () { /* continua tentando */ });
    }

    function connect() {
        if (closed) return;
        socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws/torneio/' + root.dataset.id + '/');
        socket.onopen = function () {
            tries = 0;
            lastWord = Date.now();
            clearInterval(polling);
            polling = null;
            document.getElementById('tnOff').hidden = true;
        };
        socket.onmessage = function (event) {
            var message = JSON.parse(event.data);
            lastWord = Date.now();
            if (message.type === 'state') take(message.state);
            else if (message.type === 'result' && waiting[message.id]) waiting[message.id](message);
            else if (message.type === 'gone') { closed = true; UI.toast(message.message, 'error', 8000); }
        };
        socket.onclose = function () {
            tries++;
            document.getElementById('tnOff').hidden = !offline();
            if (closed) return;
            if (!polling) polling = setInterval(poll, 6000);
            setTimeout(connect, Math.min(15000, 700 * Math.pow(1.7, tries)));
        };
    }
    setInterval(function () {
        if (!socket || socket.readyState !== 1) return;
        if (Date.now() - lastWord > 90000) { socket.close(); return; }
        // Em andamento pede o estado: o tempo que alguem esta fora do ar passa sem nada mudar no servidor
        socket.send(state.status === 'active' ? '{"type":"state"}' : '{"type":"ping"}');
    }, 20000);
    // Mesas abertas: a vida e o turno mudam sem o torneio mudar, entao a tela pergunta mais vezes
    setInterval(function () {
        if (document.hidden || state.status !== 'active' || !watchable() || !socket || socket.readyState !== 1) return;
        socket.send('{"type":"state"}');
    }, 7000);
    document.addEventListener('visibilitychange', function () {
        if (document.hidden) return;
        if (socket && socket.readyState === 1) socket.send('{"type":"state"}'); else poll();
    });
    window.addEventListener('pageshow', function (event) { if (event.persisted) poll(); });

    render();
    connect();
})();
