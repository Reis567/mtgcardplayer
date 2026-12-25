/* DRAFT-TELA: meus decks de draft: copiar a lista, amistoso contra um bot */
(function () {
    'use strict';
    document.querySelectorAll('[data-pips]').forEach(el => { el.innerHTML = UI.pips(el.dataset.pips); });
    const list = document.getElementById('draft-decks');
    let busy = false;
    function post(data, button) {
        if (busy) return;
        busy = true;
        const before = button.innerHTML;
        button.disabled = true;
        button.innerHTML = UI.icon('circle-notch', 'icon-spin') + ' Um instante';
        fetch((list && list.dataset.play) || '/draft/decks/jogar/', {
            method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' }, body: JSON.stringify(data),
        }).then(r => r.json()).then(answer => {
            if (answer.url) { location.href = answer.url; return; }
            throw new Error(answer.error || 'Não deu certo. Tente de novo.');
        }).catch(error => {
            busy = false;
            button.disabled = false;
            button.innerHTML = before;
            UI.toast(error instanceof TypeError ? 'Sem conexão agora. Tente de novo em instantes.' : error.message, 'error', 4500);
        });
    }
    document.addEventListener('click', event => {
        const play = event.target.closest('[data-play-deck]'), copy = event.target.closest('[data-copy-deck]'), close = event.target.closest('[data-close-friendly]');
        if (play) post({ deck: play.dataset.playDeck }, play);
        else if (close) UI.confirm({ title: 'Encerrar o amistoso', text: 'A partida acaba sem vencedor. Ela não conta para nada.', ok: 'Encerrar', cancel: 'Voltar' }).then(yes => { if (yes) post({ close: true }, close); });
        else if (copy) {
            const box = document.querySelector('[data-deck-text="' + copy.dataset.copyDeck + '"]'), ok = () => UI.toast('Lista copiada.', 'ok');
            const old = () => { box.hidden = false; box.select(); try { document.execCommand('copy'); ok(); } catch (e) { UI.toast('Selecione a lista e copie.', 'info'); return; } box.hidden = true; };
            if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(box.value).then(ok, old); else old();
        }
    });
    window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
})();
