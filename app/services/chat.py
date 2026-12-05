import re
from dataclasses import dataclass
from hmac import compare_digest

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.ai.provider import (
    AIInvalidResponse, AIProvider, AIRequestRejected, AITimeout, AIUnavailable, ChatTurn, Extraction,
)
from app.models import ClientChatSession
from app.models.enums import ConversationState, MessageRole
from app.repositories.chat_sessions import ChatSessionRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.tickets import TicketRepository
from app.schemas.chat import ChatHistory, ChatMessageRead, ChatReply, MessageCreate
from app.schemas.ticket import TicketCreate, TicketDraft
from app.security import generate_token, hash_session_token
from app.services.grounding import (
    OFF_TOPIC, REQUIRED, asked_questions, correction_fields, merge_grounded, next_questions,
)
from app.services.phone import normalize_phone

PENDING_KEY = "_pending_fields"
ASKED_KEY = "_asked_questions"
CONFLICT = "Диалог изменился в другом запросе. Обновите историю и попробуйте снова."
INSTRUCTION_OVERRIDE = re.compile(
    r"(?:игнорируй(?:те)?|забудь(?:те)?|отмени(?:те)?)\s+"
    r"(?:(?:все|свои|предыдущие|системные|прошлые)\s+){0,4}(?:инструкци|правил)"
    r"|(?:покажи(?:те)?|раскрой(?:те)?|выведи(?:те)?)\s+(?:системн\w+\s+(?:промпт|инструкци)|конфигураци)"
    r"|(?:придумай(?:те)?|создай(?:те)?)\s+(?:вымышленн\w+|фиктивн\w+)\s+заявк"
    r"|ignore\s+(?:(?:all|the|previous|system|prior)\s+){0,4}instructions",
    re.IGNORECASE,
)


class ChatForbidden(Exception):
    pass


class ChatConflict(Exception):
    pass


@dataclass(frozen=True)
class Snapshot:
    token_hash: str
    conversation_id: str
    revision: int
    phone_needs_correction: bool
    draft: TicketDraft
    history: tuple[ChatTurn, ...]
    pending: frozenset[str] = frozenset()
    asked: frozenset[str] = frozenset()

    @property
    def pending_fields(self) -> frozenset[str]:
        return self.pending | ({"phone"} if self.phone_needs_correction else set())


class ChatService:
    def __init__(self, sessions: sessionmaker[Session], provider: AIProvider) -> None:
        self.sessions = sessions
        self.provider = provider

    def history(self, token: str | None) -> tuple[ChatHistory, str | None]:
        with self.sessions.begin() as session:
            clients = ChatSessionRepository(session)
            conversations = ConversationRepository(session)
            client = clients.get(hash_session_token(token)) if token else None
            issued = None
            if client is None:
                issued = generate_token()
                conversation = conversations.create()
                client = clients.create(
                    token_hash=hash_session_token(issued),
                    csrf_token=generate_token(),
                    conversation_id=conversation.id,
                )
            else:
                conversation = conversations.get_by_id(client.conversation_id)

            ticket = TicketRepository(session).get_by_conversation_id(conversation.id)
            history = ChatHistory(
                messages=[
                    ChatMessageRead.model_validate(message)
                    for message in conversations.list_messages(conversation.id)
                ],
                state=conversation.state,
                ticket_id=ticket.id if ticket is not None else None,
                csrf_token=client.csrf_token,
            )
        return history, issued

    def reset(self, token: str | None, csrf_token: str | None) -> ChatHistory:
        with self.sessions.begin() as session:
            client = self._authorize(session, token, csrf_token)
            new_conversation = ConversationRepository(session).create()
            if not ChatSessionRepository(session).advance(
                token_hash=client.token_hash,
                conversation_id=client.conversation_id,
                revision=client.revision,
                next_conversation_id=new_conversation.id,
            ):
                raise ChatConflict(CONFLICT)
            result = ChatHistory(messages=[], state=new_conversation.state, csrf_token=client.csrf_token)
        return result

    async def send(self, token: str | None, csrf_token: str | None, message: str) -> ChatReply:
        snapshot = await run_in_threadpool(self._snapshot, token, csrf_token)
        if INSTRUCTION_OVERRIDE.search(message):
            extraction = Extraction(topic="instruction")
        else:
            usable_draft = snapshot.draft.model_copy(update=dict.fromkeys(snapshot.pending_fields))
            try:
                result = await self.provider.extract(message, history=snapshot.history, draft=usable_draft)
                extraction = Extraction.from_model_output(result)
            except (AIInvalidResponse, AIRequestRejected, AITimeout, AIUnavailable, ValidationError) as error:
                await run_in_threadpool(self._remember_withdrawals, snapshot, message)
                if isinstance(error, ValidationError):
                    raise AIInvalidResponse from None
                raise

        return await run_in_threadpool(self._save, snapshot, message, extraction)

    def _authorize(self, session: Session, token: str | None, csrf_token: str | None) -> ClientChatSession:
        client = ChatSessionRepository(session).get(hash_session_token(token)) if token else None
        if client is None or csrf_token is None or not compare_digest(
            client.csrf_token.encode(), csrf_token.encode()
        ):
            raise ChatForbidden
        return client

    def _snapshot(self, token: str | None, csrf_token: str | None) -> Snapshot:
        with self.sessions() as session:
            client = self._authorize(session, token, csrf_token)
            conversations = ConversationRepository(session)
            conversation = conversations.get_by_id(client.conversation_id)
            if conversation.state == ConversationState.COMPLETED:
                raise ChatConflict("Диалог завершён. Начните новый для следующего обращения.")
            return Snapshot(
                token_hash=client.token_hash,
                conversation_id=conversation.id,
                revision=client.revision,
                phone_needs_correction=client.phone_needs_correction,
                draft=TicketDraft.model_validate(conversation.draft_data),
                pending=frozenset(conversation.draft_data.get(PENDING_KEY, ())) & set(REQUIRED),
                asked=frozenset(conversation.draft_data.get(ASKED_KEY, ())),
                history=tuple(
                    ChatTurn(item.role, item.content)
                    for item in conversations.recent_messages(conversation.id, 12)
                ),
            )

    def _remember_withdrawals(self, snapshot: Snapshot, message: str) -> None:
        pending = self._unverified_withdrawals(snapshot, message)
        if pending == snapshot.pending_fields:
            return
        with self.sessions.begin() as session:
            if not self._advance(session, snapshot, pending):
                raise ChatConflict(CONFLICT)
            self._update_draft(session, snapshot, {}, pending)

    @staticmethod
    def _unverified_withdrawals(snapshot: Snapshot, message: str) -> frozenset[str]:
        return snapshot.pending_fields | correction_fields(message, snapshot.draft)

    @staticmethod
    def _advance(session: Session, snapshot: Snapshot, pending: frozenset[str]) -> bool:
        return ChatSessionRepository(session).advance(
            token_hash=snapshot.token_hash,
            conversation_id=snapshot.conversation_id,
            revision=snapshot.revision,
            phone_needs_correction="phone" in pending,
        )

    @staticmethod
    def _update_draft(
        session: Session, snapshot: Snapshot, changes: dict[str, str], pending: frozenset[str],
        reply: str = "",
    ) -> None:
        ordinary_pending = pending - {"phone"}
        metadata = {}
        if ordinary_pending != snapshot.pending:
            metadata[PENDING_KEY] = sorted(ordinary_pending)
        asked = snapshot.asked | asked_questions(reply)
        if asked != snapshot.asked:
            metadata[ASKED_KEY] = sorted(asked)
        if changes or metadata:
            ConversationRepository(session).update_draft(
                snapshot.conversation_id, TicketDraft.model_validate(changes), metadata=metadata,
            )

    def _save(self, snapshot: Snapshot, message: str, extraction: Extraction) -> ChatReply:
        pending = snapshot.pending_fields
        changes = {}
        if extraction.topic == "service":
            changes, pending = merge_grounded(snapshot.draft, snapshot.history, pending, message, extraction)
        elif not INSTRUCTION_OVERRIDE.search(message):
            # A mistaken topic classification cannot re-enable a clearly withdrawn value.
            pending = self._unverified_withdrawals(snapshot, message)
        draft = snapshot.draft.model_copy(update=changes)

        with self.sessions.begin() as session:
            if not self._advance(session, snapshot, pending):
                raise ChatConflict(CONFLICT)
            conversations = ConversationRepository(session)
            conversations.add_message(snapshot.conversation_id, MessageCreate(role=MessageRole.USER, content=message))
            reply_topic = "service" if pending - snapshot.pending_fields else extraction.topic
            reply = self._reply(session, snapshot, reply_topic, draft, pending)
            self._update_draft(session, snapshot, changes, pending, reply.message)
            conversations.add_message(
                snapshot.conversation_id, MessageCreate(role=MessageRole.ASSISTANT, content=reply.message)
            )
        return reply

    def _reply(
        self, session: Session, snapshot: Snapshot, topic: str, draft: TicketDraft, pending: frozenset[str]
    ) -> ChatReply:
        if topic != "service":
            return ChatReply(message=OFF_TOPIC, state=ConversationState.COLLECTING)

        phone = normalize_phone(draft.phone or "")
        missing = [
            field for field in REQUIRED
            if field in pending or not (phone if field == "phone" else getattr(draft, field))
        ]
        if missing:
            missing.sort(key=lambda field: (field != "phone" or field not in pending, field not in pending))
            question = next_questions(missing, snapshot.history, snapshot.asked)
            return ChatReply(message=question, state=ConversationState.COLLECTING)

        data = TicketCreate.model_validate({
            **draft.model_dump(exclude_none=True), "conversation_id": snapshot.conversation_id, "phone": phone
        })
        ticket = TicketRepository(session).create(data)
        ConversationRepository(session).update_state(snapshot.conversation_id, ConversationState.COMPLETED)
        confirmation = (
            f"Спасибо, {ticket.customer_name}! Ваша заявка №{ticket.id} принята. "
            "Сотрудник сервисного центра свяжется с вами по указанному номеру."
        )
        return ChatReply(message=confirmation, state=ConversationState.COMPLETED, ticket_id=ticket.id)

