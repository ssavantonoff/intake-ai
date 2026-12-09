function bindDashboard(workspace) {
    const find = (selector) => workspace.querySelector(selector);
    const filters = find('[data-ticket-filters]');
    const summary = find('[data-summary]');
    const summaryFeedback = find('[data-summary-feedback]');
    const results = find('[data-results]');
    const listFeedback = find('[data-list-feedback]');
    const listState = find('[data-list-state]');
    const table = find('[data-table]');
    const rows = find('[data-ticket-rows]');
    const template = find('[data-ticket-row]');
    const pagination = find('[data-pagination]');
    const previous = find('[data-page-prev]');
    const next = find('[data-page-next]');
    const detail = find('[data-ticket-detail]');
    const detailTitle = find('[data-detail-title]');
    const detailClose = find('[data-detail-close]');
    const detailContent = find('[data-detail-content]');
    const detailFeedback = find('[data-detail-feedback]');
    const detailLoading = find('[data-detail-loading]');
    const statusForm = find('[data-status-form]');
    const statusSelect = statusForm.elements.status;
    const statusButton = statusForm.querySelector('button');
    const statusError = find('[data-status-error]');
    const statusResult = find('[data-status-result]');
    const csrfToken = document.querySelector('#logout-form').dataset.csrfToken;
    const endpoints = workspace.dataset;
    const labels = JSON.parse(endpoints.labels);
    const transitions = JSON.parse(endpoints.transitions);
    const compact = window.matchMedia('(max-width: 1050px)');
    const dateFormat = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short' });
    const timeFormat = new Intl.DateTimeFormat('ru-RU', { timeStyle: 'short' });
    const numberFormat = new Intl.NumberFormat('ru-RU');
    const pageSize = 10;
    let offset = 0;
    let filterTimer;
    let listRequest;
    let summaryRequest;
    let detailRequest;
    let selectedId = null;
    let selectedTicket = null;
    let savingStatus = false;

    async function readJSON(url, options = {}) {
        const response = await fetch(url, options);
        if (response.status === 401) {
            window.location.replace(endpoints.loginUrl);
            return null;
        }
        const data = await response.json().catch(() => null);
        if (!response.ok || !data) {
            const error = new Error(typeof data?.detail === 'string' ? data.detail : 'Не удалось получить ответ от сервера.');
            error.status = response.status;
            throw error;
        }
        return data;
    }

    function showError(element, error, fallback) {
        element.textContent = error instanceof TypeError ? fallback : error.message;
    }

    async function refreshSummary() {
        summaryRequest?.abort();
        const signal = (summaryRequest = new AbortController()).signal;
        summary.setAttribute('aria-busy', 'true');
        summaryFeedback.hidden = true;
        try {
            const counts = await readJSON(endpoints.summaryUrl, { signal });
            if (!counts || signal.aborted) return;
            for (const counter of summary.querySelectorAll('[data-count]')) {
                counter.textContent = numberFormat.format(counts[counter.dataset.count]);
            }
        } catch (error) {
            if (signal.aborted) return;
            for (const counter of summary.querySelectorAll('[data-count]')) counter.textContent = '—';
            summaryFeedback.hidden = false;
            showError(find('[data-summary-error]'), error, 'Не удалось загрузить сводку.');
        } finally {
            if (!signal.aborted) summary.setAttribute('aria-busy', 'false');
        }
    }

    function setValue(element, field, value) {
        element.textContent = labels[field]?.[value] ?? value;
        if (field === 'status' || field === 'priority') element.dataset[field] = value;
    }

    function setDate(element, value) {
        const date = new Date(value);
        element.dateTime = value;
        const day = dateFormat.format(date);
        const time = timeFormat.format(date);
        if (element.querySelector('[data-date]')) {
            element.querySelector('[data-date]').textContent = day;
            element.querySelector('[data-time]').textContent = time;
        } else {
            element.textContent = `${day}, ${time}`;
        }
    }

    function markSelection() {
        for (const row of rows.querySelectorAll('[data-ticket-id]')) {
            const selected = row.dataset.ticketId === selectedId;
            row.dataset.selected = String(selected);
            row.querySelector('.ticket-open').setAttribute('aria-current', String(selected));
        }
    }

    function renderList(page) {
        const focusedId = document.activeElement?.closest('[data-ticket-id]')?.dataset.ticketId;
        const body = document.createDocumentFragment();
        for (const ticket of page.items) {
            const row = template.content.firstElementChild.cloneNode(true);
            row.dataset.ticketId = String(ticket.id);
            for (const element of row.querySelectorAll('[data-cell]')) {
                const field = element.dataset.cell;
                if (field === 'created_at') setDate(element, ticket.created_at);
                else setValue(element, field, ticket[field]);
            }
            const button = row.querySelector('.ticket-open');
            button.textContent = `№${ticket.id}`;
            button.setAttribute('aria-label', `Открыть заявку №${ticket.id}`);
            body.append(row);
        }
        rows.replaceChildren(body);
        markSelection();
        if (focusedId) focusRow(focusedId);
        table.hidden = page.items.length === 0;
        if (page.total === 0) {
            listState.textContent = ['search', 'status', 'category', 'priority'].some(name => filters.elements[name].value.trim())
                ? 'По заданным условиям ничего не найдено.' : 'Заявок пока нет.';
        } else {
            const shown = `${numberFormat.format(page.offset + 1)}–${numberFormat.format(page.offset + page.items.length)}`;
            listState.textContent = `${shown} из ${numberFormat.format(page.total)}`;
        }
        const pages = Math.ceil(page.total / page.limit);
        pagination.hidden = pages < 2;
        find('[data-page-number]').textContent = `Страница ${Math.floor(page.offset / page.limit) + 1} из ${pages}`;
        previous.disabled = page.offset === 0;
        next.disabled = page.offset + page.limit >= page.total;
    }

    async function refreshList(start = offset) {
        clearTimeout(filterTimer);
        listRequest?.abort();
        const signal = (listRequest = new AbortController()).signal;
        offset = start;
        previous.disabled = next.disabled = true;
        listFeedback.hidden = true;
        listState.textContent = 'Загружаем заявки…';
        results.setAttribute('aria-busy', 'true');
        const query = new URLSearchParams({ limit: pageSize, offset: start, search_in_description: 'false' });
        for (const name of ['search', 'status', 'category', 'priority']) {
            const value = filters.elements[name].value.trim();
            if (value) query.set(name, value);
        }
        try {
            const page = await readJSON(`${endpoints.ticketsUrl}?${query}`, { signal });
            if (!page || signal.aborted) return;
            const lastOffset = Math.max(0, Math.ceil(page.total / pageSize) - 1) * pageSize;
            if (start > lastOffset) {
                await refreshList(lastOffset);
                return;
            }
            renderList(page);
        } catch (error) {
            if (signal.aborted) return;
            table.hidden = pagination.hidden = true;
            listState.textContent = '';
            listFeedback.hidden = false;
            showError(find('[data-list-error]'), error, 'Не удалось загрузить заявки.');
        } finally {
            if (!signal.aborted) results.setAttribute('aria-busy', 'false');
        }
    }

    function ticketURL(pattern, id) {
        return pattern.replace('/ticket-id', `/${encodeURIComponent(id)}`);
    }

    function focusRow(id) {
        const row = [...rows.querySelectorAll('[data-ticket-id]')].find(item => item.dataset.ticketId === id);
        const target = table.hidden ? null : row?.querySelector('.ticket-open');
        (target ?? find('#staff-tickets-title')).focus({ preventScroll: true });
    }

    function updateStatusControls() {
        const canChange = Boolean(selectedTicket && transitions[selectedTicket.status].length);
        statusForm.hidden = !canChange;
        statusSelect.disabled = !canChange || savingStatus;
        statusButton.disabled = !canChange || savingStatus || statusSelect.value === selectedTicket.status;
    }

    function renderDetail(ticket) {
        selectedTicket = ticket;
        for (const element of detailContent.querySelectorAll('[data-value]')) {
            const field = element.dataset.value;
            if (element instanceof HTMLTimeElement) setDate(element, ticket[field]);
            else setValue(element, field, ticket[field]);
        }
        statusSelect.replaceChildren(...[ticket.status, ...transitions[ticket.status]]
            .map(value => new Option(labels.status[value], value)));
        updateStatusControls();
        detailContent.hidden = false;
    }

    async function loadDetail(id) {
        detailRequest?.abort();
        const signal = (detailRequest = new AbortController()).signal;
        detailContent.hidden = detailFeedback.hidden = true;
        detailLoading.textContent = 'Загружаем заявку…';
        try {
            const ticket = await readJSON(ticketURL(endpoints.detailUrl, id), { signal });
            if (ticket && !signal.aborted) renderDetail(ticket);
        } catch (error) {
            if (signal.aborted) return;
            detailFeedback.hidden = false;
            showError(find('[data-detail-error]'), error, 'Не удалось загрузить заявку.');
        } finally {
            if (!signal.aborted) detailLoading.textContent = '';
        }
    }

    function openDetail(id) {
        selectedId = id;
        selectedTicket = null;
        detailTitle.textContent = `Заявка №${id}`;
        statusError.textContent = statusResult.textContent = '';
        markSelection();
        void loadDetail(id);
        if (!detail.open) {
            if (compact.matches) detail.showModal();
            else detail.show();
        }
        detailClose.focus({ preventScroll: true });
    }

    filters.addEventListener('submit', event => {
        event.preventDefault();
        void refreshList(0);
    });
    filters.elements.search.addEventListener('input', () => {
        clearTimeout(filterTimer);
        listRequest?.abort();
        previous.disabled = next.disabled = true;
        filterTimer = setTimeout(() => void refreshList(0), 250);
    });
    filters.addEventListener('change', event => {
        if (event.target instanceof HTMLSelectElement) void refreshList(0);
    });
    filters.addEventListener('reset', () => {
        clearTimeout(filterTimer);
        filterTimer = setTimeout(() => void refreshList(0), 0);
    });
    previous.addEventListener('click', () => void refreshList(Math.max(0, offset - pageSize)));
    next.addEventListener('click', () => void refreshList(offset + pageSize));
    find('[data-list-retry]').addEventListener('click', () => void refreshList());
    find('[data-summary-retry]').addEventListener('click', () => void refreshSummary());
    find('[data-detail-retry]').addEventListener('click', () => void loadDetail(selectedId));

    rows.addEventListener('click', event => {
        const row = event.target.closest('[data-ticket-id]');
        if (row && window.getSelection()?.isCollapsed !== false) openDetail(row.dataset.ticketId);
    });
    detailClose.addEventListener('click', () => detail.close());
    detail.addEventListener('close', () => {
        if (detail.open) return;
        const closedId = selectedId;
        selectedId = selectedTicket = null;
        detailRequest?.abort();
        markSelection();
        focusRow(closedId);
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !event.defaultPrevented && detail.open && !compact.matches) detail.close();
    });
    compact.addEventListener('change', () => {
        if (!detail.open) return;
        detail.close();
        if (compact.matches) detail.showModal();
        else detail.show();
    });
    window.addEventListener('pageshow', event => {
        if (event.persisted) window.location.reload();
    });

    statusSelect.addEventListener('change', updateStatusControls);
    statusForm.addEventListener('submit', async event => {
        event.preventDefault();
        if (statusButton.disabled || savingStatus) return;
        const id = selectedId;
        const requestedStatus = statusSelect.value;
        const hadFormFocus = statusForm.contains(document.activeElement);
        savingStatus = true;
        statusError.textContent = '';
        statusResult.textContent = 'Сохраняем статус…';
        updateStatusControls();
        try {
            const updated = await readJSON(ticketURL(endpoints.statusUrl, id), {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
                body: JSON.stringify({ status: requestedStatus }),
            });
            if (!updated) return;
            if (detail.open && selectedId === id) {
                renderDetail(updated);
                statusResult.textContent = 'Статус обновлён.';
                if (hadFormFocus && (document.activeElement === document.body || statusForm.contains(document.activeElement))) {
                    statusResult.focus();
                }
            }
            await Promise.all([refreshList(), refreshSummary()]);
        } catch (error) {
            if (detail.open && selectedId === id) {
                if (error.status === 409 || error.status === 404) {
                    await Promise.all([loadDetail(id), refreshList(), refreshSummary()]);
                }
                if (detail.open && selectedId === id) {
                    statusResult.textContent = '';
                    showError(statusError, error, 'Не удалось сохранить статус. Проверьте соединение и попробуйте снова.');
                    if (hadFormFocus && document.activeElement === document.body) {
                        const target = !detailContent.hidden ? statusError
                            : detailFeedback.hidden ? detailClose : find('[data-detail-retry]');
                        target.focus();
                    }
                }
            }
        } finally {
            savingStatus = false;
            updateStatusControls();
        }
    });

    void refreshSummary();
    void refreshList();
}

const dashboard = document.querySelector('#staff-workspace');
if (dashboard) bindDashboard(dashboard);
