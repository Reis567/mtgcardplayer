/* MESA MAIS: o que o jogo de papel tem fora das cartas em campo.

   Botao "Mesa" (e o "..." do celular): turnos extras, emblemas, masmorra, Anel, bencao, velocidade, taxa, limite de mao,
   votacao e o topo da biblioteca. Menu da carta: "Exilio e tempo" (jogar do exilio, suspender, voltar sozinha, sair de
   fase), editar ficha, prender em um jogador. O servidor (realtime/mesa.py e exilio.py) guarda e confere tudo:
   gameState.mesa e o que a mesa toda ve; gameState.mesa_meu, so o que e deste assento. */
const MM = (function () {
    'use strict';

    const M = () => (gameState && gameState.mesa) || {};
    const mine = () => (gameState && gameState.mesa_meu) || {};
    const playing = () => !IS_SPECTATOR && gameState && gameState.status !== 'finished';
    const esc = value => escapeHtml(value);
    const cap = value => value.charAt(0).toUpperCase() + value.slice(1);
    const nick = seat => seat === mySeat ? 'você' : ((findPlayerBySeat(seat) || {}).nickname || '?');
    const people = () => gameState.players.filter(p => p.is_alive);
    const icon = name => UI.icon(name);
    const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
    const status = seat => (M().status || {})[seat] || {};
    const myZones = () => (gameState.zones_data || {})[mySeat] || {};
    const SKIPS = [['turn', 'O turno inteiro', 'o turno'], ['untap', 'Desvirar', 'desvirar'], ['upkeep', 'Manutenção', 'a manutenção'], ['draw', 'Compra', 'a compra'],
        ['main1', 'Principal 1', 'a principal 1'], ['combat', 'Combate', 'o combate'], ['main2', 'Principal 2', 'a principal 2'], ['end', 'Etapa final', 'a etapa final']];
    const UNTIL = [['turno', 'Só neste turno'], ['proximo', 'Até o fim do próximo turno'], ['sempre', 'Enquanto estiver exilada']];
    const DEST = [['hand', 'Mão'], ['battlefield', 'Campo'], ['graveyard', 'Cemitério'], ['exile', 'Exílio'], ['exile_play', 'Exílio, jogo neste turno'],
        ['top', 'Topo'], ['bottom', 'Fundo'], ['random', 'Fundo ao acaso']];
    const RING = ['Quem carrega é lendária e não pode ser bloqueada por criatura de poder maior.', 'Quando ela ataca, compre uma carta e descarte uma.',
        'Quem a bloqueia é sacrificada no fim do combate.', 'Quando ela causa dano de combate a um jogador, cada oponente perde 3 de vida.'];

    // ================================================================ a janela
    let box = null, win = null;   // win = { name, draw, v, opts, live, sig }
    const seen = new Set();       // revelacoes e votacoes que ja abriram sozinhas aqui

    function open(name, draw, v = {}, live = false) {
        if (typeof hideContextMenu === 'function') hideContextMenu();
        if (typeof hideCardHoverPreview === 'function') hideCardHoverPreview();
        win = { name, draw, v, opts: [], live, back: null };
        if (!box) {
            box = document.createElement('div');
            box.className = 'mm';
            box.addEventListener('click', onClick);
            box.addEventListener('input', e => { const key = e.target.dataset && e.target.dataset.text; if (key && win) win.v[key] = e.target.value; });
            box.addEventListener('keydown', e => { e.stopPropagation(); if (e.key === 'Escape') close(); });
            box.addEventListener('contextmenu', e => e.stopPropagation());
        }
        if (!box.isConnected) document.body.appendChild(box);
        paintWindow(true);
    }

    function close() {
        win = null;
        if (box) box.remove();
        hideCardHoverPreview();
    }

    const liveSig = () => JSON.stringify([gameState.mesa, gameState.mesa_meu, gameState.titles, gameState.turn_number, gameState.players.map(p => p.is_alive)]);

    function paintWindow(fresh) {
        if (!win) return;
        win.sig = liveSig();
        win.opts = [];
        const page = win.draw(win.v);
        if (!page) { close(); return; }
        const old = box.querySelector('.mm-scroll'), scroll = fresh || !old ? 0 : old.scrollTop;
        const focus = !fresh && document.activeElement && box.contains(document.activeElement) ? document.activeElement.dataset.key : null;
        box.innerHTML = `<section class="mm-box${page.wide ? ' is-wide' : ''}" tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="mmTitle">
            <header>${page.back ? act(page.back, `${icon('arrow-left')}`, 'mm-x', 'Voltar') : ''}<h3 id="mmTitle">${esc(page.title)}</h3><button type="button" class="mm-x" data-close aria-label="Fechar">${icon('x')}</button></header>
            <div class="mm-scroll">${page.lead ? `<p class="mm-lead">${page.lead}</p>` : ''}${page.body || ''}</div>
            ${page.foot ? `<footer>${page.foot}</footer>` : ''}</section>`;
        const now = box.querySelector('.mm-scroll');
        now.scrollTop = scroll;
        const target = focus && box.querySelector(`[data-key="${focus}"]`);
        if (target) target.focus({ preventScroll: true });
        else if (fresh) (box.querySelector('[data-text]') || box.querySelector('.mm-box')).focus({ preventScroll: true });
    }

    function onClick(e) {
        e.stopPropagation();
        if (e.target === box || e.target.closest('[data-close]')) { close(); return; }
        const el = e.target.closest('[data-act]');
        if (!el || el.disabled || !win) return;
        const run = win.opts[Number(el.dataset.act)];
        if (run) run();
    }

    // ---- pecas da janela
    function act(run, html, cls = '', label = '', off = false) {
        win.opts.push(run);
        const index = win.opts.length - 1;
        return `<button type="button" data-act="${index}" data-key="k${index}" class="${cls}"${label ? ` aria-label="${esc(label)}" title="${esc(label)}"` : ''}${off ? ' disabled' : ''}>${html}</button>`;
    }
    const option = (ico, title, text, run, now = '') => act(run, `${icon(ico)}<span><b>${esc(title)}</b><small>${esc(text)}</small></span>${now ? `<em>${esc(now)}</em>` : ''}`, 'mm-opt');
    const main = (ico, label, run, off) => act(run, icon(ico) + `<span>${esc(label)}</span>`, 'is-main', '', off);
    const plain = (label, run, ico) => act(run, (ico ? icon(ico) : '') + `<span>${esc(label)}</span>`);
    const set = (key, value) => () => { win.v[key] = value; paintWindow(); };
    const seg = (key, rows) => `<div class="mm-seg" role="group">${rows.map(([value, label]) => act(set(key, value), esc(label), win.v[key] === value ? 'is-on' : '')).join('')}</div>`;
    const field = (label, html, help = '') => `<div class="mm-field"><b>${esc(label)}</b>${html}${help ? `<small>${esc(help)}</small>` : ''}</div>`;
    function step(value, less, more, label = '', min = 0, max = 99) {
        return `<div class="mm-step">${act(less, icon('minus'), '', 'Tirar 1' + (label ? ' de ' + label : ''), value <= min)}<output>${value}</output>${act(more, icon('plus'), '', 'Pôr 1' + (label ? ' em ' + label : ''), value >= max)}</div>`;
    }
    const num = (key, min, max) => step(win.v[key], set(key, Math.max(min, win.v[key] - 1)), set(key, Math.min(max, win.v[key] + 1)), '', min, max);
    const text = (key, hint, max, big) => big ? `<textarea data-text="${key}" data-key="t-${key}" maxlength="${max}" placeholder="${esc(hint)}">${esc(win.v[key] || '')}</textarea>`
        : `<input data-text="${key}" data-key="t-${key}" maxlength="${max}" placeholder="${esc(hint)}" value="${esc(win.v[key] || '')}" autocomplete="off">`;
    const who = key => seg(key, people().map(p => [p.seat_position, p.seat_position === mySeat ? 'Você' : p.nickname]));
    const send = (action, data) => sendAction(action, data);
    const sendClose = (action, data) => { if (send(action, data)) close(); };
    const picture = card => {
        const src = card.image_normal || card.image_small;
        return src ? `<img src="${esc(src)}" alt="">` : `<span class="mm-blank"><b>${esc(card.name)}</b><small>${esc(card.type_line)}</small></span>`;
    };

    // ================================================================ o painel "Mesa"
    function panel() {
        open('panel', () => {
            const own = status(mySeat), many = (M().emblemas || {})[mySeat] || [], hand = handLimit();
            const casts = commanders().reduce((sum, card) => sum + Number(card.commander_cast_count || 0) * 2, 0);
            const waiting = M().voto, extra = (M().extra || []).length;
            const limited = document.body.classList.contains('is-limited');
            return {
                title: 'Mesa', wide: true, lead: 'O que vale para os jogadores e para o turno, fora das cartas em campo.',
                body: `<h4>Turno e mesa</h4><div class="mm-opts">
                    ${option('skip-forward', 'Turnos e etapas', 'Dar turno extra, ou fazer alguém pular o turno, a compra, o combate...', turns, extra ? plural(extra, 'extra', 'extras') : '')}
                    ${option('scales', 'Votação', 'Todos escolhem uma opção. Pode ser secreta até o fim.', vote, waiting ? (waiting.aberta ? 'Aberta' : 'Terminou') : '')}
                    ${option('stack', 'Mais da biblioteca', 'Exilar ou revelar do topo, cascata, descobrir, revelar até achar.', library)}</div>
                    <h4>Você</h4><div class="mm-opts">
                    ${option('seal-check', 'Emblemas', 'Texto que vale até o fim da partida e ninguém remove.', () => emblems(), many.length ? String(many.length) : '')}
                    ${option('map-trifold', 'Masmorra', 'Aventurar-se: escolher a masmorra e andar de sala em sala. A iniciativa leva à Undercity.', dungeon, own.masmorra ? own.masmorra.room : '')}
                    ${option('circle', 'O Anel', 'O Anel tenta você: sobe o nível e escolhe quem carrega.', ring, own.anel ? 'Nível ' + own.anel.nivel : '')}
                    ${option('gauge', 'Bênção da cidade e velocidade', 'Marcar a bênção (dez permanentes) e a velocidade, de 1 a 4.', blessing, [own.bencao ? 'Bênção' : '', own.velocidade ? 'Vel. ' + own.velocidade : ''].filter(Boolean).join(', '))}
                    ${limited ? '' : option('crown', 'Taxa do comandante', 'Corrigir quanto a mais ele custa, se a conta da mesa errou.', tax, casts ? '+' + casts : '')}
                    ${option('hand', 'Limite de mão', 'Sete cartas no fim do turno, outro número ou sem limite.', limit, hand === 0 ? 'Sem limite' : String(hand))}</div>`,
            };
        }, {}, true);
    }

    function turns(seat) {
        open('turns', v => {
            const extra = (M().extra || []).filter(one => one === v.seat).length, lost = (M().pular || {})[v.seat] || {};
            const row = ([what, label]) => `<div class="mm-row${lost[what] ? ' is-on' : ''}"><span>${esc(label)}</span>${step(Number(lost[what] || 0),
                () => send('turno_pular', { seat: v.seat, what, delta: -1 }), () => send('turno_pular', { seat: v.seat, what }), label, 0, 9)}</div>`;
            const queue = (M().extra || []).map(one => esc(nick(one))).join(', depois ');
            return {
                title: 'Turnos e etapas', back: panel, lead: queue ? `Depois deste turno: ${queue}. Em seguida a mesa volta à ordem normal.` : 'O turno extra vem logo depois deste. O que for pulado vale na próxima vez da pessoa.',
                body: field('De quem', who('seat')) + `<div class="mm-row${extra ? ' is-on' : ''}"><span><b>Turnos extras</b><small>Vêm logo depois do turno atual</small></span>${step(extra,
                    () => send('turno_extra', { seat: v.seat, delta: -1 }), () => send('turno_extra', { seat: v.seat }), 'turnos extras', 0, 10)}</div>
                    <h4>Pular na próxima vez</h4>${SKIPS.map(row).join('')}`,
            };
        }, { seat: Number.isInteger(seat) ? seat : mySeat }, true);
    }

    // ---- emblemas
    const emblemOf = card => {
        const found = /emblem with [“"]([^”"]+)[”"]/i.exec(card.oracle_text || '');
        return found ? found[1] : '';
    };
    function emblems(prefill) {
        open('emblems', v => {
            const all = M().emblemas || {};
            const list = Object.keys(all).map(seat => all[seat].map(row => `<div class="mm-row"><span><b>${esc(row.nome)}, de ${esc(nick(Number(seat)))}</b><small>${UI.mana(esc(row.texto))}</small></span>${
                playing() && (Number(seat) === mySeat || row.de === mySeat) ? act(() => send('emblema', { op: 'tirar', id: row.id }), icon('trash'), 'mm-mini', 'Tirar o emblema') : ''}</div>`).join('')).join('');
            return {
                title: 'Emblemas', back: prefill ? null : panel, lead: 'O emblema fica com o jogador até o fim da partida. Não é uma permanente: ninguém destrói nem exila.',
                body: (list ? `<div class="mm-list">${list}</div><h4>Novo emblema</h4>` : '')
                    + field('De quem é', who('seat')) + field('Nome', text('name', 'Ex.: Elspeth', 60)) + field('O que ele faz', text('text', 'Copie da carta', 300, true)),
                foot: main('plus', 'Criar emblema', () => {
                    if (!(win.v.text || '').trim()) { showToast('Escreva o que o emblema faz.'); return; }
                    if (send('emblema', { seat: win.v.seat, name: win.v.name, text: win.v.text })) { if (prefill) close(); else { win.v.name = win.v.text = ''; paintWindow(); } }
                }),
            };
        }, { seat: mySeat, name: '', text: '', ...(prefill || {}) }, true);
    }

    // ---- masmorra
    let dungeons = null;
    function dungeon() {
        if (!dungeons) send('masmorra', { op: 'lista' });
        open('dungeon', () => {
            const now = status(mySeat).masmorra, done = status(mySeat).completas || [];
            const doneText = done.length ? `<p class="mm-note">Completas: ${done.map(esc).join(', ')}.</p>` : '';
            if (now) {
                const next = new Set(now.next);
                return {
                    title: now.name, back: panel, lead: `Você está em <b>${esc(now.room)}</b>. ${next.size > 1 ? 'Escolha a próxima sala quando se aventurar de novo.' : 'Quando se aventurar de novo, avance.'}`,
                    body: `<div class="mm-rooms">${now.rooms.map(room => {
                        const here = room.name === now.room, can = next.has(room.name);
                        const inner = `<b>${esc(room.name)}</b><small>${esc(room.text)}</small>${here ? '<em>Você está aqui</em>' : can ? '<em>Avançar</em>' : ''}`;
                        return can ? act(() => send('masmorra', { op: 'avancar', room: room.name }), inner, 'mm-room is-next') : `<div class="mm-room${here ? ' is-here' : ''}">${inner}</div>`;
                    }).join('')}</div>${doneText}`,
                    foot: plain('Sair da masmorra', () => askConfirm('Sair da masmorra?', 'Ela não conta como completa.', 'Sair').then(ok => ok && send('masmorra', { op: 'sair' }))),
                };
            }
            return {
                title: 'Escolha a masmorra', back: panel, lead: 'Você entra na primeira sala e faz o que ela manda. A mesa guarda onde você está.',
                body: dungeons ? `<div class="mm-opts">${dungeons.map(row => option('map-trifold', row.name, `${row.said} Primeira sala: ${row.text}`, () => send('masmorra', { op: 'entrar', key: row.key }))).join('')}</div>${doneText}` : '<p class="mm-note">Carregando...</p>',
            };
        }, {}, true);
    }

    // ---- o Anel
    const myCreatures = () => (myZones().battlefield || []).filter(card => /Creature/.test(card.type_line || '') || ((gameState.pt || {})[card.id] || {}).t !== undefined);
    function ring() {
        open('ring', v => {
            const now = status(mySeat).anel || { nivel: 0 }, crew = myCreatures();
            if (!v.id || !crew.some(card => card.id === v.id)) v.id = now.portador || (crew[0] || {}).id || null;
            return {
                title: 'O Anel', back: panel, lead: now.nivel ? `Nível ${now.nivel} de 4.${now.portador ? '' : ' Ninguém carrega o Anel agora.'}` : 'O Anel ainda não tentou você.',
                body: `<ol class="mm-ring">${RING.map((line, index) => `<li class="${index < now.nivel ? 'is-on' : ''}"><b>${index + 1}</b><span>${line}</span></li>`).join('')}</ol>
                    <h4>Quem carrega</h4>${crew.length ? grid(crew, v.id, id => { win.v.id = id; paintWindow(); }) : '<p class="mm-note">Você não tem criatura: o nível sobe mesmo assim.</p>'}`,
                foot: (now.nivel ? plain('Só trocar quem carrega', () => { if (win.v.id) send('anel', { op: 'portador', object_id: win.v.id }); }) : '')
                    + main('circle', now.nivel === 4 ? 'O Anel me tentou de novo' : `O Anel me tentou (nível ${now.nivel + 1})`, () => sendClose('anel', { op: 'tentar', ...(win.v.id ? { object_id: win.v.id } : {}) })),
            };
        }, {}, true);
    }

    function blessing() {
        open('blessing', () => {
            const own = status(mySeat), count = (myZones().battlefield || []).length, speed = own.velocidade || 0;
            return {
                title: 'Bênção da cidade e velocidade', back: panel,
                body: `<div class="mm-row${own.bencao ? ' is-on' : ''}"><span><b>Bênção da cidade</b><small>Com dez permanentes e uma carta com ascend, você ganha a bênção e não perde mais. Você tem ${count}.</small></span>${act(() => send('bencao', { on: !own.bencao }), own.bencao ? 'Tirar' : 'Ganhei', own.bencao ? 'mm-mini' : 'mm-mini is-main')}</div>
                    <div class="mm-row${speed ? ' is-on' : ''}"><span><b>Velocidade${speed === 4 ? ' máxima' : ''}</b><small>Começa em 1. Sobe 1 por turno seu, na primeira vez que um oponente perde vida. O máximo é 4.</small></span>${step(speed, () => send('velocidade', { value: speed - 1 }), () => send('velocidade', { value: speed + 1 }), 'velocidade', 0, 4)}</div>`,
            };
        }, {}, true);
    }

    function commanders() {
        const zones = myZones(), rows = [];
        ['command', 'battlefield', 'graveyard', 'exile', 'hand'].forEach(zone => (zones[zone] || []).forEach(card => { if (card.is_commander && card.owner_seat === mySeat) rows.push(card); }));
        return rows;
    }
    function tax() {
        open('tax', () => ({
            title: 'Taxa do comandante', back: panel, lead: 'Cada vez que ele sai da zona de comando, custa 2 a mais. A mesa conta sozinha: aqui você corrige.',
            body: commanders().map(card => {
                const casts = Number(card.commander_cast_count || 0);
                return `<div class="mm-row"><span><b>${esc(card.name)}</b><small>Conjurado ${plural(casts, 'vez', 'vezes')}: custa ${casts * 2} a mais</small></span>${step(casts,
                    () => send('taxa_comandante', { object_id: card.id, delta: -1 }), () => send('taxa_comandante', { object_id: card.id, delta: 1 }), card.name, 0, 50)}</div>`;
            }).join('') || '<p class="mm-note">Seu comandante não está em uma zona visível agora.</p>',
        }), {}, 'cards');
    }

    // ---- limite de mao
    const handLimit = () => { const saved = (M().limite || {})[mySeat]; return saved === undefined ? 7 : Number(saved); };
    function limit() {
        const now = handLimit();
        open('limit', v => ({
            title: 'Limite de mão', back: panel, lead: 'Ao passar o turno com cartas demais, a mesa pergunta o que descartar.',
            body: seg('how', [['7', 'Sete (o normal)'], ['0', 'Sem limite'], ['n', 'Outro número']]) + (v.how === 'n' ? field('Quantas cartas', num('n', 1, 99)) : ''),
            foot: main('check', 'Gravar', () => sendClose('limite_mao', { value: win.v.how === 'n' ? win.v.n : Number(win.v.how) })),
        }), { how: now === 7 || now === 0 ? String(now) : 'n', n: now || 8 });
    }
    // Passar o turno, ou sair da etapa de limpeza, com cartas demais: pergunta antes
    const nextTurnBase = nextTurn, nextPhaseBase = nextPhase;
    nextTurn = () => discardFirst(nextTurnBase);
    nextPhase = () => gameState && gameState.current_phase === 'cleanup' ? discardFirst(nextPhaseBase) : nextPhaseBase();
    function discardFirst(pass) {
        const hand = (myZones().hand || []).length, max = playing() ? handLimit() : 0;
        if (!isMyTurn() || !playing() || !max || hand <= max) return pass();
        const over = hand - max;
        open('discard', v => {
            const cards = myZones().hand || [];
            v.ids = v.ids.filter(id => cards.some(card => card.id === id));
            return {
                title: `Descarte ${plural(over, 'carta', 'cartas')}`, wide: true, lead: `Você tem ${hand} na mão e o limite é ${max}. Escolha e a vez passa em seguida.`,
                body: grid(cards, v.ids, id => { v.ids = v.ids.includes(id) ? v.ids.filter(one => one !== id) : v.ids.concat(id).slice(-over); paintWindow(); }),
                foot: plain('Não tenho limite', () => { if (send('limite_mao', { value: 0 })) { close(); pass(); } })
                    + plain('Passar assim mesmo', () => { close(); pass(); })
                    + main('skull', `Descartar e passar (${v.ids.length}/${over})`, () => {
                        const ids = v.ids.slice();
                        close();
                        if (ids.every(id => send('move_card', { object_id: id, zone: 'graveyard' }))) pass();
                    }, v.ids.length !== over),
            };
        }, { ids: [] });
    }

    // ---- votacao
    function vote() {
        const poll = M().voto;
        if (poll) { seen.add(poll.id + poll.aberta); return poll.aberta ? ballot() : result(); }
        if (!playing()) return;
        open('newvote', v => ({
            title: 'Abrir votação', back: panel, lead: 'A pergunta aparece para a mesa toda. Termina quando todos votarem. Os bots também votam, cada um com o seu critério.',
            body: field('Pergunta', text('title', 'Ex.: Paz ou guerra?', 80))
                + field('Opções', Array.from({ length: v.count }, (_, index) => text('o' + index, `Opção ${index + 1}`, 40)).join('') + (v.count < 8 ? plain('Mais uma opção', set('count', v.count + 1), 'plus') : ''))
                + field('Voto', seg('secret', [[false, 'Aberto'], [true, 'Secreto até o fim']]), v.secret ? 'Ninguém vê os votos até todos votarem.' : 'Cada voto aparece na hora.'),
            foot: main('scales', 'Abrir votação', () => {
                const options = Array.from({ length: win.v.count }, (_, index) => (win.v['o' + index] || '').trim()).filter(Boolean);
                if (new Set(options).size < 2) { showToast('Escreva duas opções diferentes, pelo menos.'); return; }
                sendClose('voto', { op: 'abrir', title: win.v.title || '', options, secreto: win.v.secret });
            }),
        }), { title: '', count: 2, secret: false });
    }
    const votersOf = (poll, index) => Object.keys(poll.votos).filter(seat => poll.votos[seat] === index).map(seat => nick(Number(seat)));
    function ballot() {
        open('ballot', () => {
            const poll = M().voto;
            if (!poll) return null;
            if (!poll.aberta) return resultPage(poll);
            const mineNow = mine().voto, missing = people().filter(p => !poll.votaram.includes(p.seat_position)).map(p => nick(p.seat_position));
            const canVote = playing() && (findPlayerBySeat(mySeat) || {}).is_alive;
            return {
                title: poll.titulo, lead: `Votação ${poll.secreto ? 'secreta: os votos aparecem no fim' : 'aberta'}. ${missing.length ? 'Falta ' + esc(missing.join(', ')) + '.' : ''}`,
                body: `<div class="mm-opts is-one">${poll.opcoes.map((label, index) => {
                    const names = votersOf(poll, index), on = mineNow === index;
                    const inner = `${icon(on ? 'check-circle' : 'circle')}<span><b>${esc(label)}</b>${names.length ? `<small>${esc(names.join(', '))}</small>` : ''}</span>`;
                    return canVote ? act(() => send('voto', { op: 'votar', id: poll.id, option: index }), inner, 'mm-opt' + (on ? ' is-on' : '')) : `<div class="mm-opt">${inner}</div>`;
                }).join('')}</div>`,
                foot: playing() && poll.de === mySeat ? plain('Cancelar votação', () => send('voto', { op: 'limpar', id: poll.id })) + plain('Encerrar agora', () => send('voto', { op: 'fechar', id: poll.id })) : '',
            };
        }, {}, true);
    }
    function resultPage(poll) {
        const total = Object.keys(poll.votos).length || 1, best = Math.max(...poll.opcoes.map((_, index) => votersOf(poll, index).length));
        return {
            title: poll.titulo, lead: 'Resultado da votação. Os votos ficam no registro da partida.',
            body: poll.opcoes.map((label, index) => {
                const names = votersOf(poll, index);
                return `<div class="mm-result${names.length === best ? ' is-on' : ''}"><i style="width:${Math.round(100 * names.length / total)}%"></i><span><b>${esc(label)}</b><small>${esc(names.join(', ') || 'Ninguém')}</small></span><strong>${names.length}</strong></div>`;
            }).join(''),
            foot: playing() ? main('check', 'Fechar para todos', () => sendClose('voto', { op: 'limpar', id: poll.id })) : '',
        };
    }
    function result() { open('ballot', () => M().voto ? (M().voto.aberta ? null : resultPage(M().voto)) : null, {}, true); }

    // ================================================================ o topo da biblioteca
    function library() {
        open('library', () => ({
            title: 'Mais da biblioteca', back: panel, lead: 'Tudo aqui é com o topo da sua biblioteca.',
            body: `<div class="mm-opts">
                ${option('prohibit', 'Exilar do topo', 'Quantas quiser, à vista ou viradas para baixo, podendo jogar depois.', topExile)}
                ${option('eye', 'Revelar do topo', 'A mesa toda vê e você escolhe para onde vai cada uma.', () => ask('Revelar do topo', 'Quantas cartas revelar para todos?', 'topo_revelar', 'count', 3, 60))}
                ${option('wind', 'Cascata', 'Revela até uma carta mais barata, para conjurar de graça.', () => ask('Cascata', 'Qual é o valor de mana da mágica com cascata? A mesa procura uma carta que custe menos.', 'topo_ate', 'valor', 4, 20, { como: 'cascata' }))}
                ${option('compass', 'Descobrir', 'Revela até uma carta de valor N ou menos: conjure ou ponha na mão.', () => ask('Descobrir', 'Descobrir quanto?', 'topo_ate', 'valor', 3, 20, { como: 'descobrir' }))}
                ${option('magnifying-glass', 'Revelar até achar um tipo', 'Criatura, terreno, artefato... O resto vai para o fundo ao acaso.', untilType)}</div>`,
        }));
    }
    function ask(title, lead, action, key, value, max, extra = {}) {
        open('ask', () => ({ title, back: library, lead, body: `<div class="mm-big">${num('n', 1, max)}</div>`, foot: main('eye', 'Revelar', () => sendClose(action, { ...extra, [key]: win.v.n })) }), { n: value });
    }
    function untilType() {
        const types = [['creature', 'Criatura'], ['land', 'Terreno'], ['nonland', 'Que não seja terreno'], ['artifact', 'Artefato'], ['enchantment', 'Encantamento'], ['instant', 'Instantânea'], ['sorcery', 'Feitiço'], ['planeswalker', 'Planeswalker']];
        open('until', () => ({ title: 'Revelar até achar', back: library, lead: 'A mesa para na primeira carta desse tipo.', body: seg('kind', types), foot: main('eye', 'Revelar', () => sendClose('topo_ate', { como: 'tipo', tipo: win.v.kind })) }), { kind: 'creature' });
    }
    function topExile() {
        open('topexile', v => ({
            title: 'Exilar do topo', back: library,
            body: field('Quantas', num('count', 1, 30)) + field('Como', seg('hidden', [[false, 'À vista'], [true, 'Viradas para baixo']]), v.hidden ? 'A mesa vê só o verso.' : '')
                + (v.hidden ? field('Você pode olhar?', seg('see', [[true, 'Sim'], [false, 'Não']])) : '')
                + field('Você pode jogar', seg('until', [['', 'Não'], ...UNTIL])),
            foot: main('prohibit', 'Exilar', () => sendClose('topo_exilar', { count: win.v.count, escondida: win.v.hidden, eu_vejo: win.v.see, ate: win.v.until || null })),
        }), { count: 1, hidden: false, see: true, until: '' });
    }

    // ---- as cartas reveladas, para a mesa toda
    const revealKey = now => now ? now.titulo + now.cartas.map(card => card.id).join() : '';
    function reveal() {
        const key = revealKey(M().revelado);
        if (!key) return;
        seen.add(key);
        open('reveal', v => {
            const now = M().revelado;
            if (!now || revealKey(now) !== key) return null;
            const own = playing() && now.seat === mySeat, found = now.achou[0], hit = now.cartas.find(card => card.id === found);
            const quick = own && (hit || now.como !== 'topo') && !v.each;
            const finish = (dest, extra = {}) => () => sendClose('revelado_fim', { destinos: hit ? { [found]: dest } : {}, resto: 'random', ...extra });
            const cards = `<div class="mm-cards${own && !quick ? ' has-pick' : ''}">${now.cartas.map(card => `<div class="mm-card${card.id === found ? ' is-on' : ''}" data-mm-card="${card.id}">${picture(card)}<b>${esc(card.name)}</b>${
                own && !quick ? `<select data-dest="${card.id}" aria-label="Destino de ${esc(card.name)}">${DEST.map(([value, label]) => `<option value="${value}"${(v.to[card.id] || 'top') === value ? ' selected' : ''}>${label}</option>`).join('')}</select>` : ''}</div>`).join('')}</div>`;
            let foot = '', lead = own ? '' : 'Quem revelou decide para onde vão.';
            if (quick) {
                lead = hit ? `Achou <b>${esc(hit.name)}</b>. As outras vão para o fundo da biblioteca, em ordem aleatória.` : 'Não achou nenhuma. Todas vão para o fundo da biblioteca, em ordem aleatória.';
                foot = plain('Escolher uma por uma', set('each', true));
                if (!hit) foot += main('arrow-down', 'Pôr todas no fundo', finish(''));
                else if (now.como === 'tipo') foot += plain('Pôr em campo', finish('battlefield'), 'sword') + main('hand', 'Pôr na mão', finish('hand'));
                else foot += plain('Não conjurar', () => sendClose('revelado_fim', { resto: 'random' })) + (now.como === 'descobrir' ? plain('Pôr na mão', finish('hand'), 'hand') : '') + main('sword', 'Conjurar de graça', finish('battlefield', { conjurar: true }));
            } else if (own) {
                lead = 'Escolha para onde vai cada uma. No topo, a primeira da lista fica por cima.';
                foot = now.cartas.length > 1 ? plain('Todas no fundo ao acaso', () => sendClose('revelado_fim', { resto: 'random' })) : '';
                foot += main('check', 'Pronto', () => sendClose('revelado_fim', { destinos: win.v.to, resto: 'top' }));
            }
            return { title: now.titulo, wide: true, lead, body: cards, foot };
        }, { to: {}, each: false }, true);
    }
    document.addEventListener('change', e => { if (win && win.v.to && e.target.dataset && e.target.dataset.dest) win.v.to[e.target.dataset.dest] = e.target.value; });

    // ================================================================ uma carta: exilio, tempo, fase
    function grid(cards, on, pick) {
        const chosen = Array.isArray(on) ? on : [on];
        return `<div class="mm-cards is-small">${cards.map(card => act(() => pick(card.id), `${picture(card)}<b>${esc(card.name)}</b>${card.whose ? `<small>${esc(card.whose)}</small>` : ''}`, 'mm-card' + (chosen.includes(card.id) ? ' is-on' : ''), card.name)).join('')}</div>`;
    }
    const face = id => (mine().faces || {})[id];
    const cardOf = id => ({ ...(findCardById(id) || {}), ...(face(id) || {}) });
    function zoneOf(id) {
        for (const seat of Object.keys(gameState.zones_data)) for (const zone of ['hand', 'battlefield', 'graveyard', 'exile', 'command']) if ((gameState.zones_data[seat][zone] || []).some(card => card.id === id)) return zone;
        return '';
    }

    function pickSource(id, title, done) {
        const cards = [];
        Object.keys(gameState.zones_data).forEach(seat => (gameState.zones_data[seat].battlefield || []).forEach(card => { if (card.id !== id && !/Basic Land/.test(card.type_line || '')) cards.push({ ...card, whose: Number(seat) === mySeat ? '' : 'de ' + nick(Number(seat)) }); }));
        open('source', v => ({
            title, wide: true, lead: 'Quando a carta escolhida sair do campo, a mesa devolve sozinha.',
            body: cards.length ? grid(cards, v.id, one => { win.v.id = one; paintWindow(); }) : '<p class="mm-note">Não há outra carta em campo.</p>',
            foot: main('link', 'É esta', () => { const source = win.v.id; close(); done(source); }, !v.id),
        }), {});
    }

    function mayPlay(id) {
        open('mayplay', () => ({
            title: 'Pode jogar do exílio', back: () => card(id), lead: `<b>${esc(cardOf(id).name)}</b> fica marcada no exílio, com o botão de jogar para quem você escolher.`,
            body: field('Quem pode jogar', who('seat')) + field('Até quando', seg('until', UNTIL)) + field('Custo', seg('free', [[false, 'Paga o custo'], [true, 'Sem pagar']])),
            foot: main('sword', 'Marcar', () => sendClose('exilio_marcar', { object_id: id, tipo: 'jogar', seat: win.v.seat, ate: win.v.until, gratis: win.v.free })),
        }), { seat: mySeat, until: 'turno', free: false });
    }
    function suspend(id) {
        const found = /Suspend (\d+)/i.exec(cardOf(id).oracle_text || '');
        open('suspend', () => ({
            title: 'Suspender', back: () => card(id), lead: 'Sai um marcador de tempo no começo de cada turno seu. Quando acabar, a mesa avisa e você joga sem pagar.',
            body: `<div class="mm-big">${num('n', 1, 30)}</div>`, foot: main('hourglass', 'Suspender', () => sendClose('exilio_marcar', { object_id: id, tipo: 'suspensa', tempo: win.v.n })),
        }), { n: found ? Number(found[1]) : 3 });
    }
    function lend(id) {
        const others = people().filter(p => p.seat_position !== mySeat);
        open('lend', () => ({
            title: 'Emprestar', back: () => card(id), lead: `Outro jogador controla <b>${esc(cardOf(id).name)}</b> por um tempo e ela volta sozinha.`,
            body: field('Para quem', seg('seat', others.map(p => [p.seat_position, p.nickname]))) + field('Até quando', seg('when', [['fim', 'Até o fim do turno'], ['fonte', 'Até outra carta sair do campo']])),
            foot: main('user-switch', 'Emprestar', () => {
                const seat = win.v.seat;
                if (win.v.when === 'fim') sendClose('volta_dono', { object_id: id, seat, quando: 'fim' });
                else pickSource(id, 'Volta quando sair do campo...', source => send('volta_dono', { object_id: id, seat, quando: 'fonte', source_id: source }));
            }),
        }), { seat: (others[0] || {}).seat_position, when: 'fim' });
    }

    function play(id) {
        const mark = (M().marcas || {})[id];
        if (!mark) return;
        const go = force => sendClose('exilio_jogar', { object_id: id, ...(force ? { mesmo_assim: true } : {}) });
        if (typeof closeZoneViewer === 'function' && document.getElementById('zoneViewerModal').classList.contains('show')) closeZoneViewer();
        if (mark.espera) askConfirm('Jogar mesmo assim?', mark.espera, 'Jogar').then(ok => ok && go(true));
        else go(false);
    }

    const KIND = { jogar: 'Pode jogar', suspensa: 'Suspensa', guardada: 'Guardada', tramada: 'Pronta' };
    function markText(mark) {
        const whose = mark.seat === mySeat ? '' : ` (${nick(mark.seat)})`;
        if (mark.tipo === 'suspensa') return mark.tempo ? `Suspensa: ${plural(mark.tempo, 'marcador', 'marcadores')}${whose}` : `Jogue agora${whose}`;
        if (mark.espera) return `${KIND[mark.tipo]}: outro turno${whose}`;
        return KIND[mark.tipo] + ({ turno: ' neste turno', proximo: ' até o próximo turno', sempre: '' }[mark.ate] || '') + whose;
    }
    const backText = back => back.quando === 'fim' ? (back.dono === undefined || back.dono === null ? 'Volta na etapa final' : `Volta para ${nick(back.dono)} no fim do turno`)
        : `Volta quando ${back.nome || 'a outra carta'} sair${back.dono === undefined || back.dono === null ? '' : ', para ' + nick(back.dono)}`;

    function card(id) {
        const zone = zoneOf(id);
        if (!zone) return;
        open('card', () => {
            const now = zoneOf(id), data = cardOf(id);
            if (now !== zone) return null;
            const mark = (M().marcas || {})[id], back = (M().voltas || {})[id], rows = [];
            const add = (ico, title, help, run) => rows.push(option(ico, title, help, run));
            const token = data.is_token, others = people().length > 1;
            if (mark && mark.seat === mySeat) add('sword', mark.gratis ? 'Jogar sem pagar' : 'Jogar agora', mark.espera || 'Vai para o campo como qualquer carta jogada.', () => play(id));
            if (mark && mark.tipo === 'suspensa') rows.push(`<div class="mm-row"><span><b>Marcadores de tempo</b><small>Sai um no começo de cada turno</small></span>${step(mark.tempo, () => send('exilio_tempo', { object_id: id, delta: -1 }), () => send('exilio_tempo', { object_id: id, delta: 1 }), 'tempo')}</div>`);
            if (back) add('link', 'Cancelar a volta', backText(back) + '. Cancelando, ela fica onde está.', () => sendClose('volta_cancelar', { object_id: id }));
            if (now === 'battlefield') {
                add('ghost', 'Sair de fase', 'Some do jogo com o que está preso nela e volta no começo do próximo turno de quem a controla.', () => sendClose('fase_sair', { object_id: id }));
                add('ghost', 'Sair de fase até eu trazer', 'Para cartas que dizem até quando ela fica fora.', () => sendClose('fase_sair', { object_id: id, fica: true }));
                if (!token) {
                    add('arrows-clockwise', 'Exilar e voltar já', 'Volta como carta nova: sem marcadores, sem nada preso nela.', () => sendClose('volta_campo', { object_id: id, quando: 'ja' }));
                    add('hourglass', 'Exilar até a etapa final', 'Volta sozinha na próxima etapa final.', () => sendClose('volta_campo', { object_id: id, quando: 'fim' }));
                    add('link', 'Exilar até outra carta sair do campo', 'Escolha a carta que segura esta.', () => pickSource(id, 'Quem segura esta carta?', source => send('volta_campo', { object_id: id, quando: 'fonte', source_id: source })));
                }
                if (data.owner_seat !== mySeat && data.controller_seat === mySeat) {
                    const owner = nick(data.owner_seat);
                    add('user-switch', `Devolver para ${owner} no fim do turno`, 'A mesa devolve sozinha quando o turno passar.', () => sendClose('volta_dono', { object_id: id, quando: 'fim' }));
                    add('user-switch', `Devolver para ${owner} quando outra carta sair`, 'Para "enquanto você controlar" a carta que tomou esta.', () => pickSource(id, 'O controle dura enquanto...', source => send('volta_dono', { object_id: id, quando: 'fonte', source_id: source })));
                } else if (others) add('user-switch', 'Emprestar', 'Outro jogador controla por um tempo e ela volta sozinha.', () => lend(id));
            }
            if (!token && (now !== 'battlefield')) {
                const hidden = findCardById(id) && findCardById(id).is_face_down;
                if (!mark || mark.tipo !== 'jogar') add('sword', now === 'exile' ? 'Pode jogar do exílio' : 'Exilar e poder jogar', 'Escolha quem pode jogar e até quando.', () => mayPlay(id));
                if (!mark && !hidden) add('hourglass', 'Suspender', 'Exilada com marcadores de tempo. Quando acabam, você joga de graça.', () => suspend(id));
                if (!mark && !hidden && now !== 'graveyard') add('eye-slash', 'Guardar virada para baixo (foretell)', 'Só você sabe qual é. Dá para jogar a partir de outro turno.', () => sendClose('exilio_marcar', { object_id: id, tipo: 'guardada' }));
                if (!mark && !hidden) add('bookmark-simple', 'Deixar pronta (plot)', 'À vista no exílio. Jogue de graça em outro turno.', () => sendClose('exilio_marcar', { object_id: id, tipo: 'tramada' }));
                if (now === 'exile') {
                    if (!back) {
                        add('arrows-clockwise', 'Voltar ao campo na etapa final', 'Para cartas exiladas só por este turno.', () => sendClose('volta_campo', { object_id: id, quando: 'fim' }));
                        add('link', 'Voltar quando outra carta sair', 'Escolha a carta do campo que segura esta aqui.', () => pickSource(id, 'Quem segura esta carta?', source => send('volta_campo', { object_id: id, quando: 'fonte', source_id: source })));
                    }
                    if (hidden) add('eye', 'Mostrar para a mesa', 'Vira a carta para cima no exílio.', () => sendClose('exilio_desmarcar', { object_id: id, mostrar: true, manter: true }));
                    if (mark && !hidden) add('eraser', 'Tirar a marca', 'A carta continua no exílio, sem o botão de jogar.', () => sendClose('exilio_desmarcar', { object_id: id }));
                }
            }
            return { title: data.name || 'Carta', lead: mark ? esc(markText(mark)) + '.' : '', body: `<div class="mm-opts">${rows.join('')}</div>` };
        }, {}, true);
    }

    // ---- fora de fase
    function phased(id) {
        open('phased', () => {
            const seat = Object.keys(M().fase || {}).find(one => M().fase[one].some(row => row.id === id));
            if (seat === undefined) return null;
            const data = { ...M().fase[seat].find(row => row.id === id), ...(face(id) || {}) }, own = playing() && (Number(seat) === mySeat || data.owner_seat === mySeat);
            const marks = Object.entries(data.counters || {}).filter(([, count]) => count > 0).map(([name, count]) => `${count} ${name}`).join(', ');
            return {
                title: data.name, lead: (data.fica ? 'Fora de fase até alguém trazer de volta.' : `Fora de fase. Volta no começo do ${Number(seat) === mySeat ? 'seu próximo turno' : 'próximo turno de ' + esc(nick(Number(seat)))}.`) + (marks ? ` Marcadores: ${esc(marks)}.` : ''),
                body: `<div class="mm-cards is-single"><div class="mm-card">${picture(data)}</div></div>`,
                foot: own ? main('arrow-bend-up-left', 'Trazer de volta agora', () => sendClose('fase_voltar', { object_id: id })) : '',
            };
        }, {}, true);
    }

    // ---- aura ou maldicao num jogador
    function curse(id) {
        const now = (M().presas || {})[id];
        open('curse', () => ({
            title: 'Prender em um jogador', lead: 'Para auras e maldições que encantam o jogador, não uma carta. O nome aparece ao lado dele.',
            body: field('Em quem', who('seat')),
            foot: (now === undefined ? '' : plain('Soltar', () => sendClose('prender_jogador', { object_id: id, seat: null }))) + main('link', 'Prender', () => sendClose('prender_jogador', { object_id: id, seat: win.v.seat })),
        }), { seat: now === undefined ? (people().find(p => p.seat_position !== mySeat) || {}).seat_position : now });
    }

    // ---- editar ficha
    function editToken(id) {
        const data = findCardById(id);
        if (!data) return;
        const same = (myZones().battlefield || []).filter(one => one.is_token && !one.card_id && ['name', 'type_line', 'power', 'toughness', 'token_colors', 'oracle_text'].every(key => (one[key] || '') === (data[key] || ''))).length;
        const colors = [['W', 'Branco'], ['U', 'Azul'], ['B', 'Preto'], ['R', 'Vermelho'], ['G', 'Verde']];
        open('token', v => ({
            title: 'Editar ficha', body: field('Nome', text('name', 'Ex.: Goblin', 100)) + field('Tipo', text('type', 'Ex.: Creature — Goblin', 100))
                + `<div class="mm-two">${field('Poder', text('power', '1', 10))}${field('Resistência', text('toughness', '1', 10))}</div>`
                + field('Cores', `<div class="mm-seg">${colors.map(([key, label]) => act(() => { win.v.colors = v.colors.includes(key) ? v.colors.filter(one => one !== key) : v.colors.concat(key); paintWindow(); }, label, v.colors.includes(key) ? 'is-on' : '')).join('')}</div>`, 'Nenhuma marcada: incolor.')
                + field('Habilidades', text('abilities', 'Ex.: Flying, haste', 500, true))
                + (same > 1 ? field('Quantas mudar', seg('all', [[false, 'Só esta'], [true, `As ${same} iguais`]])) : ''),
            foot: main('check', 'Gravar', () => {
                const now = win.v;
                if (!now.name.trim() || !now.type.trim()) { showToast('A ficha precisa de nome e tipo.'); return; }
                sendClose('ficha_editar', { object_id: id, iguais: now.all, name: now.name, type: now.type, power: now.power, toughness: now.toughness, colors: now.colors.join(','), abilities: now.abilities });
            }),
        }), { name: data.name || '', type: data.type_line || '', power: data.power || '', toughness: data.toughness || '', abilities: data.oracle_text || '', all: false, colors: String(data.token_colors || '').split(/[^WUBRG]*/).filter(Boolean) });
    }

    // ================================================================ menus que ja existem
    const item = (label, ico, call, submenu) => ({ label, icon: ico, submenu, action: `hideContextMenu(); ${call}` });
    function fieldItems(data, isMe, many) {
        if (!playing() || !data) return [];
        if (many) return isMe ? [item(`Tirar de fase (${selectedCards.size})`, 'ghost', 'MM.phaseSelected()'), { divider: true }] : [];
        const out = [], bots = typeof BT !== 'undefined' && ((gameState.bot || {}).seats || {});
        const botCard = bots && (bots[data.controller_seat] || bots[data.owner_seat]);
        if (isMe || botCard) out.push(item('Exílio e tempo...', 'hourglass', `MM.card('${data.id}')`, true));
        if (!isMe) return out.length ? [{ divider: true }, ...out] : out;
        if (data.is_token && !data.card_id && !data.is_face_down) out.push(item('Editar ficha...', 'pencil-simple', `MM.editToken('${data.id}')`));
        if (/\bAura\b|\bCurse\b/.test(data.type_line || '') || /enchant (?:player|opponent)/i.test(data.oracle_text || '') || (M().presas || {})[data.id] !== undefined) out.push(item('Prender em um jogador...', 'user', `MM.curse('${data.id}')`));
        if (!data.is_face_down && emblemOf(data)) out.push(item('Criar o emblema...', 'seal-check', `MM.emblemFrom('${data.id}')`));
        return [{ divider: true }, ...out];
    }
    const handItems = data => playing() ? [item('Exílio e tempo...', 'hourglass', `MM.card('${data.id}')`, true)] : [];
    const zoneItems = (id, zone) => playing() && zone !== 'command' ? [item('Exílio e tempo...', 'hourglass', `MM.card('${id}')`, true), { divider: true }] : [];
    const commandItems = () => playing() ? [item('Corrigir a taxa...', 'crown', 'MM.tax()')] : [];
    const libraryItems = () => playing() ? [item('Mais da biblioteca...', 'stack', 'MM.library()', true), { divider: true }] : [];
    function phaseSelected() {
        const ids = [...selectedCards];
        selectedCards.clear();
        updateCardSelectionVisual();
        send('fase_sair', { object_ids: ids });
    }
    function emblemFrom(id) {
        const data = findCardById(id);
        if (data) emblems({ name: data.name.split(',')[0], text: emblemOf(data) });
    }

    // ================================================================ o que aparece na mesa
    let bar = null;
    function chip(html, call, cls = '', title = '') {
        return `<${call ? 'button type="button"' : 'span'} class="mm-chip ${cls}"${call ? ` onclick="event.stopPropagation(); ${call}"` : ''}${title ? ` title="${esc(title)}"` : ''}>${html}</${call ? 'button' : 'span'}>`;
    }
    function paintBar() {
        const now = M(), chips = [];
        (playing() ? mine().avisos || [] : []).forEach(row => {
            const run = row.kind === 'pronta' ? `MM.play('${row.card}')` : row.kind === 'iniciativa' ? 'MM.dungeon()' : '';
            chips.push(`<span class="mm-chip is-notice">${icon(row.kind === 'pronta' ? 'hourglass' : 'castle-turret')}<span>${esc(row.text)}</span>${run ? `<button type="button" class="is-go" onclick="event.stopPropagation(); ${run}">${row.kind === 'pronta' ? 'Jogar' : 'Avançar'}</button>` : ''}<button type="button" aria-label="Dispensar" onclick="event.stopPropagation(); sendAction('aviso_fechar', { id: '${row.id}' })">${icon('x')}</button></span>`);
        });
        if (now.revelado) chips.push(chip(`${icon('eye')}<span>${esc(now.revelado.titulo)}</span>`, 'MM.reveal()', 'is-on', 'Ver as cartas reveladas'));
        if (now.voto) chips.push(chip(`${icon('scales')}<span>${now.voto.aberta ? 'Votação' : 'Resultado'}: ${esc(now.voto.titulo)}</span>`, 'MM.vote()', now.voto.aberta && playing() && mine().voto === undefined ? 'is-on' : ''));
        if (playing()) Object.entries(now.marcas || {}).forEach(([id, mark]) => {
            if (mark.seat !== mySeat || mark.tipo === 'suspensa' && !mark.tempo && (mine().avisos || []).some(row => row.card === id)) return;
            const data = cardOf(id), small = data.image_small || data.image_normal;
            chips.push(chip(`${small ? `<img src="${esc(small)}" alt="">` : icon('sword')}<span>${mark.espera ? '' : 'Jogar '}<b>${esc(data.name || 'carta')}</b><small>${esc(markText(mark))}</small></span>`, mark.espera ? `MM.card('${id}')` : `MM.play('${id}')`, 'is-exile' + (mark.espera ? '' : ' is-ready')));
        });
        const today = now.agora || {};
        if (today.extra) chips.push(chip(`${icon('skip-forward')}<span>Turno extra</span>`, playing() ? `MM.turns(${gameState.active_player_seat})` : '', 'is-on'));
        const skipText = list => list.map(what => (SKIPS.find(row => row[0] === what) || ['', '', what])[2]).join(', ');
        if ((today.pula || []).length) chips.push(chip(`${icon('prohibit')}<span>Neste turno pula ${esc(skipText(today.pula))}</span>`, playing() ? `MM.turns(${gameState.active_player_seat})` : ''));
        if ((now.extra || []).length) chips.push(chip(`${icon('skip-forward')}<span>Turno extra a seguir: ${esc(now.extra.map(nick).join(', '))}</span>`, playing() ? `MM.turns(${now.extra[0]})` : ''));
        Object.entries(now.pular || {}).forEach(([seat, rows]) => chips.push(chip(`${icon('prohibit')}<span>${esc(cap(nick(Number(seat))))} vai pular ${esc(skipText(Object.keys(rows)))}</span>`, playing() ? `MM.turns(${seat})` : '')));
        const html = chips.join('');
        const holder = document.getElementById('gameContainer');
        if (!bar) {
            bar = document.createElement('div');
            bar.className = 'mm-bar';
            bar.id = 'mmBar';
            const place = document.getElementById('playersGrid');
            place.parentNode.insertBefore(bar, place);
        }
        if (bar.dataset.sig !== html) { bar.dataset.sig = html; bar.innerHTML = html; }
        holder.classList.toggle('mm-on', !!html);
    }

    function paintSeats() {
        const now = M();
        gameState.players.forEach(player => {
            const seat = player.seat_position, area = document.getElementById(`playerArea-${seat}`);
            const header = area && area.querySelector('.player-header');
            if (!header) return;
            const own = status(seat), chips = [], call = seat === mySeat && playing();
            const bearer = own.anel && own.anel.portador && findCardById(own.anel.portador);
            const signs = (now.emblemas || {})[seat] || [];
            if (signs.length) chips.push(chip(`${icon('seal-check')}<span>${esc(signs.length === 1 ? 'Emblema: ' + signs[0].nome : plural(signs.length, 'emblema', 'emblemas'))}</span>`, 'MM.emblems()', '', signs.map(row => row.nome + ': ' + row.texto).join('\n')));
            Object.entries(now.presas || {}).filter(([, at]) => at === seat).forEach(([id]) => {
                const data = findCardById(id);
                if (data) chips.push(chip(`${icon('link')}<span>${esc(data.name)}</span>`, `MM.zoom('${id}')`, 'is-curse', 'Presa neste jogador'));
            });
            if (own.masmorra) chips.push(chip(`${icon('map-trifold')}<span>${esc(own.masmorra.room)}</span>`, call ? 'MM.dungeon()' : '', '', `${own.masmorra.name}: ${(own.masmorra.rooms.find(room => room.name === own.masmorra.room) || {}).text}`));
            if (own.anel) chips.push(chip(`${icon('circle')}<span>Anel ${own.anel.nivel}${bearer ? ': ' + esc(bearer.name.split(',')[0]) : ''}</span>`, call ? 'MM.ring()' : '', '', RING.slice(0, own.anel.nivel).join('\n')));
            if (own.bencao) chips.push(chip(`${icon('seal-check')}<span>Bênção da cidade</span>`, call ? 'MM.blessing()' : ''));
            if (own.velocidade) chips.push(chip(`${icon('gauge')}<span>Velocidade ${own.velocidade}</span>`, call ? 'MM.blessing()' : ''));
            if ((now.limite || {})[seat] !== undefined) chips.push(chip(`${icon('hand')}<span>${now.limite[seat] ? 'Mão: até ' + now.limite[seat] : 'Mão sem limite'}</span>`, call ? 'MM.limit()' : ''));
            const away = (now.fase || {})[seat] || [];
            away.forEach(data => {
                const known = { ...data, ...(face(data.id) || {}) }, small = known.image_small || known.image_normal;
                chips.push(chip(`${small ? `<img src="${esc(small)}" alt="">` : icon('ghost')}<span>${esc(known.name)}<small>Fora de fase</small></span>`, `MM.phased('${data.id}')`, 'is-away'));
            });
            const html = chips.join('');
            let row = area.querySelector('.mm-seat');
            if (!row) {
                if (!html) return;
                row = document.createElement('div');
                row.className = 'mm-seat';
                header.after(row);
            }
            if (row.dataset.sig !== html) { row.dataset.sig = html; row.innerHTML = html; }
        });
    }

    function paintTags() {
        const want = {};
        Object.entries(M().voltas || {}).forEach(([id, back]) => { want[id] = ['link', backText(back)]; });
        Object.entries(M().presas || {}).forEach(([id, seat]) => { want[id] = ['user', `Em ${nick(seat)}`]; });
        Object.keys(M().status || {}).forEach(seat => { const at = (status(seat).anel || {}).portador; if (at) want[at] = ['circle', 'Carrega o Anel']; });
        document.querySelectorAll('.player-battlefield .card .mm-tag').forEach(tag => { if (!want[tag.closest('.card').dataset.id]) tag.remove(); });
        Object.entries(want).forEach(([id, [ico, label]]) => {
            const el = fieldCardEl(id);
            if (!el) return;
            const sig = ico + label;
            let tag = el.querySelector('.mm-tag');
            if (tag && tag.dataset.sig === sig) return;
            if (tag) tag.remove();
            tag = document.createElement('span');
            tag.className = 'mm-tag';
            tag.dataset.sig = sig;
            tag.title = label;
            tag.innerHTML = `${icon(ico)}<span>${esc(label)}</span>`;
            el.appendChild(tag);
        });
    }

    // Janela do exilio e do cemiterio: a face que so eu posso ver, a situacao de cada carta e o botao das opcoes
    function paintViewer() {
        const modal = document.getElementById('zoneViewerModal');
        if (!modal.classList.contains('show') || !['exile', 'graveyard'].includes(currentZoneViewer.zone)) return;
        const seat = currentZoneViewer.seat, bot = ((gameState.bot || {}).seats || {})[seat], can = playing() && (seat === mySeat || bot);
        modal.querySelectorAll('#zoneViewerCards .card[data-id]').forEach(el => {
            const id = el.dataset.id, mark = (M().marcas || {})[id], back = (M().voltas || {})[id], hidden = face(id);
            const ready = playing() && mark && mark.seat === mySeat && !mark.espera;
            const sig = [mark && markText(mark), back && backText(back), !!hidden, can, ready].join('|');
            if (el.dataset.mm === sig) return;
            el.dataset.mm = sig;
            el.querySelectorAll('.mm-under').forEach(old => old.remove());
            if (hidden) {
                const image = el.querySelector('img');
                if (image && hidden.image_normal) image.src = hidden.image_normal;
                el.title = `${hidden.name} (só você está vendo)`;
                el.onmouseenter = e => showCardHoverPreview(e, hidden.image_normal);
                el.onclick = e => { e.stopPropagation(); showCard(id, hidden.image_normal, hidden.name, 'exile', can, { ...hidden }); };
            }
            if (!mark && !back && !can) return;
            const under = document.createElement('div');
            under.className = 'mm-under';
            under.innerHTML = (mark || back ? `<span>${esc(mark ? markText(mark) : backText(back))}</span>` : '')
                + (ready ? `<button type="button" class="is-go" data-go="play">${icon('sword')}Jogar</button>` : '') + (can ? `<button type="button" data-go="card">${icon('hourglass')}Opções</button>` : '');
            under.addEventListener('click', e => {
                e.stopPropagation();
                const go = e.target.closest('[data-go]');
                if (go) go.dataset.go === 'play' ? play(id) : card(id);
            });
            el.appendChild(under);
        });
    }
    const viewerBase = showZoneViewer;
    showZoneViewer = function () {
        const out = viewerBase.apply(this, arguments);
        try { paintViewer(); } catch (err) { console.error(err); }
        return out;
    };

    function zoom(id) {
        const data = findCardById(id);
        if (data) showCard(id, data.image_normal || '', data.name, 'battlefield', data.controller_seat === mySeat, data);
    }

    function paint() {
        if (!gameState || !gameState.players) return;
        paintBar();
        paintSeats();
        paintTags();
        paintViewer();
        if (win && win.live && (win.live === 'cards' || win.sig !== liveSig())) paintWindow();
        // A revelacao abre para a mesa toda; a votacao, para quem ainda nao votou. Uma vez cada
        const shown = revealKey(M().revelado), poll = M().voto;
        if (!win && shown && !seen.has(shown)) reveal();
        else if (!win && poll && !seen.has(poll.id + poll.aberta)) {
            seen.add(poll.id + poll.aberta);
            if (!poll.aberta || mine().voto === undefined) poll.aberta ? ballot() : result();
        }
    }
    cfAfterRender.push(paint);

    const handleMessageBase = handleMessage;
    handleMessage = function (data) {
        handleMessageBase(data);
        if (data && data.type === 'private_action' && data.action === 'masmorra' && data.data.masmorras) {
            dungeons = data.data.masmorras;
            if (win && win.name === 'dungeon') paintWindow();
        }
    };

    return { panel, turns, vote, library, emblems, emblemFrom, dungeon, ring, blessing, tax, limit, reveal, card, play, phased, phaseSelected, curse, editToken, zoom,
        fieldItems, handItems, zoneItems, commandItems, libraryItems };
})();
