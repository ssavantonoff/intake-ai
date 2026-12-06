import re

import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("path", "heading"),
    [("/", "Здравствуйте!"), ("/login", "Вход")],
)
async def test_page_renders_russian_html(client: AsyncClient, path: str, heading: str) -> None:
    response = await client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert '<html lang="ru">' in response.text
    assert re.search(rf"<h1(?: [^>]*)?>{re.escape(heading)}</h1>", response.text)
    assert "/static/css/main.css" in response.text
    assert "/static/js/main.js" in response.text


async def test_dashboard_redirects_to_login(client: AsyncClient) -> None:
    response = await client.get("/dashboard", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


async def test_staff_login_is_separate_from_client_chat(client: AsyncClient) -> None:
    chat = await client.get("/")
    assert not re.search(r'href="[^"]*/login(?:[?#][^"]*)?"', chat.text)
    assert "Вход сотрудника" not in chat.text

    login = await client.get("/login")
    assert login.status_code == 200 and 'id="login-form"' in login.text


@pytest.mark.parametrize("path", ["/static/css/main.css", "/static/js/main.js"])
async def test_static_file_is_available(client: AsyncClient, path: str) -> None:
    response = await client.get(path)

    assert response.status_code == 200
    assert response.content

async def test_chat_page_offers_all_editable_fields_and_explicit_confirmation(client: AsyncClient) -> None:
    html = (await client.get("/")).text
    assert "/api/chat/draft" in html and "/api/chat/confirm" in html
    assert "Предварительная заявка" in html and "Подтвердить заявку" in html
    assert 'type="submit" data-draft-confirm disabled>Подтвердить заявку' in html
    assert "Сохранить правки" not in html
    for field in ("customer_name", "phone", "device", "description", "category", "priority"):
        assert f'name="{field}"' in html


async def test_chat_page_offers_cancel_processing_action(client: AsyncClient) -> None:
    html = (await client.get("/")).text
    assert "/api/chat/cancel" in html
    assert 'type="button" data-chat-cancel hidden disabled>Отменить обработку' in html


async def test_chat_starts_with_hidden_draft_and_manual_entry(client: AsyncClient) -> None:
    html = (await client.get("/")).content.decode("utf-8")
    assert '<meta charset="utf-8">' in html
    assert re.search(r'<form [^>]*\bdata-draft-form\b[^>]*\bhidden\b[^>]*>', html)
    assert 'data-chat-manual hidden disabled>Заполнить вручную' in html
    assert re.search(r'<nav\b[^>]*>.*data-chat-reset hidden disabled>Новый диалог.*</nav>', html, re.S)

async def test_chat_has_labeled_log_and_hidden_success_card(client: AsyncClient) -> None:
    html = (await client.get("/")).text
    assert 'data-history-list aria-label="Переписка" aria-live="polite"' in html
    assert 'data-chat-success aria-labelledby="success-title" hidden' in html
    assert 'data-success-reset>Новое обращение' in html
    assert 'data-draft-error role="alert"' in html
    assert 'for="chat-message">Сообщение' in html
