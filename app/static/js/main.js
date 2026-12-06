function bindAuthForm(form, getPayload) {
    const button = form.querySelector('button[type="submit"]');
    const error = form.querySelector('[data-error]');

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        button.disabled = true;
        error.textContent = '';

        try {
            const headers = { 'X-CSRF-Token': form.dataset.csrfToken };
            const options = { method: 'POST', headers };
            if (getPayload) {
                headers['Content-Type'] = 'application/json';
                options.body = JSON.stringify(getPayload());
            }

            const response = await fetch(form.dataset.endpoint, options);
            if (response.ok || (!getPayload && response.status === 401)) {
                window.location.assign(form.dataset.redirect);
                return;
            }

            const result = await response.json().catch(() => null);
            error.textContent = typeof result?.detail === 'string'
                ? result.detail
                : 'Не удалось выполнить запрос. Попробуйте ещё раз.';
        } catch {
            error.textContent = 'Не удалось связаться с сервером.';
        } finally {
            button.disabled = false;
        }
    });
}

const loginForm = document.querySelector('#login-form');
if (loginForm) {
    bindAuthForm(loginForm, () => ({
        username: loginForm.elements.username.value,
        password: loginForm.elements.password.value,
    }));
}

const logoutForm = document.querySelector('#logout-form');
if (logoutForm) {
    bindAuthForm(logoutForm);
}

function bindIntakeChat(chat) {
    const form = chat.querySelector('[data-chat-form]');
    const input = form.elements.message;
    const send = form.querySelector('button[type="submit"]');
    const reset = form.querySelector('[data-chat-reset]');
    const cancel = form.querySelector('[data-chat-cancel]');
    const manual = form.querySelector('[data-chat-manual]');
    const historyList = chat.querySelector('[data-history-list]');
    const status = chat.querySelector('[data-chat-status]');
    const error = chat.querySelector('[data-chat-error]');
    const draftForm = chat.querySelector('[data-draft-form]');
    const draftFields = draftForm.querySelector('fieldset');
    const draftStatus = draftForm.querySelector('[data-draft-status]');
    const saveDraft = draftForm.querySelector('button[type="submit"]');
    const confirmDraft = draftForm.querySelector('[data-draft-confirm]');
    let draft = null;
    let csrfToken = '';
    let completed = false;
    let pending = false;
    let cancelling = false;
    let activeMessage = null;
    const manualKey = 'intake-chat.manual-conversation';
    let manualConversation = null;
    try {
        manualConversation = sessionStorage.getItem(manualKey);
    } catch {
        // The form still works if browser storage is disabled.
    }

    function openManualDraft() {
        manualConversation = draft.conversation_id;
        try {
            sessionStorage.setItem(manualKey, manualConversation);
        } catch {
            // Keep the manual choice for the current page.
        }
        updateControls();
    }

    function appendMessage(role, text) {
        const entry = document.createElement('li');
        const label = document.createElement('strong');
        const content = document.createElement('p');
        label.textContent = role === 'user' ? 'Вы' : 'Помощник';
        content.textContent = text;
        entry.append(label, content);
        historyList.append(entry);
    }

    function editedFields() {
        if (!draft || draftForm.hidden) return {};
        return Object.fromEntries(Object.entries(draft.fields).flatMap(([name, value]) => {
            const edited = draftForm.elements[name].value.trim() || null;
            return edited === value ? [] : [[name, edited]];
        }));
    }

    function updateControls() {
        const ready = draft && !draft.processing && draft.missing_fields.length === 0;
        const manualMode = draft && manualConversation === draft.conversation_id;
        draftForm.hidden = completed || !(ready || manualMode);
        const dirty = Object.keys(editedFields()).length > 0;
        const busy = pending || cancelling;
        input.disabled = send.disabled = !csrfToken || completed || busy || dirty;
        reset.disabled = !csrfToken || busy;
        cancel.hidden = completed || !(activeMessage || draft?.processing);
        cancel.disabled = cancel.hidden || !csrfToken || cancelling || (pending && !activeMessage);
        manual.hidden = !draft || completed || !draftForm.hidden || !cancel.hidden;
        manual.disabled = manual.hidden || !csrfToken || busy;
        draftFields.disabled = draftForm.hidden || busy || draft.processing;
        saveDraft.disabled = draftForm.hidden || !dirty || busy || draft?.processing;
        confirmDraft.disabled = draftForm.hidden || !ready || dirty || busy;
        if (draft) {
            if (dirty) draftStatus.textContent = 'Сохраните правки перед подтверждением или отправкой сообщения.';
            else if (draft.processing) draftStatus.textContent = 'Можно отменить обработку и заполнить заявку вручную.';
            else if (draft.missing_fields.length) draftStatus.textContent = 'Заполните все поля, кроме срочности.';
            else draftStatus.textContent = 'Проверьте данные и подтвердите заявку.';
        }
    }

    function renderDraft(preview) {
        draft = preview;
        if (!draft) return;
        for (const [name, value] of Object.entries(draft.fields)) {
            draftForm.elements[name].value = value ?? '';
        }
    }

    function renderHistory(data) {
        historyList.replaceChildren();
        for (const message of data.messages) {
            appendMessage(message.role, message.content);
        }
        csrfToken = data.csrf_token;
        completed = data.state === 'completed';
        renderDraft(data.draft);
    }

    async function readResponse(response) {
        const data = await response.json().catch(() => null);
        if (!response.ok || !data) {
            throw new Error(typeof data?.detail === 'string'
                ? data.detail
                : response.status === 422 ? 'Проверьте значения и длину полей.'
                    : 'Не удалось получить ответ от сервера.');
        }
        return data;
    }

    async function perform(task, label) {
        if (pending || cancelling) return;
        pending = true;
        error.textContent = '';
        status.textContent = label;
        updateControls();
        try {
            await task();
        } catch (problem) {
            error.textContent = problem instanceof TypeError
                ? 'Не удалось связаться с сервером.'
                : problem.message;
        } finally {
            status.textContent = completed ? 'Диалог завершён.' : '';
            pending = false;
            updateControls();
        }
    }

    async function loadHistory(signal) {
        const data = await readResponse(await fetch(chat.dataset.history, { signal }));
        if (!signal?.aborted) renderHistory(data);
    }

    async function sendJSON(endpoint, method, data, signal) {
        return fetch(endpoint, {
            method,
            signal,
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
            body: JSON.stringify(data),
        });
    }

    async function readMutation(response) {
        if (response.status === 409 || response.status === 403) await loadHistory();
        return readResponse(response);
    }

    form.addEventListener('submit', (event) => {
        event.preventDefault();
        const message = input.value.trim();
        if (!message || !csrfToken || completed || send.disabled) return;
        const controller = new AbortController();
        const signal = controller.signal;
        // The server advances the current revision when it starts processing a message.
        activeMessage = { controller, revision: draft.revision + 1 };
        void perform(async () => {
            try {
                const response = await sendJSON(chat.dataset.message, 'POST', { message }, signal);
                // Failed extraction can invalidate a field and change the draft version.
                if (!response.ok && response.status !== 422) await loadHistory(signal);
                const result = await readResponse(response);
                if (signal.aborted) return;
                if (draft && result.draft.revision > draft.revision) {
                    appendMessage('user', message);
                    appendMessage('assistant', result.message);
                    renderDraft(result.draft);
                }
                input.value = '';
            } catch (problem) {
                if (!signal.aborted) throw problem;
            } finally {
                activeMessage = null;
            }
        }, 'Ожидаем ответ…');
    });

    cancel.addEventListener('click', async () => {
        if (cancel.disabled) return;
        const request = activeMessage;
        const revision = draft?.processing ? draft.revision : request?.revision;
        if (revision === undefined) return;
        cancelling = true;
        error.textContent = '';
        updateControls();
        try {
            const response = await sendJSON(chat.dataset.cancel, 'POST', { revision });
            const preview = await readMutation(response);
            request?.controller.abort();
            renderDraft(preview);
            openManualDraft();
        } catch (problem) {
            error.textContent = problem instanceof TypeError
                ? 'Не удалось связаться с сервером.'
                : problem.message;
        } finally {
            cancelling = false;
            updateControls();
        }
    });

    manual.addEventListener('click', () => {
        if (manual.disabled) return;
        openManualDraft();
        draftForm.elements[draft.missing_fields[0] ?? 'customer_name'].focus();
    });

    draftForm.addEventListener('input', updateControls);
    draftForm.addEventListener('change', updateControls);
    draftForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (saveDraft.disabled) return;
        const changes = { revision: draft.revision, fields: editedFields() };
        void perform(async () => {
            const response = await sendJSON(chat.dataset.draft, 'PATCH', changes);
            renderDraft(await readMutation(response));
        }, 'Сохраняем правки…');
    });

    confirmDraft.addEventListener('click', () => {
        if (confirmDraft.disabled) return;
        const revision = draft.revision;
        void perform(async () => {
            const response = await sendJSON(chat.dataset.confirm, 'POST', { revision });
            const result = await readMutation(response);
            appendMessage('assistant', result.message);
            completed = result.state === 'completed';
            renderDraft(result.draft);
        }, 'Подтверждаем заявку…');
    });

    reset.addEventListener('click', () => {
        if (!csrfToken) return;
        void perform(async () => {
            const response = await fetch(chat.dataset.reset, {
                method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
            });
            if (response.status === 409 || response.status === 403) await loadHistory();
            renderHistory(await readResponse(response));
            input.value = '';
        }, 'Начинаем новый диалог…');
    });

    void perform(loadHistory, 'Загружаем переписку…');
}

const intakeChat = document.querySelector('#intake-chat');
if (intakeChat) {
    bindIntakeChat(intakeChat);
}
