/* BOT: a pergunta "resolve?" na mesa. O bot conjurou; a mesa decide se passa, se responde ou se anula.
   O servidor manda gameState.bot.ask (engine/bot/windows.py) e espera bot_control {op: 'answer', id, value}.
   Carregado depois de bot.js. */
const BTR = (function () {
    'use strict';

    const esc = escapeHtml;
    const KEY = 'xmage:bot-pergunta';
    const MODES = [
        ['always', 'Em toda mágica', 'O bot conjura, espera e só segue quando você deixar.'],
        ['smart', 'Só quando posso responder', 'Pergunta se você tem mana aberta e algo para jogar na vez dele.'],
        ['never', 'Nunca', 'O bot joga direto, sem parar.'],
    ];
    let box = null;          // o quadro da pergunta
    let small = '';          // id da pergunta que a pessoa recolheu
    let sent = null;         // { id, value, at }: resposta mandada, esperando a mesa
    let sayMode = false;     // lista "Quando perguntar" aberta
    let clock = 0;
    let told = false;        // a preferencia guardada ja foi mandada nesta partida

    const bot = () => (gameState && gameState.bot && gameState.bot.seats ? gameState.bot : null);
    const mine = () => (gameState && gameState.players || []).find(player => player.seat_position === mySeat);
    const plays = () => { const player = mine(); return !IS_SPECTATOR && !!player && player.is_alive; };
    const nameOf = seat => { const player = gameState.players.find(item => item.seat_position === Number(seat)); return player ? player.nickname : ''; };
    const answerOf = (ask, seat) => (ask.answers || {})[String(seat)] || '';
    const open = () => { const state = bot(); return (state && state.ask) || null; };

    function mode() {
        const state = bot();
        return state && state.asks && state.asks.modes ? state.asks.modes[String(mySeat)] || '' : '';
    }

    function answer(value, extra) {
        const ask = open();
        const about = value === 'mode' || value === 'listen';
        if (!about && (!ask || (sent && sent.id === ask.id && sent.value === value && Date.now() - sent.at < 2500))) return;
        if (!sendAction('bot_control', Object.assign({ op: 'answer', id: ask ? ask.id : '', value }, extra || {}))) return;
        if (!about) sent = { id: ask.id, value, at: Date.now() };
        paint();
    }

    function setMode(value) {
        try { localStorage.setItem(KEY, value); } catch (e) { /* sem armazenamento: vale so nesta partida */ }
        answer('mode', { mode: value });
        sayMode = false;
    }

    // A escolha feita numa partida vale nas proximas
    function remember() {
        const now = mode();
        if (told || !now || !plays()) return;
        told = true;
        let saved = '';
        try { saved = localStorage.getItem(KEY) || ''; } catch (e) { /* sem armazenamento */ }
        if (saved && saved !== now && MODES.some(item => item[0] === saved)) answer('mode', { mode: saved });
    }

    // ---------------------------------------------------------------- o quadro
    function title(ask) {
        const who = `<b>${esc(ask.nick)}</b>`;
        if (ask.kind === 'end') return `${who} vai encerrar o turno`;
        return ask.kind === 'ability' ? `${who} usou uma habilidade` : `${who} conjurou`;
    }

    function html(ask) {
        const big = String(ask.image || '').replace('/small/', '/normal/');
        const own = answerOf(ask, mySeat);
        const asked = (ask.seats || []).map(Number);
        const can = plays();
        const holding = can && own === 'hold';
        const late = asked.filter(seat => seat !== mySeat && answerOf(ask, seat) !== 'ok');
        const waits = late.map(seat => esc(nameOf(seat)) + (answerOf(ask, seat) === 'hold' ? ' (respondendo)' : '')).join(', ');
        const busy = sent && sent.id === ask.id && Date.now() - sent.at < 2500;
        const off = busy ? ' disabled' : '';
        const aims = (ask.targets || []).map(aim => {
            const me = Number(aim.seat) === mySeat && !IS_SPECTATOR;
            return `<span class="br-aim${me ? ' is-mine' : ''}">${UI.icon('crosshair')}<span>Alvo: <b>${esc(aim.name)}</b>${aim.id ? (me ? ' (sua)' : ` (de ${esc(nameOf(aim.seat))})`) : ''}</span></span>`;
        }).join('');
        let acts = '';
        if (can && own === 'ok') acts = `<p class="br-wait">${UI.icon('hourglass')}<span>${waits ? 'Esperando ' + waits : 'Seguindo'}</span></p>`;
        else if (can && (asked.includes(mySeat) || own)) {
            const end = ask.kind === 'end';
            acts = `<div class="br-acts">
                <button type="button" class="br-btn is-main" data-br="ok"${off}>${UI.icon('check')}<span>${holding ? 'Pronto, pode seguir' : end ? 'Pode encerrar' : 'Resolve'}</span></button>
                ${holding ? '' : `<button type="button" class="br-btn" data-br="hold"${off}>${UI.icon('hand-pointing')}<span>Vou responder</span></button>`}
                ${end ? '' : `<button type="button" class="br-btn" data-br="countered"${off}>${UI.icon('prohibit')}<span>Foi anulada</span></button>`}
            </div>`;
        } else acts = `<p class="br-wait">${UI.icon('hourglass')}<span>Esperando ${waits || 'a mesa'}</span></p>`;
        const hint = holding ? 'Jogue a sua carta normalmente. Uma anulação que a mesa entende já vale sozinha; nas outras, toque em "Foi anulada".'
            : ask.kind === 'end' ? 'Última chance de jogar algo neste turno.' : '';
        const more = can ? `<div class="br-more">
                ${own === 'ok' ? '' : `<button type="button" class="br-link" data-br="until"${off}>${UI.icon('skip-forward')}Não perguntar até a minha vez</button>`}
                <button type="button" class="br-link" data-br="when" aria-expanded="${sayMode}">${UI.icon('gear')}Quando perguntar</button>
            </div>${sayMode ? modeList() : ''}` : '';
        return `<div class="br-head"><span class="br-title">${title(ask)}</span>
                ${ask.left === null || ask.left === undefined || own === 'hold' ? '' : '<span class="br-left" data-left></span>'}
                <button type="button" class="br-x" data-br="small" aria-label="Recolher a pergunta" title="Recolher e olhar a mesa">${UI.icon('minus')}</button></div>
            <div class="br-main">
                ${ask.image ? `<img class="br-pic" src="${esc(big)}" alt="${esc(ask.name || '')}" data-big="${esc(big)}">` : ''}
                <div class="br-tx">${ask.name && ask.kind !== 'end' ? `<strong>${esc(ask.name)}</strong>` : ''}
                    ${ask.text ? `<p>${esc(ask.text)}</p>` : ''}${aims}${hint ? `<p class="br-hint">${hint}</p>` : ''}</div>
            </div>${acts}${more}`;
    }

    function smallHtml(ask) {
        const own = answerOf(ask, mySeat);
        const act = plays() && own !== 'ok' && ((ask.seats || []).map(Number).includes(mySeat) || own);
        return `<button type="button" class="br-open" data-br="big">${UI.icon('caret-up')}<span>${ask.kind === 'end' ? 'Fim do turno de ' + esc(ask.nick) : esc(ask.name)}</span></button>
            ${act ? `<button type="button" class="br-btn is-main" data-br="ok">${UI.icon('check')}<span>${own === 'hold' ? 'Pronto, pode seguir' : ask.kind === 'end' ? 'Pode encerrar' : 'Resolve'}</span></button>
                ${own === 'hold' && ask.kind !== 'end' ? `<button type="button" class="br-btn" data-br="countered">${UI.icon('prohibit')}<span>Foi anulada</span></button>` : ''}` : ''}`;
    }

    function modeList() {
        const now = mode();
        return `<div class="br-modes" role="radiogroup" aria-label="Quando os bots perguntam">${MODES.map(([key, label, note]) =>
            `<button type="button" role="radio" aria-checked="${now === key}" class="${now === key ? 'is-on' : ''}" data-br-mode="${key}"><b>${label}</b><small>${note}</small></button>`).join('')}</div>`;
    }

    // Painel "Bots": a mesma escolha, a qualquer hora
    function panelRow() {
        const state = bot();
        if (!mode() || !plays()) return '';
        const skip = (state.asks.skip || []).map(Number).includes(mySeat);
        return `<div class="br-panel"><h4>Perguntar se resolve</h4>${modeList()}
            ${skip ? `<button type="button" class="bt-link" data-br="listen">${UI.icon('arrow-counter-clockwise')}Voltar a perguntar já neste turno</button>` : ''}</div>`;
    }

    function place() {
        if (!box) return;
        const phone = document.body.classList.contains('tq-phone');
        box.classList.toggle('is-phone', phone);
        let floor = 0;
        document.querySelectorAll(phone ? '.my-zones-row, #btDock.is-phone' : '#myHandContainer.show, #btDock.is-float').forEach(node => {
            const rect = node.getClientRects().length ? node.getBoundingClientRect() : null;
            if (rect && rect.top > window.innerHeight * .35) floor = Math.max(floor, window.innerHeight - rect.top);
        });
        box.style.bottom = Math.round(floor + 10) + 'px';
        box.style.maxHeight = Math.max(220, window.innerHeight - Math.round(floor) - 70) + 'px';
    }

    function tick() {
        const ask = open();
        const spot = box && box.querySelector('[data-left]');
        if (!ask || !spot) return;
        const left = Math.max(0, Number(ask.left) - Math.floor((Date.now() - Number(box.dataset.at)) / 1000));
        spot.textContent = left + ' s';
        spot.title = 'Com mais gente na mesa, quem não responde deixa passar';
    }

    function paint() {
        const ask = open();
        document.querySelectorAll('.br-pending').forEach(node => { if (!ask || node.dataset.id !== ask.card_id) node.classList.remove('br-pending'); });
        if (!ask || !gameState || gameState.status === 'finished') {
            if (box) box.remove();
            box = null;
            sayMode = false;
            clearInterval(clock);
            clock = 0;
            return;
        }
        if (!box) {
            box = document.createElement('section');
            box.id = 'btAsk';
            box.className = 'br-box';
            box.setAttribute('role', 'region');
            box.setAttribute('aria-live', 'polite');
            box.addEventListener('click', onClick);
            document.body.appendChild(box);
        }
        if (box.dataset.id !== ask.id) {
            box.dataset.id = ask.id;
            box.classList.remove('is-new');
            void box.offsetWidth;
            box.classList.add('is-new');
        }
        if (box.dataset.left !== String(ask.left)) { box.dataset.left = String(ask.left); box.dataset.at = String(Date.now()); }
        const tiny = small === ask.id;
        box.classList.toggle('is-small', tiny);
        const code = tiny ? smallHtml(ask) : html(ask);
        if (box.dataset.sig !== code) { box.dataset.sig = code; box.innerHTML = code; }
        if (!clock) clock = setInterval(tick, 500);
        tick();
        place();
        if (ask.kind === 'cast' && ask.card_id) document.querySelectorAll(`.card[data-id="${CSS.escape(ask.card_id)}"]`).forEach(node => node.classList.add('br-pending'));
    }

    function onClick(e) {
        const pick = e.target.closest('[data-br-mode]');
        const el = e.target.closest('[data-br]');
        if (!pick && !el) return;
        e.stopPropagation();
        if (pick) { setMode(pick.dataset.brMode); return; }
        const act = el.dataset.br;
        const ask = open();
        if (act === 'when') { sayMode = !sayMode; paint(); }
        else if (act === 'small') { small = ask ? ask.id : ''; paint(); }
        else if (act === 'big') { small = ''; paint(); }
        else {
            if (act === 'hold' && ask) small = ask.id;      // vai jogar: o quadro sai da frente do campo
            answer(act);
        }
    }

    // Enter: resolve. So quando nada mais espera o teclado.
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Enter' || e.repeat || e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || !open() || !plays()) return;
        const at = e.target;
        if (at.closest && at.closest('input, textarea, select, button, a, [role="button"], [contenteditable="true"]')) return;
        if (typeof cfDialogNow !== 'undefined' && cfDialogNow) return;
        const ask = open();
        if (answerOf(ask, mySeat) === 'ok' || !(ask.seats || []).map(Number).includes(mySeat)) return;
        e.preventDefault();
        answer('ok');
    });
    window.addEventListener('resize', place);

    cfAfterRender.push(function () {
        const ask = open();
        if (sent && (!ask || ask.id !== sent.id || answerOf(ask, mySeat) === (sent.value === 'hold' ? 'hold' : 'ok'))) sent = null;
        remember();
        paint();
    });

    return { panelRow, onClick, answer, open };
})();
