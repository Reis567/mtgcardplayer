/* ASSISTENTES: Assistente de Jogo na mesa: habilidades ativadas, lembretes de gatilho e marcadores.

   Carregado depois de assist.js (Auto-Pay) e usa o que a mesa ja tem: gameState, mySeat, sendAction,
   showToast, askConfirm, UI... Aqui fica SO a tela. Quem le as cartas, monta a previa, confere e
   aplica e o servidor (engine/assist e as acoes ability_*, reminder_*, counter_*, proliferate):
   nada do que a tela manda e aceito sem ser recalculado la.

   Cada modulo e ligado por jogador nas configuracoes (Assistente de Jogo). Desligado, este arquivo
   nao acrescenta nem muda nada na mesa. Ligado:
     habilidades  o menu das minhas cartas no campo ganha "Ativar habilidade..."; a previa mostra o
                  custo e o efeito, e so o Confirmar muda a mesa
     gatilhos     um botao discreto na minha area conta os lembretes; a lista abre por cima da mesa
     marcadores   as sugestoes entram na mesma lista e no menu da carta; "Proliferar..." lista o que
                  tem marcador na mesa */
const AS = (function () {
    'use strict';

    const esc = escapeHtml;
    const PHASES = ['untap', 'upkeep', 'draw', 'main1', 'combat_begin', 'combat_attackers', 'combat_blockers',
        'combat_damage', 'combat_end', 'main2', 'end', 'cleanup'];
    // O comeco do turno e uma coisa so para quem joga: manutencao, compra e a entrada na fase principal
    const TURN_START = PHASES.indexOf('main1');
    const PLAYER_KINDS = [['energy', 'energia'], ['experience', 'experiência'], ['rad', 'radiação'], ['tickets', 'ingressos']];
    const ROMAN = ['', 'I', 'II', 'III', 'IV', 'V', 'VI', 'VII', 'VIII'];
    const MODULE_OF = { list: 'abilities', ability: 'abilities', counters: 'counters', prolif: 'counters' };
    const KICKER = { list: 'Habilidades', ability: 'Habilidade', counters: 'Marcadores', prolif: 'Proliferar', tray: 'Lembretes', contra: 'Aplicar no bot' };

    let box = null;          // painel aberto: { kind, root, shade, ... }
    let reqSeq = 500000;     // numero de cada pedido: resposta de pedido antigo e descartada
    let asking = false;      // pergunta de confirmacao aberta: Esc e Enter sao dela, nao do painel
    let menuCard = null;     // carta cujo menu esta sendo montado agora
    let menuRow = false;     // menu do fundo do meu campo sendo montado agora
    const seen = new Set();  // lembretes que o jogador ja viu na lista (o botao so chama atencao para os novos)
    const amounts = {};      // quantidade digitada em cada sugestao de marcador que pergunta
    const remMana = {};      // {id do lembrete: posicao da mana escolhida}
    const remTargets = {};   // jogador escolhido em cada lembrete cujo efeito pede um: {id: {posicao: assento}}
    const remCards = {};     // cartas que podem ser o alvo de cada lembrete: {id: {posicao: [carta]}} (o servidor diz)
    const expanded = new Set();   // lembretes de texto longo que o jogador abriu inteiros

    // ---------------------------------------------------------------- leitura do estado
    function mine() {
        return (((gameState && gameState.assist) || {}).seats || {})[mySeat] || {};
    }

    function on(module) {
        return !IS_SPECTATOR && mine()[module] === true;
    }

    function moduleInfo(key) {
        return (((gameState && gameState.assist) || {}).modules || []).find(item => item.key === key) || null;
    }

    function online() {
        return NET.online && socket && socket.readyState === WebSocket.OPEN;
    }

    function sheetMode() {
        return document.body.classList.contains('tq') || window.innerWidth <= 700;
    }

    function fieldOf(seat) {
        const zones = gameState && gameState.zones_data && gameState.zones_data[seat];
        return (zones && zones.battlefield) || [];
    }

    function myCard(id) {
        return fieldOf(mySeat).find(card => card.id === id) || null;
    }

    function hintOf(id) {
        return ((gameState && gameState.assist_hints) || {})[id] || {};
    }

    const remAfter = {};     // o que a tela abre depois que um lembrete e aplicado
    const remMode = {};      // modo escolhido em cada lembrete de "Choose one": {id: numero}

    // Lembrete de "Choose one" com o modo escolhido: os efeitos dele entram no lugar
    function withMode(item) {
        if (!Array.isArray(item.modes)) return item;
        const mode = item.modes[remMode[item.id]];
        return mode ? Object.assign({}, item, { fx: mode.fx || [], cond: item.cond || mode.cond, notes: (item.notes || []).concat(mode.notes || []) }) : item;
    }

    function reminders() {
        if (!gameState || !Array.isArray(gameState.assist_rem)) return [];
        // equipamento ou aura solta: o lembrete espera quieto ate ela estar em alguem (Helm of the Host)
        const links = gameState.attachments || {};
        return gameState.assist_rem.filter(item => (!item.host || links[item.obj]) && !(item.fx || []).some(effect => effect.kind === 'play_exiled' && !inExile(effect.card))).map(withMode);
    }

    function inExile(id) {
        return Object.values(gameState.zones_data || {}).some(zones => (zones.exile || []).some(card => card.id === id));
    }

    function botSeats() {
        return Object.keys(((gameState && gameState.bot) || {}).seats || {}).map(Number);
    }

    function plural(count, one, many) {
        return `${count} ${count === 1 ? one : many}`;
    }

    function text(value) {
        return UI.mana(esc(value));
    }

    function note(html, bad, icon) {
        return `<div class="ap-note${bad ? ' is-bad' : ''}">${UI.icon(icon || (bad ? 'warning-circle' : 'info'))}<div>${html}</div></div>`;
    }

    function pic(image) {
        return image ? `<img class="ap-pic" src="${esc(image)}" alt="" loading="lazy">` : '<span class="ap-pic"></span>';
    }

    function symbols(list) {
        return UI.mana((list || []).map(mana => `{${mana}}`).join(''));
    }

    function newKey() {
        return 'as' + Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
    }

    function counterLabel(kind) {
        const names = { loyalty: 'lealdade', lore: 'conhecimento', level: 'nível', time: 'tempo', fade: 'desvanecimento',
            age: 'idade', charge: 'carga', oil: 'óleo', quest: 'missão', verse: 'verso', storage: 'armazenamento',
            stun: 'atordoamento', shield: 'escudo' };
        return names[kind] || kind;
    }

    function proliferable(counters) {
        return Object.keys(counters || {}).filter(kind => Number(counters[kind]) > 0 && !kind.startsWith('marker-')).sort();
    }

    // ---------------------------------------------------------------- casca dos paineis
    function openBox(kind, state) {
        closeBox();
        if (typeof AP !== 'undefined') AP.close();
        hideContextMenu();
        hideCardHoverPreview();
        if (typeof TQ !== 'undefined' && TQ.closeSheet && kind !== 'tray') TQ.closeSheet();
        const root = document.createElement('div');
        root.className = `ap-panel as-panel as-k-${kind}`;
        root.id = 'asPanel';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', KICKER[kind]);
        const shade = document.createElement('div');
        shade.className = 'ap-shade';
        shade.addEventListener('click', () => closeBox());
        root.addEventListener('click', onClick);
        root.addEventListener('mouseover', onHover);
        root.addEventListener('mouseleave', () => mark(null));
        box = Object.assign({ kind, root, shade, key: newKey(), req: 0, loading: false, busy: false, error: '', note: '', help: false, timer: null }, state);
        document.body.appendChild(shade);
        document.body.appendChild(root);
        paint();
    }

    function closeBox() {
        stopAiming(false);
        if (!box) return;
        // lembrete que eu mesmo abri pelo menu e nao apliquei: sai junto com o painel
        const mineOpen = box.manual;
        if (mineOpen && online() && reminders().some(item => item.id === mineOpen)) sendAction('reminder_done', { id: mineOpen, all: true });
        clearTimeout(box.timer);
        box.root.remove();
        box.shade.remove();
        box = null;
        mark(null);
        drawPill();
    }

    function request(action, data) {
        if (!box) return false;
        box.req = ++reqSeq;
        const sent = sendAction(action, Object.assign({ req: box.req }, data));
        if (!sent) {
            box.loading = false;
            box.busy = false;
            box.error = 'Sem conexão: o pedido não foi enviado.';
        }
        return sent;
    }

    // A carta do painel (ou a do lembrete sob o mouse) fica marcada no campo
    function mark(id) {
        document.querySelectorAll('.card.as-mark').forEach(el => el.classList.remove('as-mark'));
        const target = id || (box && box.id);
        if (!target) return;
        document.querySelectorAll(`.player-battlefield .card[data-id="${target}"]`).forEach(el => el.classList.add('as-mark'));
    }

    function onHover(e) {
        const row = e.target.closest('[data-obj]');
        if (row) mark(row.dataset.obj);
    }

    function head(image, title, sub) {
        return `<div class="ap-head">
            ${image ? `<img class="ap-thumb" src="${esc(image)}" alt="">` : ''}
            <div class="ap-title"><div class="ap-kicker">${KICKER[box.kind]}</div>${title ? `<h3>${esc(title)}</h3>` : ''}
            ${sub ? `<div class="ap-cost">${sub}</div>` : ''}</div>
            <button type="button" class="ap-x" data-act="close" aria-label="Fechar" title="Fechar (Esc)">${UI.icon('x')}</button>
        </div>`;
    }

    // O que o modulo cobre e o que nao cobre, com as palavras do registro de modulos do servidor
    function help(key) {
        const info = moduleInfo(key);
        if (!info || !info.covers) return '';
        const open = box && box.help;
        return `<div class="as-help">
            <button type="button" class="as-link" data-act="help" aria-expanded="${!!open}">${UI.icon('question')}O que este assistente cobre</button>
            ${open ? `<p><b>Cobre:</b> ${esc(info.covers)}</p><p><b>Não cobre:</b> ${esc(info.limits || '')}</p>` : ''}
        </div>`;
    }

    function paint() {
        if (!box) return;
        const root = box.root;
        const old = root.querySelector('.ap-body');
        const scroll = old ? old.scrollTop : 0;
        const focused = document.activeElement && root.contains(document.activeElement) ? document.activeElement.dataset.act : null;
        const draw = { list: paintList, ability: paintAbility, counters: paintCounters, prolif: paintProlif, tray: paintTray, contra: paintContra }[box.kind];
        root.innerHTML = draw();
        // texto de lembrete que nao coube nas linhas: so ele ganha o "ver tudo"
        root.querySelectorAll('.as-rem-text.is-clamp').forEach(el => {
            const more = el.nextElementSibling;
            if (more && more.classList.contains('as-more')) more.hidden = el.scrollHeight <= el.clientHeight + 2;
        });
        const body = root.querySelector('.ap-body');
        if (body) body.scrollTop = box.note || box.error ? 0 : scroll;
        if (focused) {
            const again = root.querySelector(`.ap-foot [data-act="${focused}"]:not(:disabled)`);
            if (again) again.focus({ preventScroll: true });
        }
        place();
        mark(null);
    }

    function anchorRect() {
        if (box.kind === 'tray') {
            const pill = document.getElementById('asPill');
            return pill ? pill.getBoundingClientRect() : null;
        }
        const el = box.id ? document.querySelector(`.player-area.is-me .player-battlefield .card[data-id="${box.id}"]`) : null;
        return el ? el.getBoundingClientRect() : null;
    }

    // Computador: ao lado da carta (ou acima do botao dos lembretes), inteiro dentro da tela e sem
    // cobrir a carta. Celular: folha de baixo, como o Auto-Pay.
    function place() {
        const root = box.root;
        const sheet = sheetMode();
        root.classList.toggle('is-sheet', sheet);
        box.shade.classList.toggle('is-sheet', sheet);
        if (sheet) {
            root.style.left = root.style.top = root.style.bottom = '';
            return;
        }
        const rect = anchorRect();
        const width = root.offsetWidth || 396;
        const height = root.offsetHeight || 300;
        const maxLeft = window.innerWidth - width - 12;
        const maxTop = window.innerHeight - height - 12;
        let left = maxLeft;
        let top = 80;
        if (rect && box.kind === 'tray') {
            left = rect.right - width;
            top = rect.top - height - 8;
            if (top < 12) top = rect.bottom + 8;
        } else if (rect) {
            left = rect.right + 14;
            if (left > maxLeft) left = rect.left - width - 14;
            top = rect.top + rect.height / 2 - height / 2;
        }
        root.style.left = Math.round(Math.max(12, Math.min(left, maxLeft))) + 'px';
        root.style.top = Math.round(Math.max(12, Math.min(top, maxTop))) + 'px';
        root.style.bottom = 'auto';
    }

    function guard(module) {
        if (IS_SPECTATOR || !gameState || !on(module)) return false;
        if (!online()) {
            warnOffline();
            return false;
        }
        return true;
    }

    // ---------------------------------------------------------------- habilidades: lista da carta
    function abilities(id) {
        if (!guard('abilities')) return;
        const card = myCard(id);
        if (!card) {
            showToast('Essa carta não está no seu campo.');
            return;
        }
        openBox('list', { id, name: card.name || 'Carta', image: card.image_small || card.image_normal || '', rows: null, loading: true });
        request('ability_list', { object_id: id });
        paint();
    }

    function paintList() {
        let body = '';
        if (box.error) body = note(esc(box.error), true);
        else if (!box.rows) body = `<div class="ap-loading">${UI.icon('circle-notch', 'icon-spin')}<span>Lendo a carta...</span></div>`;
        else if (!box.rows.length) body = note('Esta carta não tem habilidade ativada que o assistente reconheça.');
        else {
            body = `<p class="ap-label">Qual habilidade</p>` + box.rows.map(row => `
                <button type="button" class="ap-alt as-ability" data-act="pick" data-index="${Number(row.index)}">
                    <span class="as-cost">${text(row.cost)}</span>
                    <span class="as-effect">${text(row.effect)}${row.gate ? `<small>vale no ${esc(row.gate)}</small>` : ''}</span>
                    ${UI.icon('caret-right')}
                </button>`).join('');
        }
        return `${head(box.image, box.name, '')}<div class="ap-body">${body}${help('abilities')}</div>
            <div class="ap-foot is-two"><button type="button" class="ap-btn" data-act="close">Fechar<kbd>Esc</kbd></button></div>`;
    }

    // ---------------------------------------------------------------- habilidades: previa
    function openAbility(id, index, from) {
        const card = myCard(id);
        if (!card) return;
        openBox('ability', {
            id, index, name: (from && from.name) || card.name || 'Carta', image: (from && from.image) || card.image_small || '',
            back: !!(from && from.back), request: {}, preview: null, edit: false, manualOk: false, later: new Set(), token: null,
            tokenOn: true, loading: true,
        });
        askPreview(false);
    }

    function askPreview(quiet) {
        if (!box || box.kind !== 'ability') return;
        box.quiet = !!quiet;
        if (!quiet) box.loading = true;
        request('ability_preview', Object.assign({ object_id: box.id, index: box.index }, box.request));
        paint();
    }

    function takePreview(preview) {
        box.preview = preview;
        const asked = preview.request || {};
        box.request = {
            x: asked.x || 0, sources: Array.isArray(asked.sources) ? asked.sources : null, choices: asked.choices || {},
            prefer: asked.prefer === 'few' ? 'few' : 'safe', apply: asked.apply || [], mana_pick: asked.mana_pick || {},
            mana_by_hand: asked.mana_by_hand === true, targets: asked.targets || {},
        };
        if (!(preview.manual || []).length) box.manualOk = false;
        // A ficha que o texto manda criar, quando a mesa sabe descrever exatamente uma
        // (so quando o servidor nao leu a ficha: se leu, ela ja esta entre os efeitos)
        const read = (preview.effects || []).some(effect => effect.kind === 'token');
        const tokens = !read && /\bcreates?\b/i.test(preview.effect_text || '') ? tokensFromText(preview.effect_text) : [];
        box.token = tokens.length === 1 && tokens[0].count > 0 ? tokens[0] : null;
        box.loading = false;
    }

    function change(patch) {
        if (!box || box.busy) return;
        Object.assign(box.request, patch);
        box.note = '';
        box.error = '';
        askPreview(false);
    }

    function chosenSources() {
        if (Array.isArray(box.request.sources)) return box.request.sources.slice();
        const plan = box.preview && box.preview.mana && box.preview.mana.plan;
        return plan ? plan.taps.map(tap => tap.id) : [];
    }

    const STEP_ICONS = { tap: 'arrow-clockwise', untap: 'arrow-counter-clockwise', life: 'heart', sac_self: 'skull',
        exile_self: 'prohibit', remove_counter: 'minus-circle', loyalty: 'shield-star' };

    function costRows(preview) {
        const rows = [];
        const mana = preview.mana;
        const plan = mana && mana.plan;
        if (plan && Object.keys(plan.pool_used || {}).length) {
            rows.push(`<li class="ap-tap"><span class="ap-pic is-pool">${UI.icon('drop')}</span>
                <div class="ap-tap-text"><b>Reserva de mana</b><span>usar ${symbols(Object.keys(plan.pool_used).reduce((all, kind) => all.concat(Array(plan.pool_used[kind]).fill(kind)), []))}</span></div></li>`);
        }
        ((plan && plan.taps) || []).forEach(tap => {
            const hurt = tap.damage || tap.life ? `<span class="ap-hurt">custa ${Number(tap.damage || 0) + Number(tap.life || 0)} de vida</span>` : '';
            rows.push(`<li class="ap-tap" data-obj="${esc(tap.id)}">${pic(tap.image)}
                <div class="ap-tap-text"><b>${esc(tap.name)}</b><span>virar para gerar ${symbols(tap.mana)}</span>${hurt}
                ${tap.warn ? `<span class="ap-warn">${esc(tap.warn)}</span>` : ''}</div></li>`);
        });
        (preview.steps || []).forEach(step => {
            rows.push(`<li class="ap-tap"><span class="ap-pic is-pool${step.kind === 'life' ? ' is-life' : ''}">${UI.icon(STEP_ICONS[step.kind] || 'check')}</span>
                <div class="ap-tap-text"><b>${esc(step.text.charAt(0).toUpperCase() + step.text.slice(1))}</b></div></li>`);
        });
        if (!rows.length && !(preview.manual || []).length) rows.push('<li class="ap-tap"><div class="ap-tap-text"><span>Nada a pagar: o custo é zero.</span></div></li>');
        let html = rows.length ? `<div><p class="ap-label">Ao confirmar, a mesa paga</p><div class="ap-box"><ul class="ap-taps">${rows.join('')}</ul></div></div>` : '';
        if (preview.x_needed) {
            html += `<div class="ap-box"><div class="ap-line"><span>Valor de X</span><span class="ap-step">
                <button type="button" class="ap-mini" data-act="x" data-step="-1" ${preview.x > 0 ? '' : 'disabled'} aria-label="X: menos 1">${UI.icon('minus')}</button>
                <b>${Number(preview.x)}</b>
                <button type="button" class="ap-mini" data-act="x" data-step="1" ${preview.x < 99 ? '' : 'disabled'} aria-label="X: mais 1">${UI.icon('plus')}</button>
            </span></div></div>`;
        }
        return html;
    }

    function manaTrouble(preview) {
        const mana = preview.mana;
        if (box.request.mana_by_hand) {
            return `<button type="button" class="ap-alt" data-act="byhand" data-on="0">${UI.icon('magic-wand')}<span>Deixar a mesa pagar a mana<small>hoje ${text(preview.mana_cost)} fica por sua conta</small></span></button>`;
        }
        if (!mana) return '';
        const plan = mana.plan;
        let why = '';
        if (mana.manual) why = esc(mana.manual.text);
        else if (!plan || !plan.payable) {
            const missing = plan ? UI.mana((plan.missing || []).join('')) : '';
            why = plan && plan.exhaustive === false ? 'Há fontes diferentes demais na mesa para a mesa calcular este pagamento.'
                : `Falta ${missing || 'mana'} nas suas fontes desviradas.`;
            const blind = (preview.unrecognized || []).concat(preview.partial || []);
            if (blind.length) why += ` A mesa não usa sozinha: <b>${esc(blind.join(', '))}</b>.`;
        } else if ((mana.invalid_sources || []).length) why = 'Uma das fontes escolhidas não pode ser usada agora.';
        if (!why) return '';
        return note(`<b>A mesa não paga esta mana sozinha.</b> ${why}`, true)
            + `<button type="button" class="ap-alt" data-act="byhand" data-on="1">${UI.icon('hand-palm')}<span>Vou pagar a mana à mão<small>vire as fontes você mesmo; a mesa cuida do resto do custo</small></span></button>`;
    }

    function sourceRows(preview) {
        const mana = preview.mana;
        if (!mana || !mana.sources || !mana.sources.length) return note('Nenhuma permanente sua foi reconhecida como fonte de mana.');
        const chosen = new Set(chosenSources());
        const used = {};
        ((mana.plan && mana.plan.taps) || []).forEach(tap => { used[tap.id] = tap.option; });
        const rows = mana.sources.map(source => {
            const usable = !source.tapped && source.options.length > 0;
            const active = chosen.has(source.id) && usable;
            let state = '';
            if (source.tapped) state = '<span class="ap-dim">já virada</span>';
            else if (!source.options.length) state = `<span class="ap-dim">${esc(source.blocked || 'não paga este custo')}</span>`;
            const options = usable ? source.options.map(option => {
                const lit = active && used[source.id] === option.i;
                const hurt = option.damage || option.life;
                return `<button type="button" class="ap-mini${lit ? ' is-on' : ''}${hurt ? ' is-hurt' : ''}" data-act="opt" data-id="${esc(source.id)}" data-option="${Number(option.i)}"
                    aria-pressed="${lit}" title="${hurt ? 'essa mana custa vida' : 'gerar esta mana'}">${symbols(option.mana)}</button>`;
            }).join('') : '';
            return `<li class="ap-tap${usable ? '' : ' is-off'}" data-obj="${esc(source.id)}">
                <button type="button" class="ap-check${active ? ' is-on' : ''}" data-act="src" data-id="${esc(source.id)}" ${usable ? '' : 'disabled'}
                    aria-pressed="${active}" aria-label="${active ? 'Tirar' : 'Usar'} ${esc(source.name)}">${UI.icon('check')}</button>
                ${pic(source.image)}
                <div class="ap-tap-text"><b>${esc(source.name)}</b>${state}${options ? `<div class="ap-opts">${options}</div>` : ''}
                ${source.warn ? `<span class="ap-warn">${esc(source.warn)}</span>` : ''}</div></li>`;
        }).join('');
        return `<div><p class="ap-label">Suas fontes de mana: marque as que vai virar</p><div class="ap-box"><ul class="ap-taps">${rows}</ul></div></div>`
            + (mana.mode === 'custom' ? `<button type="button" class="ap-alt" data-act="suggest">${UI.icon('magic-wand')}<span>Voltar à sugestão da mesa</span></button>` : '');
    }

    // Jogadores entre os quais escolher o de um efeito ("target opponent loses 2 life")
    function seatNick(seat) {
        const player = (gameState.players || []).find(entry => entry.seat_position === seat);
        return player ? (seat === mySeat ? 'Você' : player.nickname) : 'Jogador';
    }

    function playerChips(seats, chosen, act, attrs) {
        return `<div class="ap-opts as-who">${seats.map(seat =>
            `<button type="button" class="ap-mini${seat === chosen ? ' is-on' : ''}" data-act="${act}" ${attrs} data-seat="${Number(seat)}" aria-pressed="${seat === chosen}">${esc(seatNick(seat))}</button>`).join('')}</div>`;
    }

    // O jogador escolhe uma carta para este efeito? ("creatures you control get +1/+1" vale para todas)
    function picks(effect) {
        return !!effect.aim && effect.word !== 'all' && effect.kind !== 'people' && effect.aim !== 'that target';
    }

    // ---------------------------------------------------------------- escolher o alvo na mesa
    // Efeito em uma carta ("destroy target artifact"): o servidor manda as cartas que podem ser o alvo. O painel
    // mostra as miniaturas delas e o botao "Escolher na mesa", que esconde o painel e deixa tocar na carta.
    let aiming = null;       // {ids: Set, pick: fn(id), text}

    function cardChips(cards, chosen, act, attrs) {
        const onField = cards.some(card => fieldOf(card.seat).some(entry => entry.id === card.id));
        const now = cards.find(card => card.id === chosen);
        const rows = cards.map(card => `<button type="button" class="as-aim${card.id === chosen ? ' is-on' : ''}${card.warn ? ' is-warn' : ''}" data-act="${act}" ${attrs} data-card="${esc(card.id)}" data-obj="${esc(card.id)}"
            aria-pressed="${card.id === chosen}" title="${esc(card.name)}${card.warn ? ': ' + esc(card.warn) : ''}">
            ${card.image ? `<img src="${esc(card.image)}" alt="" loading="lazy">` : '<i></i>'}
            <b>${esc(card.name)}</b><span>${esc(card.seat === mySeat ? 'sua' : seatNick(card.seat))}</span></button>`).join('');
        return `${onField ? `<button type="button" class="ap-mini as-aim-go" data-act="aim" data-for="${act}" ${attrs}>${UI.icon('crosshair')}Escolher na mesa</button>` : ''}
            <div class="as-aims">${rows}</div>${now && now.warn ? `<span class="ap-warn">${esc(now.warn)}</span>` : ''}`;
    }

    function markAims() {
        document.querySelectorAll('.card.as-can').forEach(el => el.classList.remove('as-can'));
        if (!aiming) return;
        document.querySelectorAll('.player-battlefield .card[data-id]').forEach(el => { if (aiming.ids.has(el.dataset.id)) el.classList.add('as-can'); });
    }

    function startAiming(cards, label, pick) {
        if (!box || !cards.length) return;
        stopAiming(false);
        aiming = { ids: new Set(cards.map(card => card.id)), pick };
        box.root.hidden = box.shade.hidden = true;
        document.body.classList.add('as-aiming');
        const banner = document.createElement('div');
        banner.className = 'attach-banner as-aim-banner';
        banner.innerHTML = `${UI.icon('crosshair')}<span></span><button type="button">Voltar</button>`;
        banner.querySelector('span').textContent = `Toque na carta: ${label}`;
        banner.querySelector('button').addEventListener('click', e => { e.stopPropagation(); stopAiming(true); });
        document.body.appendChild(banner);
        markAims();
        // Celular mostra um jogador por vez: se nenhum alvo esta a vista, vai para a mesa de quem tem um
        const lit = [...document.querySelectorAll('.card.as-can')];
        const area = lit.length && !lit.some(el => el.offsetParent) && lit[0].closest('.player-area');
        if (area && typeof TQ !== 'undefined' && TQ.setView) { TQ.setView(Number(area.dataset.seat)); markAims(); }
    }

    function stopAiming(back) {
        if (!aiming) return;
        aiming = null;
        document.body.classList.remove('as-aiming');
        document.querySelectorAll('.as-aim-banner').forEach(el => el.remove());
        markAims();
        if (box) {
            box.root.hidden = box.shade.hidden = false;
            if (back) paint();
        }
    }

    // So o toque em uma carta do campo e da escolha: o resto da tela (trocar de jogador, rolar) segue como sempre
    document.addEventListener('click', function (e) {
        if (!aiming || !e.target.closest) return;
        const el = e.target.closest('.player-battlefield .card[data-id]');
        if (!el) return;
        e.preventDefault();
        e.stopPropagation();
        if (!aiming.ids.has(el.dataset.id)) return showToast('Essa carta não pode ser o alvo deste efeito.');
        const pick = aiming.pick;
        stopAiming(false);
        pick(el.dataset.id);
    }, true);

    // "destruir o alvo (artefato)" -> "destruir Sol Ring"
    function onCard(label, name) {
        return label.replace(/ (?:no alvo \([^)]*\)|a qualquer alvo)/, () => ` em ${name}`).replace(/o alvo \([^)]*\)/, () => name);
    }

    // Pede ao servidor as cartas que podem ser o alvo dos lembretes abertos na lista
    let aimTimer = null;
    function askReminderCards() {
        clearTimeout(aimTimer);
        aimTimer = setTimeout(() => {
            if (!box || box.kind !== 'tray' || !online()) return;
            reminders().filter(item => (item.fx || []).some(effect => picks(effect) && !effect.card)).slice(0, 12)
                .forEach(item => sendAction('reminder_targets', Object.assign({ id: item.id }, item.modes ? { mode: remMode[item.id] } : {})));
        }, 120);
    }

    function aimCards(item, position) {
        return ((remCards[item.id] || {})[position]) || [];
    }

    // Quem pode ser o jogador do efeito de um lembrete (a mesma conta que o servidor refaz ao aplicar)
    function reminderChoices(item, effect) {
        const alive = (gameState.players || []).filter(player => player.is_alive).map(player => player.seat_position);
        if (!effect.who) return [];
        if (effect.who === 'that') return alive.includes(item.ev) ? [item.ev] : [];
        if (effect.who === 'opponent') return alive.filter(seat => seat !== mySeat);
        return alive;
    }

    // "add one mana of any color" num gatilho: a cor e sempre do jogador
    function choosesMana(effect) {
        return effect.kind === 'mana' && (effect.options || []).length > 1;
    }

    // {posicao: assento} dos efeitos do lembrete que pedem jogador; null enquanto faltar escolher algum
    function reminderTargets(item) {
        const picked = remTargets[item.id] || {};
        const out = {};
        let missing = false;
        let broken = false;
        let rest = 0;       // efeitos que se aplicam sem alvo, ou com o alvo ja escolhido
        (item.fx || []).forEach((effect, position) => {
            if (effect.client || effect.hand) return;
            // "If you do": sem o efeito de antes, este tambem fica de fora
            if (effect.linked && broken) return;
            if (effect.aim === 'that target') return;      // segue a carta escolhida no efeito de antes
            broken = false;
            if (choosesMana(effect) && remMana[item.id] === undefined) { missing = true; return; }
            if ((!effect.who && !picks(effect)) || effect.card) { rest += 1; return; }
            const choices = reminderChoices(item, effect);
            const valid = choices.includes(picked[position]) || aimCards(item, position).some(card => card.id === picked[position]);
            const chosen = valid ? picked[position] : (choices.length === 1 && !picks(effect) ? choices[0] : null);
            if (chosen !== null) { out[position] = chosen; rest += 1; }
            // "up to one", "you may": sem alvo escolhido, so este efeito fica de fora
            else if (!picks(effect) || !(effect.optional || /^up to/.test(effect.aim))) missing = true;
            else broken = true;
        });
        return missing || !rest ? null : out;
    }

    // ---------------------------------------------------------------- busca guiada na biblioteca
    // "Search your library for a basic land card, put it onto the battlefield tapped, then shuffle":
    // a mesa abre a biblioteca de sempre so com o que serve, diz o que buscar e, ao tocar na carta, oferece
    // o destino certo. Nunca prende: "Ver tudo" mostra o resto e as acoes de sempre continuam la.
    let searching = null;     // {from, word, most, dest, left, text, all}
    let searchHooked = false;

    // A carta serve para a busca? Le so a linha de tipo (o texto "basic land" de Evolving Wilds nao conta)
    function searchFits(card) {
        const line = String(card.type_line || '').split(' // ')[0];
        const words = line.replace('\u2014', ' ').split(/\s+/);
        if (searching.most >= 0 && cardManaValue(card) > searching.most) return false;
        let want = searching.word;
        if (want === 'card') return true;
        if (/^basic /.test(want)) {
            if (!words.includes('Basic') || !words.includes('Land')) return false;
            want = want.slice(6);
            if (want === 'land') return true;
        }
        return want.split(/, or |,? or |, /).some(name => words.includes(name.charAt(0).toUpperCase() + name.slice(1)));
    }

    function searchDest() {
        return { hand: 'Pôr na mão', battlefield: 'Pôr no campo', tapped: 'Pôr no campo virada', top: 'Embaralhar e pôr no topo' }[searching.dest] || 'Pôr no campo';
    }

    function drawSearchBanner() {
        const modal = document.querySelector('#libraryViewerModal .modal-content');
        let bar = document.getElementById('asSearch');
        if (!searching || !modal) {
            if (bar) bar.remove();
            return;
        }
        if (!bar) {
            bar = document.createElement('div');
            bar.id = 'asSearch';
            bar.className = 'as-search';
            bar.addEventListener('click', e => {
                if (!e.target.closest('[data-as="all"]')) return;
                searching.all = !searching.all;
                renderLibraryViewer();
                drawSearchBanner();
            });
            modal.insertBefore(bar, document.getElementById('libraryViewerTools'));
        }
        const left = searching.left > 1 ? ` Faltam ${searching.left}.` : '';
        bar.innerHTML = `${UI.icon('magnifying-glass')}<div><b>Busca de ${esc(searching.from)}</b>
            <span>${esc(searching.text.charAt(0).toUpperCase() + searching.text.slice(1))}. Toque na carta e escolha “${esc(searchDest())}”.${left}</span></div>
            ${searching.word === 'card' ? '' : `<button type="button" class="ap-mini" data-as="all">${searching.all ? 'Só as que servem' : 'Ver tudo'}</button>`}`;
    }

    function searchPick(cardId) {
        if (!searching) return;
        const dest = searching.dest;
        // o lembrete que so pedia a busca sai da lista com a primeira carta escolhida
        if (searching.rem) sendAction('reminder_done', { id: searching.rem.id, n: searching.rem.n });
        searching.rem = null;
        if (dest === 'top') {
            // "then shuffle and put that card on top": fechar embaralha, e so depois a carta sobe
            closeModal();
            closeLibraryViewer();
            sendAction('put_top', { object_id: cardId });
            return;
        }
        moveFromLibrary(cardId, dest === 'hand' ? 'hand' : 'battlefield');
        if (dest === 'tapped') sendAction('tap_card', { object_id: cardId });
        searching.left -= 1;
        if (searching.left > 0 && libraryViewerCards.some(searchFits)) return drawSearchBanner();
        closeLibraryViewer();      // fecha e embaralha, como o texto manda
    }

    function hookSearch() {
        if (searchHooked) return true;
        if (![window.showLibraryViewerModal, window.showLibraryCardActions, window.closeLibraryViewer, window.moveFromLibrary,
            window.organizeForViewer, window.cardManaValue].every(fn => typeof fn === 'function')) return false;
        searchHooked = true;
        const open = window.showLibraryViewerModal;
        window.showLibraryViewerModal = function () {
            open.apply(this, arguments);
            if (searching) drawSearchBanner();
        };
        // so as cartas que servem, antes do filtro e da ordem que o jogador escolher nas ferramentas da janela
        const organize = window.organizeForViewer;
        window.organizeForViewer = function (cards, kind) {
            const narrow = searching && kind === 'library' && !searching.all;
            return organize.call(this, narrow ? cards.filter(searchFits) : cards, kind);
        };
        const actions = window.showLibraryCardActions;
        window.showLibraryCardActions = function (cardId) {
            actions.apply(this, arguments);
            const holder = document.getElementById('modalActions');
            if (!searching || !holder) return;
            const go = document.createElement('button');
            go.type = 'button';
            go.className = 'action-btn as-search-go';
            go.innerHTML = `${UI.icon('magnifying-glass')}<span>${esc(searchDest())} (busca de ${esc(searching.from)})</span>`;
            go.addEventListener('click', () => searchPick(cardId));
            holder.insertBefore(go, holder.firstChild);
        };
        const close = window.closeLibraryViewer;
        window.closeLibraryViewer = function () {
            searching = null;
            drawSearchBanner();
            return close.apply(this, arguments);
        };
        return true;
    }

    function startSearch(effect, from, rem) {
        if (!online()) return;
        if (!hookSearch()) {
            showToast(`Agora é com você: ${effect.text}.`);
            return;
        }
        searching = { from: from || 'carta', word: effect.word || 'card', dest: effect.dest || 'battlefield', rem: rem || null,
            most: Number.isInteger(effect.most) ? effect.most : -1, all: false, left: Math.max(1, Number(effect.amount) || 1), text: effect.text || '' };
        sendAction('view_library');
    }

    function tokenLabel(token) {
        const size = token.power !== '' ? ` ${token.power}/${token.toughness}` : '';
        return `${token.count > 1 ? token.count + 'x ' : ''}${token.name}${size}`;
    }

    function effectRows(preview) {
        const rows = [];
        const applied = new Set(box.request.apply || []);
        (preview.effects || []).forEach(effect => {
            if (effect.hand) {
                // quem faz e o jogador (descartar: ele escolhe a carta); a mesa so lembra
                rows.push(`<li class="ap-tap as-hand">
                    <span class="ap-pic is-pool">${UI.icon('hand')}</span>
                    <div class="ap-tap-text"><b>${esc(effect.text.charAt(0).toUpperCase() + effect.text.slice(1))}</b><span class="ap-dim">a mesa lembra você depois de confirmar</span></div></li>`);
                return;
            }
            // vidência e proliferar: a tela abre a janela de sempre depois da confirmação
            const scry = !!effect.client;
            const active = scry ? !box.later.has(effect.i) : applied.has(effect.i);
            let extra = '';
            if (effect.kind === 'mana' && (effect.options || []).length > 1) {
                // mana que o texto nao diz qual e ("da cor escolhida"): a tela nao marca nenhuma por conta propria
                const now = effect.pick === null || effect.pick === undefined ? -1 : Number(effect.pick);
                extra = `${now < 0 && active ? '<span class="as-ask">Escolha a mana:</span>' : ''}<div class="ap-opts">${effect.options.map((option, position) =>
                    `<button type="button" class="ap-mini${position === now ? ' is-on' : ''}" data-act="pickmana" data-effect="${Number(effect.i)}" data-option="${position}" aria-pressed="${position === now}">${symbols(option)}</button>`).join('')}</div>`;
            }
            if (picks(effect)) {
                const cards = effect.cards || [];
                const asks = applied.has(effect.i) && (effect.target === null || effect.target === undefined);
                const attrs = `data-effect="${Number(effect.i)}"`;
                extra = cards.length || effect.choices.length
                    ? `${asks ? '<span class="as-ask">Escolha o alvo:</span>' : ''}${effect.choices.length ? playerChips(effect.choices, effect.target, 'picktarget', attrs) : ''}${cards.length ? cardChips(cards, effect.target, 'picktarget', attrs) : ''}`
                    : '<span class="ap-dim">não há carta que possa ser o alvo agora</span>';
            } else if (Array.isArray(effect.choices)) {
                // efeito em um jogador: quem? (um so possivel ja vem escolhido)
                const asks = applied.has(effect.i) && (effect.target === null || effect.target === undefined);
                extra = effect.choices.length
                    ? `${asks ? '<span class="as-ask">Toque no jogador:</span>' : ''}${playerChips(effect.choices, effect.target, 'picktarget', `data-effect="${Number(effect.i)}"`)}`
                    : '<span class="ap-dim">não há jogador que possa ser o alvo</span>';
            }
            const label = !scry ? effect.text : (effect.kind === 'search' ? `${effect.text}: abrir a biblioteca já filtrada`
                : `${effect.text}: abrir a janela de ${effect.kind === 'scry' ? 'vidência' : (effect.kind === 'surveil' ? 'escolha' : 'proliferar')}`);
            const may = effect.optional ? '<span class="ap-dim">o texto diz “você pode”</span>' : '';
            rows.push(`<li class="ap-tap">
                <button type="button" class="ap-check${active ? ' is-on' : ''}" data-act="${scry ? 'scry' : 'apply'}" data-effect="${Number(effect.i)}" aria-pressed="${!!active}" aria-label="${esc(label)}">${UI.icon('check')}</button>
                <div class="ap-tap-text"><b>${esc(label.charAt(0).toUpperCase() + label.slice(1))}</b>${may}${extra}</div></li>`);
        });
        if (box.token) {
            rows.push(`<li class="ap-tap">
                <button type="button" class="ap-check${box.tokenOn ? ' is-on' : ''}" data-act="token" aria-pressed="${!!box.tokenOn}" aria-label="Criar a ficha">${UI.icon('check')}</button>
                <div class="ap-tap-text"><b>Criar a ficha ${esc(tokenLabel(box.token))}</b></div></li>`);
        }
        if (!rows.length) return '';
        const cond = preview.conditional ? '<p class="as-cond">O texto tem uma condição (“se...”): confira antes de aplicar.</p>' : '';
        return `<div><p class="ap-label">Aplicar junto, ao confirmar</p><div class="ap-box"><ul class="ap-taps">${rows.join('')}</ul></div>${cond}</div>`;
    }

    function abilityBody() {
        const preview = box.preview;
        if (!preview) {
            return box.error ? note(esc(box.error), true)
                : `<div class="ap-loading">${UI.icon('circle-notch', 'icon-spin')}<span>Lendo a habilidade...</span></div>`;
        }
        let html = '';
        if (box.note) html += note(esc(box.note), false, 'arrows-clockwise');
        if (box.error) html += note(esc(box.error), true);
        (preview.problems || []).forEach(item => { html += note(`<b>${esc(item)}</b>`, true); });
        const extras = (preview.notes || []).map(item => `<span class="ap-dim">${esc(item)}</span>`).join('')
            + (preview.gate ? `<span class="ap-warn">só vale no ${esc(preview.gate)}: confira os marcadores de nível</span>` : '');
        html += `<div><p class="ap-label">Efeito${preview.word && preview.kind !== 'keyword' ? ` · ${esc(preview.word)}` : ''}</p>
            <div class="ap-box as-text"><p>${text(preview.effect_shown || preview.effect_text)}</p>${extras}</div></div>`;
        if (box.edit && preview.mana && !box.request.mana_by_hand) html += sourceRows(preview);
        else html += costRows(preview);
        html += manaTrouble(preview);
        if ((preview.manual || []).length) {
            html += `<div><p class="ap-label">Esta parte do custo é com você</p><div class="ap-box"><ul class="ap-taps">
                <li class="ap-tap"><button type="button" class="ap-check${box.manualOk ? ' is-on' : ''}" data-act="manualok" aria-pressed="${!!box.manualOk}" aria-label="Já paguei à mão">${UI.icon('check')}</button>
                <div class="ap-tap-text"><b>Já paguei à mão</b>${preview.manual.map(item => `<span>${text(item)}</span>`).join('')}</div></li></ul></div></div>`;
        }
        html += effectRows(preview);
        if (!(preview.effects || []).length && !box.token) {
            const paid = (preview.steps || []).length || (preview.mana && !box.request.mana_by_hand);
            html += note(paid ? 'A mesa paga o custo e anuncia o efeito no registro. Resolver o efeito (alvo, escolhas) é com você, como sempre.'
                : 'A mesa só anuncia a ativação no registro. Pagar este custo e resolver o efeito é com você, como sempre.');
        }
        if (preview.life_loss) {
            html += `<div class="ap-sum"><span class="ap-k">Vida</span><span class="ap-v is-bad">−${Number(preview.life_loss)} <small>(${Number(preview.life)} → ${Number(preview.life_after)})</small></span>
                ${preview.lethal ? '<ul class="ap-effects"><li><b>Você fica sem vida e sai da partida.</b></li></ul>' : ''}</div>`;
        }
        (preview.warnings || []).forEach(item => { html += note(esc(item.charAt(0).toUpperCase() + item.slice(1)) + '.'); });
        if ((preview.held || []).length && preview.mana) {
            html += note(`<b>${esc(preview.held.join(', '))}</b> no campo pode ter desligado uma fonte sua, e a mesa não sabe qual: confira as fontes em “Alterar pagamento”.`, true);
        }
        return html + help('abilities');
    }

    // Efeito marcado para aplicar que pede um jogador e ainda nao tem
    // mana que so o jogador sabe qual e, ainda sem escolha
    function missingMana() {
        const applied = new Set((box.request && box.request.apply) || []);
        return !!box.preview && (box.preview.effects || []).some(effect => effect.kind === 'mana' && effect.pick === null && applied.has(effect.i));
    }

    function missingTarget() {
        const preview = box.preview;
        if (missingMana()) return true;
        const applied = new Set((box.request && box.request.apply) || []);
        return !!preview && (preview.effects || []).some(effect => Array.isArray(effect.choices) && (effect.choices.length || (effect.cards || []).length)
            && applied.has(effect.i) && (effect.target === null || effect.target === undefined));
    }

    function abilityReady() {
        const preview = box.preview;
        return !!preview && preview.payable && !box.loading && !box.busy && (!(preview.manual || []).length || box.manualOk)
            && !missingTarget();
    }

    function paintAbility() {
        const preview = box.preview;
        const cost = preview ? `<span>Custo ${text(preview.cost_shown || preview.cost_text)}</span>` : '';
        const lock = box.busy ? 'disabled' : '';
        const canEdit = preview && preview.mana && !preview.mana.manual && !box.request.mana_by_hand;
        return `${head(box.image, box.name, cost)}<div class="ap-body">${abilityBody()}</div>
            <div class="ap-foot">
                <button type="button" class="ap-btn is-main" data-act="confirm" ${abilityReady() ? '' : 'disabled'}>${UI.icon(box.busy ? 'circle-notch' : 'lightning', box.busy ? 'icon-spin' : '')}<span>${box.busy ? 'Ativando...' : (missingTarget() ? (missingMana() ? 'Escolha a mana' : 'Escolha o alvo do efeito') : 'Confirmar e ativar')}</span>${box.busy || missingTarget() ? '' : '<kbd>Enter</kbd>'}</button>
                ${canEdit ? `<button type="button" class="ap-btn" data-act="edit" ${lock} aria-pressed="${box.edit}">${box.edit ? 'Ver o resumo' : 'Alterar pagamento'}</button>` : ''}
                ${box.back ? `<button type="button" class="ap-btn" data-act="back" ${lock}>Outra habilidade</button>` : ''}
                <button type="button" class="ap-btn" data-act="close" title="Cancelar (Esc)">Cancelar</button>
            </div>`;
    }

    function confirmAbility() {
        if (!box || box.kind !== 'ability' || !abilityReady()) return;
        const preview = box.preview;
        const go = lethalOk => {
            if (!box || box.busy) return;
            box.busy = true;      // o botao trava ja: um segundo clique nao manda outro pedido
            box.note = '';
            box.error = '';
            const data = Object.assign({
                object_id: box.id, index: box.index, rev: preview.rev, sig: preview.sig, key: box.key,
                manual_ok: box.manualOk === true, lethal_ok: lethalOk,
            }, box.request);
            if (box.token && box.tokenOn) {
                const token = box.token;
                data.token = { token_name: token.name, token_type: token.type, token_power: token.power, token_toughness: token.toughness,
                    token_colors: token.colors, token_abilities: token.abilities, count: Math.min(token.count, 20), is_tapped: token.tapped, row: token.row };
            }
            request('ability_confirm', data);
            paint();
        };
        if (preview.lethal) {
            asking = true;
            askConfirm('Pagar e ficar sem vida?',
                `Este custo tira ${preview.life_loss} de vida: você fica com ${preview.life_after} e sai da partida.`,
                'Ativar assim mesmo', true).then(ok => {
                setTimeout(() => { asking = false; }, 0);
                if (ok) go(true);
            });
            return;
        }
        go(false);
    }

    function onAbilityResult(action, result) {
        if (!box || result.req !== box.req) return;
        if (action === 'ability_list') {
            if (box.kind !== 'list') return;
            box.loading = false;
            if (!result.success) return failed(result);
            box.rows = result.abilities || [];
            box.name = result.name || box.name;
            box.image = result.image || box.image;
            if (box.rows.length === 1) openAbility(box.id, box.rows[0].index, { name: box.name, image: box.image, back: false });
            else paint();
            return;
        }
        if (box.kind !== 'ability') return;
        if (action === 'ability_preview') {
            if (!result.success) {
                if (result.code === 'gone' || result.code === 'off') return failed(result);
                box.loading = false;
                box.error = result.error || 'Não foi possível ler a habilidade.';
                paint();
                return;
            }
            const before = box.preview && box.preview.sig;
            takePreview(result.preview);
            box.error = '';
            if (box.quiet && before && before !== result.preview.sig) box.note = 'A mesa mudou: a prévia foi refeita.';
            paint();
            return;
        }
        // ability_confirm
        if (result.success) {
            const done = result.activated || {};
            const skipped = box.later;
            const box_name = box.name;
            const wanted = (box.preview.effects || []).filter(effect => effect.client && !skipped.has(effect.i));
            closeBox();
            if (done.after === 'attach' && done.object_id) startAttach(done.object_id);
            runClient(wanted, done.name || box_name);
            const said = (done.told || []).concat((done.hand || []).length ? [`Agora é com você: ${done.hand.join(' e ')}`] : []);
            if (said.length) showToast(said.map(line => line.charAt(0).toUpperCase() + line.slice(1)).join('. ') + '.');
            return;
        }
        box.busy = false;
        if (result.code === 'duplicate') return closeBox();
        if (result.code === 'gone' || result.code === 'off') return failed(result);
        if (result.preview) takePreview(result.preview);
        if (result.code === 'stale') {
            box.note = 'A mesa mudou antes da confirmação. Nada foi feito: confira de novo.';
            box.error = '';
        } else box.error = result.error || 'Não foi possível concluir. Nada foi alterado.';
        box.key = result.code === 'failed' ? newKey() : box.key;
        paint();
    }

    // ---------------------------------------------------------------- surveil
    // A janela de vidência de sempre, com o cemitério no lugar do fundo da biblioteca
    let surveilHooked = false;
    let surveiling = '';       // '' | 'asked' | 'open'

    function surveil(count) {
        if (!hookSurveil()) return sendAction('look_top', { count });
        surveiling = 'asked';
        sendAction('scry', { count, surveil: true });
    }

    function drawSurveil() {
        const label = document.querySelector('#scryBottom > span');
        const open = surveiling === 'open';
        document.body.classList.toggle('as-surveil', open);
        if (open) document.getElementById('scryTitle').textContent = 'Surveil: topo ou cemitério';
        if (label) label.innerHTML = `${UI.icon(open ? 'skull' : 'arrow-down', 'icon-sm')} ${open ? 'Cemitério' : 'Fundo'}`;
    }

    function hookSurveil() {
        if (surveilHooked) return true;
        if (![window.showScryModal, window.confirmScry, window.closeScryModal].every(fn => typeof fn === 'function')) return false;
        surveilHooked = true;
        const show = window.showScryModal;
        window.showScryModal = function () {
            show.apply(this, arguments);
            surveiling = surveiling === 'asked' ? 'open' : '';
            drawSurveil();
        };
        const confirm = window.confirmScry;
        window.confirmScry = function () {
            if (surveiling !== 'open') return confirm.apply(this, arguments);
            const ids = where => Array.from(document.querySelectorAll(`#${where} .card`)).map(el => el.dataset.id);
            const top = ids('scryTopCards');
            if (top.length) sendAction('reorder_scry', { order: top.map(id => ({ id, position: 'top' })) });
            ids('scryBottomCards').forEach(id => sendAction('move_card', { object_id: id, zone: 'graveyard' }));
            window.closeScryModal();
        };
        const close = window.closeScryModal;
        window.closeScryModal = function () {
            close.apply(this, arguments);
            surveiling = '';
            drawSurveil();
        };
        return true;
    }

    // Efeitos que a tela resolve com as janelas de sempre
    function runClient(effects, name) {
        effects.forEach(effect => {
            if (effect.kind === 'scry') sendAction('scry', { count: Number(effect.amount) || 1 });
            else if (effect.kind === 'surveil') surveil(Number(effect.amount) || 1);
            else if (effect.kind === 'search') { closeBox(); startSearch(effect, name); }
            else if (effect.kind === 'proliferate') proliferate();
        });
    }

    function failed(result) {
        closeBox();
        showToast(result.error || 'Não foi possível concluir.');
    }

    // ---------------------------------------------------------------- marcadores da carta
    function counters(id) {
        if (!guard('counters')) return;
        const card = myCard(id);
        if (!card) {
            showToast('Essa carta não está no seu campo.');
            return;
        }
        openBox('counters', { id, name: card.name || 'Carta', image: card.image_small || card.image_normal || '', rows: null, loading: true });
        request('counter_list', { object_id: id });
        paint();
    }

    function amountOf(key, fallback) {
        const value = Number(amounts[key]);
        return value > 0 ? Math.min(99, value) : Math.max(1, Number(fallback) || 1);
    }

    function stepper(key, value) {
        return `<span class="ap-step">
            <button type="button" class="ap-mini" data-act="amount" data-key="${esc(key)}" data-step="-1" ${value > 1 ? '' : 'disabled'} aria-label="Menos 1">${UI.icon('minus')}</button>
            <b>${Number(value)}</b>
            <button type="button" class="ap-mini" data-act="amount" data-key="${esc(key)}" data-step="1" ${value < 99 ? '' : 'disabled'} aria-label="Mais 1">${UI.icon('plus')}</button>
        </span>`;
    }

    function putLabel(amount, counter) {
        const many = Math.abs(amount) === 1 ? '' : 'es';
        return amount > 0 ? `Pôr ${amount} marcador${many} de ${counterLabel(counter)}` : `Tirar ${Math.abs(amount)} marcador${many} de ${counterLabel(counter)}`;
    }

    function paintCounters() {
        let body = '';
        if (box.error) body += note(esc(box.error), true);
        if (!box.rows) body += `<div class="ap-loading">${UI.icon('circle-notch', 'icon-spin')}<span>Lendo a carta...</span></div>`;
        else if (!box.rows.length) body += note('Nenhum marcador a sugerir para esta carta agora. Os marcadores à mão continuam no menu da carta.');
        else {
            body += `<p class="ap-label">Sugestões do texto da carta</p><div class="ap-box"><ul class="ap-taps">` + box.rows.map(row => {
                const key = `${box.id}:${row.key}`;
                const empty = row.amount < 0 && row.have <= 0;
                const amount = row.ask ? amountOf(key, 1) : row.amount;
                const label = row.chapter ? `Avançar para o capítulo ${ROMAN[row.chapter] || row.chapter}` : putLabel(amount, row.counter);
                return `<li class="ap-tap as-sug">
                    <div class="ap-tap-text"><b>${esc(row.label.charAt(0).toUpperCase() + row.label.slice(1))}</b>
                    ${row.text ? `<span>${text(row.text)}</span>` : ''}
                    <span class="ap-dim">tem ${Number(row.have)} agora${row.check ? ' · o texto tem uma condição: confira' : ''}</span>
                    <div class="as-acts">${row.ask ? stepper(key, amount) : ''}
                        <button type="button" class="ap-btn as-go" data-act="sug" data-key="${esc(row.key)}" ${empty || box.busy ? 'disabled' : ''}>${UI.icon(amount > 0 ? 'plus-circle' : 'minus-circle')}<span>${esc(empty ? 'Sem marcador para tirar' : label)}</span></button>
                    </div></div></li>`;
            }).join('') + '</ul></div>';
        }
        return `${head(box.image, box.name, '')}<div class="ap-body">${body}${help('counters')}</div>
            <div class="ap-foot is-two"><button type="button" class="ap-btn" data-act="close">Fechar<kbd>Esc</kbd></button></div>`;
    }

    function onCounterResult(action, result) {
        if (!box || box.kind !== 'counters' || result.req !== box.req) return;
        box.loading = false;
        box.busy = false;
        if (action === 'counter_list') {
            if (!result.success) return failed(result);
            box.rows = result.suggestions || [];
            paint();
            return;
        }
        if (result.success) {
            tellAll(result.told);
            box.key = newKey();
            box.error = '';
            request('counter_list', { object_id: box.id });     // o que ainda vale depois deste marcador
            return;
        }
        if (result.code === 'duplicate') return;
        if (result.code === 'gone' && !myCard(box.id)) return failed(result);
        box.error = result.error || 'Não foi possível pôr o marcador.';
        request('counter_list', { object_id: box.id });
        paint();
    }

    // ---------------------------------------------------------------- proliferar
    function prolifItems() {
        const cards = [];
        const players = [];
        (gameState.players || []).forEach(player => {
            const seat = player.seat_position;
            fieldOf(seat).forEach(card => {
                if (card.is_face_down && seat !== mySeat) return;
                const kinds = proliferable(card.counters);
                if (kinds.length) cards.push({ id: card.id, name: card.name || 'Carta', image: card.image_small || '', seat, owner: player.nickname, kinds, counters: card.counters });
            });
            const named = ((gameState.named_counters || {})[seat]) || {};
            const kinds = [];
            if (Number(player.poison_counters) > 0) kinds.push(['veneno', Number(player.poison_counters)]);
            PLAYER_KINDS.forEach(([kind, label]) => { if (Number(named[kind]) > 0) kinds.push([label, Number(named[kind])]); });
            if (kinds.length) players.push({ seat, name: player.nickname, kinds });
        });
        return { cards, players };
    }

    function proliferate() {
        if (!guard('counters')) return;
        openBox('prolif', { cards: new Set(), seats: new Set() });
    }

    function paintProlif() {
        const items = prolifItems();
        // o que saiu da mesa sai da escolha
        box.cards = new Set([...box.cards].filter(id => items.cards.some(card => card.id === id)));
        box.seats = new Set([...box.seats].filter(seat => items.players.some(player => player.seat === seat)));
        let body = '';
        if (box.error) body += note(esc(box.error), true);
        if (!items.cards.length && !items.players.length) body += note('Nada na mesa tem marcador para proliferar.');
        else {
            if (items.players.length) {
                body += `<p class="ap-label">Jogadores</p><div class="ap-box"><ul class="ap-taps">${items.players.map(player => {
                    const active = box.seats.has(player.seat);
                    return `<li class="ap-tap"><button type="button" class="ap-check${active ? ' is-on' : ''}" data-act="pseat" data-seat="${Number(player.seat)}" aria-pressed="${active}" aria-label="${esc(player.name)}">${UI.icon('check')}</button>
                        <div class="ap-tap-text"><b>${esc(player.name)}${player.seat === mySeat ? ' (você)' : ''}</b>
                        <span>${player.kinds.map(([label, value]) => `${esc(label)} ${value} ${active ? `→ <i class="as-up">${value + 1}</i>` : ''}`).join(' · ')}</span></div></li>`;
                }).join('')}</ul></div>`;
            }
            if (items.cards.length) {
                body += `<p class="ap-label">Permanentes</p><div class="ap-box"><ul class="ap-taps">${items.cards.map(card => {
                    const active = box.cards.has(card.id);
                    return `<li class="ap-tap" data-obj="${esc(card.id)}"><button type="button" class="ap-check${active ? ' is-on' : ''}" data-act="pcard" data-id="${esc(card.id)}" aria-pressed="${active}" aria-label="${esc(card.name)}">${UI.icon('check')}</button>
                        ${pic(card.image)}
                        <div class="ap-tap-text"><b>${esc(card.name)}</b>
                        <span>${card.kinds.map(kind => `${esc(counterLabel(kind))} ${Number(card.counters[kind])} ${active ? `→ <i class="as-up">${Number(card.counters[kind]) + 1}</i>` : ''}`).join(' · ')}</span>
                        <span class="ap-dim">${card.seat === mySeat ? 'sua' : 'de ' + esc(card.owner)}</span></div></li>`;
                }).join('')}</ul></div>`;
                body += `<div class="as-quick"><button type="button" class="ap-mini" data-act="pmine">Marcar as minhas</button><button type="button" class="ap-mini" data-act="pnone">Desmarcar tudo</button></div>`;
            }
        }
        const total = box.cards.size + box.seats.size;
        return `${head('', '', '<span>Marque o que ganha mais um marcador de cada tipo que já tem.</span>')}<div class="ap-body">${body}${help('counters')}</div>
            <div class="ap-foot">
                <button type="button" class="ap-btn is-main" data-act="pgo" ${total && !box.busy ? '' : 'disabled'}>${UI.icon(box.busy ? 'circle-notch' : 'check', box.busy ? 'icon-spin' : '')}<span>${total ? `Proliferar (${total})` : 'Proliferar'}</span>${box.busy ? '' : '<kbd>Enter</kbd>'}</button>
                <button type="button" class="ap-btn" data-act="close" title="Cancelar (Esc)">Cancelar</button>
            </div>`;
    }

    function confirmProlif() {
        if (!box || box.kind !== 'prolif' || box.busy || !(box.cards.size + box.seats.size)) return;
        box.busy = true;
        box.error = '';
        request('proliferate', { key: box.key, objects: [...box.cards], players: [...box.seats] });
        paint();
    }

    // Recados do servidor depois de confirmar ("Hardened Scales: 1 marcador virou 2")
    function tellAll(lines) {
        if ((lines || []).length) showToast(lines.map(line => line.charAt(0).toUpperCase() + line.slice(1)).join('. ') + '.');
    }

    function onProlifResult(result) {
        if (!box || box.kind !== 'prolif' || result.req !== box.req) return;
        box.busy = false;
        if (result.success) tellAll(result.told);
        if (result.success || result.code === 'duplicate') return closeBox();
        if (result.code === 'off') return failed(result);
        box.error = result.error || 'Não foi possível proliferar.';
        box.key = newKey();
        paint();
    }

    // ---------------------------------------------------------------- lembretes
    function isNow(item) {
        // `late`: disparou na vez de um bot (que dura segundos) e ficou para eu resolver agora
        if (item.late || !item.phase) return true;
        const at = PHASES.indexOf(item.phase);
        return at <= Math.max(TURN_START, PHASES.indexOf(gameState.current_phase));
    }

    function sorted() {
        const first = box && box.focus;
        return reminders().slice().sort((a, b) => (b.id === first) - (a.id === first) || PHASES.indexOf(a.phase || 'untap') - PHASES.indexOf(b.phase || 'untap'));
    }

    function drawPill() {
        const area = document.getElementById(`playerArea-${mySeat}`);
        let pill = document.getElementById('asPill');
        const list = (on('triggers') || on('counters')) ? reminders() : [];
        const now = list.filter(isNow);
        if (!area || !list.length) {
            if (pill) pill.remove();
            if (box && box.kind === 'tray') closeBox();
            return;
        }
        if (!pill || pill.parentNode !== area) {
            if (pill) pill.remove();
            pill = document.createElement('button');
            pill.type = 'button';
            pill.id = 'asPill';
            pill.className = 'as-pill';
            pill.addEventListener('click', e => { e.stopPropagation(); toggleTray(); });
            pill.addEventListener('contextmenu', e => { e.preventDefault(); e.stopPropagation(); });
            area.appendChild(pill);
        }
        const fresh = now.some(item => !seen.has(item.id));
        const label = now.length ? plural(now.length, 'lembrete', 'lembretes') : `${plural(list.length, 'lembrete', 'lembretes')} para depois`;
        const html = `${UI.icon('bell')}<b>${now.length || list.length}</b><span>${now.length ? (now.length === 1 ? 'lembrete' : 'lembretes') : 'para depois'}</span>`;
        if (pill.dataset.sig !== html) {
            pill.dataset.sig = html;
            pill.innerHTML = html;
        }
        pill.title = `${label}: gatilhos e marcadores das suas cartas. Só você vê.`;
        pill.setAttribute('aria-label', label);
        pill.classList.toggle('is-new', fresh && !(box && box.kind === 'tray'));
        pill.classList.toggle('is-quiet', !now.length);
        pill.classList.toggle('is-open', !!(box && box.kind === 'tray'));
        // Celular: logo abaixo do cabecalho da minha area (o canto de baixo fica sobre os terrenos)
        const header = area.querySelector('.player-header');
        pill.style.setProperty('--as-top', (header ? header.offsetTop + header.offsetHeight + 3 : 60) + 'px');
        if (document.body.classList.contains('tq-phone')) dodge(pill, area);
    }

    // Celular: o botao nao fica em cima de outro controle da minha area (etiqueta do Auto-Pay, reserva
    // de mana, "+ Marcador"...). Se encostar em algum, vai para a esquerda dele, na mesma linha, onde nao
    // tapa carta; sem espaco ali, desce para baixo dele.
    function dodge(pill, area) {
        const frame = area.getBoundingClientRect();
        pill.style.setProperty('--as-right', '6px');
        for (let turn = 0; turn < 6; turn++) {
            const mine = pill.getBoundingClientRect();
            let below = 0;
            let left = mine.left;
            area.querySelectorAll('button, [role="button"], .ap-row > *').forEach(el => {
                if (el === pill || pill.contains(el) || el.closest('.card') || !el.getClientRects().length) return;
                const rect = el.getBoundingClientRect();
                if (rect.right <= mine.left - 4 || rect.left >= mine.right + 4 || rect.bottom <= mine.top || rect.top >= mine.bottom) return;
                below = Math.max(below, rect.bottom);
                left = Math.min(left, rect.left);
            });
            if (!below) return;
            if (left - mine.width - 6 > frame.left + 8) {
                pill.style.setProperty('--as-right', Math.round(frame.right - left + 6) + 'px');
                continue;
            }
            pill.style.setProperty('--as-right', '6px');
            pill.style.setProperty('--as-top', Math.round(below - area.getBoundingClientRect().top + 3) + 'px');
        }
    }

    // "loyalty: 5" nao cabe na carta pequena e esta em ingles: o marcador de lealdade vira o escudo
    // com o numero (como na carta de verdade). O clique no marcador continua o mesmo.
    function tidyBadges() {
        document.querySelectorAll('.player-battlefield .card .counter-badge.generic[data-counter="loyalty"]:not(.as-loyalty)').forEach(badge => {
            const count = (badge.textContent.match(/\d+\s*$/) || ['0'])[0].trim();
            badge.classList.add('as-loyalty');
            badge.title = `Lealdade: ${count}`;
            badge.setAttribute('aria-label', `Lealdade: ${count}`);
            badge.innerHTML = `${UI.icon('shield-star')}<b>${esc(count)}</b>`;
        });
    }

    const TURN_WORDS = { flying: 'voar', trample: 'atropelar', haste: 'ímpeto', vigilance: 'vigilância', lifelink: 'vínculo', deathtouch: 'toque mortífero',
        'first strike': 'iniciativa', 'double strike': 'golpe duplo', reach: 'alcance', menace: 'ameaçar', hexproof: 'resist. a magia',
        indestructible: 'indestrutível', shroud: 'manto', unblockable: 'sem bloqueio', creature: 'criatura', saddled: 'selada', regenerate: 'regenera' };

    function signed(value) {
        const amount = Number(value) || 0;
        return (amount < 0 ? '−' : '+') + Math.abs(amount);
    }

    // O que vale so ate o fim do turno (dano marcado, bonus, palavras-chave): uma etiqueta na carta, que some sozinha na virada
    function drawTurnTags() {
        document.querySelectorAll('.as-eot').forEach(el => el.remove());
        const cards = (gameState && gameState.assist_eot) || {};
        Object.keys(cards).forEach(id => {
            const el = document.querySelector(`.player-battlefield .card[data-id="${id}"]`);
            if (!el) return;
            const entry = cards[id];
            const parts = [];
            if (Number(entry.dmg) > 0) parts.push(`<b class="${entry.dead ? 'is-dead' : ''}">${Number(entry.dmg)} de dano</b>`);
            if (Number(entry.p) || Number(entry.t)) parts.unshift(`<b>${signed(entry.p)}/${signed(entry.t)}</b>`);
            const words = (entry.kw || []).map(word => TURN_WORDS[word] || word);
            if (words.length) parts.push(`<i>${esc(words.length > 2 ? words.slice(0, 2).join(', ') + ` +${words.length - 2}` : words.join(', '))}</i>`);
            if (!parts.length) return;
            const span = document.createElement('span');
            span.className = 'as-eot';
            span.title = 'Até o fim do turno' + (words.length ? ': ' + words.join(', ') : '');
            span.innerHTML = parts.join('');
            el.appendChild(span);
        });
    }

    function toggleTray(focus) {
        if (box && box.kind === 'tray') {
            closeBox();
            return;
        }
        if (!reminders().length) return;
        openBox('tray', { focus: typeof focus === 'string' ? focus : '' });
        reminders().forEach(item => { if (isNow(item)) seen.add(item.id); });
        drawPill();
        askReminderCards();
    }

    function applyLabel(item) {
        // o que o servidor aplica: fica de fora o que abre janela (vidência, proliferar) e o que e a mao
        const effects = (item.fx || []).filter(effect => !effect.client && !effect.hand && effect.kind !== 'scry');
        return effects.map(effect => effect.text).join(' e ');
    }

    // O mesmo, com o nome do jogador escolhido no lugar de "um oponente"
    function applyLabelFor(item) {
        const targets = reminderTargets(item) || {};
        let broken = false;
        return (item.fx || []).map((effect, position) => {
            if (effect.client || effect.hand || effect.kind === 'scry') return null;
            if (effect.linked && broken) return null;
            broken = picks(effect) && !effect.card && targets[position] === undefined && !!(effect.optional || /^up to/.test(effect.aim));
            if (effect.card) return effect.text;
            if (picks(effect) && targets[position] === undefined) return effect.optional || /^up to/.test(effect.aim) ? null : effect.text;
            if (typeof targets[position] === 'string') {
                const card = aimCards(item, position).find(entry => entry.id === targets[position]);
                return onCard(effect.text, card ? card.name : 'o alvo');
            }
            if (!effect.who || targets[position] === undefined) return effect.text;
            const nick = seatNick(targets[position]);
            if (effect.kind === 'people') return effect.text.replace(/um jogador|um oponente|aquele jogador/, nick === 'Você' ? 'você' : nick);
            const amount = Number(effect.amount);
            if (effect.per || String(effect.word || '').startsWith('half_')) return effect.text.replace(/àquele jogador/, nick === 'Você' ? 'a você' : `a ${nick}`).replace(/um jogador|um oponente|aquele jogador/, nick);
            if (effect.kind === 'player_gain') return `${nick} ganha ${amount} de vida`;
            if (effect.kind === 'player_counter') return effect.text.replace(/um jogador|um oponente|aquele jogador/, nick);
            if (effect.word === 'damage') return `causar ${amount} de dano a ${nick === 'Você' ? 'você' : nick}`;
            return `${nick} perde ${amount} de vida`;
        }).filter(Boolean).join(' e ');
    }

    // A ficha que o texto do gatilho manda criar, quando o servidor nao a leu e a mesa sabe descrever uma so
    function reminderToken(item) {
        if (item.ctr || (item.fx || []).some(effect => effect.kind === 'token')) return null;
        if (!/\bcreates?\b/i.test(item.text || '')) return null;
        const tokens = tokensFromText(item.text);
        return tokens.length === 1 && tokens[0].count > 0 ? tokens[0] : null;
    }

    // Texto da carta no lembrete: o que passa de tres linhas vem cortado, com "ver tudo" (ver paint)
    function reminderText(item) {
        const raw = item.text || item.label || '';
        const open = expanded.has(item.id);
        return `<p class="as-rem-text${open ? '' : ' is-clamp'}">${text(raw)}</p>
            <button type="button" class="as-more" data-act="rem-more" data-id="${esc(item.id)}" aria-expanded="${open}"${open ? '' : ' hidden'}>${open ? 'ver menos' : 'ver tudo'}</button>`;
    }

    // Efeito que a mesa nao leu inteiro: o que ela oferece aplicar no bot (o servidor sugere)
    function vsLabel(item) {
        const said = String(item.vs || '');
        return `${said.charAt(0).toUpperCase()}${said.slice(1)}...`;
    }

    // "destruir o alvo (criatura)" -> "Destruir: criatura"
    function aimTitle(said) {
        const parts = /^(.+) o alvo \((.+)\)$/.exec(said || '');
        return parts ? `${parts[1].charAt(0).toUpperCase()}${parts[1].slice(1)}: ${parts[2]}` : `Alvo: ${said}`;
    }

    // Disparos iguais que um toque aplica juntos: nenhum mira carta, abre janela ou pede conferencia
    function timesOf(item) {
        const many = Number(item.n) || 1;
        if (many < 2 || item.ctr || item.modes || (item.cond && !item.unpaid) || item.check || item.hit === 2 || !applyLabel(item)) return 1;
        return (item.fx || []).some(effect => effect.card || effect.client || effect.hand || picks(effect) || choosesMana(effect)) ? 1 : many;
    }

    // Vida que aplicar o lembrete tira de mim
    function lifeLost(item) {
        const aimed = reminderTargets(item) || {};
        return (item.fx || []).filter((effect, position) => effect.kind === 'lose'
            || (effect.kind === 'player_lose' && aimed[position] === mySeat)).reduce((sum, effect) => sum + Number(effect.amount), 0);
    }

    function wouldDie(item, times) {
        const lost = lifeLost(item) * (times || 1);
        const me = (gameState.players || []).find(player => player.seat_position === mySeat);
        return !!(lost && me && me.life - lost <= 0);
    }

    // Lembrete que um toque so resolve sem pergunta: efeito lido, nada a conferir, nenhum jogador a escolher
    function quickApply(item) {
        if (!isNow(item) || item.modes || item.hit === 2 || item.cond || item.check) return false;
        if (item.ctr) return !item.saga && !item.ctr.ask && Number(item.ctr.amount) > 0;
        if (!applyLabel(item) || reminderTargets(item) === null || (item.fx || []).some(choosesMana)) return false;
        if (item.ask || (item.fx || []).some(effect => picks(effect) && !effect.card)) return false;
        if ((item.fx || []).some(effect => effect.who && effect.who !== 'that' && !effect.client && !effect.hand)) return false;
        return !wouldDie(item, timesOf(item));
    }

    function reminderHtml(item) {
        const later = !isNow(item);
        const card = myCard(item.obj);
        const acts = [];
        // dano de combate a um jogador entre humanos: a mesa nao sabe se o dano passou, o jogador diz
        const hit = item.hit === 2;
        let extra = '';
        const ctr = item.ctr;
        if (ctr) {
            const have = card ? Number((card.counters || {})[ctr.counter]) || 0 : 0;
            if (item.saga) {
                const chapter = have + 1;
                const line = item.saga[String(chapter)];
                if (line) {
                    extra += `<p class="as-rem-text"><b>Capítulo ${ROMAN[chapter] || chapter}:</b> ${text(line)}</p>`;
                    acts.push(`<button type="button" class="ap-btn as-go" data-act="rem-apply" data-id="${esc(item.id)}">${UI.icon('book-open')}<span>Pôr o marcador do capítulo ${ROMAN[chapter] || chapter}</span></button>`);
                } else extra += '<p class="as-rem-text">Esta Saga já passou do último capítulo: sacrifique-a.</p>';
            } else if (ctr.ask) {
                const key = `rem:${item.id}`;
                const amount = amountOf(key, ctr.x || 1);
                extra += ctr.x ? `<p class="as-cond">X pago no Auto-Pay: ${Number(ctr.x)}. Ajuste se for outro valor.</p>` : '<p class="as-cond">A quantidade depende da mesa: diga quantos.</p>';
                acts.push(stepper(key, amount));
                acts.push(`<button type="button" class="ap-btn as-go" data-act="rem-apply" data-id="${esc(item.id)}">${UI.icon('plus-circle')}<span>${esc(putLabel(amount, ctr.counter))}</span></button>`);
            } else {
                const empty = ctr.amount < 0 && have <= 0;
                if (empty) extra += '<p class="as-cond">Não há mais marcador para tirar: veja o que o texto manda (em geral, sacrificar).</p>';
                else acts.push(`<button type="button" class="ap-btn as-go" data-act="rem-apply" data-id="${esc(item.id)}">${UI.icon(ctr.amount > 0 ? 'plus-circle' : 'minus-circle')}<span>${esc(putLabel(ctr.amount, ctr.counter))}</span></button>`);
            }
        }
        if (item.modes) {
            extra += `<div class="as-modes">${item.modes.map((mode, position) => `<button type="button" class="ap-alt${remMode[item.id] === position ? ' is-on' : ''}" data-act="rem-mode" data-id="${esc(item.id)}" data-mode="${position}" aria-pressed="${remMode[item.id] === position}"><span>${text(mode.text)}</span></button>`).join('')}</div>`;
        }
        const apply = applyLabel(item);
        (item.fx || []).forEach((effect, position) => {
            if (choosesMana(effect)) {
                extra += `<div class="as-pick"><span class="ap-dim">Qual mana?</span><div class="ap-opts">${effect.options.map((option, index) =>
                    `<button type="button" class="ap-mini${remMana[item.id] === index ? ' is-on' : ''}" data-act="rem-mana" data-id="${esc(item.id)}" data-option="${index}" aria-pressed="${remMana[item.id] === index}">${symbols(option)}</button>`).join('')}</div></div>`;
                return;
            }
            if ((!effect.who && !picks(effect)) || effect.card || effect.client || effect.hand) return;
            const choices = reminderChoices(item, effect);
            if (picks(effect)) {
                const cards = aimCards(item, position);
                const picked = (remTargets[item.id] || {})[position];
                const attrs = `data-id="${esc(item.id)}" data-effect="${position}"`;
                if (!cards.length && !choices.length) extra += `<p class="as-cond">${remCards[item.id] ? 'Não há carta que possa ser o alvo agora.' : 'Vendo quem pode ser o alvo...'}</p>`;
                else extra += `<div class="as-pick is-cards"><span class="ap-dim">${esc(aimTitle(effect.text))}</span>${choices.length ? playerChips(choices, picked, 'rem-target', attrs) : ''}${cards.length ? cardChips(cards, picked, 'rem-target', attrs) : ''}</div>`;
                return;
            }
            if (!choices.length) extra += '<p class="as-cond">Não há jogador que possa ser o alvo.</p>';
            else if (choices.length > 1 || effect.who !== 'that') {
                const picked = (remTargets[item.id] || {})[position];
                const chosen = choices.includes(picked) ? picked : (choices.length === 1 ? choices[0] : null);
                extra += `<div class="as-pick"><span class="ap-dim">${effect.kind === 'people' ? 'Qual jogador' : effect.kind === 'player_gain' ? 'Quem ganha' : effect.kind === 'player_counter' ? 'Quem recebe' : (effect.word === 'damage' ? 'Dano em quem' : 'Quem perde')}?</span>${playerChips(choices, chosen, 'rem-target', `data-id="${esc(item.id)}" data-effect="${position}"`)}</div>`;
            }
        });
        const ready = reminderTargets(item) !== null;
        const times = timesOf(item);
        if (apply) acts.push(`<button type="button" class="ap-btn as-go" data-act="rem-apply" data-id="${esc(item.id)}" data-times="${times}"${ready ? '' : ' disabled title="Falta escolher"'}>${UI.icon('check-circle')}<span>${hit ? 'Conectou' : item.unpaid ? `Não pagou${times > 1 ? ` (${times} vezes)` : ''}` : times > 1 ? `Aplicar ${times} vezes` : 'Aplicar'}: ${esc(applyLabelFor(item) || 'escolha o alvo')}${(item.fx || []).some(effect => effect.kind === 'search') ? ', e abrir a busca' : ''}</span></button>`);
        if (times > 1) acts.push(`<button type="button" class="ap-btn" data-act="rem-apply" data-id="${esc(item.id)}" data-times="1"${ready ? '' : ' disabled'}>Só uma</button>`);
        const byHand = (item.fx || []).filter(effect => effect.hand).map(effect => effect.text);
        if (byHand.length) extra += `<p class="as-cond">Depois, com você: ${esc(byHand.join(' e '))}.</p>`;
        // "so se nao for pago" ja esta dito nos botoes "Não pagou" e "Pagou"
        (item.notes || []).filter(line => !(item.unpaid && line.startsWith('só se não for pago'))).forEach(line => { extra += `<p class="as-cond">${esc(line.charAt(0).toUpperCase() + line.slice(1))}.</p>`; });
        if (item.vs) acts.unshift(`<button type="button" class="ap-btn as-go" data-act="rem-vs" data-id="${esc(item.id)}">${UI.icon('target')}<span>${esc(vsLabel(item))}</span></button>`);
        const token = reminderToken(item);
        if (token) acts.push(`<button type="button" class="ap-btn" data-act="rem-token" data-id="${esc(item.id)}">${UI.icon('plus-circle')}<span>Criar a ficha ${esc(tokenLabel(token))}</span></button>`);
        const search = (item.fx || []).find(effect => effect.kind === 'search');
        if (search && !apply) acts.push(`<button type="button" class="ap-btn as-go" data-act="rem-search" data-id="${esc(item.id)}">${UI.icon('magnifying-glass')}<span>${esc(search.text.charAt(0).toUpperCase() + search.text.slice(1))}</span></button>`);
        const scry = (item.fx || []).find(effect => effect.kind === 'scry' || effect.kind === 'surveil');
        if (scry && !apply) acts.push(`<button type="button" class="ap-btn as-go" data-act="rem-scry" data-id="${esc(item.id)}" data-kind="${esc(scry.kind)}" data-count="${Number(scry.amount)}">${UI.icon('eye')}<span>${scry.kind === 'scry' ? 'Vidência' : 'Surveil'} ${Number(scry.amount)}</span></button>`);
        if (item.prolif && on('counters')) acts.push(`<button type="button" class="ap-btn" data-act="rem-prolif">${UI.icon('arrows-split')}<span>Proliferar...</span></button>`);
        const many = Number(item.n) > 1;
        acts.push(`<button type="button" class="ap-btn" data-act="rem-done" data-id="${esc(item.id)}" data-n="${Number(item.n) || 1}">${UI.icon('check')}<span>${item.unpaid ? (many ? 'Pagou (um)' : 'Pagou') : hit ? (many ? 'Conectou (um)' : (apply ? 'Já fiz' : 'Conectou')) : (many ? 'Feito (um)' : 'Feito')}</span></button>`);
        if (!item.unpaid || many) acts.push(`<button type="button" class="ap-btn as-ghost" data-act="rem-skip" data-id="${esc(item.id)}">${hit ? 'Não conectou' : (many ? 'Ignorar todos' : 'Ignorar')}</button>`);
        const cond = item.unpaid ? '' : (item.cond || item.check) && !ctr ? '<p class="as-cond">O texto tem uma condição: confira antes de aplicar.</p>'
            : (item.check ? '<p class="as-cond">O texto tem uma condição: confira.</p>' : '');
        return `<li class="as-rem${later ? ' is-later' : ''}" data-obj="${esc(item.obj)}">
            ${pic(item.img)}
            <div class="as-rem-main">
                <div class="as-rem-top"><b>${esc(item.name)}</b>${many ? `<span class="as-n">×${Number(item.n)}</span>` : ''}</div>
                <div class="as-when">${esc(item.title || '')}${item.late && !String(item.title || '').includes(item.late) ? ' · na vez de ' + esc(item.late) : ''}${item.m === 'counters' ? ' · marcador' : ''}</div>
                ${ctr && item.saga ? '' : reminderText(item)}
                ${extra}${cond}
                <div class="as-acts">${acts.join('')}</div>
            </div></li>`;
    }

    function paintTray() {
        const list = sorted();
        const now = list.filter(isNow);
        const later = list.filter(item => !isNow(item));
        let body = '';
        if (box.error) body += note(esc(box.error), true);
        if (now.length > 1) {
            // varios de uma vez: aplicar os que nao pedem escolha, ou dispensar tudo
            const quick = now.filter(quickApply);
            body += `<div class="as-all">${quick.length > 1 ? `<button type="button" class="ap-btn as-go" data-act="rem-all">${UI.icon('check-circle')}<span>Aplicar ${quick.length} sem escolha</span></button>` : ''}
                <button type="button" class="ap-btn as-ghost" data-act="rem-none">Dispensar os ${now.length}</button></div>`;
        }
        if (now.length) body += `<ul class="as-rems">${now.map(reminderHtml).join('')}</ul>`;
        else body += note('Nada para agora. Os lembretes abaixo são de etapas que ainda vêm neste turno.');
        if (later.length) body += `<p class="ap-label">Mais tarde neste turno</p><ul class="as-rems">${later.map(reminderHtml).join('')}</ul>`;
        const key = on('triggers') ? 'triggers' : 'counters';
        return `${head('', '', '<span>Só você vê. A mesa nunca aplica sozinha.</span>')}<div class="ap-body">${body}${help(key)}</div>`;
    }

    let lastSend = null;

    function applyReminder(id, times) {
        const item = reminders().find(entry => entry.id === id);
        if (!item || !online()) return;
        const send = lethalOk => {
            const data = { id, key: newKey(), lethal_ok: lethalOk };
            if (times > 1) data.times = times;
            if (item.modes) data.mode = remMode[id];
            if (item.ctr && item.ctr.ask) data.amount = amountOf(`rem:${id}`, item.ctr.x || 1);
            if ((item.fx || []).some(choosesMana)) data.pick = remMana[id];
            const targets = reminderTargets(item);
            if (targets && Object.keys(targets).length) data.targets = targets;
            if (box) box.error = '';
            // depois de aplicado, a tela abre o que e dela: busca, vidência, proliferar
            remAfter[id] = { name: item.name, fx: (item.fx || []).filter(effect => effect.client) };
            lastSend = lethalOk ? null : send;
            sendAction('reminder_apply', data);
        };
        if (item.ctr) return send(false);     // sugestao de marcador: um clique confirma
        if (reminderTargets(item) === null) return showToast((item.fx || []).some(choosesMana) ? 'Escolha a mana.' : 'Escolha o alvo do efeito.');
        const apply = applyLabelFor(item);
        const fatal = () => {
            const lost = lifeLost(item) * (times || 1);
            const me = (gameState.players || []).find(player => player.seat_position === mySeat);
            asking = true;
            askConfirm('Ficar sem vida?', `Este efeito tira ${lost} de vida: você fica com ${me.life - lost} e sai da partida.`, 'Aplicar assim mesmo', true)
                .then(sure => { setTimeout(() => { asking = false; }, 0); if (sure) send(true); });
        };
        // Um toque aplica (o botão já diz o que vai acontecer, e um desfazer devolve). A pergunta fica
        // para o que tem condição a conferir e para o que tira a minha última vida.
        const warned = (item.fx || []).map((effect, position) => {
            const chosen = (reminderTargets(item) || {})[position];
            const card = typeof chosen === 'string' && aimCards(item, position).find(entry => entry.id === chosen);
            return card && card.warn && card.warn !== 'é comandante' ? `${card.name} ${card.warn}` : '';
        }).filter(Boolean);
        if (warned.length) {
            asking = true;
            askConfirm('Aplicar mesmo assim?', `${warned.join('. ')}.`, 'Aplicar assim mesmo')
                .then(ok => { setTimeout(() => { asking = false; }, 0); if (ok) { if (wouldDie(item, times)) fatal(); else send(false); } });
            return;
        }
        if ((!item.cond || item.unpaid) && !item.check) return wouldDie(item, times) ? fatal() : send(false);
        asking = true;
        askConfirm('Aplicar o gatilho?', `${item.name}: ${apply}. O texto tem uma condição: confira antes.`, 'Aplicar')
            .then(ok => {
                setTimeout(() => { asking = false; }, 0);
                if (!ok) return;
                if (wouldDie(item)) fatal(); else send(false);
            });
    }

    function applyAll() {
        if (!online()) return;
        sorted().filter(quickApply).slice(0, 30).forEach(item => applyReminder(item.id, timesOf(item)));
    }

    function dismissAll() {
        const now = sorted().filter(isNow);
        if (!now.length || !online()) return;
        asking = true;
        askConfirm(`Dispensar os ${now.length} lembretes?`, 'Nada muda na mesa: os lembretes só saem da sua lista. Os de etapas que ainda vêm continuam.', 'Dispensar')
            .then(ok => {
                setTimeout(() => { asking = false; }, 0);
                if (ok) now.forEach(item => sendAction('reminder_done', { id: item.id, all: true }));
            });
    }

    function onReminderResult(action, result) {
        if (result.success && result.id && remAfter[result.id]) {
            const after = remAfter[result.id];
            delete remAfter[result.id];
            // "If you do" depois de um efeito que ficou de fora: a janela dele tambem nao abre
            const open = after.fx.filter(effect => !(effect.linked && result.unaimed));
            if (open.length) runClient(open, after.name);
        }
        const said = !result.success ? [] : (result.told || []).concat((result.hand || []).length ? [`Agora é com você: ${result.hand.join(' e ')}`] : []);
        if (said.length) showToast(said.map(line => line.charAt(0).toUpperCase() + line.slice(1)).join('. ') + '.');
        if (Array.isArray(result.reminders)) {
            gameState.assist_rem = result.reminders;
            drawPill();
            if (box && box.kind === 'tray') paint();
        }
        if (result.success || result.code === 'duplicate') return;
        if (result.code === 'lethal' && lastSend) {
            // a conta era da mesa ("1 de vida para cada..."): so o servidor sabia que chegava a zero
            const again = lastSend;
            lastSend = null;
            asking = true;
            askConfirm('Ficar sem vida?', 'Este efeito tira o resto da sua vida: você sai da partida.', 'Aplicar assim mesmo', true)
                .then(sure => { setTimeout(() => { asking = false; }, 0); if (sure) again(true); });
            return;
        }
        if (box && box.kind === 'tray') {
            box.error = result.error || 'Não foi possível aplicar.';
            paint();
        } else showToast(result.error || 'Não foi possível aplicar.');
    }

    // ---------------------------------------------------------------- cliques dos paineis
    // Alvo de um efeito da habilidade: escolher a carta tambem marca o efeito ("up to one" comeca desmarcado)
    function pickTarget(index, value) {
        const apply = (box.request.apply || []).filter(item => item !== index).concat(index).sort((a, b) => a - b);
        change({ targets: Object.assign({}, box.request.targets, { [index]: value }), apply });
    }

    function aimFrom(el) {
        const index = Number(el.dataset.effect);
        const field = cards => cards.filter(card => fieldOf(card.seat).some(entry => entry.id === card.id));
        if (box.kind === 'ability') {
            const effect = ((box.preview || {}).effects || []).find(entry => entry.i === index);
            if (effect) startAiming(field(effect.cards || []), effect.text, id => pickTarget(index, id));
        } else if (box.kind === 'contra') {
            startAiming(contraCards(), contraOp().say(contraN()), id => { box.targets.add(id); paint(); });
        } else if (box.kind === 'tray') {
            const item = reminders().find(entry => entry.id === el.dataset.id);
            if (!item) return;
            startAiming(field(aimCards(item, index)), (item.fx[index] || {}).text || 'o alvo', id => {
                remTargets[item.id] = Object.assign({}, remTargets[item.id], { [index]: id });
                paint();
            });
        }
    }

    function onClick(e) {
        const el = e.target.closest('[data-act]');
        if (!el || !box || el.disabled) return;
        const act = el.dataset.act;
        if (act === 'close') return closeBox();
        if (act === 'help') { box.help = !box.help; return paint(); }
        if (act === 'aim') return aimFrom(el);
        if (box.kind === 'list') {
            if (act === 'pick') openAbility(box.id, Number(el.dataset.index), { name: box.name, image: box.image, back: true });
        } else if (box.kind === 'ability') {
            if (act === 'confirm') confirmAbility();
            else if (box.busy) return;
            else if (act === 'back') abilities(box.id);
            else if (act === 'edit') { box.edit = !box.edit; paint(); }
            else if (act === 'x') change({ x: Math.max(0, Math.min(99, (box.request.x || 0) + Number(el.dataset.step))) });
            else if (act === 'manualok') { box.manualOk = !box.manualOk; paint(); }
            else if (act === 'byhand') change({ mana_by_hand: el.dataset.on === '1', sources: null, choices: {} });
            else if (act === 'scry') {
                const index = Number(el.dataset.effect);
                if (box.later.has(index)) box.later.delete(index); else box.later.add(index);
                paint();
            }
            else if (act === 'token') { box.tokenOn = !box.tokenOn; paint(); }
            else if (act === 'apply') {
                const index = Number(el.dataset.effect);
                const now = (box.request.apply || []).filter(item => item !== index);
                change({ apply: now.length === (box.request.apply || []).length ? now.concat(index).sort((a, b) => a - b) : now });
            } else if (act === 'picktarget') {
                pickTarget(Number(el.dataset.effect), el.dataset.card || Number(el.dataset.seat));
            } else if (act === 'pickmana') {
                const picks = Object.assign({}, box.request.mana_pick);
                picks[el.dataset.effect] = Number(el.dataset.option);
                change({ mana_pick: picks });
            } else if (act === 'suggest') change({ prefer: 'safe', sources: null, choices: {} });
            else if (act === 'src') {
                const id = el.dataset.id;
                const now = chosenSources();
                const choices = Object.assign({}, box.request.choices);
                if (now.includes(id)) {
                    delete choices[id];
                    change({ sources: now.filter(item => item !== id), choices });
                } else change({ sources: now.concat(id), choices });
            } else if (act === 'opt') {
                const id = el.dataset.id;
                const now = chosenSources();
                const choices = Object.assign({}, box.request.choices);
                const option = Number(el.dataset.option);
                if (choices[id] === option && now.includes(id)) delete choices[id];
                else choices[id] = option;
                change({ sources: now.includes(id) ? now : now.concat(id), choices });
            }
        } else if (box.kind === 'counters') {
            if (act === 'amount') {
                amounts[el.dataset.key] = Math.max(1, Math.min(99, amountOf(el.dataset.key, 1) + Number(el.dataset.step)));
                paint();
            } else if (act === 'sug' && !box.busy) {
                const row = (box.rows || []).find(item => item.key === el.dataset.key);
                if (!row) return;
                const data = { object_id: box.id, suggestion: row.key, key: box.key };
                if (row.ask) data.amount = amountOf(`${box.id}:${row.key}`, 1);
                box.busy = true;
                box.error = '';
                request('counter_apply', data);
                paint();
            }
        } else if (box.kind === 'prolif') {
            if (act === 'pgo') confirmProlif();
            else if (box.busy) return;
            else if (act === 'pcard') { box.cards.has(el.dataset.id) ? box.cards.delete(el.dataset.id) : box.cards.add(el.dataset.id); paint(); }
            else if (act === 'pseat') { const seat = Number(el.dataset.seat); box.seats.has(seat) ? box.seats.delete(seat) : box.seats.add(seat); paint(); }
            else if (act === 'pmine') { prolifItems().cards.forEach(card => { if (card.seat === mySeat) box.cards.add(card.id); }); paint(); }
            else if (act === 'pnone') { box.cards.clear(); box.seats.clear(); paint(); }
        } else if (box.kind === 'contra') {
            onContraClick(act, el);
        } else if (box.kind === 'tray') {
            if (act === 'rem-vs') {
                const item = reminders().find(entry => entry.id === el.dataset.id);
                if (item) contra(item.obj, Number(item.line) - 1, item.id, box.manual === item.id);
                return;
            }
            if (act === 'amount') {
                const fallback = (reminders().find(item => `rem:${item.id}` === el.dataset.key) || { ctr: {} }).ctr.x || 1;
                amounts[el.dataset.key] = Math.max(1, Math.min(99, amountOf(el.dataset.key, fallback) + Number(el.dataset.step)));
                paint();
            } else if (act === 'rem-apply') applyReminder(el.dataset.id, Number(el.dataset.times) || 1);
            else if (act === 'rem-target') {
                remTargets[el.dataset.id] = Object.assign({}, remTargets[el.dataset.id], { [el.dataset.effect]: el.dataset.card || Number(el.dataset.seat) });
                paint();
            }
            else if (act === 'rem-mana') {
                remMana[el.dataset.id] = Number(el.dataset.option);
                paint();
            }
            else if (act === 'rem-done') sendAction('reminder_done', { id: el.dataset.id, n: Number(el.dataset.n) || 1 });
            else if (act === 'rem-skip') sendAction('reminder_done', { id: el.dataset.id, all: true });
            else if (act === 'rem-mode') {
                const id = el.dataset.id;
                remMode[id] = remMode[id] === Number(el.dataset.mode) ? undefined : Number(el.dataset.mode);
                delete remTargets[id];
                delete remCards[id];
                askReminderCards();
                paint();
            }
            else if (act === 'rem-all') applyAll();
            else if (act === 'rem-none') dismissAll();
            else if (act === 'rem-more') {
                if (expanded.has(el.dataset.id)) expanded.delete(el.dataset.id); else expanded.add(el.dataset.id);
                paint();
            }
            else if (act === 'rem-scry') {
                // um toque: abre a janela e fecha o lembrete, se ele so pedia isso
                const item = reminders().find(entry => entry.id === el.dataset.id);
                if (item && item.fx.every(entry => entry.kind === el.dataset.kind)) sendAction('reminder_done', { id: item.id, n: Number(item.n) || 1 });
                closeBox();
                runClient([{ kind: el.dataset.kind, amount: el.dataset.count }], '');
            }
            else if (act === 'rem-search') {
                const item = reminders().find(entry => entry.id === el.dataset.id);
                const effect = item && (item.fx || []).find(entry => entry.kind === 'search');
                if (effect) {
                    closeBox();
                    startSearch(effect, item.name, item.fx.every(entry => entry.kind === 'search') ? { id: item.id, n: Number(item.n) || 1 } : null);
                }
            }
            else if (act === 'rem-token') {
                // a mesma criação de ficha do menu da carta; o lembrete continua aberto até o jogador fechar
                const item = reminders().find(entry => entry.id === el.dataset.id);
                const token = item && reminderToken(item);
                if (token) sendAction('create_token', { token_name: token.name, token_type: token.type, token_power: token.power,
                    token_toughness: token.toughness, token_colors: token.colors, token_abilities: token.abilities,
                    count: Math.min(token.count, 20), is_tapped: token.tapped, row: token.row });
            }
            else if (act === 'rem-prolif') proliferate();
        }
    }

    // ---------------------------------------------------------------- aplicar no bot
    // Contra a maquina nao ha a quem pedir: o painel aplica o efeito da minha carta no que e do bot. O servidor le a
    // linha e ja marca a acao e as cartas que cabem; sem leitura, o jogador escolhe na lista completa.
    const OPS = {
        exile: { name: 'Exilar', icon: 'prohibit', say: () => 'exilar', hint: 'Sai do jogo. O comandante do bot vai para a zona de comando.' },
        destroy: { name: 'Destruir', icon: 'skull', say: () => 'destruir', hint: 'Vai para o cemitério do bot.' },
        bounce: { name: 'Devolver', icon: 'arrow-bend-up-left', say: () => 'devolver para a mão', hint: 'Volta para a mão do dono. Ficha deixa de existir.' },
        control: { name: 'Tomar', icon: 'hand-grabbing', say: () => 'tomar o controle de', hint: 'Passa para o seu campo.' },
        tap: { name: 'Virar', icon: 'arrow-clockwise', say: () => 'virar', hint: 'Fica virada até o bot desvirar.' },
        untap: { name: 'Desvirar', icon: 'arrow-counter-clockwise', say: () => 'desvirar', hint: 'Volta a ficar em pé.' },
        sacrifice: { name: 'Sacrificar esta', icon: 'fire', say: () => 'fazer sacrificar', hint: 'Você aponta qual. Não conta como destruir nem como alvo.' },
        damage: { name: 'Dano na carta', icon: 'lightning', n: true, say: n => `causar ${n} de dano em`, hint: 'Criatura com dano letal morre na hora.' },
        shrink: { name: 'Dar -N/-N', icon: 'arrow-down', n: true, say: n => `dar -${n}/-${n} para`, hint: 'Vale até o fim do turno.' },
        counter: { name: 'Marcador', icon: 'plus-circle', n: true, say: n => `pôr ${n} marcador${n === 1 ? '' : 'es'} em`, hint: 'Põe o marcador que o texto diz.' },
        goad: { name: 'Incitar', icon: 'megaphone', say: () => 'incitar', hint: 'Até o seu próximo turno ela tem de atacar, e outro jogador que não você, se houver.' },
        top: { name: 'Topo da biblioteca', icon: 'arrow-up', say: () => 'pôr no topo da biblioteca', hint: 'O dono compra de novo.' },
        bottom: { name: 'Fundo da biblioteca', icon: 'arrow-down', say: () => 'pôr no fundo da biblioteca', hint: 'Sai de cena.' },
        shuffle: { name: 'Embaralhar', icon: 'shuffle', say: () => 'embaralhar na biblioteca', hint: 'Vai para a biblioteca do dono.' },
        hurt: { name: 'Dano no jogador', icon: 'lightning', seat: true, n: true, say: n => `causar ${n} de dano a`, hint: 'Tira a vida do jogador.' },
        lose: { name: 'Perder vida', icon: 'heart-break', seat: true, n: true, say: n => `tirar ${n} de vida de`, hint: 'Perder vida não é dano.' },
        discard: { name: 'Descartar', icon: 'trash', seat: true, n: true, say: n => `fazer descartar ${n}:`, hint: 'O bot escolhe o que descarta.' },
        random: { name: 'Descartar ao acaso', icon: 'dice-five', seat: true, n: true, say: n => `fazer descartar ${n} ao acaso:`, hint: 'A mesa sorteia.' },
        mill: { name: 'Triturar', icon: 'stack', seat: true, n: true, say: n => `triturar ${n} de`, hint: 'Do topo da biblioteca para o cemitério.' },
        exile_top: { name: 'Exilar do topo', icon: 'stack-simple', seat: true, n: true, say: n => `exilar ${n} do topo de`, hint: 'Do topo da biblioteca para o exílio, com a face para cima.' },
        edict: { name: 'Sacrificar, ele escolhe', icon: 'fire', seat: true, n: true, say: n => `fazer sacrificar ${n}:`, hint: 'O bot escolhe o que perde.' },
        grave: { name: 'Exilar do cemitério', icon: 'prohibit', grave: true, say: () => 'exilar do cemitério', hint: 'Tira cartas do cemitério do bot.' },
        raise: { name: 'Pegar do cemitério', icon: 'hand-grabbing', grave: true, say: () => 'pôr no seu campo', hint: 'Do cemitério do bot para o seu campo.' },
    };
    const COMMON = [['Em uma carta', ['exile', 'destroy', 'bounce', 'control', 'tap', 'sacrifice', 'damage', 'shrink', 'goad']],
        ['No jogador', ['hurt', 'lose', 'discard', 'random', 'mill', 'exile_top', 'edict']], ['No cemitério dele', ['grave', 'raise']]];

    function contra(id, line, rem, manual) {
        if (!guard('triggers')) return;
        const card = myCard(id) || {};
        if (box) box.manual = '';
        openBox('contra', { id, line: Number.isInteger(line) ? line : -1, rem: rem || '', manual: manual ? rem : '', name: card.name || '', data: null, op: '', n: 0,
            targets: new Set(), seats: new Set(), all: false, wide: false, until: false, play: '' });
        askContra();
    }

    function askContra() {
        if (box && box.kind === 'contra' && online()) request('contra_options', { source_id: box.id, line: box.line, rem: box.rem });
    }

    // "Resolver efeito" no menu: a mesa abre aquela linha, mesmo que nao tenha visto o acontecimento
    function effect(id, line) {
        if (!guard('triggers')) return;
        if (typeof TQ !== 'undefined' && TQ.closeSheet) TQ.closeSheet();
        sendAction('effect_open', { object_id: id, line });
    }

    function onEffectOpen(result) {
        if (!result.success) return showToast(result.error || 'Não foi possível abrir.');
        gameState.assist_rem = result.reminders || [];
        const item = reminders().find(entry => entry.id === result.id);
        if (!item) return showToast('Esta carta precisa estar anexada para o efeito valer.');
        openReminder(item, item.title === 'Aberto pelo menu da carta');
    }

    // Vai direto ao que resolve: o painel do bot quando a mesa nao leu o efeito, a lista (com este no topo) quando leu
    function openReminder(item, manual) {
        const ready = (item.fx || []).length || item.modes || item.ctr;
        if (item.vs && !ready) return contra(item.obj, Number(item.line) - 1, item.id, manual);
        if (box) closeBox();
        toggleTray(item.id);
        if (box) box.manual = manual ? item.id : '';
    }

    function contraOp() {
        return OPS[box.op] || OPS.exile;
    }

    function contraN() {
        return Math.max(1, Math.min(99, Number(box.n) || 1));
    }

    function readOp() {
        return ((box.data && box.data.ops) || []).findIndex(item => item.op === box.op);
    }

    // As cartas em que a acao cabe: as que o texto aceita, ou todas quando a mesa nao leu (ou o jogador pediu)
    function contraCards() {
        const data = box.data || {};
        if (contraOp().grave) return data.grave || [];
        const index = readOp();
        const cards = (data.cards || []).slice().sort((a, b) => a.land - b.land);
        return index < 0 || box.all ? cards : cards.filter(card => card.fit.includes(index));
    }

    function pickOp(op) {
        const read = (box.data.ops || []).find(item => item.op === op);
        const words = OPS[op];
        box.op = op;
        box.n = (read && read.n) || 1;
        box.counter = (read && read.counter) || '-1/-1';
        box.all = false;
        box.error = '';
        box.targets = new Set(read && read.all ? contraCards().map(card => card.id) : []);
        const seats = (box.data.seats || []).map(item => item.seat);
        box.seats = new Set(words.seat ? (box.data.ev !== null && seats.includes(box.data.ev) ? [box.data.ev] : seats.length === 1 ? seats : []) : []);
        box.until = op === 'exile' ? !!box.data.until : op === 'control' && (box.data.eot || /for as long as/i.test(box.data.text || ''));
        box.play = op === 'exile_top' ? box.data.play || '' : '';
    }

    function onContraResult(action, result) {
        if (action === 'contra_apply') {
            if (result.success) {
                if (box && box.kind === 'contra') { box.manual = ''; closeBox(); }
                const said = (result.done || []).join('. ');
                return showToast(`${said.charAt(0).toUpperCase()}${said.slice(1)}.`, false);
            }
            if (!box || box.kind !== 'contra') return showToast(result.error || 'Não foi possível aplicar.');
            box.busy = false;
            if (result.code === 'warn') {
                paint();
                asking = true;
                askConfirm('Aplicar mesmo assim?', `${result.error} Confira se o efeito passa por isso.`, 'Aplicar assim mesmo')
                    .then(ok => { setTimeout(() => { asking = false; }, 0); if (ok) confirmContra(true); });
                return;
            }
            box.error = result.error || 'Não foi possível aplicar.';
            paint();
            return askContra();
        }
        if (!box || box.kind !== 'contra' || result.req !== undefined && result.req && result.req !== box.req) return;
        if (!result.success) { showToast(result.error); return closeBox(); }
        const first = !box.data;
        box.data = result;
        box.name = result.name;
        if (first) {
            box.wide = !(result.ops || []).length;
            if (!box.wide) pickOp(result.ops[0].op);
        } else {
            const alive = new Set((result.cards || []).concat(result.grave || []).map(card => card.id));
            box.targets = new Set([...box.targets].filter(id => alive.has(id)));
        }
        if (!aiming) paint();
    }

    function contraReady() {
        if (!box.data || !box.op || box.busy) return false;
        return contraOp().seat ? box.seats.size > 0 : box.targets.size > 0;
    }

    function confirmContra(ok) {
        if (!box || box.kind !== 'contra' || !contraReady() || !online()) return;
        const data = { source_id: box.id, line: box.line, op: box.op, ok: ok === true };
        if (box.rem) data.rem = box.rem;
        if (contraOp().n) data.n = contraN();
        if (contraOp().seat) data.seats = [...box.seats]; else data.targets = [...box.targets];
        if (box.op === 'counter') data.counter = box.counter;
        if (box.op === 'edict') data.what = box.data.what;
        if (box.op === 'exile_top' && box.play) data.play = box.play;
        if (box.until && box.op === 'exile') data.until = 'leaves';
        if (box.until && box.op === 'control') data.until = box.data.eot || !/for as long as/i.test(box.data.text || '') ? 'eot' : 'leaves';
        box.busy = true;
        box.error = '';
        sendAction('contra_apply', data);
        paint();
    }

    function contraChip(op, read) {
        const words = OPS[op];
        return `<button type="button" class="as-op${box.op === op ? ' is-on' : ''}" data-act="op" data-op="${op}" aria-pressed="${box.op === op}">${UI.icon(words.icon)}<span>${words.name}${read && read.n && words.n ? ` ${Number(read.n)}` : ''}</span></button>`;
    }

    function contraToggle(label, hint, act, isOn) {
        return `<button type="button" class="as-check${isOn ? ' is-on' : ''}" data-act="${act}" aria-pressed="${isOn}">${UI.icon(isOn ? 'check-circle' : 'circle')}<span>${label}<small>${hint}</small></span></button>`;
    }

    function paintContra() {
        const data = box.data;
        const foot = main => `<div class="ap-foot">${main}<button type="button" class="ap-btn" data-act="close" title="Cancelar (Esc)">Cancelar</button></div>`;
        if (!data) return `${head('', box.name, '')}<div class="ap-body">${note('Lendo a carta e o campo do bot...')}</div>${foot('')}`;
        let body = box.error ? note(esc(box.error), true) : '';
        if (data.text) body += `<div class="as-text"><p>${text(data.text).replace(/\n/g, '<br>')}</p></div>`;
        const read = data.ops || [];
        if (read.length) body += `<p class="ap-label">O que o texto faz</p><div class="as-ops">${read.map(item => contraChip(item.op, item)).join('')}</div>`;
        const known = new Set(read.map(item => item.op));
        if (!box.wide && box.op && !known.has(box.op)) body += `<p class="ap-label">O que você escolheu</p><div class="as-ops">${contraChip(box.op)}</div>`;
        if (box.wide) {
            COMMON.forEach(([title, ops]) => {
                const rest = ops.filter(op => !known.has(op));
                if (rest.length) body += `<p class="ap-label">${title}</p><div class="as-ops">${rest.map(op => contraChip(op)).join('')}</div>`;
            });
        } else body += `<button type="button" class="as-link" data-act="wide">${UI.icon('caret-down')}Outra ação</button>`;
        const words = box.op ? contraOp() : null;
        if (words) {
            body += `<p class="as-op-hint">${esc(words.hint)}</p>`;
            if (words.n) body += `<div class="as-count"><span>Quanto?</span>${stepper('contra', contraN())}</div>`;
            if (words.seat) {
                body += `<p class="ap-label">Em quem</p><div class="as-seats">${data.seats.map(item => `<button type="button" class="as-seat${box.seats.has(item.seat) ? ' is-on' : ''}" data-act="cseat" data-seat="${item.seat}" aria-pressed="${box.seats.has(item.seat)}"><b>${esc(seatNick(item.seat))}</b><span>${item.life} de vida · ${plural(item.hand, 'carta', 'cartas')} na mão · ${item.library} na biblioteca</span></button>`).join('')}</div>`;
            } else {
                const cards = contraCards();
                const hidden = readOp() >= 0 && !words.grave && (data.cards || []).length > cards.length;
                const onField = !words.grave && cards.length;
                const many = data.seats.length > 1;
                body += `<p class="ap-label">Qual carta</p>`;
                if (!cards.length) body += `<p class="as-cond">${words.grave ? 'O cemitério do bot está vazio.' : hidden ? 'Nenhuma carta do bot combina com o que o texto pede.' : 'O bot não tem cartas no campo.'}</p>`;
                body += `<div class="as-row">${onField ? `<button type="button" class="ap-mini as-aim-go" data-act="aim">${UI.icon('crosshair')}Escolher na mesa</button>` : ''}${cards.length > 1 ? `<button type="button" class="ap-mini as-aim-go" data-act="call">${box.targets.size === cards.length ? 'Desmarcar' : `Marcar as ${cards.length}`}</button>` : ''}</div>`;
                if (cards.length) body += `<div class="as-aims is-many">${cards.map(card => {
                    const warn = [card.warn, box.op === 'destroy' && card.solid ? 'é indestrutível' : ''].filter(Boolean).join('; ');
                    return `<button type="button" class="as-aim${box.targets.has(card.id) ? ' is-on' : ''}${warn ? ' is-warn' : ''}" data-act="ccard" data-card="${esc(card.id)}" data-obj="${esc(card.id)}" aria-pressed="${box.targets.has(card.id)}" title="${esc(card.name)}${warn ? ': ' + esc(warn) : ''}">
                        ${card.image ? `<img src="${esc(card.image)}" alt="" loading="lazy">` : '<i></i>'}<b>${esc(card.name)}</b><span>${esc(warn || (many ? seatNick(card.seat) : card.commander ? 'comandante' : card.token ? 'ficha' : ''))}</span></button>`;
                }).join('')}</div>`;
                if (hidden) body += `<button type="button" class="as-link" data-act="callcards">${UI.icon('eye')}Mostrar todas as cartas do bot</button>`;
            }
            if (box.op === 'exile') body += contraToggle('Volta quando esta carta sair do campo', 'A mesa devolve sozinha. Desligado, o exílio é para sempre.', 'until', box.until);
            if (box.op === 'control') {
                const stays = !data.eot && /for as long as/i.test(data.text || '');
                body += contraToggle(stays ? 'Só enquanto esta carta ficar no campo' : 'Só até o fim do turno', 'A mesa devolve sozinha.', 'until', box.until);
            }
            if (box.op === 'exile_top') body += contraToggle('Eu posso jogar a carta exilada', 'Ela aparece nos seus lembretes, com o botão de jogar.', 'play', !!box.play);
        }
        const count = words ? (words.seat ? box.seats.size : box.targets.size) : 0;
        const label = !words ? 'Escolha a ação' : !count ? (words.seat ? 'Escolha o jogador' : 'Escolha a carta') : `${words.name}${words.n ? ` ${contraN()}` : ''}${words.seat ? '' : ` (${plural(count, 'carta', 'cartas')})`}`;
        return `${head(data.image, data.name, '')}<div class="ap-body">${body}</div>${foot(`<button type="button" class="ap-btn is-main" data-act="cgo" ${contraReady() ? '' : 'disabled'}>${UI.icon(box.busy ? 'circle-notch' : 'check', box.busy ? 'icon-spin' : '')}<span>${esc(label)}</span></button>`)}`;
    }

    function onContraClick(act, el) {
        if (box.busy || !box.data) return;
        const flip = (set, value) => { if (set.has(value)) set.delete(value); else set.add(value); };
        if (act === 'cgo') return confirmContra();
        if (act === 'op') { pickOp(el.dataset.op); box.wide = false; }      // a lista recolhe: o que falta escolher fica a vista
        else if (act === 'wide') box.wide = true;
        else if (act === 'amount') box.n = Math.max(1, Math.min(99, contraN() + Number(el.dataset.step)));
        else if (act === 'cseat') flip(box.seats, Number(el.dataset.seat));
        else if (act === 'ccard') flip(box.targets, el.dataset.card);
        else if (act === 'call') box.targets = new Set(box.targets.size === contraCards().length ? [] : contraCards().map(card => card.id));
        else if (act === 'callcards') box.all = true;
        else if (act === 'until') box.until = !box.until;
        else if (act === 'play') box.play = box.play ? '' : box.data.play || 'turn';
        else return;
        paint();
    }

    // ---------------------------------------------------------------- aviso do gatilho que acabou de acontecer
    const put = new Set();      // avisos que o jogador guardou para depois: seguem no botao de lembretes
    function drawPeek() {
        const area = document.getElementById(`playerArea-${mySeat}`);
        let peek = document.getElementById('asPeek');
        const list = area && on('triggers') && botSeats().length && !box && !aiming ? reminders().filter(item => item.m === 'triggers' && isNow(item)
            && !seen.has(item.id) && !put.has(item.id) && (item.vs || (item.fx || []).length || item.modes)) : [];
        const item = list[list.length - 1];
        if (!item) { if (peek) peek.remove(); return; }
        if (!peek) {
            peek = document.createElement('div');
            peek.id = 'asPeek';
            peek.className = 'as-peek';
            peek.setAttribute('role', 'status');
            peek.addEventListener('click', e => {
                e.stopPropagation();
                const button = e.target.closest('button');
                const now = button && reminders().find(entry => entry.id === peek.dataset.id);
                if (!now) return;
                if (button.dataset.go === 'later') { laterAll(); return drawPeek(); }
                if (quickApply(now)) { put.add(now.id); applyReminder(now.id, timesOf(now)); } else openReminder(now, false);
                drawPeek();
            });
        }
        if (peek.parentNode !== area) area.appendChild(peek);
        const said = applyLabel(item) || item.vs || (item.modes ? 'escolher uma opção' : (item.fx || []).map(effect => effect.text).join(' e '));
        const title = item.title || '';      // o nome ja esta em cima: "Causou dano de combate a Bot Medio"
        const when = title.startsWith(`${item.name} `) ? title.slice(item.name.length + 1) : title;
        const html = `${pic(item.img)}<div class="as-peek-main"><b>${esc(item.name)}</b><span>${esc(when.charAt(0).toUpperCase() + when.slice(1))}</span><p>${esc(said.charAt(0).toUpperCase() + said.slice(1))}</p>
            <div class="as-peek-acts"><button type="button" class="ap-btn is-main" data-go="now">${quickApply(item) ? 'Aplicar' : 'Resolver'}</button><button type="button" class="ap-btn" data-go="later" title="Continua no botão de lembretes">Depois${list.length > 1 ? ` (${list.length})` : ''}</button></div></div>`;
        if (peek.dataset.html !== html) { peek.dataset.html = html; peek.innerHTML = html; }
        peek.dataset.id = item.id;
        const pill = document.getElementById('asPill');
        if (pill && document.body.classList.contains('tq-phone')) peek.style.setProperty('--as-top', `${pill.offsetTop + pill.offsetHeight + 6}px`);
    }

    function laterAll() {
        reminders().filter(isNow).forEach(item => put.add(item.id));
    }


    // ---------------------------------------------------------------- menu da carta e folha do celular
    function menuItems(card) {
        const items = [];
        if (!card || card.is_face_down) return items;
        const hint = hintOf(card.id);
        if (on('triggers')) {
            (hint.e || []).forEach(([line, label]) => items.push({ label: `Resolver efeito: ${esc(label.replace(': ', ', '))}`, icon: 'sparkle', action: `AS.effect('${card.id}',${Number(line)}); hideContextMenu();` }));
            if (hint.g) items.push({ label: 'Aplicar no bot...', icon: 'target', action: `AS.contra('${card.id}'); hideContextMenu();` });
        }
        if (on('abilities') && hint.a) {
            items.push({ label: hint.a > 1 ? `Ativar habilidade... (${Number(hint.a)})` : 'Ativar habilidade...', icon: 'lightning', action: `AS.abilities('${card.id}'); hideContextMenu();` });
        }
        if (on('counters') && hint.c) {
            items.push({ label: 'Marcadores sugeridos...', icon: 'plus-circle', action: `AS.counters('${card.id}'); hideContextMenu();` });
        }
        if (on('counters') && proliferable(card.counters).length) {
            items.push({ label: 'Proliferar...', icon: 'arrows-split', action: 'AS.proliferate(); hideContextMenu();' });
        }
        return items;
    }

    const cardMenuBase = showBattlefieldContextMenu;
    showBattlefieldContextMenu = function (e, card, isMe = false) {
        menuCard = isMe && !IS_SPECTATOR ? card : null;
        try {
            return cardMenuBase(e, card, isMe);
        } finally {
            menuCard = null;
        }
    };

    const rowMenuBase = showBattlefieldRowContextMenu;
    showBattlefieldRowContextMenu = function (e) {
        menuRow = !IS_SPECTATOR;
        try {
            return rowMenuBase(e);
        } finally {
            menuRow = false;
        }
    };

    const menuBase = showContextMenu;
    showContextMenu = function (e, items, openUpward = false) {
        try {
            if (menuCard && Array.isArray(items)) {
                const extra = menuItems(myCard(menuCard.id) || menuCard);
                // logo abaixo de "Ver carta": e o que o assistente tem a oferecer para esta carta
                if (extra.length) items = items.slice(0, 1).concat(extra, items.slice(1));
            } else if (menuRow && Array.isArray(items) && on('counters')) {
                items = items.concat([{ label: 'Proliferar...', icon: 'arrows-split', action: 'AS.proliferate(); hideContextMenu();' }]);
            }
        } catch (err) { console.error(err); }
        return menuBase(e, items, openUpward);
    };

    // Celular: a folha da carta ganha os mesmos atalhos, acima das acoes de sempre
    function decorateSheet() {
        const sheet = document.querySelector('.tq-sheet.show[data-kind="card"]');
        if (!sheet || sheet.querySelector('.as-sheet-row') || typeof TQ === 'undefined' || !TQ.st) return;
        const open = TQ.st.sheet;
        if (!open || open.kind !== 'card' || open.zone !== 'battlefield') return;
        const card = myCard(open.id);
        const acts = sheet.querySelector('.tq-acts');
        if (!card || !acts) return;
        const hint = hintOf(card.id);
        const buttons = [];
        if (on('triggers')) {
            (hint.e || []).forEach(([line, label]) => buttons.push(`<button type="button" class="is-wide" onclick="AS.effect('${card.id}',${Number(line)})">${UI.icon('sparkle')}<span>Resolver efeito<small>${esc(label)}</small></span></button>`));
            if (hint.g) buttons.push(`<button type="button" onclick="AS.contra('${card.id}')">${UI.icon('target')}<span>Aplicar no bot</span></button>`);
        }
        if (on('abilities') && hint.a) buttons.push(`<button type="button" onclick="AS.abilities('${card.id}')">${UI.icon('lightning')}<span>Ativar habilidade${hint.a > 1 ? ` (${Number(hint.a)})` : ''}</span></button>`);
        if (on('counters') && hint.c) buttons.push(`<button type="button" onclick="AS.counters('${card.id}')">${UI.icon('plus-circle')}<span>Marcadores sugeridos</span></button>`);
        if (on('counters') && proliferable(card.counters).length) buttons.push(`<button type="button" onclick="AS.proliferate()">${UI.icon('arrows-split')}<span>Proliferar</span></button>`);
        if (buttons.length) acts.insertAdjacentHTML('beforebegin', `<div class="as-sheet-row">${buttons.join('')}</div>`);
    }

    let sheetWatched = null;
    function watchSheet() {
        const sheet = document.querySelector('.tq-sheet');
        if (!sheet || sheet === sheetWatched) return;
        sheetWatched = sheet;
        new MutationObserver(() => { try { decorateSheet(); } catch (err) { console.error(err); } })
            .observe(sheet, { childList: true, attributes: true, attributeFilter: ['class', 'data-kind'] });
    }

    // ---------------------------------------------------------------- ganchos da mesa
    function onState() {
        drawPill();
        drawPeek();
        if (!box) return;
        if (box.kind === 'contra') return box.busy ? null : askContra();
        const module = MODULE_OF[box.kind];
        if (module && !on(module)) return closeBox();
        if (box.kind === 'tray') {
            if (!reminders().length) return closeBox();
            reminders().forEach(item => { if (isNow(item)) seen.add(item.id); });
            askReminderCards();
            return paint();
        }
        if (box.kind === 'prolif') return box.busy ? null : paint();
        if (!myCard(box.id)) {
            const waiting = box.busy;
            closeBox();
            if (!waiting) showToast('A carta saiu do seu campo: o painel foi fechado.', false);
            return;
        }
        if (box.busy || box.loading) return;
        clearTimeout(box.timer);
        if (box.kind === 'ability') box.timer = setTimeout(() => { if (box && box.kind === 'ability' && !box.busy) askPreview(true); }, 160);
        else if (box.kind === 'counters') box.timer = setTimeout(() => { if (box && box.kind === 'counters' && !box.busy) request('counter_list', { object_id: box.id }); }, 160);
    }

    cfAfterRender.push(function () {
        watchSheet();
        tidyBadges();
        drawTurnTags();
        drawPill();
        drawPeek();
        markAims();
        mark(null);
        decorateSheet();
    });

    const handleMessageBase = handleMessage;
    handleMessage = function (data) {
        handleMessageBase(data);
        try {
            if (data && data.type === 'action_result' && data.result) {
                const action = data.action;
                if (action === 'ability_list' || action === 'ability_preview' || action === 'ability_confirm') onAbilityResult(action, data.result);
                else if (action === 'counter_list' || action === 'counter_apply') onCounterResult(action, data.result);
                else if (action === 'proliferate') onProlifResult(data.result);
                else if (action === 'contra_options' || action === 'contra_apply') onContraResult(action, data.result);
                else if (action === 'effect_open') onEffectOpen(data.result);
                else if (action === 'reminder_targets') {
                    if (data.result.success) remCards[data.result.id] = data.result.cards || {};
                    if (data.result.success && box && box.kind === 'tray' && !aiming) paint();
                } else if (action === 'reminder_done' || action === 'reminder_apply') onReminderResult(action, data.result);
            } else if (data && data.type === 'game_state') onState();
        } catch (err) { console.error(err); }
    };

    // Teclas, antes dos atalhos da mesa: Esc fecha, Enter confirma. Com a previa de uma habilidade ou o
    // proliferar abertos os atalhos do jogo nao valem (nada acontece na mesa por engano no meio).
    document.addEventListener('keydown', function (e) {
        if (!box) return;
        if (cfDialogNow || asking) return;
        const field = e.target.closest && e.target.closest('input, textarea, select, [contenteditable="true"]');
        if (field && !field.closest('.ap-panel')) return;
        if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            if (aiming) return stopAiming(true);
            closeBox();
            return;
        }
        if (box.kind === 'tray' || e.ctrlKey || e.metaKey || e.altKey || e.key === 'Tab') return;
        e.stopPropagation();
        if (e.key === 'Enter' && !(e.target.closest && e.target.closest('button, input, textarea, select'))) {
            e.preventDefault();
            if (box.kind === 'ability') confirmAbility();
            else if (box.kind === 'prolif') confirmProlif();
            else if (box.kind === 'contra') confirmContra();
        }
    }, true);

    // Lista de habilidades e sugestoes de marcador: um clique fora fecha (como um menu). A previa, o
    // proliferar e os lembretes ficam: o jogador mexe na mesa com eles abertos.
    document.addEventListener('mousedown', function (e) {
        if (!box || sheetMode() || (box.kind !== 'list' && box.kind !== 'counters')) return;
        if (!box.root.contains(e.target) && !e.target.closest('.cf-dialog, .context-menu')) closeBox();
    }, true);

    window.addEventListener('resize', function () {
        if (box) place();
        drawPill();
    });

    return { abilities, counters, proliferate, toggleTray, close: closeBox, on, effect, contra };
})();
