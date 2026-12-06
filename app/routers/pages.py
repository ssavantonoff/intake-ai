from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.repositories.users import UserRepository
from app.routers.auth import CurrentSession, Database, set_session_cookie
from app.services.auth import AuthService
from app.services.tickets import ALLOWED_TRANSITIONS

router = APIRouter(include_in_schema=False)
TICKET_LABELS = {
    "status": {"new": "Новая", "in_progress": "В работе", "completed": "Завершена", "cancelled": "Отменена"},
    "category": {
        "repair": "Ремонт", "diagnostics": "Диагностика", "maintenance": "Обслуживание",
        "consultation": "Консультация", "other": "Другое",
    },
    "priority": {"low": "Низкая", "normal": "Обычная", "high": "Высокая", "unspecified": "Не указана"},
}


@router.get("/", response_class=HTMLResponse)
def chat(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request=request, name="chat.html")


@router.get("/login", response_class=HTMLResponse)
def login(request: Request, database: Database, active_session: CurrentSession) -> Response:
    if active_session is not None and active_session.user_id is not None:
        return RedirectResponse(url="/dashboard", status_code=status.HTTP_303_SEE_OTHER)

    issued = None
    if active_session is None:
        issued = AuthService(database).create_login_session()
        database.commit()
        csrf_token = issued.csrf_token
    else:
        csrf_token = active_session.csrf_token

    response = request.app.state.templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"csrf_token": csrf_token},
        headers={"Cache-Control": "no-store"},
    )
    if issued is not None:
        set_session_cookie(request, response, issued)
    return response


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, active_session: CurrentSession, database: Database) -> Response:
    if active_session is None or active_session.user_id is None:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    employee = UserRepository(database).get_by_id(active_session.user_id)
    transitions = {
        current: [target for target in TICKET_LABELS["status"] if target in allowed]
        for current, allowed in ALLOWED_TRANSITIONS.items()
    }
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "csrf_token": active_session.csrf_token,
            "username": employee.username if employee is not None else None,
            "ticket_labels": TICKET_LABELS,
            "status_transitions": transitions,
        },
        headers={"Cache-Control": "no-store"},
    )
