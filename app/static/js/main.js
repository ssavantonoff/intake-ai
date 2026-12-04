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

    function updateControls() {
        input.disabled = send.disabled = !csrfToken || completed || pending;
        reset.disabled = !csrfToken || pending;
    }

    function renderHistory(data) {
        historyList.replaceChildren();
        for (const message of data.messages) {
            appendMessage(message.role, message.content);
        }
        csrfToken = data.csrf_token;
        completed = data.state === 'completed';
    }

    async function readResponse(response) {
        const data = await response.json().catch(() => null);
        if (!response.ok || !data) {
            throw new Error(typeof data?.detail === 'string'
                ? data.detail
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

    form.addEventListener('submit', (event) => {
        event.preventDefault();
        const message = input.value.trim();
        if (!message || !csrfToken || completed) return;
        void perform(async () => {
            const response = await fetch(chat.dataset.message, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
                body: JSON.stringify({ message }),
            });
            if (response.status === 409 || response.status === 403) await loadHistory();
            const result = await readResponse(response);
            appendMessage('user', message);
            appendMessage('assistant', result.message);
            input.value = '';
            completed = result.state === 'completed';
        }, 'Ожидаем ответ…');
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
