import pytest
from httpx import AsyncClient

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("path", "heading"),
    [("/", "Клиентский чат"), ("/login", "Вход")],
)
async def test_page_renders_russian_html(client: AsyncClient, path: str, heading: str) -> None:
    response = await client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert '<html lang="ru">' in response.text
    assert f"<h1>{heading}</h1>" in response.text
    assert "/static/css/main.css" in response.text
    assert "/static/js/main.js" in response.text


async def test_dashboard_redirects_to_login(client: AsyncClient) -> None:
    response = await client.get("/dashboard", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


@pytest.mark.parametrize("path", ["/static/css/main.css", "/static/js/main.js"])
async def test_static_file_is_available(client: AsyncClient, path: str) -> None:
    response = await client.get(path)

    assert response.status_code == 200
    assert response.content

async def test_chat_page_offers_all_editable_fields_and_explicit_confirmation(client: AsyncClient) -> None:
    html = (await client.get("/")).text
    assert "/api/chat/draft" in html and "/api/chat/confirm" in html
    assert "Предварительная заявка" in html and "Подтвердить заявку" in html
    assert "Сохранить правки" in html
    for field in ("customer_name", "phone", "device", "description", "category", "priority"):
        assert f'name="{field}"' in html


async def test_chat_page_offers_cancel_processing_action(client: AsyncClient) -> None:
    html = (await client.get("/")).text
    assert "/api/chat/cancel" in html
    assert 'type="button" data-chat-cancel hidden disabled>Отменить обработку' in html


async def test_chat_starts_with_hidden_draft_and_manual_entry(client: AsyncClient) -> None:
    html = (await client.get("/")).content.decode("utf-8")
    assert '<meta charset="utf-8">' in html
    assert '<form data-draft-form aria-labelledby="draft-title" hidden>' in html
    assert 'data-chat-manual hidden disabled>Заполнить вручную' in html
