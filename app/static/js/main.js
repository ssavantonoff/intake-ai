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
    const messageEntry = chat.querySelector('[data-message-entry]');
    const send = form.querySelector('button[type="submit"]');
    const reset = document.querySelector('.site-header [data-chat-reset]');
    const resetDialog = document.querySelector('[data-reset-dialog]');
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
    const retryHistory = chat.querySelector('[data-history-retry]');
    const editHint = chat.querySelector('[data-chat-edit-hint]');
    const recovery = chat.querySelector('[data-chat-recovery]');
    const recoveryTitle = recovery.querySelector('h2');
    const recoveryDescription = recovery.querySelector('[data-recovery-description]');
    const restoreRecovery = recovery.querySelector('[data-restore-recovery]');
    const discardRecovery = recovery.querySelector('[data-discard-recovery]');
    const draftForm = chat.querySelector('[data-draft-form]');
    const draftFields = draftForm.querySelector('fieldset');
    const draftTitle = draftForm.querySelector('[data-draft-title]');
    const draftStatus = draftForm.querySelector('[data-draft-status]');
    const draftError = draftForm.querySelector('[data-draft-error]');
    const phone = draftForm.elements.phone;
    const phoneError = draftForm.querySelector('[data-draft-phone-error]');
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
    let historyLoadFailed = false;
    let historyCheck = null;
    let recoverableInput = null;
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
        const active = document.activeElement;
        if (draftForm.contains(active)) {
            requestAnimationFrame(() => {
                if (document.activeElement === active) active.scrollIntoView({ block: 'nearest' });
            });
        }
    }
    viewport?.addEventListener('resize', fitVisibleViewport);
    fitVisibleViewport();

    function moveToEnd({ smooth = false, review = false, message = null } = {}) {
        requestAnimationFrame(() => {
            const viewportRect = scroll.getBoundingClientRect();
            let offset = scroll.scrollHeight;
            if (review && !draftForm.hidden) {
                if (draftForm.contains(document.activeElement)) return;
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

    function warnBeforeLeaving(event) {
        event.preventDefault();
        event.returnValue = true;
    }

    function setPhoneError(message = '') {
        phoneError.textContent = message;
        if (message) {
            phone.setAttribute('aria-invalid', 'true');
            phone.setAttribute('aria-describedby', phoneError.id);
        } else {
            phone.removeAttribute('aria-invalid');
            phone.removeAttribute('aria-describedby');
        }
    }

    function updateControls() {
        const ready = draft && !draft.processing && !draft.awaiting_device_model && draft.missing_fields.length === 0;
        if (ready) reviewConversation = draft.conversation_id;
        const manualMode = draft && manualConversation === draft.conversation_id;
        const reviewing = draft && !draft.awaiting_device_model && reviewConversation === draft.conversation_id;
        const showDraft = !completed && !recoverableInput && (reviewing || manualMode);
        const reveal = draftForm.hidden && showDraft;
        draftForm.hidden = !showDraft;
        if (reveal) {
            draftForm.classList.add('draft-card-reveal');
            moveToEnd({ smooth: true, review: true });
        }
        if (draftForm.hidden) draftForm.classList.remove('draft-card-reveal');
        const processing = Boolean(activeMessage || draft?.processing || deliveryToCheck);
        if (processing && !waiting.isConnected) historyList.append(waiting);
        if (!processing) waiting.remove();
        const hasMessages = Boolean(historyList.querySelector('.chat-message'));
        welcome.hidden = completed || recoverableInput || !draftForm.hidden || hasMessages || processing;
        composer.hidden = completed && !historyCheck;
        success.hidden = !completed || ticketId === null;
        successTitle.textContent = ticketId === null ? '' : `Заявка №${ticketId} принята`;
        const dirty = Object.keys(editedFields()).length > 0;
        const checkingEdits = historyCheck && (historyCheck.message || Object.keys(historyCheck.fields).length);
        if (dirty || recoverableInput || checkingEdits) window.addEventListener('beforeunload', warnBeforeLeaving);
        else window.removeEventListener('beforeunload', warnBeforeLeaving);
        const hint = dirty ? 'Подтвердите заявку или отмените правки, чтобы продолжить переписку.' : '';
        if (editHint.textContent !== hint) editHint.textContent = hint;
        const busy = pending || cancelling;
        const blocked = Boolean(historyCheck || recoverableInput);
        recovery.hidden = !recoverableInput;
        restoreRecovery.hidden = completed;
        restoreRecovery.disabled = busy || processing || Boolean(historyCheck);
        discardRecovery.disabled = busy || Boolean(historyCheck);
        recoveryDescription.textContent = completed
            ? 'Начните новое обращение, чтобы перенести данные.'
            : 'Сервер переключил диалог. Можно перенести несохранённые данные в текущий диалог и проверить их перед отправкой.';
        retryHistory.hidden = !historyLoadFailed;
        retryHistory.disabled = busy;
        const hideMessageEntry = dirty || blocked;
        if (messageEntry.hidden !== hideMessageEntry) {
            messageEntry.hidden = hideMessageEntry;
            if (!hideMessageEntry) sizeMessage();
        }
        input.disabled = !csrfToken || completed || dirty || blocked || (!activeMessage && processing);
        input.readOnly = busy;
        send.disabled = input.disabled || busy || processing || !input.value.trim();
        reset.hidden = !hasMessages && !dirty;
        successReset.disabled = !csrfToken || busy || processing || Boolean(historyCheck);
        reset.disabled = successReset.disabled || Boolean(recoverableInput);
        cancel.hidden = completed || !(activeMessage || draft?.processing);
        cancel.disabled = cancel.hidden || !csrfToken || Boolean(historyCheck) || cancelling || (pending && !activeMessage);
        manual.hidden = !draft || blocked || completed || !draftForm.hidden || !cancel.hidden;
        manual.disabled = manual.hidden || !csrfToken || busy || processing;
        draftFields.disabled = draftForm.hidden || blocked || busy || processing;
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
        setPhoneError();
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
            const error = new Error(typeof data?.detail === 'string'
                ? data.detail
                : response.status === 422 ? 'Проверьте значения и длину полей.'
                    : 'Не удалось получить ответ от сервера.');
            error.field = response.headers.get('X-Invalid-Field');
            throw error;
        }
        return data;
    }

    async function perform(task, label, errorTarget = error) {
        if (pending || cancelling) return;
        const draftHadFocus = errorTarget === draftError
            && (draftForm.contains(document.activeElement) || document.activeElement === document.body);
        let movedFocus = false;
        const noteFocus = () => { movedFocus = true; };
        if (draftHadFocus) document.addEventListener('focusin', noteFocus, { once: true });
        pending = true;
        for (const notice of [error, draftError, successError]) notice.textContent = '';
        status.dataset.working = String(Boolean(label));
        status.textContent = label;
        updateControls();
        let invalidPhone = false;
        try {
            await task();
            return true;
        } catch (problem) {
            invalidPhone = errorTarget === draftError && problem.field === 'phone';
            if (invalidPhone) setPhoneError(problem.message);
            else errorTarget.textContent = problem instanceof TypeError
                ? 'Не удалось связаться с сервером.' : problem.message;
            return false;
        } finally {
            status.textContent = '';
            status.dataset.working = 'false';
            pending = false;
            updateControls();
            document.removeEventListener('focusin', noteFocus);
            if (invalidPhone && draftHadFocus && !movedFocus) phone.focus();
            else if (!recovery.hidden && document.activeElement === document.body) recoveryTitle.focus();
        }
    }

    async function loadHistory(signal) {
        const data = await readResponse(await fetch(chat.dataset.history, { signal }));
        if (!signal?.aborted) renderHistory(data);
    }

    function captureInput() {
        return { conversationId: draft?.conversation_id, ticketId, fields: editedFields(), message: input.value };
    }

    async function reconcileHistory() {
        const previous = historyCheck;
        const data = await readResponse(await fetch(chat.dataset.history));
        const changed = data.draft?.conversation_id !== previous.conversationId || (data.ticket_id ?? null) !== previous.ticketId;
        if (changed) {
            if (Object.keys(previous.fields).length || previous.message) recoverableInput = previous;
            input.value = '';
            sizeMessage();
        }
        renderHistory(data, changed ? {} : previous.fields);
        historyCheck = null;
        return changed;
    }

    async function initializeHistory() {
        try {
            if (historyCheck) {
                if (!await reconcileHistory()) {
                    (completed ? successError : error).textContent = 'Диалог остался прежним. Можно продолжить работу.';
                }
            } else {
                await loadHistory();
            }
            historyLoadFailed = false;
        } catch {
            historyLoadFailed = true;
            throw new Error(historyCheck
                ? 'Не удалось проверить текущий диалог. Повторите загрузку переписки.'
                : 'Не удалось загрузить переписку. Повторите загрузку.');
        }
    }

    retryHistory.addEventListener('click', async () => {
        if (retryHistory.disabled) return;
        let movedFocus = false;
        const noteFocus = event => {
            if (event.target !== retryHistory) movedFocus = true;
        };
        document.addEventListener('focusin', noteFocus);
        const loaded = await perform(initializeHistory, 'Загружаем переписку…');
        document.removeEventListener('focusin', noteFocus);
        if (movedFocus || ![retryHistory, document.body].includes(document.activeElement)) return;
        if (loaded) {
            if (!recovery.hidden) recoveryTitle.focus();
            else if (completed) successTitle.focus();
            else if (!input.disabled) input.focus();
            else if (!confirmDraft.disabled) {
                const firstEdit = Object.keys(editedFields())[0] ?? 'customer_name';
                draftForm.elements[firstEdit].focus();
            } else if (!cancel.hidden) cancel.focus();
        } else if (loaded === false) retryHistory.focus();
    });

    function scheduleHistoryRefresh() {
        clearTimeout(historyTimer);
        if (pending || cancelling || historyCheck || activeMessage || !(draft?.processing || deliveryToCheck)) return;
        historyTimer = setTimeout(async () => {
            const before = draft;
            try {
                const data = await readResponse(await fetch(chat.dataset.history));
                if (draft === before && !pending && !cancelling && !historyCheck) {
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

    async function readMutation(response, previous) {
        if (response.status === 409 || response.status === 403) {
            historyCheck = previous ?? captureInput();
            await initializeHistory();
        }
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

    restoreRecovery.addEventListener('click', () => {
        if (restoreRecovery.disabled || !recoverableInput || !draft) return;
        const { fields, message } = recoverableInput;
        recoverableInput = null;
        for (const [name, value] of Object.entries(fields)) draftForm.elements[name].value = value ?? '';
        input.value = message;
        if (Object.keys(fields).length) {
            openManualDraft();
            draftForm.elements[Object.keys(fields)[0]].focus();
        } else {
            updateControls();
            input.focus();
        }
    });

    discardRecovery.addEventListener('click', () => {
        recoverableInput = null;
        updateControls();
        if (completed) successReset.focus();
        else if (!input.disabled) input.focus();
        else if (!cancel.hidden) cancel.focus();
    });

    phone.addEventListener('input', () => setPhoneError());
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
        draftError.textContent = '';
        setPhoneError();
        const missing = requiredFields.find(name => !draftForm.elements[name].value.trim());
        if (missing) {
            if (missing === 'phone') setPhoneError('Укажите контактный телефон.');
            else draftError.textContent = 'Заполните обязательные поля заявки перед подтверждением.';
            draftForm.elements[missing].focus();
            return;
        }
        const previous = captureInput();
        const changes = previous.fields;
        void perform(async () => {
            if (Object.keys(changes).length) {
                const response = await sendJSON(chat.dataset.draft, 'PATCH', { revision: draft.revision, fields: changes });
                renderDraft(await readMutation(response, previous));
            }
            const response = await sendJSON(chat.dataset.confirm, 'POST', { revision: draft.revision });
            const result = await readMutation(response, previous);
            completed = result.state === 'completed';
            ticketId = result.ticket_id ?? null;
            renderDraft(result.draft);
            moveToEnd({ smooth: true });
            requestAnimationFrame(() => successTitle.focus({ preventScroll: true }));
        }, 'Подтверждаем заявку…', draftError);
    });

    async function resetConversation() {
        if (successReset.disabled || (!completed && reset.disabled)) return;
        const previous = captureInput();
        const resetDone = await perform(async () => {
            try {
                const response = await fetch(chat.dataset.reset, {
                    method: 'POST', headers: { 'X-CSRF-Token': csrfToken },
                });
                renderHistory(await readResponse(response), {});
            } catch {
                historyCheck = previous;
                await initializeHistory();
                return;
            }
            input.value = '';
            sizeMessage();
        }, 'Начинаем новый диалог…');
        if (resetDone && document.activeElement === document.body) {
            if (!recovery.hidden) recoveryTitle.focus();
            else if (!input.disabled) input.focus();
        }
    }
    reset.addEventListener('click', () => {
        if (completed) {
            void resetConversation();
            return;
        }
        resetDialog.returnValue = '';
        resetDialog.showModal();
    });
    resetDialog.addEventListener('close', () => {
        if (resetDialog.returnValue === 'reset') void resetConversation();
    });
    successReset.addEventListener('click', resetConversation);

    void perform(initializeHistory, 'Загружаем переписку…');
}

const intakeChat = document.querySelector('#intake-chat');
if (intakeChat) {
    bindIntakeChat(intakeChat);
}
