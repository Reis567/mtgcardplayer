/* TREINO: na mesa de treino, recomecar, voltar ao comeco de um turno e guardar a mesa como esta. */
const TREINO = (function () {
    'use strict';
    const url = '/treino/mesa/' + document.currentScript.dataset.game + '/';
    let box = null, busy = false;

    function ask(payload) {
        const how = payload ? { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken() }, body: JSON.stringify(payload) } : {};
        return fetch(url, how).then(a => a.json().catch(() => ({})).then(made => { if (!a.ok) throw new Error(made.error || 'Não deu certo. Tente de novo.'); return made; }));
    }
    function close() { if (box) box.remove(); box = null; }
    function say(text) { const el = box && box.querySelector('[data-say]'); if (el) el.textContent = text; else showToast(text); }
    function send(payload) {
        if (busy) return;
        busy = true;
        if (box) box.classList.add('is-busy');
        ask(payload).then(made => {
            if (made.url) { location.href = made.url; return; }
            busy = false;
            close();
            showToast('Situação guardada. Ela fica na página Mesa de treino.');
        }).catch(error => { busy = false; if (box) box.classList.remove('is-busy'); say(error.message); });
    }
    function open() {
        if (box) return close();
        box = document.createElement('div');
        box.className = 'tm';
        box.innerHTML = '<div class="tm-box" role="dialog" aria-modal="true" aria-label="Treino"><header><h3>Treino</h3><button type="button" data-tm="close" aria-label="Fechar">' + UI.icon('x') + '</button></header>' +
            '<button type="button" class="tm-act" data-tm="again">' + UI.icon('arrow-clockwise') + '<span><b>Recomeçar</b><small>A mesma montagem, com o deck embaralhado de novo</small></span></button>' +
            '<a class="tm-act" href="/treino/?mesa=' + url.split('/')[3] + '">' + UI.icon('pencil-simple') + '<span><b>Mudar a montagem</b><small>Outro adversário, outras cartas, outra vida</small></span></a>' +
            '<h4>Voltar ao começo do turno</h4><div class="tm-turns" data-turns><span>Carregando...</span></div>' +
            '<h4>Guardar a mesa como está agora</h4><form class="tm-keep"><input maxlength="60" placeholder="Nome da situação" aria-label="Nome da situação" required><button>Guardar</button></form><p data-say role="status"></p></div>';
        box.addEventListener('click', event => {
            const el = event.target.closest('button');
            if (event.target === box || (el && el.dataset.tm === 'close')) return close();
            if (!el) return;
            if (el.dataset.tm === 'again') send({ do: 'again' });
            else if (el.dataset.turn) send({ do: 'back', turn: Number(el.dataset.turn) });
        });
        box.addEventListener('submit', event => { event.preventDefault(); const name = box.querySelector('input').value.trim(); if (name) send({ do: 'keep', name: name }); });
        box.addEventListener('keydown', event => { event.stopPropagation(); if (event.key === 'Escape') close(); });
        document.body.appendChild(box);
        box.querySelector('[data-tm="close"]').focus();
        const mine = box;
        ask().then(made => {
            if (box !== mine) return;
            mine.querySelector('[data-turns]').innerHTML = made.turns.slice().reverse().map((turn, i) => '<button type="button" data-turn="' + turn + '">' + (i === 0 && gameState && gameState.turn_number === turn ? 'Este turno (' + turn + ')' : turn) + '</button>').join('') || '<span>Os seus turnos aparecem aqui conforme você joga.</span>';
        }).catch(error => { if (box === mine) mine.querySelector('[data-turns]').innerHTML = '<span>' + UI.escapeHtml(error.message) + '</span>'; });
    }
    return { open: open, close: close };
})();
