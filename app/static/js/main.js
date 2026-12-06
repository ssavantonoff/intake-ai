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
        if (!draft) return {};
        return Object.fromEntries(Object.entries(draft.fields).flatMap(([name, value]) => {
            const edited = draftForm.elements[name].value.trim() || null;
            return edited === value ? [] : [[name, edited]];
        }));
    }

    function updateControls() {
        const dirty = Object.keys(editedFields()).length > 0;
        input.disabled = send.disabled = !csrfToken || completed || pending || dirty;
        reset.disabled = !csrfToken || pending;
        draftFields.disabled = !draft || pending || draft.processing;
        saveDraft.disabled = !dirty || pending || draft?.processing;
        confirmDraft.disabled = !draft || dirty || pending || draft.processing || draft.missing_fields.length > 0;
        if (draft) {
            if (dirty) draftStatus.textContent = 'Сохраните правки перед подтверждением или отправкой сообщения.';
            else if (draft.processing) draftStatus.textContent = 'Чат обрабатывает сообщение. Обновите страницу, чтобы увидеть результат.';
            else if (draft.missing_fields.length) draftStatus.textContent = 'Заполните все поля, кроме срочности.';
            else draftStatus.textContent = 'Проверьте данные и подтвердите заявку.';
        }
    }

    function renderDraft(preview) {
        draft = preview;
        draftForm.hidden = completed;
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
        if (pending) return;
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

    async function loadHistory() {
        renderHistory(await readResponse(await fetch(chat.dataset.history)));
    }

    async function sendJSON(endpoint, method, data) {
        return fetch(endpoint, {
            method,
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
        void perform(async () => {
            const response = await sendJSON(chat.dataset.message, 'POST', { message });
            // A failed extraction may have invalidated a field or changed the draft version.
            if (!response.ok && response.status !== 422) await loadHistory();
            const result = await readResponse(response);
            appendMessage('user', message);
            appendMessage('assistant', result.message);
            input.value = '';
            renderDraft(result.draft);
        }, 'Ожидаем ответ…');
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
