"""Serve regressions at http://127.0.0.1:8123/ui-regressions using disposable data.

Run from the repository root with python -m tests.browser.run_ui_regressions.
Restart the runner and open the page in a fresh browser session for another run.
"""

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.database import Base
from app.main import create_app
from app.models import Conversation, Ticket, User
from app.security import hash_password


class Fault(BaseModel):
    status: int = Field(default=200, ge=200, le=599)
    delay: float = Field(default=0, ge=0, le=2)
    after_success: bool = False


def main() -> None:
    with TemporaryDirectory() as directory:
        app = create_app(Settings(_env_file=None, database_url=f"sqlite:///{directory}/test.db"))
        Base.metadata.create_all(app.state.engine)
        with app.state.session_factory.begin() as session:
            session.add(User(username="ui-test", password_hash=hash_password("synthetic-ui-test")))
            conversation = Conversation()
            session.add(conversation)
            session.flush()
            session.add(Ticket(
                conversation_id=conversation.id, customer_name="Тестовый клиент",
                phone="+72220000000", device="Учебный ноутбук", description="Требуется диагностика.",
                category="diagnostics",
            ))

        faults = {"history": [Fault(status=503)]}

        @app.middleware("http")
        async def test_response(request: Request, call_next):
            route = {
                ("GET", "/api/chat/history"): "history",
                ("POST", "/api/chat/reset"): "reset",
                ("POST", "/api/chat/message"): "message",
                ("PATCH", "/api/chat/draft"): "draft",
                ("POST", "/api/chat/confirm"): "confirm",
            }.get((request.method, request.url.path))
            if request.method == "PATCH" and request.url.path.startswith("/api/tickets/"):
                route = "status"
            queue = faults.get(route)
            if queue:
                fault = queue.pop(0)
                await asyncio.sleep(fault.delay)
                if fault.after_success:
                    original = await call_next(request)
                    if original.status_code != 200 or fault.status == 200:
                        return original
                if fault.status != 200:
                    return JSONResponse({"detail": "Временный сбой на стенде."}, status_code=fault.status)
            return await call_next(request)

        @app.post("/ui-regressions/faults")
        async def set_faults(next_faults: dict[str, list[Fault]]):
            faults.update(next_faults)
            return {"ok": True}

        @app.get("/ui-regressions")
        def browser_test():
            return FileResponse(Path(__file__).with_name("ui_regressions.html"))

        uvicorn.run(app, host="127.0.0.1", port=8123, access_log=False)


if __name__ == "__main__":
    main()
