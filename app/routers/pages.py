from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.routers.auth import CurrentSession, Database, set_session_cookie
from app.services.auth import AuthService

router = APIRouter(include_in_schema=False)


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
def dashboard(request: Request, active_session: CurrentSession) -> Response:
    if active_session is None or active_session.user_id is None:
        return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={"csrf_token": active_session.csrf_token},
        headers={"Cache-Control": "no-store"},
    )
