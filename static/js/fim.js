/* FIM: a tela de fim da partida entre pessoas. O resumo, e a mesma turma na sala seguinte com um toque
   (lobby/revanche.py). Contra a maquina quem cuida do fim e o bot.js; no torneio, a chave. */
(function () {
    'use strict';
    const esc = escapeHtml;

    function html(closed) {
        const info = gameState.revanche;
        const summary = closed ? '' : `<a class="fim-btn" href="/game/${gameId}/resumo/">${UI.icon('clipboard-text')}<span>Ver o resumo</span></a>`;
        if (!info) return summary;
        const names = info.names || [];
        const mine = !IS_SPECTATOR && findPlayerBySeat(mySeat);
        const inside = !!mine && names.includes(mine.nickname);
        const others = names.filter(name => !mine || name !== mine.nickname);
        let note = '';
        if (info.started) note = 'A turma já começou a outra partida.';
        else if (others.length) note = `<b>${esc(others.join(', '))}</b> já ${others.length > 1 ? 'estão' : 'está'} na mesa nova.`;
        const go = IS_SPECTATOR || (info.started && !inside) ? '' : `<form method="post" action="/game/${gameId}/revanche/" class="fim-again">
                <input type="hidden" name="csrfmiddlewaretoken" value="${esc(csrfToken)}">
                <button type="submit" class="fim-btn is-main">${UI.icon('users-three')}<span>${others.length && !info.started ? 'Entrar na revanche' : 'Jogar de novo com a turma'}</span></button>
            </form>`;
        return `${note ? `<p class="fim-note">${note}</p>` : ''}${go}${summary}${go ? '<small class="fim-tip">Você entra com o mesmo deck e pode trocar na sala.</small>' : ''}`;
    }

    function paint() {
        const people = !!gameState && gameState.status === 'finished' && 'revanche' in gameState && (!gameState.bot || !!gameState.revanche);
        const old = document.getElementById('fimBox');
        const root = people && (document.querySelector('.closed-overlay:not(#deletedOverlay)') || document.querySelector('#winnerOverlay.show'));
        if (!root) { if (old) old.remove(); return; }
        let box = old;
        if (!box || !root.contains(box)) {
            if (old) old.remove();
            box = document.createElement('div');
            box.id = 'fimBox';
            box.className = 'fim-box';
            const link = root.querySelector('#lobbyLink, .co-actions');   // no encerrada, o resumo ja esta nos botoes dela
            if (link) root.insertBefore(box, link); else root.appendChild(box);
        }
        const now = html(root.classList.contains('closed-overlay'));
        if (box.dataset.sig !== now && !box.querySelector('[data-sent]')) { box.dataset.sig = now; box.innerHTML = now; }
        const overlay = document.getElementById('winnerOverlay');
        if (overlay) overlay.classList.toggle('has-fim', !!gameState.revanche && !IS_SPECTATOR);
    }

    document.addEventListener('submit', e => {
        const form = e.target.closest && e.target.closest('form.fim-again');
        if (!form) return;
        if (form.dataset.sent) { e.preventDefault(); return; }
        form.dataset.sent = '1';
        form.querySelector('span').textContent = 'Abrindo a mesa';
    }, true);

    cfAfterRender.push(paint);
    if (typeof showClosedNotice === 'function') {
        const base = showClosedNotice;
        showClosedNotice = function () { const out = base.apply(this, arguments); try { paint(); } catch (err) { console.error(err); } return out; };
    }
})();
