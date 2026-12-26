/* TREINO: criar cartas. Desenha a carta enquanto a pessoa escreve e manda o desenho pronto (treino/cartas.py). */
(function () {
    'use strict';
    const post = (url, payload) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': UI.csrfToken(), 'X-Requested-With': 'XMLHttpRequest' }, body: JSON.stringify(payload || {}) })
        .then(answer => answer.json().catch(() => ({})).then(made => { if (!answer.ok) throw new Error(made.error || 'Não deu certo. Tente de novo.'); return made; }));

    const gallery = document.getElementById('cards');
    if (gallery) gallery.addEventListener('click', event => {
        const button = event.target.closest('[data-drop]');
        if (!button) return;
        const row = button.closest('li');
        UI.confirm({ title: 'Apagar esta carta?', text: row.querySelector('b').textContent + '. As mesas que já usam a carta continuam com ela.', ok: 'Apagar', danger: true }).then(sure => {
            if (sure) post('/treino/cartas/' + row.dataset.id + '/apagar/').then(() => { row.remove(); if (!gallery.querySelector('li')) location.reload(); }).catch(error => UI.toast(error.message, 'error'));
        });
    });

    const form = document.getElementById('card');
    if (!form) return;
    const data = JSON.parse(document.getElementById('ccData').textContent), esc = UI.escapeHtml;
    const canvas = document.getElementById('ccCanvas'), pen = canvas.getContext('2d'), W = canvas.width, H = canvas.height;
    const ART = { x: 38, y: 112, w: 596, h: 436 }, FONT = 'Figtree, sans-serif';
    const FRAMES = { W: '#f0e7c6', U: '#a5cbe6', B: '#a9a2a0', R: '#eca68c', G: '#a3caa9', many: '#e2c56f', none: '#c9cfd6', land: '#c8b49c' };
    const DOTS = { W: '#f8f0c8', U: '#a9d8f0', B: '#c0b6b0', R: '#f3a789', G: '#9ed0aa' };
    const fields = {}, icons = {};
    form.querySelectorAll('[data-f]').forEach(el => { fields[el.dataset.f] = el; });
    let art = null, credit = data.credit || '', busy = false, changed = false, queued = false;

    /* ---- ler o que foi escrito */
    const types = () => Array.from(form.querySelectorAll('[name="type"]:checked'), el => el.value);
    function costOf(text) {        // igual a cost_of, no servidor
        const out = [], look = /\{(\d{1,2}|[WUBRGCXS]|[WUBRG]\/[WUBRGP]|2\/[WUBRG])\}|(\d{1,2}|[WUBRGCXS])/gy;
        text = text.replace(/\s+/g, '').toUpperCase();
        let at = 0, found;
        while ((look.lastIndex = at) < text.length && (found = look.exec(text))) { out.push(found[1] || found[2]); at = look.lastIndex; }
        return out;
    }
    function read() {
        const made = { types: types(), legendary: document.getElementById('ccLegend').checked };
        Object.keys(fields).forEach(key => { made[key] = fields[key].value; });
        return made;
    }

    /* ---- desenhar */
    function icon(symbol) {        // o simbolo oficial, ou null enquanto nao chega
        const name = symbol.replace('/', '');
        if (!(name in icons)) {
            icons[name] = null;
            const image = new Image();
            image.crossOrigin = 'anonymous';
            image.onload = () => { icons[name] = image; paint(); };
            image.src = 'https://svgs.scryfall.io/card-symbols/' + encodeURIComponent(name) + '.svg';
        }
        return icons[name];
    }
    function dot(symbol, x, y, size) {
        const image = icon(symbol);
        if (image) try { pen.drawImage(image, x, y, size, size); return; } catch (error) { icons[symbol.replace('/', '')] = null; }
        pen.fillStyle = DOTS[symbol[0]] || '#cbc5c1';
        pen.beginPath(); pen.arc(x + size / 2, y + size / 2, size / 2, 0, 7); pen.fill();
        pen.fillStyle = '#111216'; pen.font = '700 ' + size * (symbol.length > 1 ? .5 : .72) + 'px ' + FONT;
        pen.textAlign = 'center'; pen.fillText(symbol, x + size / 2, y + size * .75); pen.textAlign = 'left';
    }
    function box(x, y, w, h, r, fill) { pen.fillStyle = fill; pen.beginPath(); pen.roundRect(x, y, w, h, r); pen.fill(); }
    function fit(text, weight, size, width) {
        do pen.font = weight + ' ' + size + 'px ' + FONT; while (pen.measureText(text).width > width && --size > 13);
    }
    function lines(text, size, width) {        // [[{t|s, x}], ...] mais o espaco entre paragrafos
        const rows = [];
        pen.font = '500 ' + size + 'px ' + FONT;
        const space = pen.measureText(' ').width;
        text.split('\n').filter(part => part.trim()).forEach((part, i) => {
            let row = [], x = 0;
            const flush = () => { rows.push({ row: row, gap: i && !row.later ? 1 : 0 }); row = []; row.later = true; x = 0; };
            part.trim().split(/\s+/).forEach(word => {
                const bits = word.split(/(\{[^{}\s]+\})/).filter(Boolean).map(bit => bit[0] === '{' && bit.length > 2 ? { s: bit.slice(1, -1).toUpperCase(), w: size * 1.04 } : { t: bit, w: pen.measureText(bit).width });
                const wide = bits.reduce((sum, bit) => sum + bit.w, 0);
                if (x && x + wide > width) flush();
                bits.forEach(bit => { bit.x = x; x += bit.w; row.push(bit); });
                x += space;
            });
            flush();
        });
        return rows;
    }
    function draw() {
        const card = read(), cost = costOf(card.cost), kinds = card.types;
        const colors = 'WUBRG'.split('').filter(color => cost.some(symbol => symbol.indexOf(color) !== -1));
        const frame = FRAMES[colors.length > 1 ? 'many' : colors[0] || (kinds.includes('Land') ? 'land' : 'none')];
        pen.textBaseline = 'alphabetic';
        pen.fillStyle = '#0d0e11'; pen.fillRect(0, 0, W, H);
        box(24, 24, W - 48, H - 72, 18, frame);
        box(34, 36, W - 68, 62, 12, 'rgba(255,255,255,.55)');
        cost.forEach((symbol, i) => dot(symbol, W - 48 - (cost.length - i) * 38, 50, 34));
        pen.fillStyle = '#111216';
        const name = card.name.trim() || 'Nome da carta', left = W - 118 - cost.length * 38;
        fit(name, 800, 34, left); pen.fillText(name, 50, 79, left);
        pen.fillStyle = '#23262d'; pen.fillRect(ART.x, ART.y, ART.w, ART.h);
        if (art) {
            const w = art.naturalWidth || art.width, h = art.naturalHeight || art.height, scale = Math.max(ART.w / w, ART.h / h);
            pen.drawImage(art, (w - ART.w / scale) / 2, (h - ART.h / scale) / 2, ART.w / scale, ART.h / scale, ART.x, ART.y, ART.w, ART.h);
        }
        box(34, 560, W - 68, 54, 12, 'rgba(255,255,255,.55)');
        const order = ['Artifact', 'Enchantment', 'Land', 'Planeswalker', 'Creature', 'Instant', 'Sorcery'];
        const kind = (card.legendary ? 'Legendary ' : '') + (order.filter(type => kinds.includes(type)).join(' ') || 'Tipo') + (card.subtypes.trim() ? ' — ' + card.subtypes.trim() : '');
        pen.fillStyle = '#111216'; fit(kind, 700, 27, W - 104); pen.fillText(kind, 50, 596, W - 104);
        box(38, 626, W - 76, 246, 10, 'rgba(255,255,255,.72)');
        const corner = kinds.includes('Creature') ? (card.power.trim() || '?') + '/' + (card.toughness.trim() || '?') : kinds.includes('Planeswalker') ? card.loyalty.trim() || '?' : '';
        const room = corner ? 196 : 222;
        let size = 28, rows, tall;
        do { rows = lines(card.text, size, W - 116); tall = rows.reduce((sum, item) => sum + size * (1.25 + item.gap * .45), 0); } while (tall > room && --size > 12);
        let y = 638 + Math.max(0, (room - tall) / 2) + size;
        rows.forEach(item => {
            y += item.gap * size * .45;
            item.row.forEach(bit => {
                if (bit.s) return dot(bit.s, 58 + bit.x, y - size * .84, size * .96);
                pen.fillStyle = '#111216'; pen.font = '500 ' + size + 'px ' + FONT; pen.fillText(bit.t, 58 + bit.x, y);
            });
            y += size * 1.25;
        });
        if (corner) {
            box(W - 176, 836, 134, 58, 14, '#0d0e11'); box(W - 171, 841, 124, 48, 10, frame);
            pen.fillStyle = '#111216'; pen.textAlign = 'center'; fit(corner, 800, 36, 112); pen.fillText(corner, W - 109, 878); pen.textAlign = 'left';
        }
        pen.fillStyle = '#c9cdd6'; pen.font = '500 17px ' + FONT;
        pen.fillText('Carta criada no New XMagé' + (art && credit ? '. Arte de ' + credit : ''), 40, 914, W - 80);
    }
    function paint() { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; draw(); }); } }

    /* ---- preencher */
    function sync() {
        const now = types();
        form.querySelectorAll('[data-only]').forEach(el => { el.hidden = !now.includes(el.dataset.only); });
        document.getElementById('ccNoArt').hidden = !art;
        paint();
    }
    function fill(card) {
        Object.keys(fields).forEach(key => { fields[key].value = card[key] || ''; });
        form.querySelectorAll('[name="type"]').forEach(el => { el.checked = card.types.includes(el.value); });
        document.getElementById('ccLegend').checked = !!card.legendary;
        sync();
    }
    function setArt(url, from) {
        const image = new Image();
        image.crossOrigin = 'anonymous';
        image.onload = () => { art = image; credit = from || ''; sync(); };
        image.onerror = () => UI.toast('Não consegui abrir essa imagem.', 'error');
        image.src = url;
    }

    /* ---- partir de uma carta */
    const search = document.getElementById('ccBase'), list = document.getElementById('ccFound');
    let timer = 0, turn = 0;
    search.addEventListener('input', () => {
        clearTimeout(timer);
        const mine = ++turn, text = search.value.trim();
        if (text.length < 2) { list.hidden = true; return; }
        timer = setTimeout(() => fetch('/cards/api/autocomplete/?q=' + encodeURIComponent(text), { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(a => a.json()).then(made => {
            if (mine !== turn) return;
            list.hidden = false;
            list.innerHTML = made.results.slice(0, 8).map(card => '<button type="button" data-base="' + card.id + '">' + (card.image_small ? '<img src="' + esc(card.image_small) + '" alt="">' : '') + '<span>' + esc(card.name) + '</span></button>').join('') || '<p>Nenhuma carta com esse nome.</p>';
        }).catch(() => { if (mine === turn) { list.hidden = false; list.innerHTML = '<p>A busca falhou. Tente de novo.</p>'; } }), 220);
    });
    list.addEventListener('click', event => {
        const button = event.target.closest('[data-base]');
        if (!button) return;
        fetch('/treino/cartas/base/?card=' + button.dataset.base, { headers: { 'X-Requested-With': 'XMLHttpRequest' } }).then(a => { if (!a.ok) throw new Error(); return a.json(); }).then(made => {
            list.hidden = true; search.value = ''; changed = true;
            art = null;
            fill(made.card);
            if (made.art) setArt(made.art + (made.art.includes('?') ? '&' : '?') + 'criar', made.credit);
        }).catch(() => UI.toast('Não consegui abrir essa carta.', 'error'));
    });

    /* ---- o resto da pagina */
    form.addEventListener('input', event => {
        if (event.target === search) return;
        changed = true;
        if (event.target.name === 'type' && event.target.checked) {
            const alone = ['Instant', 'Sorcery'];        // esses dois nao dividem a carta com outro tipo
            form.querySelectorAll('[name="type"]').forEach(el => { if (el !== event.target && (alone.includes(event.target.value) || alone.includes(el.value))) el.checked = false; });
        }
        sync();
    });
    document.getElementById('ccFile').addEventListener('change', event => {
        const file = event.target.files[0];
        event.target.value = '';
        if (!file) return;
        changed = true;
        setArt(URL.createObjectURL(file), '');
    });
    document.getElementById('ccNoArt').addEventListener('click', () => { art = null; credit = ''; changed = true; sync(); });
    form.addEventListener('keydown', event => { if (event.key === 'Enter' && event.target.tagName === 'INPUT') event.preventDefault(); });
    form.addEventListener('submit', event => {
        event.preventDefault();
        if (busy) return;
        const test = !event.submitter || event.submitter.value === 'test', payload = read();
        draw();
        payload.face = canvas.toDataURL('image/jpeg', .92);
        if (art) {
            const small = document.createElement('canvas');
            small.width = 626; small.height = 458;
            small.getContext('2d').drawImage(canvas, ART.x, ART.y, ART.w, ART.h, 0, 0, 626, 458);
            payload.art = small.toDataURL('image/jpeg', .92);
            payload.credit = credit;
        }
        busy = true; form.classList.add('is-busy');
        post(data.save, payload).then(made => { changed = false; location.href = test ? '/treino/?carta=' + made.card : '/treino/cartas/'; })
            .catch(error => { busy = false; form.classList.remove('is-busy'); UI.toast(error.message, 'error'); });
    });
    window.addEventListener('beforeunload', event => { if (changed) event.preventDefault(); });

    fill(data.card || { types: ['Creature'] });
    if (data.art) setArt(data.art, data.credit);
    if (document.fonts) Promise.all(['500', '700', '800'].map(weight => document.fonts.load(weight + ' 28px Figtree'))).then(paint, paint);
})();
