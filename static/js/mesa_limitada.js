/* MESA-LIMITADA: a tela da partida de draft (1 contra 1, 20 de vida, sem comandante).
   Carregado so nessas partidas, depois dos outros modulos. Tudo vem de gameState.match:
   { label, title, round, game_number, best_of, score, url, draw_by, final, undo_left }

   - selo no cabecalho com rodada, jogo e placar, que leva ao torneio
   - propor, aceitar e recusar empate
   - comprar com o grimorio vazio: a mesa pergunta antes de dar a derrota
   - quem comeca nao compra: a mesa pergunta antes da compra do primeiro turno
   - fim de jogo: vitoria ou empate, o tempo que resta para desfazer e a volta ao torneio */
(function () {
    'use strict';

    const START = 20;
    const match = () => (gameState && gameState.match) || {};
    // Amistoso com deck de draft: a mesma mesa, sem torneio atras
    const friendly = () => !!match().url && match().url.indexOf('/draft/') === 0;
    const seated = () => !IS_SPECTATOR;
    const rival = () => gameState.players.find(p => p.seat_position !== mySeat) || {};
    const isBot = player => !!(gameState.bot && gameState.bot.seats && gameState.bot.seats[player.seat_position]);
    const over = () => gameState.status === 'finished';

    // "2 a 1", do ponto de vista de quem olha (quem assiste ve na ordem dos assentos)
    function scoreText() {
        const score = match().score;
        if (!Array.isArray(score) || score.length !== 2) return '';
        const mine = seated() ? mySeat : 0;
        return `${Number(score[mine]) || 0} a ${Number(score[1 - mine]) || 0}`;
    }

    // ---------------------------------------------------------------- selo do cabecalho
    function paintChip() {
        const head = document.getElementById('mlChip');
        // Celular: a barra de cima nao tem lugar; o selo vai para a linha dos marcadores, na minha mesa
        const row = document.body.classList.contains('tq-one') ? document.querySelector('.player-area .cf-named .cf-add') : null;
        let mini = document.getElementById('mlMini');
        if (row && (!mini || mini.parentNode !== row.parentNode)) {
            if (mini) mini.remove();
            mini = document.createElement('a');
            mini.id = 'mlMini';
            mini.className = 'ml-chip ml-mini';
            row.after(mini);
        }
        [head, row ? mini : null].forEach(chip => { if (chip) fillChip(chip); });
        const back = document.querySelector('.game-header .hd-back');
        const url = match().url;
        if (url && back && back.getAttribute('href') !== url) { back.setAttribute('href', url); back.title = friendly() ? 'Voltar aos seus decks' : 'Voltar ao torneio'; }
    }

    function fillChip(chip) {
        const m = match(), score = scoreText();
        const long = [m.round ? `Rodada ${Number(m.round)}` : '', Number(m.best_of) > 1 ? `Jogo ${Number(m.game_number) || 1}` : ''].filter(Boolean).join(' · ') || 'Draft';
        const short = [m.round ? `R${Number(m.round)}` : '', Number(m.best_of) > 1 ? `J${Number(m.game_number) || 1}` : ''].filter(Boolean).join(' · ') || 'Draft';
        const html = `${UI.icon('trophy')}<span class="ml-long">${long}</span><span class="ml-short">${short}</span>${score ? `<b>${score}</b>` : ''}`;
        if (chip.dataset.sig !== html) { chip.dataset.sig = html; chip.innerHTML = html; }
        const title = [m.title || 'Partida de draft', long, score ? `placar ${score}` : '', m.url ? (friendly() ? 'voltar aos seus decks' : 'abrir o torneio') : ''].filter(Boolean).join(', ');
        chip.title = title;
        chip.setAttribute('aria-label', title);
        if (m.url && chip.getAttribute('href') !== m.url) chip.setAttribute('href', m.url);
    }

    // ---------------------------------------------------------------- mao inicial
    // Contra gente, a mesma faixa que a partida contra a maquina tem (la, quem desenha e o bot.js)
    function paintOpening() {
        let bar = document.getElementById('mlOpen');
        const kept = match().kept || [];
        const other = rival();
        const mine = kept.includes(mySeat);
        const show = seated() && !over() && !isBot(other) && Number(gameState.turn_number) === 1
            && !(mine && kept.includes(other.seat_position)) && !cfMulliganInfo().owed;
        if (!show) { if (bar) bar.remove(); return; }
        const first = findPlayerBySeat(gameState.active_player_seat);
        const starts = first ? (first.seat_position === mySeat ? 'Você começa e não compra no primeiro turno.' : `${escapeHtml(first.nickname)} começa.`) : '';
        const html = mine
            ? `<div class="bt-start-tx"><span>${UI.icon('hourglass')}${escapeHtml(other.nickname)} ainda está decidindo a mão inicial.</span></div>`
            : `<div class="bt-start-ico">${UI.icon('cards')}</div>
                <div class="bt-start-tx"><b>Você contra ${escapeHtml(other.nickname)}</b><span>${starts} Veja a sua mão: se não servir, faça mulligan.</span></div>
                <div class="bt-start-acts">
                    <button type="button" class="bt-btn" data-ml="mulligan">${UI.icon('shuffle')}<span>Mulligan</span></button>
                    <button type="button" class="bt-btn is-main" data-ml="keep">${UI.icon('check')}<span>Ficar com a mão</span></button>
                </div>`;
        if (!bar) {
            bar = document.createElement('div');
            bar.id = 'mlOpen';
            bar.setAttribute('role', 'status');
            bar.addEventListener('click', e => {
                const button = e.target.closest('button');
                if (!button) return;
                if (button.dataset.ml === 'mulligan') performMulligan();
                else sendAction('mulligan_keep', { object_ids: [] });
            });
            document.body.appendChild(bar);
        }
        bar.className = 'bt-start' + (mine ? ' ml-wait' : '');
        if (bar.dataset.sig !== html) { bar.dataset.sig = html; bar.innerHTML = html; }
    }

    // ---------------------------------------------------------------- veneno no lugar do dano de comandante
    function paintPoison() {
        const quick = document.getElementById('cmdQuickBtn');
        const me = findPlayerBySeat(mySeat);
        if (!quick || !me) return;
        const poison = Number(me.poison_counters) || 0;
        document.getElementById('cmdQuickValue').textContent = poison;
        quick.classList.toggle('is-lethal', poison >= 10);
        quick.classList.toggle('is-warn', poison >= 7 && poison < 10);
    }

    // ---------------------------------------------------------------- empate combinado
    function offerDraw() {
        if (typeof closeSettingsModal === 'function') closeSettingsModal();
        if (over()) return;
        const other = rival();
        if (isBot(other)) { showToast('O bot não combina empate.'); return; }
        if (match().draw_by === mySeat) { sendAction('match_draw', { op: 'refuse' }); return; }
        if (match().draw_by === other.seat_position) { answerDraw(true); return; }
        askConfirm('Propor empate?', `Se ${other.nickname} aceitar, este jogo termina empatado e o resultado vai para o torneio na hora.`, 'Propor empate')
            .then(ok => { if (ok) sendAction('match_draw', { op: 'offer' }); });
    }

    function answerDraw(yes) {
        if (!yes) { sendAction('match_draw', { op: 'refuse' }); return; }
        askConfirm('Aceitar o empate?', 'O jogo termina agora, empatado. Não dá para voltar atrás.', 'Aceitar o empate')
            .then(ok => { if (ok) sendAction('match_draw', { op: 'accept' }); });
    }

    function paintDraw() {
        let bar = document.getElementById('mlDraw');
        const by = over() || !seated() ? null : match().draw_by;
        if (by === null || by === undefined) { if (bar) bar.remove(); return; }
        const mine = by === mySeat;
        const html = `${UI.icon('handshake')}<span>${mine ? `Você propôs empate a ${escapeHtml(rival().nickname)}.` : `<b>${escapeHtml(rival().nickname)}</b> propôs empate.`}</span>`
            + (mine ? '<button type="button" data-ml="refuse">Retirar</button>'
                : '<button type="button" data-ml="refuse">Recusar</button><button type="button" class="is-main" data-ml="accept">Aceitar</button>');
        if (!bar) {
            bar = document.createElement('div');
            bar.id = 'mlDraw';
            bar.className = 'ml-draw';
            bar.setAttribute('role', 'status');
            bar.addEventListener('click', e => {
                const button = e.target.closest('button');
                if (button) answerDraw(button.dataset.ml === 'accept');
            });
            document.body.appendChild(bar);
        }
        if (bar.dataset.sig !== html) { bar.dataset.sig = html; bar.innerHTML = html; }
    }

    // ---------------------------------------------------------------- comprar
    let firstDrawAsked = false;
    const sendBase = sendAction;
    sendAction = function (action, data = {}) {
        // Quem comeca nao compra no primeiro turno. Carta que manda comprar existe: a mesa pergunta uma vez.
        if (action === 'draw_card' && !data.lose && !firstDrawAsked && gameState && Number(gameState.turn_number) === 1 && isMyTurn()) {
            askConfirm('Comprar no primeiro turno?', 'Quem começa não compra a carta do turno. Compre só se uma carta mandou.', 'Comprar mesmo assim').then(ok => {
                if (!ok) return;
                firstDrawAsked = true;
                sendBase('draw_card', data);
            });
            return true;
        }
        return sendBase(action, data);
    };

    const resultBefore = cfOnMessage.action_result;
    cfOnMessage.action_result = function (data) {
        if (resultBefore) resultBefore(data);
        if (!data.result || data.result.code !== 'library_empty') return;
        askConfirm('Seu grimório acabou', 'Quem tem de comprar e não consegue perde a partida. Se foi só um clique errado, cancele.', 'Perdi a partida', true)
            .then(ok => { if (ok) sendBase('draw_card', { lose: true }); });
    };

    confirmConcede = function () {
        askConfirm('Desistir deste jogo?', friendly() ? 'O amistoso acaba aqui. Ele não conta para nada.' : `${rival().nickname} vence este jogo e o resultado vai para o torneio na hora.`, 'Desistir', true)
            .then(ok => { if (ok) sendAction('concede'); });
    };

    // ---------------------------------------------------------------- fim de jogo
    let deadline = 0;       // ate quando da para desfazer (relogio deste aparelho)
    let deadlineFor = '';

    function secondsLeft() { return Math.max(0, Math.ceil((deadline - Date.now()) / 1000)); }

    function paintEnd() {
        const overlay = document.getElementById('winnerOverlay');
        const ended = over();
        document.body.classList.toggle('ml-ended', ended);
        let box = document.getElementById('mlEnd');
        if (!ended) {
            deadlineFor = '';
            if (box) box.remove();
            return;
        }
        const m = match();
        // O prazo vem em segundos: guarda pelo relogio daqui, e so refaz se o servidor disser outra coisa
        const stamp = `${gameState.winner_id}|${m.final}`;
        if (stamp !== deadlineFor || Math.abs(secondsLeft() - Number(m.undo_left || 0)) > 3) {
            deadlineFor = stamp;
            deadline = Date.now() + Number(m.undo_left || 0) * 1000;
        }
        const winner = gameState.players.find(p => p.id === gameState.winner_id);
        if (!winner) {
            document.getElementById('winnerText').textContent = 'Empate';
            const faces = document.getElementById('winnerAvatar');
            if (faces && !faces.firstChild) faces.innerHTML = gameState.players.map(p => UI.avatar(p, 'xl')).join('');
        } else {
            document.getElementById('winnerText').textContent = winner.seat_position === mySeat ? 'Você venceu!' : `${winner.nickname} venceu!`;
        }
        overlay.classList.toggle('is-draw', !winner);
        overlay.classList.add('show');
        const eyebrow = overlay.querySelector('.winner-eyebrow');
        eyebrow.textContent = [Number(m.best_of) > 1 ? `Fim do jogo ${Number(m.game_number) || 1}` : 'Fim de jogo', m.round ? `rodada ${Number(m.round)}` : ''].filter(Boolean).join(' · ');
        const link = document.getElementById('lobbyLink');
        if (m.url && link.getAttribute('href') !== m.url) {
            link.setAttribute('href', m.url);
            link.innerHTML = `${UI.icon(friendly() ? 'books' : 'trophy')} ${friendly() ? 'Voltar aos seus decks' : 'Voltar ao torneio'}`;
        }
        if (!box) {
            box = document.createElement('div');
            box.id = 'mlEnd';
            box.className = 'ml-end';
            box.addEventListener('click', e => { if (e.target.closest('button')) sendAction('match_confirm'); });
            overlay.insertBefore(box, link);
        }
        const mayConfirm = seated() && !m.final && (!winner || winner.seat_position !== mySeat || isBot(rival()));
        const html = m.final
            ? `<span>${UI.icon('check')}${friendly() ? 'Fim do amistoso. Ele não conta para o torneio.' : 'Resultado registrado no torneio.'}</span>`
            : `<span>${UI.icon('timer')}O resultado vale em <b id="mlLeft">${secondsLeft()}</b> s. ${canUndo() ? 'Até lá, dá para desfazer a última jogada.' : 'Até lá, quem deu o golpe pode desfazer.'}</span>`
                + (mayConfirm ? '<button type="button">Confirmar agora</button>' : '');
        const sig = `${m.final}|${mayConfirm}|${canUndo()}`;
        if (box.dataset.sig !== sig) { box.dataset.sig = sig; box.innerHTML = html; }
    }

    setInterval(() => {
        const left = document.getElementById('mlLeft');
        if (left) left.textContent = secondsLeft();
    }, 500);

    // ---------------------------------------------------------------- vida: o alerta e proporcional a 20
    function paintLife() {
        gameState.players.forEach(p => {
            const node = document.querySelector(`#playersGrid [data-seat="${p.seat_position}"] .player-life`);
            if (node) node.classList.toggle('ml-low', p.life > 0 && p.life <= START / 4);
        });
    }

    cfAfterRender.push(function () {
        if (!gameState || !gameState.match) return;
        paintChip();
        paintPoison();
        paintOpening();
        paintDraw();
        paintLife();
        paintEnd();
    });

    window.ML = { offerDraw, answerDraw };
})();
