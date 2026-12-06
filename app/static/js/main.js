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
    const reset = document.querySelector('.site-header [data-chat-reset]');
    const cancel = form.querySelector('[data-chat-cancel]');
    const manual = form.querySelector('[data-chat-manual]');
    const scroll = chat.querySelector('[data-chat-scroll]');
    const welcome = chat.querySelector('[data-chat-welcome]');
    const composer = chat.querySelector('[data-chat-composer]');
    const success = chat.querySelector('[data-chat-success]');
    const successTitle = chat.querySelector('[data-success-title]');
    const successReset = chat.querySelector('[data-success-reset]');
    const successError = chat.querySelector('[data-success-error]');
    const historyList = chat.querySelector('[data-history-list]');
    const status = chat.querySelector('[data-chat-status]');
    const error = chat.querySelector('[data-chat-error]');
    const draftForm = chat.querySelector('[data-draft-form]');
    const draftFields = draftForm.querySelector('fieldset');
    const draftTitle = draftForm.querySelector('[data-draft-title]');
    const draftStatus = draftForm.querySelector('[data-draft-status]');
    const draftError = draftForm.querySelector('[data-draft-error]');
    const confirmDraft = draftForm.querySelector('[data-draft-confirm]');
    const revertDraft = draftForm.querySelector('[data-draft-revert]');
    const requiredFields = ['customer_name', 'phone', 'device', 'category', 'description'];
    const waiting = document.createElement('li');
    waiting.className = 'chat-status';
    waiting.dataset.working = 'true';
    waiting.dataset.chatWaiting = '';
    waiting.setAttribute('role', 'status');
    waiting.textContent = 'Ожидаем ответ…';
    let draft = null;
    let csrfToken = '';
    let completed = false;
    let ticketId = null;
    let pending = false;
    let cancelling = false;
    let activeMessage = null;
    let deliveryToCheck = null;
    let historyTimer;
    let reviewConversation = null;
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

    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const viewport = window.visualViewport;
    function fitVisibleViewport() {
        // iOS may shrink only the visual viewport when the keyboard opens.
        const height = viewport && viewport.scale === 1 && viewport.height < window.innerHeight
            ? `${viewport.height}px`
            : '';
        document.body.style.setProperty('--chat-height', height);
    }
    viewport?.addEventListener('resize', fitVisibleViewport);
    fitVisibleViewport();

    function moveToEnd({ smooth = false, review = false, message = null } = {}) {
        requestAnimationFrame(() => {
            const viewportRect = scroll.getBoundingClientRect();
            let offset = scroll.scrollHeight;
            if (review && !draftForm.hidden) {
                offset = scroll.scrollTop + draftForm.getBoundingClientRect().top - viewportRect.top - 14;
            } else if (message?.isConnected) {
                offset = Math.max(0, scroll.scrollTop + message.getBoundingClientRect().bottom - viewportRect.bottom + 16);
            }
            scroll.scrollTo({ top: offset, behavior: smooth && !reducedMotion.matches ? 'smooth' : 'auto' });
        });
    }

    function sizeMessage() {
        input.style.height = 'auto';
        input.style.height = `min(${input.scrollHeight}px, 8rem)`;
    }

    function appendMessage(role, text, animate = false) {
        const entry = document.createElement('li');
        const bubble = document.createElement('div');
        const label = document.createElement('strong');
        const content = document.createElement('p');
        const fromClient = role === 'user';
        entry.className = fromClient ? 'chat-message chat-message-user' : 'chat-message';
        if (animate) entry.classList.add('chat-message-new');
        if (!fromClient) {
            const mark = document.createElement('span');
            mark.className = 'brand-mark message-avatar';
            mark.setAttribute('aria-hidden', 'true');
            entry.append(mark);
        }
        bubble.className = 'message-bubble';
        label.className = 'message-label';
        label.textContent = fromClient ? 'Вы' : 'Помощник';
        content.textContent = text;
        bubble.append(label, content);
        entry.append(bubble);
        historyList.append(entry);
        return entry;
    }

    function editedFields() {
        if (!draft || draftForm.hidden) return {};
        return Object.fromEntries(Object.entries(draft.fields).flatMap(([name, value]) => {
            const edited = draftForm.elements[name].value.trim() || null;
            return edited === value ? [] : [[name, edited]];
        }));
    }

    function updateControls() {
        const ready = draft && !draft.processing && !draft.awaiting_device_model && draft.missing_fields.length === 0;
        if (ready) reviewConversation = draft.conversation_id;
        const manualMode = draft && manualConversation === draft.conversation_id;
        const reviewing = draft && !draft.awaiting_device_model && reviewConversation === draft.conversation_id;
        const reveal = draftForm.hidden && !completed && (reviewing || manualMode);
        draftForm.hidden = completed || !(reviewing || manualMode);
        if (reveal) {
            draftForm.classList.add('draft-card-reveal');
            moveToEnd({ smooth: true, review: true });
        }
        if (draftForm.hidden) draftForm.classList.remove('draft-card-reveal');
        const processing = Boolean(activeMessage || draft?.processing || deliveryToCheck);
        if (processing && !waiting.isConnected) historyList.append(waiting);
        if (!processing) waiting.remove();
        const hasMessages = Boolean(historyList.querySelector('.chat-message'));
        welcome.hidden = completed || !draftForm.hidden || hasMessages || processing;
        composer.hidden = completed;
        success.hidden = !completed || ticketId === null;
        successTitle.textContent = ticketId === null ? '' : `Заявка №${ticketId} принята`;
        const dirty = Object.keys(editedFields()).length > 0;
        const busy = pending || cancelling;
        input.disabled = !csrfToken || completed || dirty || (!activeMessage && processing);
        input.readOnly = busy;
        send.disabled = input.disabled || busy || processing || !input.value.trim();
        reset.hidden = !hasMessages;
        reset.disabled = successReset.disabled = !csrfToken || busy || processing;
        cancel.hidden = completed || !(activeMessage || draft?.processing);
        cancel.disabled = cancel.hidden || !csrfToken || cancelling || (pending && !activeMessage);
        manual.hidden = !draft || completed || !draftForm.hidden || !cancel.hidden;
        manual.disabled = manual.hidden || !csrfToken || busy || processing;
        draftFields.disabled = draftForm.hidden || busy || processing;
        confirmDraft.disabled = draftFields.disabled;
        revertDraft.hidden = !dirty;
        if (draft) {
            draftTitle.textContent = manualMode && !ready ? 'Заполнение вручную' : 'Предварительная заявка';
            if (processing) draftStatus.textContent = 'Можно отменить обработку и заполнить заявку вручную.';
            else if (requiredFields.some(name => !draftForm.elements[name].value.trim())) {
                draftStatus.textContent = 'Заполните все поля, кроме срочности.';
            } else draftStatus.textContent = 'Проверьте данные и подтвердите заявку.';
        }
        scheduleHistoryRefresh();
    }

    function renderDraft(preview) {
        draft = preview;
        if (!draft) return;
        for (const [name, value] of Object.entries(draft.fields)) {
            draftForm.elements[name].value = value ?? '';
        }
    }

    function renderHistory(data, localEdits = editedFields()) {
        const conversationId = draft?.conversation_id;
        historyList.replaceChildren();
        csrfToken = data.csrf_token;
        completed = data.state === 'completed';
        ticketId = data.ticket_id ?? null;
        const messages = data.messages;
        // The confirmation card represents the final assistant message after confirmation.
        const last = messages.at(-1);
        const hasConfirmation = completed && ticketId !== null && last?.role === 'assistant'
            && last.content.includes(`№${ticketId}`);
        for (const message of hasConfirmation ? messages.slice(0, -1) : messages) {
            appendMessage(message.role, message.content);
        }
        renderDraft(data.draft);
        if (draft?.conversation_id === conversationId) {
            for (const [name, value] of Object.entries(localEdits)) draftForm.elements[name].value = value ?? '';
        }
        if (deliveryToCheck && !draft?.processing) {
            const { message, copies, conversation } = deliveryToCheck;
            if (draft?.conversation_id === conversation && messages.filter(row =>
                row.role === 'user' && row.content === message).length === copies) {
                input.value = message;
                sizeMessage();
            }
            deliveryToCheck = null;
        }
        moveToEnd({ review: !completed && !draft?.processing });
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

    async function perform(task, label, errorTarget = error) {
        if (pending || cancelling) return;
        pending = true;
        for (const notice of [error, draftError, successError]) notice.textContent = '';
        status.dataset.working = String(Boolean(label));
        status.textContent = label;
        updateControls();
        try {
            await task();
        } catch (problem) {
            errorTarget.textContent = problem instanceof TypeError
                ? 'Не удалось связаться с сервером.'
                : problem.message;
        } finally {
            status.textContent = '';
            status.dataset.working = 'false';
            pending = false;
            updateControls();
        }
    }

    async function loadHistory(signal, keepEdits = false) {
        const data = await readResponse(await fetch(chat.dataset.history, { signal }));
        const changedConversation = data.draft?.conversation_id !== draft?.conversation_id;
        if (!signal?.aborted && !(keepEdits && changedConversation)) renderHistory(data);
    }

    function scheduleHistoryRefresh() {
        clearTimeout(historyTimer);
        if (pending || cancelling || activeMessage || !(draft?.processing || deliveryToCheck)) return;
        historyTimer = setTimeout(async () => {
            const before = draft;
            try {
                const data = await readResponse(await fetch(chat.dataset.history));
                if (draft === before && !pending && !cancelling) {
                    if (data.draft?.processing && data.draft.conversation_id === before.conversation_id
                        && data.draft.revision === before.revision) return;
                    renderHistory(data);
                }
            } catch {
                // Keep sending blocked until the server can confirm the current state.
            } finally {
                updateControls();
            }
        }, 1000);
    }

    async function sendJSON(endpoint, method, data, signal) {
        return fetch(endpoint, {
            method,
            signal,
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
            body: JSON.stringify(data),
        });
    }

    async function readMutation(response, keepEdits = false) {
        if (response.status === 409 || response.status === 403) await loadHistory(undefined, keepEdits);
        return readResponse(response);
    }

    input.addEventListener('input', () => {
        sizeMessage();
        updateControls();
    });
    input.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
        event.preventDefault();
        if (!send.disabled) form.requestSubmit();
    });

    form.addEventListener('submit', (event) => {
        event.preventDefault();
        const message = input.value.trim();
        if (!message || !csrfToken || completed || send.disabled) return;
        const controller = new AbortController();
        const signal = controller.signal;
        const conversation = draft.conversation_id;
        const copies = [...historyList.querySelectorAll('.chat-message-user p')]
            .filter(bubble => bubble.textContent === message).length;
        const optimistic = appendMessage('user', message, true);
        // The server advances the current revision when it starts processing a message.
        activeMessage = { controller, revision: draft.revision + 1, optimistic };
        input.value = '';
        sizeMessage();
        moveToEnd({ smooth: true, message: waiting });
        void perform(async () => {
            try {
                const response = await sendJSON(chat.dataset.message, 'POST', { message }, signal);
                const result = await readResponse(response);
                if (signal.aborted) return;
                if (draft?.conversation_id === conversation && result.draft.revision > draft.revision) {
                    if (!optimistic.isConnected) historyList.append(optimistic);
                    waiting.remove();
                    appendMessage('assistant', result.message, true);
                    renderDraft(result.draft);
                    moveToEnd({ smooth: true, review: true });
                }
            } catch (problem) {
                optimistic.remove();
                if (signal.aborted) return;
                // A failed response can still have changed the draft or committed the message.
                deliveryToCheck = { conversation, message, copies };
                try {
                    await loadHistory(signal);
                } catch {
                    // Retry the history lookup without sending the message again.
                }
                throw problem;
            } finally {
                activeMessage = null;
            }
        }, '');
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
            request?.optimistic.remove();
            deliveryToCheck = null;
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
    revertDraft.addEventListener('click', () => {
        renderDraft(draft);
        draftError.textContent = '';
        updateControls();
        confirmDraft.focus();
    });
    draftForm.addEventListener('submit', (event) => {
        event.preventDefault();
        if (confirmDraft.disabled) return;
        const missing = requiredFields.find(name => !draftForm.elements[name].value.trim());
        if (missing) {
            draftError.textContent = 'Заполните обязательные поля заявки перед подтверждением.';
            draftForm.elements[missing].focus();
            return;
        }
        const changes = editedFields();
        void perform(async () => {
            if (Object.keys(changes).length) {
                const response = await sendJSON(chat.dataset.draft, 'PATCH', { revision: draft.revision, fields: changes });
                renderDraft(await readMutation(response, true));
            }
            const response = await sendJSON(chat.dataset.confirm, 'POST', { revision: draft.revision });
            const result = await readMutation(response);
            completed = result.state === 'completed';
            ticketId = result.ticket_id ?? null;
            renderDraft(result.draft);
            moveToEnd({ smooth: true });
            requestAnimationFrame(() => successTitle.focus({ preventScroll: true }));
        }, 'Подтверждаем заявку…', draftError);
    });

    function resetConversation() {
        if (!csrfToken) return;
        void perform(async () => {
            const response = await fetch(chat.dataset.reset, {
                method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
            });
            if (response.status === 409 || response.status === 403) await loadHistory();
            renderHistory(await readResponse(response), {});
            input.value = '';
            sizeMessage();
        }, 'Начинаем новый диалог…', completed ? successError : error);
    }
    reset.addEventListener('click', resetConversation);
    successReset.addEventListener('click', resetConversation);

    void perform(loadHistory, 'Загружаем переписку…');
}

const intakeChat = document.querySelector('#intake-chat');
if (intakeChat) {
    bindIntakeChat(intakeChat);
}
