from fastapi import APIRouter, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

router = APIRouter(include_in_schema=False)


@router.get("/", response_class=HTMLResponse)
def chat(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request=request, name="chat.html")


@router.get("/login", response_class=HTMLResponse)
def login(request: Request) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(request=request, name="login.html")


@router.get("/dashboard")
def dashboard() -> RedirectResponse:
    return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
