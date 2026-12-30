/* AUTOPAY: Assistente de Jogo na mesa: Auto-Pay (painel de pagamento) e reserva de mana.

   Carregado depois do script da partida (game.html) e usa o que ele ja tem: gameState, mySeat,
   sendAction, moveCard, showToast, askConfirm, UI... Aqui fica SO a tela. Quem le as cartas,
   calcula e confere o pagamento e o servidor (engine/assist e as acoes autopay_* do consumer):
   nada do que a tela manda e aceito sem ser recalculado la.

   Com o Auto-Pay ligado, jogar da mao ou da zona de comando uma carta que nao e terreno abre
   antes o painel; nada muda na mesa ate o jogador confirmar. Desligado, este arquivo nao muda
   nenhuma jogada: so desenha a reserva de mana de quem tiver mana nela. */
const AP = (function () {
    'use strict';

    const TYPES = ['W', 'U', 'B', 'R', 'G', 'C'];
    const MANA_NAMES = { W: 'Branca', U: 'Azul', B: 'Preta', R: 'Vermelha', G: 'Verde', C: 'Incolor' };
    const CAST_ZONES = ['hand', 'command'];
    const esc = escapeHtml;

    let pay = null;          // painel de pagamento aberto
    let poolBox = null;      // editor da reserva aberto
    let reqSeq = 0;          // numero de cada pedido: resposta de pedido antigo e descartada
    let batch = null;        // jogadas para o campo interceptadas no mesmo instante (arrasto de varias cartas)
    let direct = false;      // "Pagar a mao" em andamento: a jogada passa direto, sem abrir o painel de novo
    let asking = false;      // pergunta do pagamento letal aberta: Esc e Enter sao dela, nao do painel
    let touchedAt = 0;       // quando o jogador mexeu na caixa das configuracoes

    // ---------------------------------------------------------------- leitura do estado
    function seatAssist(seat) {
        return (((gameState && gameState.assist) || {}).seats || {})[seat] || {};
    }

    function enabled() {
        return !IS_SPECTATOR && seatAssist(mySeat).autopay === true;
    }

    function poolOf(seat) {
        const saved = ((gameState && gameState.mana_pool) || {})[seat] || {};
        const pool = {};
        TYPES.forEach(mana => { pool[mana] = Math.max(0, Number(saved[mana]) || 0); });
        return pool;
    }

    function poolTotal(pool) {
        return TYPES.reduce((total, mana) => total + (pool[mana] || 0), 0);
    }

    // A carta, se estiver na minha mao ou na minha zona de comando
    function myCard(id) {
        const zones = gameState && gameState.zones_data && gameState.zones_data[mySeat];
        if (!zones) return null;
        for (const zone of CAST_ZONES) {
            const card = (zones[zone] || []).find(item => item.id === id);
            if (card) return { card, zone };
        }
        return null;
    }

    // Conjurar do cemiterio: so a carta minha com um custo que permita, e so quando o jogador pede (menu ou
    // janela da carta). Arrastar do cemiterio para o campo continua sendo reanimar, sem painel nenhum.
    const GRAVE_WORDS = /^(?:Flashback|Escape|Disturb|Jump-start|Retrace|Harmonize|Mayhem)(?:[ \u2014]|$)/m;

    function graveCard(id) {
        const zones = gameState && gameState.zones_data && gameState.zones_data[mySeat];
        const card = ((zones && zones.graveyard) || []).find(item => item.id === id);
        return card && GRAVE_WORDS.test(card.oracle_text || '') ? { card, zone: 'graveyard' } : null;
    }

    function castable(id) {
        return myCard(id) || graveCard(id);
    }

    function openFromGrave(id) {
        closeZoneViewer();
        open(id, {});
    }

    function isLand(card) {
        return /\bland\b/i.test(String(card.type_line || '').split(' // ')[0]);
    }

    function online() {
        return NET.online && socket && socket.readyState === WebSocket.OPEN;
    }

    function sheetMode() {
        return document.body.classList.contains('tq') || window.innerWidth <= 700;
    }

    function symbols(list) {
        return UI.mana((list || []).map(mana => `{${mana}}`).join(''));
    }

    function poolSymbols(pool) {
        return TYPES.filter(mana => pool[mana] > 0).map(mana =>
            `<span class="ap-m">${symbols([mana])}${pool[mana] > 1 ? `<b>${Number(pool[mana])}</b>` : ''}</span>`).join('');
    }

    // Mana de uma fonte: ate quatro simbolos por extenso; mais do que isso, um de cada tipo com a quantidade
    function manaList(list) {
        list = list || [];
        if (list.length <= 4) return symbols(list);
        const count = {};
        list.forEach(mana => { count[mana] = (count[mana] || 0) + 1; });
        return poolSymbols(count);
    }

    function plural(count, one, many) {
        return `${count} ${count === 1 ? one : many}`;
    }

    // ---------------------------------------------------------------- interceptar a jogada
    // So com o Auto-Pay ligado; so carta minha, da mao ou do comando, que nao seja terreno, indo
    // para o MEU campo e de face para cima. Todo o resto segue como sempre.
    function wants(id, data) {
        if (direct || !enabled() || !gameState || typeof id !== 'string') return null;
        if (data && data.face_down) return null;
        if (data && data.target_seat !== undefined && data.target_seat !== null && Number(data.target_seat) !== mySeat) return null;
        const found = myCard(id);
        if (!found || isLand(found.card)) return null;
        return found;
    }

    // Quem virou terrenos antes de jogar a carta ja pagou: ela entra direto, sem o painel cobrar de novo
    const byHand = { turn: -1, ids: new Set() };
    function noteTaps(action, data) {
        const turn = gameState ? gameState.turn_number : -1;
        if (byHand.turn !== turn) { byHand.turn = turn; byHand.ids.clear(); }
        if (action === 'mana_virar') byHand.ids.add('pagar');
        else if (action === 'undo' || action === 'untap_all') byHand.ids.clear();
        else if (action === 'tap_card' && data) {
            const card = (((gameState.zones_data || {})[mySeat] || {}).battlefield || []).find(item => item.id === data.object_id);
            if (!card || !isLand(card)) return;
            if (card.is_tapped) byHand.ids.delete(card.id); else byHand.ids.add(card.id);
        }
    }
    function alreadyPaid() {
        noteTaps('', null);
        if (!byHand.ids.size) return false;
        byHand.ids.clear();
        return true;
    }

    const moveCardBase = moveCard;
    moveCard = function (objId, zone, targetSeat = null, row = null) {
        if (zone === 'battlefield' && online() && wants(objId, { target_seat: targetSeat })) {
            if (alreadyPaid()) {
                direct = true;
                try { return moveCardBase(objId, zone, targetSeat, row); } finally { direct = false; }
            }
            closeModal();
            closeZoneViewer();
            open(objId, { row });
            return;
        }
        return moveCardBase(objId, zone, targetSeat, row);
    };

    const sendActionBase = sendAction;
    sendAction = function (action, data = {}) {
        if (action === 'move_card' && data && data.zone === 'battlefield' && online() && wants(data.object_id, data)) {
            if (!batch && alreadyPaid()) return sendActionBase(action, data);
            // Soltar varias cartas de uma vez manda uma jogada por carta: espera o fim do gesto
            if (!batch) {
                batch = [];
                setTimeout(flushBatch, 0);
            }
            batch.push(data);
            return true;
        }
        noteTaps(action, data);
        return sendActionBase(action, data);
    };

    function flushBatch() {
        const moves = batch || [];
        batch = null;
        if (moves.length === 1) {
            dropGhost(moves[0].object_id);
            open(moves[0].object_id, { row: moves[0].row || null, move: moves[0] });
            return;
        }
        moves.forEach(data => sendActionBase('move_card', data));
        if (moves.length) showToast('Várias cartas de uma vez: o Auto-Pay não abre. Jogue uma por vez para ele ajudar.', false, 3800);
    }

    // Alguns caminhos da mesa (janela da zona de comando) desenham a carta no campo antes de o
    // servidor responder. A jogada ficou esperando o painel: esse desenho adiantado sai.
    function dropGhost(id) {
        if (!myCard(id)) return;
        document.querySelectorAll('.player-battlefield .card').forEach(el => { if (el.dataset.id === id) el.remove(); });
    }

    // O "Auto-Pay (beta)" antigo adivinhava as fontes no navegador. As entradas dele (menu da
    // carta e botao da janela da carta) agora abrem este painel, que e conferido pelo servidor.
    openAutopayModal = function (card) {
        if (card && card.id) open(card.id, {});
    };

    // ---------------------------------------------------------------- painel de pagamento
    function newKey() {
        return 'ap' + Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
    }

    function open(id, opts) {
        if (IS_SPECTATOR || !gameState) return;
        const found = castable(id);
        if (!found) {
            showToast('Essa carta não está num lugar de onde você possa conjurá-la.');
            return;
        }
        if (!online()) {
            warnOffline();
            return;
        }
        close();
        closePool();
        closeModal();
        hideContextMenu();
        hideCardHoverPreview();
        const root = document.createElement('div');
        root.className = 'ap-panel';
        root.id = 'apPanel';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Auto-Pay: pagamento de ' + (found.card.name || 'carta'));
        const shade = document.createElement('div');
        shade.className = 'ap-shade';
        shade.addEventListener('click', () => close());
        root.addEventListener('click', onPanelClick);
        pay = {
            id, card: found.card, zone: found.zone, row: (opts && opts.row) || null, move: (opts && opts.move) || null,
            key: newKey(), root, shade,
            request: { face: 0, x: 0, adjust: 0, phyrexian: [], sources: null, choices: {}, amounts: {}, extras: {}, delve: 0, prefer: 'safe' },
            preview: null, req: 0, confirmReq: 0, loading: true, busy: false, edit: false, note: '', error: '', timer: null,
        };
        document.body.appendChild(shade);
        document.body.appendChild(root);
        ask(false);
        if (!sheetMode()) {
            const main = root.querySelector('.ap-btn.is-main');
            if (main) main.focus({ preventScroll: true });
        }
    }

    function close() {
        if (!pay) return;
        clearTimeout(pay.timer);
        pay.root.remove();
        pay.shade.remove();
        pay = null;
        markSources();
    }

    function ask(quiet) {
        if (!pay) return;
        pay.req = ++reqSeq;
        pay.quiet = !!quiet;
        if (!quiet) pay.loading = true;
        const sent = sendActionBase('autopay_preview', Object.assign({ object_id: pay.id, req: pay.req }, pay.request));
        if (!sent) {
            pay.loading = false;
            pay.error = 'Sem conexão: não deu para calcular o pagamento.';
        }
        paint();
    }

    function takePreview(preview) {
        pay.preview = preview;
        const asked = preview.request || {};
        pay.request = {
            face: preview.face || 0, x: asked.x || 0, adjust: asked.adjust || 0, phyrexian: asked.phyrexian || [],
            sources: Array.isArray(asked.sources) ? asked.sources : null, choices: asked.choices || {},
            amounts: asked.amounts || {}, extras: asked.extras || {}, delve: asked.delve || 0, prefer: asked.prefer === 'few' ? 'few' : 'safe',
        };
        pay.loading = false;
    }

    function onPreview(result) {
        if (!pay || result.req !== pay.req) return;
        if (!result.success) {
            if (result.code === 'gone') {
                close();
                showToast(result.error || 'Essa carta não está mais na sua mão.');
                return;
            }
            pay.loading = false;
            pay.error = result.error || 'Não foi possível calcular o pagamento.';
            paint();
            return;
        }
        const before = pay.preview && pay.preview.sig;
        takePreview(result.preview);
        pay.error = '';
        // (a cor escolhida que eu mesmo acabei de marcar tambem muda a mesa: ai nao e novidade)
        if (pay.quiet && !pay.mine && before && before !== result.preview.sig) pay.note = 'A mesa mudou: o pagamento foi recalculado.';
        pay.mine = false;
        paint();
    }

    function onConfirm(result) {
        if (!pay || result.req !== pay.confirmReq) return;
        if (result.success) {
            close();
            return;
        }
        pay.busy = false;
        if (result.code === 'duplicate') {
            close();
            return;
        }
        if (result.code === 'gone') {
            close();
            showToast(result.error || 'Essa carta não está mais na sua mão.');
            return;
        }
        if (result.preview) takePreview(result.preview);
        if (result.code === 'stale') {
            pay.note = 'A mesa mudou antes da confirmação. Nada foi pago: confira o pagamento de novo.';
            pay.error = '';
        } else {
            pay.error = result.error || 'Não foi possível concluir o pagamento. Nada foi alterado.';
        }
        paint();
    }

    function confirmPay() {
        if (!pay || pay.busy || pay.loading || !pay.preview || pay.preview.manual) return;
        const plan = pay.preview.plan;
        if (!plan || !plan.payable || (pay.preview.invalid_sources || []).length) return;
        const send = lethalOk => {
            if (!pay || !pay.busy) return;
            pay.confirmReq = ++reqSeq;
            const data = Object.assign({
                object_id: pay.id, req: pay.confirmReq, rev: pay.preview.rev, sig: pay.preview.sig, key: pay.key,
                row: pay.row, lethal_ok: lethalOk,
            }, pay.request);
            pay.busy = sendActionBase('autopay_confirm', data);
            if (!pay.busy) {
                pay.error = 'Sem conexão: o pagamento não foi enviado.';
                paint();
            }
        };
        const go = lethalOk => {
            if (!pay || pay.busy) return;
            pay.busy = true;      // o botao trava ja: um segundo clique nao manda outro pedido
            pay.note = '';
            pay.error = '';
            paint();
            send(lethalOk);
        };
        if (plan.lethal) {
            asking = true;
            askConfirm('Pagar e ficar sem vida?',
                `Este pagamento custa ${plan.life_loss} de vida: você fica com ${plan.life_after} e sai da partida.`,
                'Pagar assim mesmo', true).then(ok => {
                // A tecla que respondeu a pergunta ainda esta sendo entregue: so depois dela o painel volta a ouvir
                setTimeout(() => { asking = false; }, 0);
                if (ok) go(true);
            });
            return;
        }
        go(false);
    }

    // "Pagar a mao": a carta vai para o campo exatamente como iria sem o assistente
    function payByHand() {
        if (!pay || pay.busy) return;
        const { id, row, move } = pay;
        close();
        // moveCardBase manda a jogada pelo sendAction da mesa, que este arquivo intercepta: sem a
        // marca, a jogada voltava a abrir o painel e a carta nunca saia da mao
        direct = true;
        try {
            if (move) sendActionBase('move_card', move);
            else moveCardBase(id, 'battlefield', null, row);
        } finally {
            direct = false;
        }
    }

    function change(patch) {
        if (!pay || pay.busy) return;
        Object.assign(pay.request, patch);
        pay.note = '';
        pay.error = '';
        ask(false);
    }

    // Fontes marcadas agora (as do plano, enquanto o jogador nao escolheu a dedo)
    function chosenSources() {
        if (Array.isArray(pay.request.sources)) return pay.request.sources.slice();
        const plan = pay.preview && pay.preview.plan;
        return plan ? plan.taps.map(tap => tap.id) : [];
    }

    function onPanelClick(e) {
        const el = e.target.closest('[data-act]');
        if (!el || !pay || el.disabled) return;
        const act = el.dataset.act;
        if (act === 'close' || act === 'cancel') close();
        else if (act === 'confirm') confirmPay();
        else if (act === 'manual') payByHand();
        else if (act === 'edit') { pay.edit = !pay.edit; paint(); }
        else if (act === 'face') change({ face: Number(el.dataset.face) || 0, x: 0, adjust: 0, phyrexian: [], sources: null, choices: {}, extras: {}, delve: 0, prefer: 'safe' });
        else if (act === 'extra') {
            // custo que o jogador escolhe: um alternativo por vez (Overload) e os opcionais a mais (Kicker)
            const options = (pay.preview && pay.preview.cost && pay.preview.cost.options) || [];
            const option = options.find(item => item.key === el.dataset.key);
            if (!option) return;
            const extras = Object.assign({}, pay.request.extras);
            const now = Number(extras[option.key]) || 0;
            const next = option.repeat ? Math.max(0, Math.min(20, now + Number(el.dataset.step))) : (now ? 0 : 1);
            if (option.kind === 'alt') options.forEach(item => { if (item.kind === 'alt') delete extras[item.key]; });
            if (next) extras[option.key] = next;
            else delete extras[option.key];
            const patch = { extras, phyrexian: [], sources: null, choices: {} };
            if (option.kind === 'alt') patch.x = 0;
            change(patch);
        }
        else if (act === 'delve') {
            const cost = (pay.preview && pay.preview.cost && pay.preview.cost.delve) || { max: 0 };
            const now = pay.request.delve || 0;
            change({ delve: el.dataset.step === 'max' ? cost.max : Math.max(0, Math.min(40, now + Number(el.dataset.step))), sources: null, choices: {} });
        }
        else if (act === 'offer') {
            // as fontes que ficaram esperando (ficha de sacrificar, criatura que acabou de entrar, carta da mao) fecham a conta
            const offer = pay.preview && pay.preview.offer;
            if (offer) change({ sources: offer.sources.slice(), choices: Object.assign({}, offer.choices) });
        }
        else if (act === 'amount') {
            // quantidade de uma fonte que conta coisas da mesa (Gaea's Cradle): o jogador corrige a contagem
            const amounts = Object.assign({}, pay.request.amounts);
            if (el.dataset.step === 'reset') delete amounts[el.dataset.id];
            else amounts[el.dataset.id] = Math.max(0, Math.min(60, (Number(el.dataset.now) || 0) + Number(el.dataset.step)));
            change({ amounts });
        }
        else if (act === 'color') {
            // "mana da cor escolhida": a mesa nao sabe a cor, o dono diz (fica guardada na carta, para todos)
            const color = el.dataset.on === '1' ? '' : el.dataset.color;
            if (sendActionBase('mana_color', { object_id: el.dataset.id, color })) {
                pay.mine = true;
                pay.loading = true;
                paint();
                // a mesa responde com o estado novo, e o painel refaz a conta; se nao vier, refaz assim mesmo
                clearTimeout(pay.timer);
                pay.timer = setTimeout(() => { if (pay && !pay.busy) ask(true); }, 900);
            }
        }
        // (sobre o pedido, nao sobre a previa: dois cliques seguidos somam dois)
        else if (act === 'x') change({ x: Math.max(0, Math.min(99, (pay.request.x || 0) + Number(el.dataset.step))) });
        else if (act === 'adjust') change({ adjust: Math.max(-30, Math.min(30, (pay.request.adjust || 0) + Number(el.dataset.step))) });
        else if (act === 'phy') {
            const index = Number(el.dataset.index);
            const others = pay.request.phyrexian.filter(item => item !== index);
            change({ phyrexian: el.dataset.life === '1' ? others.concat(index).sort((a, b) => a - b) : others });
        }
        else if (act === 'prefer') change({ prefer: el.dataset.prefer === 'few' ? 'few' : 'safe', sources: null, choices: {} });
        else if (act === 'suggest') change({ prefer: 'safe', sources: null, choices: {} });
        else if (act === 'src') {
            const id = el.dataset.id;
            const now = chosenSources();
            const choices = Object.assign({}, pay.request.choices);
            if (now.includes(id)) {
                delete choices[id];
                change({ sources: now.filter(item => item !== id), choices });
            } else change({ sources: now.concat(id), choices });
        }
        else if (act === 'opt') {
            const id = el.dataset.id;
            const now = chosenSources();
            const choices = Object.assign({}, pay.request.choices);
            const option = Number(el.dataset.option);
            if (choices[id] === option && now.includes(id)) delete choices[id];   // de novo na mesma: solta a escolha
            else choices[id] = option;
            change({ sources: now.includes(id) ? now : now.concat(id), choices });
        }
    }

    // ---------------------------------------------------------------- desenho do painel
    function stepper(act, value, canDown, canUp, label) {
        return `<span class="ap-step">
            <button type="button" class="ap-mini" data-act="${act}" data-step="-1" ${canDown ? '' : 'disabled'} aria-label="${label}: menos 1">${UI.icon('minus')}</button>
            <b>${value}</b>
            <button type="button" class="ap-mini" data-act="${act}" data-step="1" ${canUp ? '' : 'disabled'} aria-label="${label}: mais 1">${UI.icon('plus')}</button>
        </span>`;
    }

    function note(text, bad, icon) {
        return `<div class="ap-note${bad ? ' is-bad' : ''}">${UI.icon(icon || (bad ? 'warning-circle' : 'info'))}<div>${text}</div></div>`;
    }

    function generic(amount) {
        const sign = amount < 0 ? '−' : '+';
        return `${sign} ${UI.mana(`{${Math.abs(amount)}}`)}`;
    }

    // Custos que o jogador escolhe: Kicker, Overload, "em vez de pagar"... Do cemiterio, por qual custo sai.
    function optionRows(cost) {
        const list = cost.options || [];
        const lastAlt = cost.zone === 'graveyard' && list.filter(option => option.kind === 'alt' && !option.off).length < 2;
        return list.map(option => {
            const price = option.cost ? UI.mana(option.cost) : (option.kind === 'alt' ? 'sem mana' : '');
            const small = option.off || option.note;
            const text = `<span>${esc(option.label)} <b class="ap-price">${option.kind === 'add' ? '+ ' : ''}${price}</b>${small ? `<small>${esc(small)}</small>` : ''}</span>`;
            const key = esc(option.key);
            if (option.repeat) {
                return `<div class="ap-line">${text}<span class="ap-step">
                    <button type="button" class="ap-mini" data-act="extra" data-key="${key}" data-step="-1" ${option.count > 0 ? '' : 'disabled'} aria-label="${esc(option.label)}: menos 1">${UI.icon('minus')}</button>
                    <b>${Number(option.count)}</b>
                    <button type="button" class="ap-mini" data-act="extra" data-key="${key}" data-step="1" ${option.count < 20 && !option.off ? '' : 'disabled'} aria-label="${esc(option.label)}: mais 1">${UI.icon('plus')}</button></span></div>`;
            }
            const fixed = option.off || (lastAlt && option.kind === 'alt' && option.count);
            return `<div class="ap-line${option.off ? ' is-off' : ''}">${text}
                <button type="button" class="ap-check${option.count ? ' is-on' : ''}" data-act="extra" data-key="${key}" ${fixed ? 'disabled' : ''}
                    aria-pressed="${!!option.count}" aria-label="${option.count ? 'Não pagar' : 'Pagar'} ${esc(option.label)}">${UI.icon('check')}</button></div>`;
        });
    }

    // O que a opcao escolhida pede e a mesa nao faz
    function todoNote(cost) {
        const list = (cost && cost.todo) || [];
        if (!list.length) return '';
        return note(`<b>Fica com você:</b> ${list.map(item => `${esc(item.label)}: ${esc(item.text)}`).join('. ')}.`, false, 'hand-palm');
    }

    function costRows(preview) {
        const cost = preview.cost;
        const rows = optionRows(cost);
        if (cost.x_count) {
            const max = cost.x_max;
            const hint = max === undefined ? '' : `<small>com as fontes sugeridas, até ${Number(max)}</small>`;
            rows.push(`<div class="ap-line"><span>Valor de X${cost.x_count > 1 ? ` (pago ${cost.x_count} vezes)` : ''}${hint}</span>${stepper('x', Number(cost.x), cost.x > 0, cost.x < 99, 'X')}</div>`);
        }
        (cost.phyrexian || []).forEach(item => {
            // Vida paga so com a vida que se tem (e se nada no campo proibir): ai o botao fica apagado
            const cant = item.can_life === false;
            const why = !cant ? '' : `<small>${cost.no_life ? `${esc(cost.no_life)} no campo: ninguém pode pagar vida` : 'você não tem 2 de vida para pagar'}</small>`;
            rows.push(`<div class="ap-line"><span>${UI.mana(item.symbol)} mana phyrexiana${why}</span>
                <span class="ap-seg">
                    <button type="button" class="ap-mini${item.life ? '' : ' is-on'}" data-act="phy" data-index="${Number(item.index)}" data-life="0" aria-pressed="${!item.life}">mana</button>
                    <button type="button" class="ap-mini is-life${item.life ? ' is-on' : ''}" data-act="phy" data-index="${Number(item.index)}" data-life="1" aria-pressed="${!!item.life}" ${cant ? 'disabled' : ''}>2 de vida</button>
                </span></div>`);
        });
        if (cost.tax) rows.push(`<div class="ap-line"><span>Imposto do comandante</span><span class="ap-amount">${generic(cost.tax)}</span></div>`);
        (cost.rules || []).forEach(rule => {
            rows.push(`<div class="ap-line"><span>${esc(rule.name)}</span><span class="ap-amount">${generic(rule.amount)}</span></div>`);
        });
        (cost.reducers || []).forEach(item => {
            rows.push(`<div class="ap-line"><span>${esc(item.name)}</span><span class="ap-amount">${generic(item.amount)}</span></div>`);
        });
        if (cost.delve) {
            const { value, max } = cost.delve;
            rows.push(`<div class="ap-line"><span>Delve<small>cada carta exilada do seu cemitério paga ${UI.mana('{1}')}; dá para usar até ${Number(max)}</small></span>
                <span class="ap-step">
                    <button type="button" class="ap-mini" data-act="delve" data-step="-1" ${value > 0 ? '' : 'disabled'} aria-label="Delve: menos 1">${UI.icon('minus')}</button>
                    <b>${Number(value)}</b>
                    <button type="button" class="ap-mini" data-act="delve" data-step="1" ${value < max ? '' : 'disabled'} aria-label="Delve: mais 1">${UI.icon('plus')}</button>
                    <button type="button" class="ap-mini" data-act="delve" data-step="max" ${value < max ? '' : 'disabled'} aria-label="Delve: usar o máximo">máx.</button>
                </span></div>`);
        }
        const adjust = Number(cost.adjust) || 0;
        const shown = adjust > 0 ? `+${adjust}` : (adjust < 0 ? `−${Math.abs(adjust)}` : '0');
        rows.push(`<div class="ap-line"><span>Ajuste do genérico<small>para custo a mais ou a menos que a mesa não calcula</small></span>${stepper('adjust', shown, adjust > -30, adjust < 30, 'Ajuste do genérico')}</div>`);
        return `<div><p class="ap-label">Custo</p><div class="ap-box">${rows.join('')}</div></div>`;
    }

    function hurtText(item) {
        const parts = [];
        if (item.damage) parts.push(`causa ${Number(item.damage)} de dano a você`);
        if (item.life) parts.push(`custa ${Number(item.life)} de vida`);
        return parts.length ? `<span class="ap-hurt">${parts.join(' e ')}</span>` : '';
    }

    // O que acontece com a fonte: virar, pagar o custo de ativacao, sacrificar, exilar da mao.
    // Perder a carta aparece com destaque (vermelho quando e coisa de valor, que so entra por escolha).
    function tapLine(tap) {
        if (tap.helper) {
            const share = tap.mana[0] === 'C' ? UI.mana('{1}') : symbols(tap.mana);
            return `<span>${tap.helper === 'convoke' ? 'virar para convocar' : 'virar para improvisar'}: paga ${share}</span>`;
        }
        const mana = manaList(tap.mana);
        const paid = tap.cost ? `pagar ${UI.mana(tap.cost)} e ` : '';
        if (tap.after === 'exile') return `<span class="${tap.explicit ? 'ap-hurt' : 'ap-warn'}">${paid}exilar da sua mão para gerar ${mana}</span>`;
        if (tap.after === 'sacrifice') {
            return `<span class="${tap.explicit ? 'ap-hurt' : 'ap-warn'}">${paid}${tap.no_tap ? 'sacrificar' : 'virar e sacrificar'} para gerar ${mana}</span>`;
        }
        if (tap.no_tap) return `<span>${paid}gerar ${mana}, sem virar</span>`;
        return `<span>${paid}virar para gerar ${mana}</span>`;
    }

    function afterText(option) {
        if (option.after === 'sacrifice') return 'sacrifica a carta';
        if (option.after === 'exile') return 'exila a carta da mão';
        return '';
    }

    function pic(image) {
        return image ? `<img class="ap-pic" src="${esc(image)}" alt="" loading="lazy">` : '<span class="ap-pic"></span>';
    }

    function planRows(preview) {
        const plan = preview.plan;
        // Busca cortada sem achar pagamento: o Auto-Pay nao sabe se falta mana, entao nao mostra plano pela metade
        if (!plan.payable && plan.exhaustive === false) return missingNote(preview);
        const rows = [];
        if (Object.keys(plan.pool_used || {}).length) {
            rows.push(`<li class="ap-tap"><span class="ap-pic is-pool">${UI.icon('drop')}</span>
                <div class="ap-tap-text"><b>Reserva de mana</b><span>usar ${poolSymbols(plan.pool_used)}</span></div></li>`);
        }
        plan.taps.forEach(tap => {
            // (o custo de ativar e o sacrificio ja estao na frase de cima)
            const extra = (tap.notes || []).filter(text => !(tap.cost && /^custa .* para ativar$/.test(text)) && !(tap.after && text === 'a própria carta é sacrificada'))
                .map(text => `<span class="ap-dim">${esc(text)}</span>`).join('');
            const gain = tap.gain ? `<span class="ap-dim">você ganha ${Number(tap.gain)} de vida</span>` : '';
            rows.push(`<li class="ap-tap">${pic(tap.image)}
                <div class="ap-tap-text"><b>${esc(tap.name)}</b>${tapLine(tap)}
                ${hurtText(tap)}${tap.warn ? `<span class="ap-warn">${esc(tap.warn)}</span>` : ''}${gain}${extra}</div></li>`);
        });
        (plan.life_parts || []).filter(part => part.kind === 'phyrexian').forEach(part => {
            rows.push(`<li class="ap-tap"><span class="ap-pic is-life">${UI.icon('heart')}</span>
                <div class="ap-tap-text"><b>Mana phyrexiana</b><span class="ap-hurt">pagar ${Number(part.amount)} de vida no lugar da mana</span></div></li>`);
        });
        if (!rows.length && plan.payable) rows.push('<li class="ap-tap"><div class="ap-tap-text"><span>Nada a pagar: o custo é zero.</span></div></li>');
        const title = preview.mode === 'custom' ? 'Sua escolha' : (preview.mode === 'few' ? 'Com menos permanentes' : 'Pagamento sugerido');
        let html = rows.length ? `<div><p class="ap-label">${title}</p><div class="ap-box"><ul class="ap-taps">${rows.join('')}</ul></div></div>` : '';
        if (!plan.payable) html += missingNote(preview) + offerHtml(preview);
        else if (plan.exhaustive === false) {
            html += note('Há fontes diferentes demais na mesa e o Auto-Pay parou de procurar: este pagamento vale, mas pode haver um melhor. Confira antes de confirmar.');
        }
        return html;
    }

    // A conta nao fecha com o que entra sozinho, mas fecha com fontes que esperam o jogador
    function offerHtml(preview) {
        const offer = preview.offer;
        if (!offer || !(offer.extra || []).length) return '';
        const names = offer.extra.map(item => {
            const how = item.after === 'sacrifice' ? 'sacrificar' : (item.after === 'exile' ? 'exilar da mão' : (item.warn || ''));
            return `${esc(item.name)}${how ? ` <i>(${esc(how)})</i>` : ''}`;
        }).join(', ');
        const life = offer.life_loss ? ` · <i class="is-bad">−${Number(offer.life_loss)} de vida</i>` : '';
        return `<button type="button" class="ap-alt is-offer" data-act="offer">${UI.icon('plus')}
            <span>Fecha usando também: ${names}<small>toque para ver esse pagamento; nada acontece antes de confirmar${life}</small></span></button>`;
    }

    function missingNote(preview) {
        const plan = preview.plan;
        if (preview.cost.needs_mode && !(plan.missing || []).length) {
            return note('<b>Escolha pelo menos um modo.</b> Esta carta não pode ser conjurada sem nenhum: marque em “Custo”.', true);
        }
        if (plan.exhaustive === false && !plan.life_short) {
            return note(`<b>O Auto-Pay não conseguiu calcular este pagamento: há fontes diferentes demais na mesa.</b>
                Ele não sabe dizer se falta mana. ${preview.mode === 'custom' ? 'Marque só as fontes que você vai usar' : 'Escolha as fontes em “Alterar pagamento”'} ou pague à mão.`, true);
        }
        const missing = UI.mana((plan.missing || []).join(''));
        const tapped = preview.tapped_sources ? ` ${plural(preview.tapped_sources, 'fonte sua já está virada', 'fontes suas já estão viradas')}.` : '';
        const custom = preview.mode === 'custom' ? ' Marque mais fontes ou volte à sugestão.' : ' Você ainda pode pagar à mão.';
        if (plan.life_short && !(plan.missing || []).length) {
            return note(`<b>Você não tem vida para pagar isso.</b> Vida paga (mana phyrexiana, fonte que pede vida para virar) só sai da vida que você tem.
                ${preview.mode === 'custom' ? 'Troque as fontes' : 'Pague a mana phyrexiana com mana'} ou pague à mão.`, true);
        }
        // Fontes que o Auto-Pay nao usa (ficha de sacrificar, custo para ativar) ou le pela metade: a mana
        // pode estar na mesa. Nao e erro, e limite dele.
        const blind = preview.unrecognized || [];
        const half = preview.partial || [];
        // Aura ou carta de nome escolhido que pode estar numa fonte minha: ela ficou fora da sugestao
        const held = preview.mode === 'custom' ? [] : (preview.held || []);
        if (blind.length || half.length || held.length) {
            const parts = [];
            if (held.length) parts.push(`deixou de fora as fontes que <b>${esc(held.join(', '))}</b> pode ter atingido (a mesa não sabe em que permanente ${held.length > 1 ? 'estão' : 'está'})`);
            if (blind.length) parts.push(`não usa <b>${esc(blind.join(', '))}</b> (sacrifício, custo para ativar ou texto que ele não lê)`);
            if (half.length) parts.push(`só lê uma parte da mana de <b>${esc(half.join(', '))}</b>`);
            return note(`<b>O Auto-Pay não fecha esta conta sozinho: falta ${missing || 'mana'}.</b>${tapped}
                Ele ${parts.join(' e ')}. ${held.length ? 'Em “Alterar pagamento”, marque as fontes que não foram atingidas; ou vire à mão e use “Pagar à mão”.'
                    : 'Se essa mana resolve, vire à mão e use “Pagar à mão”.'}`, true);
        }
        return note(`<b>Não dá para pagar: falta ${missing || 'mana'}.</b>${tapped}${custom}`, true);
    }

    function sourceRows(preview) {
        const chosen = new Set(chosenSources());
        const used = {};
        ((preview.plan && preview.plan.taps) || []).forEach(tap => { used[tap.id] = tap.option; });
        const pinned = pay.request.choices || {};
        const invalid = new Set(preview.invalid_sources || []);
        if (!preview.sources.length) return note('Nenhuma permanente sua foi reconhecida como fonte de mana.', false);
        const rows = preview.sources.map(source => {
            const usable = !source.tapped && source.options.length > 0;
            const on = chosen.has(source.id) && usable;
            let state = '';
            if (source.tapped) state = '<span class="ap-dim">já virada</span>';
            else if (!source.options.length) state = `<span class="ap-dim">${esc(source.blocked || 'não paga esta carta')}</span>`;
            else if (source.zone === 'hand') state = '<span class="ap-dim">na sua mão</span>';
            const options = usable ? source.options.map(option => {
                const active = on && used[source.id] === option.i;
                const hurt = option.damage || option.life;
                const lost = afterText(option);
                const title = [option.cost ? `paga ${option.cost} para ativar` : '', lost,
                    hurt ? `perde ${Number(option.damage) + Number(option.life)} de vida` : '', option.spend || ''].filter(Boolean).join(' · ');
                const paid = option.cost ? `${UI.mana(option.cost)}${UI.icon('arrow-right')}` : (option.helper ? (option.helper === 'convoke' ? 'convocar ' : 'improvisar ') : '');
                return `<button type="button" class="ap-mini${active ? ' is-on' : ''}${hurt || (lost && option.explicit) ? ' is-hurt' : ''}" data-act="opt" data-id="${esc(source.id)}" data-option="${Number(option.i)}"
                    aria-pressed="${active}" title="${esc(title || 'gerar esta mana')}">${paid}${option.helper && option.mana[0] === 'C' ? UI.mana('{1}') : manaList(option.mana)}</button>`;
            }).join('') : '';
            // o que a fonte pede alem de virar, por escrito (no celular nao ha a dica do mouse)
            const asks = [];
            if (usable) {
                const costly = source.options.filter(option => option.cost);
                if (costly.length) asks.push(`<span class="ap-dim">${costly.length === source.options.length ? 'tem custo para ativar' : 'a opção com seta tem custo para ativar'}: a mana dele sai das outras fontes</span>`);
                const lost = source.options.find(option => option.after);
                if (lost) asks.push(`<span class="${lost.explicit ? 'ap-hurt' : 'ap-warn'}">usar ${afterText(lost)}</span>`);
                const gain = source.options.find(option => option.gain);
                if (gain) asks.push(`<span class="ap-dim">você ganha ${Number(gain.gain)} de vida</span>`);
                const spend = source.options.find(option => option.spend && !option.helper);
                if (spend) asks.push(`<span class="ap-dim">${esc(spend.spend)}</span>`);
            }
            // a mesa contou (Gaea's Cradle, Cabal Coffers): o jogador confere e corrige
            let count = '';
            if (source.count && !source.tapped) {
                const now = Number(source.count.amount) || 0;
                count = `<div class="ap-count"><span class="ap-dim">${esc(source.count.note || 'quantidade')}</span>
                    <span class="ap-step">
                        <button type="button" class="ap-mini" data-act="amount" data-id="${esc(source.id)}" data-now="${now}" data-step="-1" ${now > 0 ? '' : 'disabled'} aria-label="${esc(source.name)}: menos 1">${UI.icon('minus')}</button>
                        <b>${now}</b>
                        <button type="button" class="ap-mini" data-act="amount" data-id="${esc(source.id)}" data-now="${now}" data-step="1" ${now < 60 ? '' : 'disabled'} aria-label="${esc(source.name)}: mais 1">${UI.icon('plus')}</button>
                    </span>
                    ${source.count.by_hand ? `<button type="button" class="ap-mini" data-act="amount" data-id="${esc(source.id)}" data-step="reset">contar pela mesa</button>` : ''}</div>`;
            }
            // "mana da cor escolhida": a mesa pergunta a cor e guarda na carta
            let colors = '';
            if ((source.needs_color || source.chosen) && source.zone !== 'hand') {
                colors = `<div class="ap-count"><span class="${source.chosen ? 'ap-dim' : 'ap-warn'}">${source.chosen ? 'cor escolhida' : 'qual é a cor escolhida?'}</span>
                    <span class="ap-seg">${TYPES.slice(0, 5).map(color =>
                        `<button type="button" class="ap-mini${source.chosen === color ? ' is-on' : ''}" data-act="color" data-id="${esc(source.id)}" data-color="${color}" data-on="${source.chosen === color ? 1 : 0}"
                            aria-pressed="${source.chosen === color}" aria-label="${MANA_NAMES[color]}">${symbols([color])}</button>`).join('')}</span></div>`;
            }
            const hurts = usable && source.options.every(option => option.damage || option.life)
                ? `<span class="ap-hurt">virar custa vida</span>` : (usable && source.options.some(option => option.damage || option.life) ? '<span class="ap-dim">contorno vermelho: essa mana custa vida</span>' : '');
            const notes = (source.notes || []).map(text => `<span class="ap-dim">${esc(text)}</span>`).join('')
                + (source.partial ? '<span class="ap-dim">tem outra habilidade de mana que o Auto-Pay não lê</span>' : '');
            const pin = on && pinned[source.id] !== undefined ? '<span class="ap-dim">mana escolhida por você</span>' : '';
            return `<li class="ap-tap${usable || count || colors ? '' : ' is-off'}">
                <button type="button" class="ap-check${on ? ' is-on' : ''}" data-act="src" data-id="${esc(source.id)}" ${usable ? '' : 'disabled'}
                    aria-pressed="${on}" aria-label="${on ? 'Tirar' : 'Usar'} ${esc(source.name)}">${UI.icon('check')}</button>
                ${pic(source.image)}
                <div class="ap-tap-text"><b>${esc(source.name)}</b>${state}${options ? `<div class="ap-opts">${options}</div>` : ''}${count}${colors}
                ${asks.join('')}${hurts}${source.warn ? `<span class="ap-warn">${esc(source.warn)}</span>` : ''}${invalid.has(source.id) ? '<span class="ap-hurt">não pode ser usada agora</span>' : ''}${notes}${pin}</div></li>`;
        }).join('');
        let html = `<div><p class="ap-label">Suas fontes de mana: marque as que vai usar</p><div class="ap-box"><ul class="ap-taps">${rows}</ul></div></div>`;
        if (preview.plan && !preview.plan.payable) html += missingNote(preview) + offerHtml(preview);
        return html;
    }

    // Cartas que o pagamento tira da mesa (ou da mao): ficam no resumo, com nome
    function lostRow(plan, after, label) {
        const gone = plan.taps.filter(tap => tap.after === after);
        if (!gone.length) return '';
        const bad = gone.some(tap => tap.explicit);
        return `<span class="ap-k">${label}</span><span class="ap-v${bad ? ' is-bad' : ''}">${esc(gone.map(tap => tap.name).join(', '))}${after === 'exile' ? ' <small>(da mão)</small>' : ''}</span>`;
    }

    function summary(preview) {
        const plan = preview.plan;
        const life = plan.life_loss
            ? `<span class="ap-v is-bad">−${Number(plan.life_loss)} <small>(${Number(preview.life)} → ${Number(plan.life_after)})</small></span>`
            : '<span class="ap-v">sem perda</span>';
        const effects = (plan.effects || []).map(text => `<li>${esc(text)}</li>`).join('');
        const lethal = plan.lethal ? '<li><b>Você fica sem vida e sai da partida.</b></li>' : '';
        return `<div class="ap-sum">
            <span class="ap-k">Mana</span><span class="ap-v">${UI.mana(plan.mana_used)}</span>
            <span class="ap-k">Viradas</span><span class="ap-v">${plural(plan.taps.filter(tap => !tap.no_tap).length, 'permanente', 'permanentes')}</span>
            ${lostRow(plan, 'sacrifice', 'Sacrifício')}${lostRow(plan, 'exile', 'Exílio')}
            <span class="ap-k">Vida</span>${life}
            ${effects || lethal ? `<ul class="ap-effects">${lethal}${effects}</ul>` : ''}
        </div>`;
    }

    function alternatives(preview) {
        let html = '';
        (preview.alternatives || []).forEach(alt => {
            const plan = alt.plan;
            const life = plan.life_loss ? `, <i>−${Number(plan.life_loss)} de vida</i>` : ', sem perder vida';
            html += `<button type="button" class="ap-alt" data-act="prefer" data-prefer="${alt.prefer === 'few' ? 'few' : 'safe'}">${UI.icon('swap')}
                <span>${esc(alt.label)}<small>${plural(plan.taps.length, 'permanente', 'permanentes')}${life}</small></span></button>`;
        });
        if (preview.mode === 'custom') {
            html += `<button type="button" class="ap-alt" data-act="suggest">${UI.icon('magic-wand')}<span>Voltar à sugestão do Auto-Pay</span></button>`;
        }
        return html;
    }

    function warnings(preview) {
        let html = '';
        (preview.notes || []).forEach(item => {
            html += note(`${esc(item.text)} <b>O Auto-Pay não cobra isso:</b> use o ajuste do genérico ou pague à mão.`);
        });
        if ((preview.cost_warnings || []).length) {
            html += note(`Pode mudar o custo e a mesa não calcula: <b>${esc(preview.cost_warnings.join(', '))}</b>. Use o ajuste do genérico.`);
        }
        if ((preview.alt_costs || []).length) {
            html += note(`Há outro jeito de pagar na mesa: <b>${esc(preview.alt_costs.join(', '))}</b>. O Auto-Pay cobra o custo de mana normal; para usar o outro jeito, escolha “Pagar à mão”.`);
        }
        // Quando a conta nao fecha, o aviso de "falta mana" ja cita essas fontes: nao repetir
        const told = !!(preview.plan && !preview.plan.payable);
        if (!told && (preview.unrecognized || []).length) {
            html += note(`Fontes que o Auto-Pay não usa (sacrifício, custo para ativar ou texto que ele não lê): <b>${esc(preview.unrecognized.join(', '))}</b>. Vire à mão.`);
        }
        if (!told && (preview.partial || []).length) {
            html += note(`Têm outra habilidade de mana que o Auto-Pay não lê (ele só usa a que entende): <b>${esc(preview.partial.join(', '))}</b>.`);
        }
        if (!told && (preview.held || []).length) {
            const many = preview.held.length > 1;
            html += note(`<b>${esc(preview.held.join(', '))}</b> no campo pode${many ? 'm' : ''} desligar ou trocar a mana de uma permanente, e a mesa não sabe de qual.
                O Auto-Pay deixou de fora da sugestão as suas fontes que podem ter sido atingidas: em “Alterar pagamento”, marque as que não foram.`, true);
        }
        if ((preview.ask_color || []).length) {
            html += note(`<b>${esc(preview.ask_color.join(', '))}</b> gera${preview.ask_color.length > 1 ? 'm' : ''} mana da cor escolhida e a mesa não sabe qual é. Em “Alterar pagamento”, diga a cor: ela fica guardada na carta.`);
        }
        if ((preview.boosters || []).length) {
            html += note(`Mana a mais já está na conta: <b>${esc(preview.boosters.join(', '))}</b>.`);
        }
        if ((preview.warnings || []).length) {
            html += note(`O Auto-Pay não calcula o efeito de <b>${esc(preview.warnings.join(', '))}</b> na mana. Se ele muda as suas fontes (mana a mais, efeito de uma habilidade já usada), altere o pagamento ou pague à mão.`);
        }
        return html;
    }

    function headHtml() {
        const preview = pay.preview;
        const face = preview && preview.faces[preview.face];
        const name = face ? face.name : (pay.card.name || 'Carta');
        const image = pay.card.image_small || pay.card.image_normal || '';
        let cost = '';
        if (preview && preview.cost && !preview.manual) {
            const text = preview.cost.text || '';
            cost = `<span>Custo ${UI.mana(text)}</span>`;
            if (preview.cost.final !== text) cost += `${UI.icon('arrow-right', 'ap-arrow')}<span>a pagar <b>${UI.mana(preview.cost.final)}</b></span>`;
        } else if (preview && face && face.mana_cost) cost = `<span>Custo ${UI.mana(face.mana_cost)}</span>`;
        return `<div class="ap-head">
            ${image ? `<img class="ap-thumb" src="${esc(image)}" alt="">` : '<span class="ap-thumb"></span>'}
            <div class="ap-title"><div class="ap-kicker">Auto-Pay</div><h3>${esc(name)}</h3><div class="ap-cost">${cost}</div></div>
            <button type="button" class="ap-x" data-act="close" aria-label="Cancelar" title="Cancelar (Esc)">${UI.icon('x')}</button>
        </div>`;
    }

    function facesHtml(preview) {
        if (!preview.faces || preview.faces.length < 2) return '';
        return `<div><p class="ap-label">Qual face ou metade</p><div class="ap-faces">${preview.faces.map(face =>
            `<button type="button" class="ap-mini${face.index === preview.face ? ' is-on' : ''}" data-act="face" data-face="${Number(face.index)}" aria-pressed="${face.index === preview.face}">
                <span>${esc(face.name)}</span>${face.is_land ? '<small>terreno</small>' : UI.mana(face.mana_cost)}</button>`).join('')}</div></div>`;
    }

    function bodyHtml() {
        const preview = pay.preview;
        if (!preview) {
            return pay.error ? note(esc(pay.error), true)
                : `<div class="ap-loading">${UI.icon('circle-notch', 'icon-spin')}<span>Calculando o pagamento...</span></div>`;
        }
        let html = '';
        if (pay.note) html += note(esc(pay.note), false, 'arrows-clockwise');
        if (pay.error) html += note(esc(pay.error), true);
        html += facesHtml(preview);
        if (preview.manual) {
            html += note(`<b>${esc(preview.manual.text)}</b>`, false, 'hand-palm');
            (preview.notes || []).forEach(item => { html += note(esc(item.text)); });
            return html;
        }
        html += costRows(preview);
        html += pay.edit ? sourceRows(preview) : planRows(preview);
        if (preview.plan.payable) html += summary(preview);
        html += todoNote(preview.cost);
        html += alternatives(preview);
        html += warnings(preview);
        return html;
    }

    function footHtml() {
        const preview = pay.preview;
        const manual = !preview || !!preview.manual;
        const plan = preview && preview.plan;
        const ready = !manual && plan && plan.payable && !(preview.invalid_sources || []).length && !pay.loading && !pay.busy;
        const lock = pay.busy ? 'disabled' : '';
        if (manual) {
            return `<div class="ap-foot is-two">
                <button type="button" class="ap-btn is-main" data-act="manual" ${preview ? lock : 'disabled'}>${UI.icon('hand-palm')}<span>Pagar à mão</span></button>
                <button type="button" class="ap-btn" data-act="cancel">Cancelar<kbd>Esc</kbd></button>
            </div>`;
        }
        return `<div class="ap-foot">
            <button type="button" class="ap-btn is-main" data-act="confirm" ${ready ? '' : 'disabled'}>${UI.icon(pay.busy ? 'circle-notch' : 'check', pay.busy ? 'icon-spin' : '')}<span>${pay.busy ? 'Pagando...' : 'Confirmar pagamento'}</span>${pay.busy ? '' : '<kbd>Enter</kbd>'}</button>
            <button type="button" class="ap-btn" data-act="edit" ${lock} aria-pressed="${pay.edit}">${pay.edit ? 'Ver o resumo' : 'Alterar pagamento'}</button>
            <button type="button" class="ap-btn" data-act="manual" ${lock}>Pagar à mão</button>
            <button type="button" class="ap-btn" data-act="cancel" title="Cancelar (Esc)">Cancelar</button>
        </div>`;
    }

    function paint() {
        if (!pay) return;
        const root = pay.root;
        const old = root.querySelector('.ap-body');
        const scroll = old ? old.scrollTop : 0;
        const focused = document.activeElement && root.contains(document.activeElement) ? document.activeElement.dataset.act : null;
        root.innerHTML = `${headHtml()}<div class="ap-body">${bodyHtml()}</div>${footHtml()}`;
        const body = root.querySelector('.ap-body');
        if (body) body.scrollTop = pay.note || pay.error ? 0 : scroll;
        if (focused) {
            const again = root.querySelector(`.ap-foot [data-act="${focused}"]:not(:disabled)`);
            if (again) again.focus({ preventScroll: true });
        }
        place(root, pay.shade, anchorOf(pay.id));
        markSources();
    }

    function anchorOf(id) {
        const el = document.querySelector(`#myHand .card[data-id="${id}"]`) || document.querySelector(`#commanderCards .card[data-id="${id}"]`);
        return el ? el.getBoundingClientRect() : null;
    }

    // Computador: perto da carta, em pe sobre a doca da mao (as outras cartas da mao continuam a
    // vista) e ao lado do total de vida do jogador, sem cobri-lo. Celular: folha de baixo.
    function place(root, shade, rect) {
        const sheet = sheetMode();
        root.classList.toggle('is-sheet', sheet);
        if (shade) shade.classList.toggle('is-sheet', sheet);
        if (sheet) {
            root.style.left = root.style.bottom = root.style.maxHeight = '';
            return;
        }
        const width = root.offsetWidth || 396;
        const gap = 14;
        const dock = document.getElementById('myHandContainer');
        const dockBox = dock && dock.getClientRects().length ? dock.getBoundingClientRect() : null;
        let bottom = 12;
        let maxLeft = window.innerWidth - width - 12;
        if (dockBox && dockBox.height && dockBox.top > 380) {
            bottom = Math.max(12, Math.round(window.innerHeight - dockBox.top + 8));
            maxLeft = Math.min(maxLeft, Math.round(dockBox.right) - width);
        }
        root.style.bottom = bottom + 'px';
        root.style.maxHeight = `calc(100dvh - ${bottom + 12}px)`;
        const clamp = value => Math.max(12, Math.min(value, maxLeft));
        let left = clamp(rect && rect.width ? rect.left + rect.width / 2 - width / 2 : maxLeft);
        // o total de vida do jogador fica a vista: o painel vai para o lado dele (de preferencia o
        // direito, que as fontes de mana ficam do lado esquerdo das fileiras)
        const lifeEl = document.querySelector('.player-area.is-me .player-life');
        const life = lifeEl ? lifeEl.getBoundingClientRect() : null;
        const covers = value => life && life.width && life.bottom < window.innerHeight - bottom
            && value < life.right + gap && value + width > life.left - gap;
        if (covers(left)) {
            const right = clamp(life.right + gap);
            const other = clamp(life.left - gap - width);
            left = !covers(right) ? right : (!covers(other) ? other : left);
        }
        root.style.left = Math.round(left) + 'px';
    }

    // Enquanto o painel esta aberto, as fontes do plano ficam marcadas no campo
    function markSources() {
        document.querySelectorAll('.card.ap-src, .card.ap-casting').forEach(el => el.classList.remove('ap-src', 'ap-src-hurt', 'ap-casting'));
        if (!pay) return;
        const plan = pay.preview && pay.preview.plan;
        ((plan && plan.taps) || []).forEach(tap => {
            document.querySelectorAll(`.player-battlefield .card[data-id="${tap.id}"], #myHand .card[data-id="${tap.id}"]`).forEach(el => {
                el.classList.add('ap-src');
                if (tap.damage || tap.life || (tap.after && tap.explicit)) el.classList.add('ap-src-hurt');
            });
        });
        document.querySelectorAll(`#myHand .card[data-id="${pay.id}"], #commanderCards .card[data-id="${pay.id}"]`).forEach(el => el.classList.add('ap-casting'));
    }

    // A mesa mudou com o painel aberto: refaz a conta (ou fecha, se a carta saiu da mao)
    function onState() {
        if (!pay) return;
        if (!castable(pay.id)) {
            const waiting = pay.busy;
            close();
            if (!waiting) showToast('A carta saiu de onde estava: o pagamento foi fechado.', false);
            return;
        }
        if (pay.busy || pay.loading) return;
        clearTimeout(pay.timer);
        pay.timer = setTimeout(() => { if (pay && !pay.busy) ask(true); }, 160);
    }

    // ---------------------------------------------------------------- reserva de mana
    // MESA: a etiqueta do Auto-Pay e a reserva moram dentro do cabecalho do jogador, junto das
    // zonas e do relogio (no celular, na linha dos marcadores, que ja existe). Nao ha mais linha
    // propria: com o Auto-Pay ligado a mesa tem a mesma altura que tem com ele desligado.
    function phoneLayout() {
        return window.matchMedia('(max-width: 640px)').matches;
    }

    function poolText(pool) {
        return TYPES.filter(mana => pool[mana] > 0).map(mana => `${MANA_NAMES[mana]} ${pool[mana]}`).join(', ');
    }

    function chipsHtml(player, mine) {
        const pool = poolOf(player.seat_position);
        const total = poolTotal(pool);
        const kinds = TYPES.filter(mana => pool[mana] > 0).length;
        const on = mine && enabled();
        let html = '';
        if (mine) {
            // (a classe ap-flag so existe com o Auto-Pay ligado: e por ela que os roteiros conferem o estado)
            const title = on ? 'Auto-Pay ligado: ao jogar uma carta, a mesa sugere o pagamento. Clique para desligar.'
                : 'Auto-Pay desligado. Clique para ligar: ao jogar uma carta, a mesa sugere o pagamento.';
            html += `<button type="button" class="ap-chip ap-toggle${on ? ' ap-flag' : ''}" data-ap="toggle" aria-pressed="${on}" aria-label="Auto-Pay ${on ? 'ligado' : 'desligado'}" title="${title}">${UI.icon('magic-wand')}<span>Auto-Pay</span></button>`;
        }
        const filled = `<span class="ap-pool-syms">${poolSymbols(pool)}</span><b class="ap-pool-n">${total}</b>`;
        const shape = `${total ? '' : ' is-empty'}${kinds > 3 ? ' is-many' : ''}`;
        if (mine && (on || total)) {
            const title = total ? `Sua reserva de mana (todos veem): ${poolText(pool)}. Clique para ajustar; ela esvazia ao passar o turno.`
                : 'Sua reserva de mana está vazia. Clique para ajustar; todos veem e ela esvazia ao passar o turno.';
            html += `<button type="button" class="ap-chip ap-pool${shape}" data-ap="pool" aria-label="Reserva de mana" title="${title}">${UI.icon('drop')}${total ? filled : ''}</button>`;
        } else if (total) {
            html += `<span class="ap-chip ap-pool is-readonly${shape}" title="Reserva de mana de ${esc(player.nickname)}: ${poolText(pool)}">${UI.icon('drop')}${filled}</span>`;
        }
        return html;
    }

    function drawRows() {
        if (!gameState || !gameState.players) return;
        const phone = phoneLayout();
        gameState.players.forEach(player => {
            const seat = player.seat_position;
            const area = document.getElementById(`playerArea-${seat}`);
            const header = area && area.querySelector('.player-header');
            if (!header) return;
            const mine = seat === mySeat && !IS_SPECTATOR;
            const html = chipsHtml(player, mine);
            let dock = area.querySelector('.ap-dock');
            if (!html) {
                if (dock) dock.remove();
                return;
            }
            // Celular: na minha area as zonas do cabecalho somem e a linha dos marcadores ja existe
            const named = phone && mine ? area.querySelector('.cf-named') : null;
            const home = named || header.querySelector('.player-zones-mini') || header;
            if (!dock) {
                dock = document.createElement('span');
                dock.className = 'ap-dock';
                dock.addEventListener('click', onRowClick);
            }
            if (dock.parentNode !== home) {
                if (named) home.appendChild(dock);
                else home.insertBefore(dock, home.firstChild);
            } else if (named && home.lastElementChild !== dock) home.appendChild(dock);
            dock.classList.toggle('is-named', !!named);
            if (dock.dataset.sig !== html) {
                dock.dataset.sig = html;
                dock.innerHTML = html;
            }
            // A linha dos marcadores nao ganha uma segunda linha por causa da etiqueta: se nao
            // couber ao lado das fichas, ela encolhe (so o icone, e a reserva vira o total)
            dock.classList.remove('is-tight');
            if (named && named.firstElementChild !== dock && dock.offsetTop > named.firstElementChild.offsetTop + 4) {
                dock.classList.add('is-tight');
            }
        });
    }

    function onRowClick(e) {
        const el = e.target.closest('[data-ap]');
        if (!el) return;
        e.stopPropagation();
        if (el.dataset.ap === 'toggle') flip();
        else if (el.dataset.ap === 'pool') openPool(el);
    }

    // Liga ou desliga o Auto-Pay direto na etiqueta (o mesmo que a caixa das configuracoes)
    function flip() {
        if (IS_SPECTATOR) return;
        const on = !enabled();
        if (!sendActionBase('assist_set', { module: 'autopay', value: on })) return;
        if (!on) close();
        showToast(on ? 'Auto-Pay ligado: ao jogar uma carta, a mesa sugere o pagamento.'
            : 'Auto-Pay desligado: as cartas vão direto para o campo.', false, 3400);
    }

    function openPool(anchor) {
        if (IS_SPECTATOR) return;
        if (poolBox) { closePool(); return; }
        close();
        hideContextMenu();
        const root = document.createElement('div');
        root.className = 'ap-panel is-pool';
        root.id = 'apPool';
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Reserva de mana');
        const shade = document.createElement('div');
        shade.className = 'ap-shade';
        shade.addEventListener('click', closePool);
        root.addEventListener('click', onPoolClick);
        poolBox = { root, shade, rect: anchor ? anchor.getBoundingClientRect() : null };
        document.body.appendChild(shade);
        document.body.appendChild(root);
        paintPool();
    }

    function closePool() {
        if (!poolBox) return;
        poolBox.root.remove();
        poolBox.shade.remove();
        poolBox = null;
    }

    function paintPool() {
        if (!poolBox) return;
        const pool = poolOf(mySeat);
        const total = poolTotal(pool);
        const rows = TYPES.map(mana => `<div class="ap-line"><span>${symbols([mana])}${MANA_NAMES[mana]}</span>
            <span class="ap-step">
                <button type="button" class="ap-mini" data-mana="${mana}" data-step="-1" ${pool[mana] > 0 ? '' : 'disabled'} aria-label="${MANA_NAMES[mana]}: menos 1">${UI.icon('minus')}</button>
                <b>${pool[mana]}</b>
                <button type="button" class="ap-mini" data-mana="${mana}" data-step="1" ${pool[mana] < 99 ? '' : 'disabled'} aria-label="${MANA_NAMES[mana]}: mais 1">${UI.icon('plus')}</button>
            </span></div>`).join('');
        poolBox.root.innerHTML = `
            <div class="ap-head">
                <div class="ap-title"><div class="ap-kicker">Reserva de mana</div><div class="ap-cost"><span>Todos veem. Esvazia ao passar o turno.</span></div></div>
                <button type="button" class="ap-x" data-close="1" aria-label="Fechar">${UI.icon('x')}</button>
            </div>
            <div class="ap-body"><div class="ap-pool-list">${rows}</div></div>
            <div class="ap-foot is-two">
                <button type="button" class="ap-btn" data-clear="1" ${total ? '' : 'disabled'}>${UI.icon('eraser')}Esvaziar</button>
                <button type="button" class="ap-btn" data-close="1">Fechar</button>
            </div>`;
        const root = poolBox.root;
        const sheet = sheetMode();
        root.classList.toggle('is-sheet', sheet);
        poolBox.shade.classList.toggle('is-sheet', sheet);
        // No computador a sombra nao aparece, mas um clique fora fecha (ver o ouvinte do documento)
        if (sheet) {
            root.style.left = root.style.top = root.style.bottom = '';
            return;
        }
        const rect = poolBox.rect;
        const width = root.offsetWidth || 268;
        const height = root.offsetHeight || 330;
        let left = rect ? rect.left : window.innerWidth - width - 24;
        let top = rect ? rect.bottom + 8 : 80;
        if (top + height > window.innerHeight - 12) {
            top = Math.max(12, window.innerHeight - 12 - height);
            if (rect) left = rect.right + 10;
        }
        root.style.left = Math.max(12, Math.min(left, window.innerWidth - width - 12)) + 'px';
        root.style.top = top + 'px';
        root.style.bottom = 'auto';
    }

    function onPoolClick(e) {
        const el = e.target.closest('button');
        if (!el || el.disabled) return;
        if (el.dataset.close) closePool();
        else if (el.dataset.clear) sendActionBase('mana_pool', { clear: true });
        else if (el.dataset.mana) sendActionBase('mana_pool', { mana: el.dataset.mana, delta: Number(el.dataset.step) });
    }

    document.addEventListener('mousedown', function (e) {
        if (poolBox && !sheetMode() && !poolBox.root.contains(e.target) && !e.target.closest('.ap-pool')) closePool();
    }, true);

    // ---------------------------------------------------------------- configuracoes
    function settingsHtml() {
        const modules = ((gameState && gameState.assist) || {}).modules || [];
        return `<h3>${UI.icon('magic-wand', 'icon-sm')} Assistente de Jogo</h3>
            <p class="ap-set-note">Ajuda opcional, só para você, e vale em qualquer aparelho. A mesa continua manual: o assistente sugere e você confirma.</p>
            ${modules.map(module => module.available ? `
                <label class="settings-check">
                    <input type="checkbox" id="apModule-${esc(module.key)}" onchange="AP.toggle('${esc(module.key)}', this)">
                    <span><b>${esc(module.name)}</b> · ${esc(module.title)}</span>
                </label>
                <p class="cf-settings-note">${esc(module.description)}</p>` : `
                <label class="settings-check is-soon">
                    <input type="checkbox" disabled>
                    <span>${esc(module.title)}<i class="ap-soon">em breve</i></span>
                </label>`).join('')}`;
    }

    function syncSettings() {
        const content = document.querySelector('#settingsModal .settings-content');
        if (!content || IS_SPECTATOR) return;
        let section = document.getElementById('apSettings');
        if (!section) {
            section = document.createElement('div');
            section.className = 'settings-section';
            section.id = 'apSettings';
            content.insertBefore(section, content.querySelector('.settings-section'));
        }
        const html = settingsHtml();
        if (section.dataset.sig !== html) {
            section.dataset.sig = html;
            section.innerHTML = html;
        }
        // Logo depois de marcar, espera o servidor confirmar em vez de piscar de volta
        if (Date.now() - touchedAt > 1500) {
            const mine = seatAssist(mySeat);
            section.querySelectorAll('input[id^="apModule-"]').forEach(box => { box.checked = mine[box.id.slice(9)] === true; });
        }
    }

    function toggle(module, box) {
        if (sendActionBase('assist_set', { module, value: box.checked })) {
            touchedAt = Date.now();
            // Sem aviso flutuante: ele caia em cima da propria opcao. A caixa marcada, a frase
            // logo abaixo dela e a etiqueta do Auto-Pay no cabecalho do jogador ja dizem o estado.
            if (module === 'autopay' && !box.checked) close();
        } else box.checked = !box.checked;
    }

    function openSettings() {
        if (IS_SPECTATOR) return;
        syncSettings();
        openSettingsModal();
        const section = document.getElementById('apSettings');
        if (!section) return;
        section.scrollIntoView({ block: 'nearest' });
        section.classList.add('ap-flash');
        setTimeout(() => section.classList.remove('ap-flash'), 1400);
    }

    // ---------------------------------------------------------------- ganchos da mesa
    cfAfterRender.push(function () {
        drawRows();
        syncSettings();
        paintPool();
        markSources();
    });

    const handleMessageBase = handleMessage;
    handleMessage = function (data) {
        handleMessageBase(data);
        try {
            if (data && data.type === 'action_result' && data.result) {
                if (data.action === 'autopay_preview') onPreview(data.result);
                else if (data.action === 'autopay_confirm') onConfirm(data.result);
            } else if (data && data.type === 'game_state') onState();
        } catch (err) { console.error(err); }
    };

    // Teclas, antes dos atalhos da mesa: Esc cancela, Enter confirma; os atalhos do jogo nao
    // valem enquanto o painel esta aberto (nada acontece na mesa por engano no meio do pagamento)
    document.addEventListener('keydown', function (e) {
        if (!pay && !poolBox) return;
        if (cfDialogNow || asking) return;   // a pergunta de confirmacao esta por cima
        // Escrevendo na conversa (ou em outro campo da mesa): as teclas sao do campo, nao do painel
        const field = e.target.closest && e.target.closest('input, textarea, select, [contenteditable="true"]');
        if (field && !field.closest('.ap-panel')) return;
        if (e.key === 'Escape') {
            e.preventDefault();
            e.stopPropagation();
            if (poolBox) closePool();
            else close();
            return;
        }
        if (!pay || e.ctrlKey || e.metaKey || e.altKey || e.key === 'Tab') return;
        e.stopPropagation();
        if (e.key === 'Enter' && !(e.target.closest && e.target.closest('button, input, textarea, select'))) {
            e.preventDefault();
            confirmPay();
        }
    }, true);

    window.addEventListener('resize', function () {
        if (pay) place(pay.root, pay.shade, anchorOf(pay.id));
        if (poolBox) paintPool();
        drawRows();   // MESA: a etiqueta muda de lugar entre a tela larga e a de celular
    });

    return { open, close, toggle, openSettings, openPool, enabled, openFromGrave, inGrave: id => !!graveCard(id) };
})();
