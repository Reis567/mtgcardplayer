/* PASTAS: guardar uma carta em qualquer tela.

   Contrato: <button type="button" data-pasta-card="<id de cards.Card>"></button>. Vazio, o botao ganha o
   icone daqui; com conteudo proprio, so ganha o comportamento. data-pasta-modo: "capa" (no canto da
   carta, o padrao dentro de .card-art), "linha" (so o icone) ou "texto" (botao com palavra).
   Um toque guarda na ultima pasta usada; segurar, a setinha ou a tecla para baixo escolhem outra.
   Botoes criados depois sao ligados sozinhos. Na mesa nao ha observador: quem desenha chama Pastas.scan(). */
(function () {
    'use strict';

    var TOKEN = (document.currentScript && document.currentScript.dataset.token) || '';
    var TABLE = document.documentElement.getAttribute('data-tema') === 'mesa';
    var SELECTOR = '[data-pasta-card]';
    var CHUNK = 400, HOLD_MS = 450;

    var folders = null;             // [{id, name, count, shared}], a usada por ultimo primeiro
    var saved = {};                 // id da carta -> [ids das pastas]
    var asked = {};                 // ids ja pedidos ao servidor
    var scanTimer = 0, loading = null;

    var esc = UI.escapeHtml, icon = UI.icon;

    /* ---------- servidor ---------- */
    function call(path, body) {
        return fetch('/pastas/api/' + path, {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json', 'X-CSRFToken': TOKEN || UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
            body: JSON.stringify(body || {})
        }).catch(function () { throw new Error('Sem conexão. Tente de novo.'); }).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (answer) {
                if (!response.ok) throw new Error(answer.error || 'Não deu certo agora. Recarregue a página e tente de novo.');
                return answer;
            });
        });
    }

    function take(answer, id) {
        if (answer.folders) folders = answer.folders;
        if (id != null) { saved[id] = answer.saved || []; asked[id] = true; }
        else Object.keys(answer.saved || {}).forEach(function (key) { saved[key] = answer.saved[key]; });
        paintAll();
    }

    /* ---------- desenho do botao ---------- */
    function idOf(button) { var id = button.getAttribute('data-pasta-card'); return /^\d+$/.test(id || '') ? id : ''; }
    function isSaved(id) { return !!(saved[id] && saved[id].length); }
    function nameOf(folderId) {
        var hit = (folders || []).filter(function (folder) { return folder.id === folderId; })[0];
        return hit ? hit.name : '';
    }

    function dress(button) {
        var own = button.textContent.trim() || button.firstElementChild;
        if (own && !button._pasta) button._pasta = { own: true };
        if (button._pasta) return;
        var mode = button.dataset.pastaModo || (button.closest('.card-art, .tile-art') ? 'capa' : 'linha');
        button._pasta = { own: false, mode: mode };
        button.type = 'button';
        button.classList.add('pasta-btn', 'is-' + mode);
        button.innerHTML = icon('folder') + (mode === 'texto' ? '<span class="pasta-word">Guardar</span>' : '') +
            '<span class="pasta-seta" aria-hidden="true">' + icon('caret-down') + '</span>';
        if (mode === 'capa' && button.parentElement && getComputedStyle(button.parentElement).position === 'static') {
            button.parentElement.classList.add('pasta-host');
        }
    }

    function paint(button) {
        var id = idOf(button), on = isSaved(id);
        button.classList.toggle('is-guardada', on);
        var where = on ? saved[id].map(nameOf).filter(Boolean).join(', ') : '';
        var last = folders && folders[0] && !folders[0].review ? folders[0].name : '';
        var title = on ? 'Guardada em ' + where + '. Toque para mudar' : 'Guardar' + (last ? ' em ' + last : ' em uma pasta') + '. Segure para escolher a pasta';
        if (button.title !== title) {
            button.title = title;
            button.setAttribute('aria-label', title);
        }
        var word = button.querySelector('.pasta-word');
        if (word) word.textContent = on ? 'Guardada' : 'Guardar';
    }

    function paintAll() { document.querySelectorAll(SELECTOR).forEach(paint); }

    /* ---------- achar os botoes da tela ---------- */
    function scan(root) {
        scanTimer = 0;
        var fresh = [];
        (root && root.querySelectorAll ? root : document).querySelectorAll(SELECTOR).forEach(function (button) {
            var id = idOf(button);
            if (!id) { button.hidden = true; return; }
            dress(button);
            if (button._pasta.id !== id) { button._pasta.id = id; paint(button); }
            if (!asked[id]) { asked[id] = true; fresh.push(Number(id)); }
        });
        while (fresh.length) load(fresh.splice(0, CHUNK));
    }

    function load(ids) {
        loading = call('estado/', { cards: ids }).then(function (answer) { take(answer); }).catch(function () {
            // Sem o estado o botao ainda guarda; a proxima tela pergunta de novo
            ids.forEach(function (id) { delete asked[id]; });
        });
        return loading;
    }

    function soon() { if (!scanTimer) scanTimer = setTimeout(scan, 120); }

    /* ---------- aviso com acoes ---------- */
    var bar = null, barTimer = 0;
    function say(text, actions, kind) {
        if (!bar) {
            bar = document.createElement('div');
            bar.className = 'pasta-aviso';
            bar.setAttribute('role', 'status');
            document.body.appendChild(bar);
        }
        clearTimeout(barTimer);
        bar.className = 'pasta-aviso is-on' + (kind === 'error' ? ' is-error' : '') + (TABLE ? ' na-mesa' : '');
        bar.innerHTML = icon(kind === 'error' ? 'warning-circle' : 'folder') + '<span>' + esc(text) + '</span>' +
            (actions || []).map(function (action, index) { return '<button type="button" data-n="' + index + '">' + esc(action.label) + '</button>'; }).join('');
        bar.onclick = function (event) {
            var hit = event.target.closest('[data-n]');
            if (!hit) return;
            hush();
            actions[+hit.dataset.n].run(hit);
        };
        barTimer = setTimeout(hush, actions && actions.length ? 6500 : 3500);
    }
    function hush() { clearTimeout(barTimer); if (bar) bar.className = 'pasta-aviso' + (TABLE ? ' na-mesa' : ''); }
    function fail(error) { say(error.message, null, 'error'); }

    /* ---------- guardar e tirar ---------- */
    var busy = {};
    function save(id, folder, quiet) {
        if (busy[id]) return Promise.resolve();
        busy[id] = true;
        var before = saved[id] || [];
        if (folder) { saved[id] = before.concat(folder); paintAll(); }
        return call('guardar/', { card: Number(id), folder: folder || null }).then(function (answer) {
            busy[id] = false;
            take(answer, id);
            if (quiet) return;
            say((answer.added ? 'Guardada em ' : 'Já estava em ') + answer.folder.name, [
                { label: 'Trocar pasta', run: function () { choose(id, anchorOf(id), answer.added ? answer.folder.id : ''); } }
            ].concat(answer.added ? [{ label: 'Desfazer', run: function () { drop(id, answer.folder.id); } }] : []));
        }).catch(function (error) {
            busy[id] = false;
            saved[id] = before;
            paintAll();
            fail(error);
        });
    }

    function drop(id, folder, quiet) {
        if (busy[id]) return Promise.resolve();
        busy[id] = true;
        return call('tirar/', { card: Number(id), folder: folder }).then(function (answer) {
            busy[id] = false;
            take(answer, id);
            if (!quiet) say('Tirada de ' + answer.folder.name, [{ label: 'Desfazer', run: function () { save(id, folder); } }]);
        }).catch(function (error) { busy[id] = false; fail(error); });
    }

    /* "Rever depois", na mesa: o servidor acha o deck pela partida. So quem marcou fica sabendo */
    function review(id) {
        var game = (location.pathname.match(/[0-9a-f]{8}-[0-9a-f-]{27}/) || [])[0];
        call('rever/', { card: Number(id), game: game }).then(function (answer) {
            asked[id] = true;
            take(answer, id);
            say(answer.added ? 'Marcada para rever. Fica na página do deck' : 'Já estava marcada para rever',
                [{ label: answer.added ? 'Desfazer' : 'Desmarcar', run: function () { drop(id, answer.folder.id, true).then(function () { if (bar) say('Desmarcada'); }); } }]);
        }).catch(fail);
    }
    /* So as cartas do proprio jogador: a pasta e do deck dele */
    function isMine(id) {
        try {
            return Object.keys(gameState.zones_data).some(function (seat) {
                var zones = gameState.zones_data[seat];
                return ['hand', 'battlefield', 'graveyard', 'exile', 'command'].some(function (zone) {
                    return Array.isArray(zones[zone]) && zones[zone].some(function (card) { return card.card_id === id && (card.owner_seat === undefined ? +seat : card.owner_seat) === mySeat; });
                });
            });
        } catch (problem) { return false; }
    }
    document.addEventListener('click', function (event) {
        var done = event.target.closest && event.target.closest('[data-pasta-visto]');
        if (!done) return;
        var panel = done.closest('.pasta-rever'), row = done.closest('li'), id = done.dataset.pastaVisto;
        done.disabled = true;
        call('tirar/', { card: Number(id), folder: panel.dataset.folder }).then(function (answer) {
            take(answer, id);
            row.hidden = true;
            panel.hidden = !panel.querySelector('li:not([hidden])');
            say('Tirada de Para rever', [{ label: 'Desfazer', run: function () {
                save(id, panel.dataset.folder, true).then(function () { row.hidden = panel.hidden = done.disabled = !isSaved(id); });
            } }]);
        }).catch(function (error) { done.disabled = false; fail(error); });
    });

    /* O mesmo botao pode ter sido redesenhado (a mesa refaz a folha): procura o que esta na tela agora */
    function anchorOf(id) {
        return Array.prototype.filter.call(document.querySelectorAll('[data-pasta-card="' + id + '"]'), function (el) { return el.offsetParent; })[0] || null;
    }

    /* ---------- escolher a pasta ---------- */
    var box = null, boxId = '', boxFrom = null, moveFrom = '';

    function rows(filter) {
        var here = saved[boxId] || [], text = (filter || '').trim().toLowerCase();
        var list = (folders || []).filter(function (folder) { return !text || folder.name.toLowerCase().indexOf(text) !== -1; });
        if (!list.length) return '<p class="pasta-vazio">' + (text ? 'Nenhuma pasta com esse nome.' : 'Você ainda não tem pastas. Crie a primeira abaixo.') + '</p>';
        return list.map(function (folder) {
            var on = here.indexOf(folder.id) !== -1;
            return '<button type="button" class="pasta-linha' + (on ? ' is-on' : '') + '" role="checkbox" aria-checked="' + on + '" data-folder="' + esc(folder.id) + '">' +
                '<span class="pasta-marca">' + (on ? icon('check') : '') + '</span><span class="pasta-nome">' + esc(folder.name) + '</span>' +
                '<span class="pasta-conta">' + folder.count + '</span></button>';
        }).join('');
    }

    function repaintRows() {
        if (!box) return;
        var search = box.querySelector('.pasta-busca'), list = box.querySelector('.pasta-lista'), top = list.scrollTop;
        var focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.folder : '';
        list.innerHTML = rows(search ? search.value : '');
        list.scrollTop = top;
        if (focused) { var again = list.querySelector('[data-folder="' + focused + '"]'); if (again) again.focus({ preventScroll: true }); }
    }

    function place() {
        var panel = box.querySelector('.pasta-painel');
        if (window.innerWidth <= 720 || !boxFrom || !boxFrom.getBoundingClientRect) { box.classList.add('is-sheet'); return; }
        var from = boxFrom.getBoundingClientRect(), width = panel.offsetWidth, height = panel.offsetHeight;
        if (!from.width) { box.classList.add('is-center'); return; }
        var left = Math.min(from.left, window.innerWidth - width - 12);
        var top = from.bottom + 8;
        if (top + height > window.innerHeight - 10) top = from.top - height - 8;
        panel.style.left = Math.max(12, left) + 'px';
        panel.style.top = Math.max(10, Math.min(top, window.innerHeight - height - 10)) + 'px';
    }

    /* from: pasta em que ela acabou de entrar; escolher outra na hora troca, em vez de guardar nas duas */
    function choose(id, anchor, from) {
        shut();
        hush();
        var ready = folders ? Promise.resolve() : (asked[id] = true, load([Number(id)]));
        ready.then(function () {
            if (!folders) { fail(new Error('Não consegui abrir as pastas. Tente de novo.')); return; }
            shut();
            boxId = String(id); boxFrom = anchor; moveFrom = from || '';
            box = document.createElement('div');
            box.className = 'pasta-escolha';
            box.innerHTML = '<div class="pasta-painel" role="dialog" aria-modal="true" aria-label="Escolher a pasta">' +
                '<div class="pasta-topo"><b>' + (moveFrom ? 'Trocar de pasta' : 'Guardar em') + '</b><button type="button" class="pasta-x" data-shut aria-label="Fechar">' + icon('x') + '</button></div>' +
                (folders.length > 8 ? '<input type="search" class="pasta-busca" placeholder="Procurar pasta" aria-label="Procurar pasta" autocomplete="off">' : '') +
                '<div class="pasta-lista">' + rows() + '</div>' +
                '<form class="pasta-nova"><input type="text" maxlength="60" placeholder="Nova pasta" aria-label="Nome da nova pasta" autocomplete="off"><button type="submit" aria-label="Criar e guardar">' + icon('plus') + '<span>Criar</span></button></form>' +
                '<a class="pasta-todas" href="/pastas/"' + (TABLE ? ' target="_blank" rel="noopener"' : '') + '>' + icon('folder') + ' Minhas pastas</a></div>';
            document.body.appendChild(box);
            place();
            var first = box.querySelector('.pasta-linha') || box.querySelector('.pasta-nova input');
            first.focus({ preventScroll: true });
        });
    }

    function shut() {
        if (!box) return;
        box.remove();
        box = null;
        if (boxFrom && boxFrom.focus && document.contains(boxFrom)) boxFrom.focus({ preventScroll: true });
    }

    function pick(folder) {
        var id = boxId;
        if ((saved[id] || []).indexOf(folder) !== -1) { drop(id, folder, true).then(repaintRows); return; }
        var old = moveFrom;
        save(id, folder, true).then(function () {
            if (!isSaved(id) || saved[id].indexOf(folder) === -1) return;
            if (old && old !== folder) {
                moveFrom = '';
                drop(id, old, true).then(function () { shut(); say('Agora está em ' + nameOf(folder)); });
                return;
            }
            repaintRows();
        });
    }

    function create(field) {
        var name = field.value.trim();
        if (!name) { field.focus(); return; }
        call('criar/', { name: name }).then(function (answer) {
            field.value = '';
            pick(answer.id);
        }).catch(fail);
    }

    /* ---------- toques ---------- */
    var hold = 0, held = false, start = null;

    function onButton(event) { return event.target && event.target.closest ? event.target.closest(SELECTOR) : null; }

    ['mousedown', 'touchstart', 'dblclick'].forEach(function (name) {
        document.addEventListener(name, function (event) { if (onButton(event)) event.stopPropagation(); }, { capture: true, passive: true });
    });
    document.addEventListener('pointerdown', function (event) {
        var button = onButton(event);
        held = false;
        if (!button || event.button) return;
        event.stopPropagation();
        start = { x: event.clientX, y: event.clientY };
        clearTimeout(hold);
        hold = setTimeout(function () { held = true; choose(idOf(button), button); }, HOLD_MS);
    }, true);
    document.addEventListener('pointermove', function (event) {
        if (start && Math.abs(event.clientX - start.x) + Math.abs(event.clientY - start.y) > 12) { clearTimeout(hold); start = null; }
    }, { capture: true, passive: true });
    ['pointerup', 'pointercancel'].forEach(function (name) {
        document.addEventListener(name, function () { clearTimeout(hold); start = null; }, true);
    });
    document.addEventListener('contextmenu', function (event) {
        var button = onButton(event);
        if (!button) return;
        event.preventDefault();
        event.stopPropagation();
        clearTimeout(hold);
        if (!held) { held = event.button !== 2; choose(idOf(button), button); }
    }, true);

    document.addEventListener('click', function (event) {
        if (box && box.contains(event.target)) {
            event.stopPropagation();
            // Soltar o dedo depois de segurar vira um clique em cima da folha que acabou de abrir
            if (held) { held = false; event.preventDefault(); return; }
            var row = event.target.closest('[data-folder]');
            if (row) pick(row.dataset.folder);
            else if (event.target === box || event.target.closest('[data-shut]')) shut();
            return;
        }
        var button = onButton(event);
        if (!button) return;
        event.preventDefault();
        event.stopPropagation();
        if (held) { held = false; return; }
        var id = idOf(button);
        if (!id) return;
        if (event.target.closest('.pasta-seta') || isSaved(id)) choose(id, button);
        else save(id);
    }, true);

    document.addEventListener('submit', function (event) {
        if (!box || !box.contains(event.target)) return;
        event.preventDefault();
        event.stopPropagation();
        create(event.target.querySelector('input'));
    }, true);
    document.addEventListener('input', function (event) {
        if (box && event.target.classList.contains('pasta-busca')) box.querySelector('.pasta-lista').innerHTML = rows(event.target.value);
    });

    document.addEventListener('keydown', function (event) {
        held = false;
        if (box) {
            // Os atalhos da mesa nao podem disparar enquanto se escreve o nome da pasta
            event.stopPropagation();
            if (event.key === 'Escape') { event.preventDefault(); shut(); return; }
            var items = Array.prototype.slice.call(box.querySelectorAll('button, input, a')), at = items.indexOf(document.activeElement);
            if (event.key === 'Tab') {
                event.preventDefault();
                items[(at + (event.shiftKey ? items.length - 1 : 1)) % items.length].focus();
            } else if ((event.key === 'ArrowDown' || event.key === 'ArrowUp') && document.activeElement.tagName !== 'INPUT') {
                event.preventDefault();
                var next = items[at + (event.key === 'ArrowDown' ? 1 : -1)];
                if (next) next.focus();
            }
            return;
        }
        var button = event.key === 'ArrowDown' && onButton(event);
        if (button) { event.preventDefault(); event.stopPropagation(); choose(idOf(button), button); }
    }, true);

    /* ---------- inicio ---------- */
    function begin() {
        scan();
        if (!TABLE) new MutationObserver(soon).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-pasta-card'] });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', begin); else begin();
    window.addEventListener('pageshow', function (event) {
        if (event.persisted) { asked = {}; saved = {}; folders = null; scan(); }
    });

    window.Pastas = {
        scan: scan, call: call, say: say, save: save, choose: choose, review: review,
        /* Um toque num menu que nao e o botao: guarda, ou abre as pastas se ja estava guardada */
        tap: function (id) {
            (asked[id] ? Promise.resolve() : (asked[id] = true, load([Number(id)]))).then(function () { if (isSaved(id)) choose(id, null); else save(id); });
        },
        /* Item do menu de contexto da mesa */
        menuItem: function (id) {
            return id ? [{ label: 'Guardar em uma pasta', icon: 'folder', action: "hideContextMenu(); Pastas.tap('" + esc(id) + "');" }].concat(
                isMine(id) ? [{ label: 'Rever depois', icon: 'flag', action: "hideContextMenu(); Pastas.review('" + esc(id) + "');" }] : []) : [];
        },
        /* Botao com a cara da tela em volta (a carta ampliada da mesa) */
        plainButton: function (id) {
            return '<button type="button" data-pasta-card="' + esc(id) + '">' + icon('folder') + '<span class="pasta-word">Guardar</span></button>';
        },
        /* HTML do botao, para telas que desenham em JavaScript */
        button: function (id, mode, extra) {
            return id ? '<button type="button" data-pasta-card="' + esc(id) + '"' + (mode ? ' data-pasta-modo="' + esc(mode) + '"' : '') + (extra ? ' class="' + esc(extra) + '"' : '') + '></button>' : '';
        },
    };
})();
