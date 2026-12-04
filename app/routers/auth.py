from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.database import get_session
from app.models import StaffSession
from app.schemas.auth import LoginRequest, LoginResponse
from app.services.auth import (
    AuthService,
    InactiveSession,
    InvalidCredentials,
    IssuedSession,
    matches_csrf,
)

SESSION_COOKIE = "intake_session"
CSRF_HEADER = "X-CSRF-Token"
CSRF_ERROR = "Запрос не подтверждён. Обновите страницу."

Database = Annotated[Session, Depends(get_session)]
CsrfHeader = Annotated[str | None, Header(alias=CSRF_HEADER)]
router = APIRouter(prefix="/auth")


def get_current_session(request: Request, database: Database) -> StaffSession | None:
    return AuthService(database).current_session(request.cookies.get(SESSION_COOKIE))


CurrentSession = Annotated[StaffSession | None, Depends(get_current_session)]


def require_employee(active_session: CurrentSession, response: Response) -> StaffSession:
    if active_session is None or active_session.user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Войдите в систему.")
    response.headers["Cache-Control"] = "no-store"
    return active_session


EmployeeSession = Annotated[StaffSession, Depends(require_employee)]


def require_employee_csrf(
    active_session: EmployeeSession, csrf_token: CsrfHeader = None
) -> StaffSession:
    return require_csrf(active_session, csrf_token)


EmployeeCsrfSession = Annotated[StaffSession, Depends(require_employee_csrf)]


def require_csrf(active_session: StaffSession | None, csrf_token: str | None) -> StaffSession:
    if active_session is None or not matches_csrf(active_session, csrf_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, CSRF_ERROR)
    return active_session


def set_session_cookie(request: Request, response: Response, issued: IssuedSession) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        issued.token,
        max_age=issued.max_age,
        secure=request.app.state.settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"


@router.post("/login")
def login_api(
    credentials: LoginRequest,
    request: Request,
    response: Response,
    database: Database,
    active_session: CurrentSession,
    csrf_token: CsrfHeader = None,
) -> LoginResponse:
    confirmed_session = require_csrf(active_session, csrf_token)
    try:
        issued = AuthService(database).login(
            confirmed_session, credentials.username, credentials.password.get_secret_value()
        )
    except InvalidCredentials:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Неверное имя пользователя или пароль."
        ) from None
    except InactiveSession:
        raise HTTPException(status.HTTP_403_FORBIDDEN, CSRF_ERROR) from None

    database.commit()
    set_session_cookie(request, response, issued)
    return LoginResponse(csrf_token=issued.csrf_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def logout_api(request: Request, database: Database, active_session: EmployeeCsrfSession) -> Response:
    AuthService(database).logout(active_session)
    database.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        SESSION_COOKIE,
        secure=request.app.state.settings.session_cookie_secure,
        httponly=True,
        samesite="lax",
    )
    return response
