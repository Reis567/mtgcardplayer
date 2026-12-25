/* CAMPO: cartas do tamanho que o campo permite, e o campo de um jogador em tamanho grande.

   As tres fileiras dividiam a altura por igual: com o meio vazio, criaturas e terrenos ficavam pequenos ao
   lado de um buraco. Aqui cada fileira recebe a altura que as cartas dela pedem, e a carta cresce ate onde
   tudo cabe. Encheu, volta ao tamanho de antes (nunca fica menor do que era). So no computador e no tablet
   com a mesa inteira; no celular o campo ja e um jogador por vez. */
const CAMPO = (function () {
    'use strict';
    const MAX = 176;          // altura maxima da carta em campo, em px
    const EMPTY = 30;         // fileira vazia: uma faixa para soltar carta
    const GAP = 8;
    const FEW = .78;          // fileira com uma ou duas cartas ao lado de outra cheia: cede altura
    let focus = null;         // assento em tamanho grande
    let timer = 0;

    const off = () => document.body.classList.contains('tq-phone') || document.body.classList.contains('tq-one');

    // Uma peca da fileira: largura = a * altura + b, deitada e em pe
    function pieces(box) {
        return [...box.children].map(node => {
            const top = node.classList.contains('card-stack') ? node.querySelector('.card.stack-top') : node;
            const under = node.classList.contains('card-stack') ? 17 * Math.max(0, node.querySelectorAll('.card').length - 1) : 0;
            return { b: under, tapped: !!top && top.classList.contains('tapped') };
        });
    }

    function lines(list, h, width, worst) {
        let count = 1, x = 0;
        for (const one of list) {
            const w = one.b + (worst || one.tapped ? h + 5 : h * 5 / 7);
            if (x && x + GAP + w > width) { count++; x = w; } else x += (x ? GAP : 0) + w;
            if (w > width) return 99;
        }
        return count;
    }

    // Altura que cada fileira pede com a carta em h
    function wants(rows, h, worst) {
        return rows.map(row => {
            if (!row.list.length) return EMPTY;
            const own = Math.floor(h * row.part);
            const n = lines(row.list, own, row.width, worst);
            return n * own + (n - 1) * GAP + row.pad;
        });
    }

    const sum = list => list.reduce((a, b) => a + b, 0);

    function largest(rows, room, from, to, worst) {
        for (let h = to; h >= from; h--) if (sum(wants(rows, h, worst)) <= room) return h;
        return 0;
    }

    function clear(field) {
        if (!field.classList.contains('is-campo')) return;
        field.classList.remove('is-campo');
        field.querySelectorAll(':scope > .battlefield-row').forEach(row => { row.style.flexGrow = ''; row.style.removeProperty('--campo'); });
    }

    function fit(area) {
        const field = area.querySelector('.player-battlefield');
        if (!field) return;
        if (off() || !field.getClientRects().length) { clear(field); return; }
        const nodes = [...field.querySelectorAll(':scope > .battlefield-row')];
        const base = parseFloat(getComputedStyle(field).getPropertyValue('--card-h')) || 119;
        const rows = nodes.map(node => {
            const box = node.querySelector('.cards-container');
            const style = getComputedStyle(node);
            return { list: pieces(box), width: node.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) , pad: parseFloat(style.paddingTop) + parseFloat(style.paddingBottom), part: 1 };
        });
        if (!rows.some(row => row.list.length)) { clear(field); return; }
        const room = field.clientHeight - (parseFloat(getComputedStyle(field).rowGap) || 0) * (rows.length - 1);
        // o tamanho de antes: fileiras iguais (a vazia valia 0,42)
        const grow = rows.map(row => (row.list.length ? 1 : .42));
        const old = Math.max(40, Math.min(base, Math.floor(room / sum(grow)) - rows[0].pad));
        const crowd = Math.max(...rows.map(row => row.list.length));
        const reach = (cap, worst) => {
            // primeiro todas do mesmo tamanho; se a fileira quase vazia ceder altura, as outras crescem mais
            rows.forEach(row => { row.part = 1; });
            const same = largest(rows, room, old, cap, worst);
            rows.forEach(row => { row.part = crowd >= 3 && row.list.length <= 2 ? FEW : 1; });
            const more = largest(rows, room, old, cap, worst);
            if (more > same * 1.05 && Math.floor(more * FEW) >= 40) return more;
            rows.forEach(row => { row.part = 1; });
            return same;
        };
        // virar uma carta nao pode mudar o tamanho de todas: a conta reserva a largura de todas deitadas
        const h = reach(MAX, true);
        // cheia, ou sem ganho: fica como era, com fileiras iguais e a rolagem delas
        if (h <= old + 1) { clear(field); return; }
        const need = wants(rows, h, true);
        // a margem de dentro ja e de cada fileira antes da divisao: contada aqui de novo, a vazia tomava altura da cheia
        field.classList.add('is-campo');
        nodes.forEach((node, index) => { node.style.flexGrow = String(Math.max(1, Math.round(need[index] - rows[index].pad))); node.style.setProperty('--campo', Math.floor(h * rows[index].part) + 'px'); });
    }

    function run() {
        timer = 0;
        if (!gameState || !gameState.players) return;
        paintFocus();
        document.querySelectorAll('#playersGrid .player-area').forEach(fit);
        if (typeof renderArrows === 'function' && arrows.length) renderArrows();
    }

    function soon() {
        if (!timer) timer = requestAnimationFrame(run);
    }

    // ---- o campo de um jogador em tamanho grande: clique no nome; clique de novo, Esc ou "Voltar" solta
    function setFocus(seat) {
        focus = seat;
        run();
    }

    function paintFocus() {
        const grid = document.getElementById('playersGrid');
        if (!grid) return;
        const seats = gameState.players.filter(player => player.is_alive).length;
        const usable = !off() && seats > 2;
        if (focus !== null && (!usable || !document.getElementById(`playerArea-${focus}`))) focus = null;
        grid.classList.toggle('has-focus', focus !== null);
        grid.classList.toggle('can-focus', usable);
        gameState.players.forEach(player => {
            const area = document.getElementById(`playerArea-${player.seat_position}`);
            if (!area) return;
            const on = player.seat_position === focus;
            area.classList.toggle('is-focus', on);
            const name = area.querySelector('.player-info .name');
            if (!name) return;
            let button = name.querySelector('.campo-big');
            if (!usable) { if (button) button.remove(); return; }
            if (!button) {
                button = document.createElement('button');
                button.type = 'button';
                button.className = 'campo-big';
                name.appendChild(button);
            }
            if (button.dataset.on !== String(on)) {
                button.dataset.on = String(on);
                button.title = on ? 'Voltar para a mesa inteira (Esc)' : `Ver grande o campo de ${player.nickname}`;
                button.setAttribute('aria-label', button.title);
                button.innerHTML = UI.icon(on ? 'arrows-in' : 'arrows-out') + (on ? '<span>Voltar à mesa</span>' : '');
            }
        });
    }

    document.addEventListener('click', e => {
        const hit = e.target.closest && e.target.closest('#playersGrid.can-focus .campo-big, #playersGrid.can-focus .player-info .name-text');
        if (!hit || document.body.classList.contains('attach-mode')) return;
        const seat = Number(hit.closest('.player-area').id.replace('playerArea-', ''));
        e.stopPropagation();
        setFocus(focus === seat ? null : seat);
    });

    document.addEventListener('keydown', e => {
        if (e.key !== 'Escape' || focus === null || e.defaultPrevented) return;
        if (document.querySelector('.bt-panel, .cf-dialog, .modal-overlay.show')) return;
        setFocus(null);
    });

    cfAfterRender.push(soon);
    window.addEventListener('resize', soon);
    // a mao que abre ou recolhe muda a altura da mesa; a carta que entra pela tela (sem estado novo) muda a fileira
    if (typeof ResizeObserver === 'function') new ResizeObserver(soon).observe(document.getElementById('playersGrid'));
    return { fit: run, focus: setFocus, focused: () => focus };
})();
