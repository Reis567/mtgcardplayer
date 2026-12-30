/* LABORATORIO: comparar decks inteiros. As caixas da lista sao a verdade; o topo mostra os escolhidos. */
(function () {
    'use strict';
    var source = document.getElementById('cpData');
    if (!source) return;
    var data = JSON.parse(source.textContent), $ = function (id) { return document.getElementById(id); };
    var form = $('cpForm'), strip = $('cpPicked'), boxes = Array.prototype.slice.call(form.querySelectorAll('input[name="com"]')), free = !form.querySelector('[name="how"]:checked');
    var main = strip.dataset.id;

    function chosen() { return boxes.filter(function (box) { return box.checked; }); }
    function value(name) { var on = form.querySelector('[name="' + name + '"]:checked'); return on ? on.value : ''; }
    function set(name, wanted) { var input = form.querySelector('[name="' + name + '"][value="' + wanted + '"]'); if (input) input.checked = true; }
    function spell(minutes) { return minutes < 1 ? 'menos de 1 minuto' : minutes < 90 ? 'cerca de ' + Math.round(minutes) + ' min' : 'cerca de ' + String(Math.round(minutes / 30) / 2).replace('.', ',') + ' h'; }

    function slot(name, art, box) {
        var item = document.createElement(box ? 'button' : 'div');
        item.className = 'lb-slot';
        if (box) { item.type = 'button'; item.title = 'Tirar da comparação'; item.addEventListener('click', function () { box.checked = false; show(); }); }
        if (art) { var image = document.createElement('img'); image.src = art; image.alt = ''; item.appendChild(image); }
        var text = document.createElement('span'), strong = document.createElement('b'), small = document.createElement('small');
        strong.textContent = name;
        small.textContent = box ? 'Tirar' : 'Principal';
        text.appendChild(strong); text.appendChild(small); item.appendChild(text);
        return item;
    }

    function show() {
        var list = chosen(), many = list.length + 1, full = many >= data.most, same = list.every(function (box) { return data.boss[box.value] === data.boss[main]; });
        strip.textContent = '';
        strip.appendChild(slot(strip.dataset.name, strip.dataset.art));
        list.forEach(function (box) {
            var card = box.closest('.lb-deck'), image = card.querySelector('img');
            strip.appendChild(slot(card.querySelector('b').textContent, image ? image.src : '', box));
        });
        if (!full) { var more = document.createElement('a'); more.className = 'lb-slot is-empty'; more.href = '#cpAll'; more.textContent = list.length ? 'Pôr mais um' : 'Escolha com quem comparar'; strip.appendChild(more); }
        boxes.forEach(function (box) { box.disabled = full && !box.checked; });
        var equal = form.querySelector('[name="how"][value="iguais"]');
        equal.disabled = !same;
        equal.closest('label').hidden = !same;
        if (free || (!same && equal.checked)) set('how', same ? 'iguais' : 'mesa');
        var how = value('how'), size = +value('size'), against = value('against');
        $('cpAgainst').hidden = how !== 'iguais';
        Array.prototype.forEach.call(form.querySelectorAll('[data-pick]'), function (button) {
            var pick = data.picks[button.dataset.pick] || [];
            button.setAttribute('aria-pressed', String(pick.length === many && list.every(function (box) { return pick.indexOf(box.value) >= 0; })));
        });
        var rivals = against === 'loja' ? data.rivals.loja : Math.max(data.rivals.grupo, 1), seats = how === 'mesa' ? many : how === 'duplas' ? 2 : Math.min(rivals + 1, 4);
        var mode = ['', '', 'duel', 'trio', 'table'][seats] || 'duel', pairs = many * (many - 1) / 2;
        var total = how === 'mesa' ? data.mesa[size] : how === 'iguais' ? data.iguais[size] * many : many === 2 ? data.um[size] : data.duplas[size] * pairs;
        var pace = data.pace[mode + '-' + value('level')] || data.fallback[mode], minutes = total * pace / 60;
        $('cpGo').disabled = many < 2;
        $('cpGo').lastElementChild.textContent = many < 2 ? 'Comparar' : many === 2 ? 'Comparar os dois' : 'Comparar os ' + many;
        $('cpTime').textContent = many < 2 ? 'Escolha pelo menos mais um deck.' : (form.querySelector('[name="every"]').checked ? '' : 'Até ') + (how === 'iguais' ? data.iguais[size] + ' mesas iguais para cada um' : total + ' partidas') + ', ' + spell(minutes) + '. ' + (size ? '' : 'Só diferença grande aparece com tão poucas. ') + (data.people ? 'Tem mais gente na fila, então pode demorar mais.' : 'Pode fechar a página: o resultado fica guardado.');
    }

    form.addEventListener('change', function (event) {
        if (event.target.id === 'cpDeck') { location.href = event.target.dataset.url + '?deck=' + event.target.value; return; }
        if (event.target.name === 'how') free = false;
        show();
    });
    Array.prototype.forEach.call(form.querySelectorAll('[data-pick]'), function (button) {
        button.addEventListener('click', function () {
            var pick = data.picks[button.dataset.pick] || [];
            boxes.forEach(function (box) { box.checked = pick.indexOf(box.value) >= 0; });
            free = true;
            show();
        });
    });
    form.addEventListener('submit', function (event) {
        event.preventDefault();
        $('cpGo').disabled = true;
        $('cpProblem').hidden = true;
        fetch(form.action, { method: 'POST', credentials: 'same-origin', headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRFToken': UI.csrfToken() }, body: new FormData(form) })
            .then(function (response) { return response.json(); })
            .then(function (answer) {
                if (answer.url) { location.href = answer.url; return; }
                throw new Error(answer.error || 'Não deu certo. Tente de novo.');
            }).catch(function (error) {
                $('cpProblem').lastElementChild.textContent = error instanceof SyntaxError || error instanceof TypeError ? 'Sem resposta do servidor. Confira a conexão.' : error.message;
                $('cpProblem').hidden = false;
                $('cpGo').disabled = false;
                $('cpProblem').scrollIntoView({ block: 'center' });
            });
    });
    show();
})();
