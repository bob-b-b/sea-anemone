// Table Overview (QC):
// - rows are clicked to tick/untick them (the checkbox column is hidden); the clicks are reported to the
//   clientside selection callback in app.py through the 'table-row-click' store (shift = tick a range).
//   That callback publishes the ticked ids on window.__qcSelectedIds, and anemoneQcApply() below highlights
//   the matching rows (the hidden checkboxes do not reliably reflect an externally set selected_row_ids).
// - the native checkbox column and the native filter row are hidden; instead each column's filter box is
//   shown inside the header cell, next to the sort control, and forwards its text to the hidden native
//   filter input. dash's IsolatedInput only submits the filter on Enter/blur, so the value is pushed on
//   every keystroke and "Enter" is sent (debounced) to make the filtering actually apply.

(function () {
    if (window._anemoneTableOverview) return;
    window._anemoneTableOverview = true;

    // a click on a body cell of the table: report the row (data-dash-row counts within the shown page) and
    // whether shift was held, so the selection callback can toggle the row or tick the range since the anchor
    document.addEventListener('click', function (e) {
        const table = document.getElementById('table-overview-data');
        if (!table || !table.contains(e.target)) return;
        if (e.target.tagName === 'INPUT') return;
        const cell = e.target.closest('td[data-dash-row]');
        if (!cell || cell.closest('thead')) return;
        if (cell.classList.contains('dash-select-cell')) return;   // the hidden checkbox column keeps its own behaviour
        if (!window.dash_clientside || !window.dash_clientside.set_props) return;
        window.dash_clientside.set_props('table-row-click', {
            data: { row: +cell.getAttribute('data-dash-row'), shift: e.shiftKey, t: Date.now() }
        });
    }, true);

    // highlight the ticked rows: every body fragment table has one <tr> per visible row, in the same order;
    // a row's id is the text of its site_id cell (the table always has site_id as the first column)
    window.anemoneQcApply = function () {
        const table = document.getElementById('table-overview-data');
        const rowDiv = table && table.querySelector('.dt-table-container__row-1');
        if (!rowDiv) return;
        const sel = new Set((window.__qcSelectedIds || []).map(String));
        const idCells = Array.from(rowDiv.querySelectorAll('td[data-dash-column="site_id"]'));
        Array.from(rowDiv.querySelectorAll(':scope > div.cell')).forEach(function (frag) {
            const trs = frag.querySelectorAll('table.cell-table > tbody > tr');
            trs.forEach(function (tr, i) {
                const idCell = idCells[i];
                tr.classList.toggle('qc-row-selected', !!idCell && sel.has(idCell.textContent.trim()));
            });
        });
    };

    const inputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;

    // push the typed text into the hidden native filter input (updates IsolatedInput's state), then send
    // "Enter" so its submit() runs and the table actually filters; debounced while typing, immediate on blur
    function submitNative(nativeInput) {
        nativeInput.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, keyCode: 13, which: 13 }));
    }
    function forwardFilter(customInput, nativeInput) {
        inputValueSetter.call(nativeInput, customInput.value);
        nativeInput.dispatchEvent(new Event('input', { bubbles: true }));
        clearTimeout(customInput._qcSubmitTimer);
        customInput._qcSubmitTimer = setTimeout(function () { submitNative(nativeInput); }, 350);
    }

    let rafPending = false;
    function enhanceTable(table) {
        // hide the checkbox column and the native filter cells (inline, so a cached stylesheet cannot bring them back)
        table.querySelectorAll('.dash-select-cell, .dash-select-header, th.dash-filter').forEach(function (el) {
            if (el.style.display !== 'none') el.style.display = 'none';
        });
        table.querySelectorAll('tr').forEach(function (tr) {
            if (tr.querySelector(':scope > th.dash-filter') && tr.style.display !== 'none') tr.style.display = 'none';
        });
        // one filter box per header cell, covering the cell except the sort control on the left
        const filterInputs = {};
        table.querySelectorAll('th.dash-filter input[type="text"]').forEach(function (input) {
            const th = input.closest('th');
            if (th) filterInputs[th.cellIndex] = input;
        });
        table.querySelectorAll('th.dash-header').forEach(function (th) {
            if (th.classList.contains('dash-select-header')) return;
            const nativeInput = filterInputs[th.cellIndex];
            if (!nativeInput) return;
            let custom = th.querySelector(':scope > input.qc-filter-input');
            if (!custom) {
                custom = document.createElement('input');
                custom.type = 'text';
                custom.className = 'qc-filter-input';   // no placeholder: the box is invisible until used
                custom.addEventListener('click', function (e) { e.stopPropagation(); });
                custom.addEventListener('mousedown', function (e) { e.stopPropagation(); });
                custom.addEventListener('input', function () {
                    th.classList.add('qc-filtering');
                    forwardFilter(custom, nativeInput);
                });
                custom.addEventListener('keydown', function (e) {
                    if (e.key === 'Enter') {
                        clearTimeout(custom._qcSubmitTimer);
                        submitNative(nativeInput);
                    }
                    e.stopPropagation();
                });
                custom.addEventListener('focus', function () { th.classList.add('qc-filtering'); });
                custom.addEventListener('blur', function () {
                    clearTimeout(custom._qcSubmitTimer);
                    submitNative(nativeInput);
                    if (!custom.value) th.classList.remove('qc-filtering');
                });
                th.appendChild(custom);
            }
            if (document.activeElement !== custom && custom.value !== nativeInput.value) custom.value = nativeInput.value;
            th.classList.toggle('qc-filtering', document.activeElement === custom || !!custom.value);
        });
        window.anemoneQcApply();
    }

    let watched = null;
    function watchTable(table) {
        watched = table;
        const schedule = function () {
            if (rafPending) return;
            rafPending = true;
            requestAnimationFrame(function () {
                rafPending = false;
                enhanceTable(watched);
            });
        };
        const observer = new MutationObserver(schedule);
        observer.observe(table, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] });
        enhanceTable(table);
    }

    // switching tabs rebuilds the panel DOM, so keep an eye on which table node is live and (re)enhance it;
    // a light poll is enough and survives the old node being detached
    function watchLoop() {
        const t = document.getElementById('table-overview-data');
        if (t && t !== watched) watchTable(t);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function () { watchLoop(); setInterval(watchLoop, 400); });
    } else {
        watchLoop();
        setInterval(watchLoop, 400);
    }
})();
