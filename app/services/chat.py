import re
from dataclasses import dataclass, replace
from hmac import compare_digest

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.ai.provider import (
    AIInvalidResponse, AIProvider, AIRequestRejected, AITimeout, AIUnavailable, ChatTurn, Extraction,
)
from app.models import ClientChatSession, Conversation
from app.models.enums import ConversationState, MessageRole, TicketPriority
from app.repositories.chat_sessions import ChatSessionRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.tickets import TicketRepository
from app.schemas.chat import (
    ChatDraftPreview, ChatHistory, ChatMessageRead, ChatReply, EditableDraft, MessageCreate,
)
from app.schemas.ticket import TicketCreate, TicketDraft
from app.security import generate_token, hash_session_token
from app.services.device_names import UNKNOWN_MODEL, generic_device, model_in_reply, without_model_decline
from app.services.grounding import (
    OFF_TOPIC, REQUIRED, WAITING, asked_questions, correction_fields, merge_grounded, next_questions,
)
from app.services.phone import normalize_phone

PENDING_KEY = "_pending_fields"
ASKED_KEY = "_asked_questions"
PROCESSING_KEY = "_processing_message"
MODEL_WAIVED_KEY = "_device_model_waived"
MODEL_QUESTION = "Подскажите производителя и модель устройства. Если не знаете, так и напишите."
REVIEW = "Проверьте данные заявки. Их можно исправить перед подтверждением."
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


class ChatDraftInvalid(Exception):
    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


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
    processing: bool = False
    model_waived: bool = False

    @property
    def pending_fields(self) -> frozenset[str]:
        return self.pending | ({"phone"} if self.phone_needs_correction else set())

    @property
    def awaiting_device_reply(self) -> bool:
        return (
            MODEL_QUESTION in self.asked and not self.model_waived and "device" not in self.pending
            and generic_device(self.draft.device) is not None
        )

    def accepts_unknown_model(self, message: str) -> bool:
        rest = without_model_decline(message, prompted=self.awaiting_device_reply)
        return rest is not None and "device" not in correction_fields(rest, self.draft)


def _draft_preview(
    draft: TicketDraft, pending: frozenset[str], revision: int, conversation_id: str, *, processing: bool = False,
    model_waived: bool = False,
) -> ChatDraftPreview:
    fields = draft.model_copy(update={
        **dict.fromkeys(pending),
        "phone": None if "phone" in pending else normalize_phone(draft.phone or ""),
        "priority": draft.priority or TicketPriority.UNSPECIFIED,
    })
    return ChatDraftPreview(
        conversation_id=conversation_id,
        fields=fields,
        revision=revision,
        missing_fields=[field for field in REQUIRED if not getattr(fields, field)],
        processing=processing,
        awaiting_device_model=not model_waived and generic_device(fields.device) is not None,
    )


def _snapshot(client: ClientChatSession, conversation: Conversation, history: tuple[ChatTurn, ...] = ()) -> Snapshot:
    return Snapshot(
        token_hash=client.token_hash,
        conversation_id=conversation.id,
        revision=client.revision,
        phone_needs_correction=client.phone_needs_correction,
        draft=TicketDraft.model_validate(conversation.draft_data),
        pending=frozenset(conversation.draft_data.get(PENDING_KEY, ())) & set(REQUIRED),
        asked=frozenset(conversation.draft_data.get(ASKED_KEY, ())),
        processing=bool(conversation.draft_data.get(PROCESSING_KEY)),
        model_waived=bool(conversation.draft_data.get(MODEL_WAIVED_KEY)),
        history=history,
    )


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
            preview = None
            if conversation.state == ConversationState.COLLECTING:
                snapshot = _snapshot(client, conversation)
                preview = _draft_preview(
                    snapshot.draft, snapshot.pending_fields, snapshot.revision, snapshot.conversation_id,
                    processing=snapshot.processing,
                    model_waived=snapshot.model_waived,
                )
            history = ChatHistory(
                messages=[
                    ChatMessageRead.model_validate(message)
                    for message in conversations.list_messages(conversation.id)
                ],
                state=conversation.state,
                ticket_id=ticket.id if ticket is not None else None,
                csrf_token=client.csrf_token,
                draft=preview,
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
            result = ChatHistory(
                messages=[], state=new_conversation.state, csrf_token=client.csrf_token,
                draft=_draft_preview(TicketDraft(), frozenset(), client.revision + 1, new_conversation.id),
            )
        return result

    async def send(self, token: str | None, csrf_token: str | None, message: str) -> ChatReply:
        blocked = bool(INSTRUCTION_OVERRIDE.search(message))
        snapshot = await run_in_threadpool(self._begin_message, token, csrf_token, message, blocked)
        try:
            if blocked:
                extraction = Extraction(topic="instruction")
            elif snapshot.awaiting_device_reply and UNKNOWN_MODEL.fullmatch(message):
                extraction = Extraction(topic="service")
            else:
                usable_draft = snapshot.draft.model_copy(update=dict.fromkeys(snapshot.pending_fields))
                result = await self.provider.extract(message, history=snapshot.history, draft=usable_draft)
                extraction = Extraction.from_model_output(result)
            return await run_in_threadpool(self._save, snapshot, message, extraction)
        except (AIInvalidResponse, AIRequestRejected, AITimeout, AIUnavailable, ValidationError, SQLAlchemyError) as error:
            await run_in_threadpool(self._finish_failed_message, snapshot)
            if isinstance(error, ValidationError):
                raise AIInvalidResponse from None
            raise

    def _begin_message(self, token: str | None, csrf_token: str | None, message: str, blocked: bool) -> Snapshot:
        with self.sessions.begin() as session:
            client = self._authorize(session, token, csrf_token)
            conversations = ConversationRepository(session)
            conversation = conversations.get_by_id(client.conversation_id)
            if conversation.state == ConversationState.COMPLETED:
                raise ChatConflict("Диалог завершён. Начните новый для следующего обращения.")
            snapshot = _snapshot(client, conversation, tuple(
                ChatTurn(item.role, item.content) for item in conversations.recent_messages(conversation.id, 12)
            ))
            pending = snapshot.pending_fields
            if not blocked:
                corrections = correction_fields(message, snapshot.draft)
                if snapshot.awaiting_device_reply and (
                    model_in_reply(snapshot.draft.device, message) or snapshot.accepts_unknown_model(message)
                ):
                    # A model answer can add detail or leave the known device type in place.
                    corrections.discard("device")
                pending |= corrections
            if not self._advance(session, snapshot, pending):
                raise ChatConflict(CONFLICT)
            self._update_draft(session, snapshot, {}, pending, processing=True)
            return replace(
                snapshot, revision=snapshot.revision + 1, processing=True,
                pending=pending - {"phone"}, phone_needs_correction="phone" in pending,
            )

    def _finish_failed_message(self, snapshot: Snapshot) -> None:
        with self.sessions.begin() as session:
            if self._advance(session, snapshot, snapshot.pending_fields):
                self._update_draft(session, snapshot, {}, snapshot.pending_fields)

    def cancel_processing(self, token: str | None, csrf_token: str | None, revision: int) -> ChatDraftPreview:
        with self.sessions.begin() as session:
            client = self._authorize(session, token, csrf_token)
            conversation = ConversationRepository(session).get_by_id(client.conversation_id)
            snapshot = _snapshot(client, conversation)
            if revision != snapshot.revision or not snapshot.processing:
                raise ChatConflict(CONFLICT)
            # Advance the revision before clearing the flag so an in-flight reply cannot commit.
            if not self._advance(session, snapshot, snapshot.pending_fields):
                raise ChatConflict(CONFLICT)
            self._update_draft(session, snapshot, {}, snapshot.pending_fields)
            return _draft_preview(
                snapshot.draft, snapshot.pending_fields, revision + 1, snapshot.conversation_id,
                model_waived=snapshot.model_waived,
            )

    def edit_draft(
        self, token: str | None, csrf_token: str | None, revision: int, fields: EditableDraft,
    ) -> ChatDraftPreview:
        changes = fields.model_dump(exclude_unset=True)
        if not changes:
            raise ChatDraftInvalid("Укажите хотя бы одно поле для изменения.")
        if changes.get("phone") is not None:
            phone = normalize_phone(changes["phone"])
            if not phone:
                raise ChatDraftInvalid("Укажите корректный контактный телефон.", field="phone")
            changes["phone"] = phone
        if "priority" in changes and changes["priority"] is None:
            changes["priority"] = TicketPriority.UNSPECIFIED
        with self.sessions.begin() as session:
            client = self._authorize(session, token, csrf_token)
            conversations = ConversationRepository(session)
            conversation = conversations.get_by_id(client.conversation_id)
            snapshot = _snapshot(client, conversation)
            if conversation.state != ConversationState.COLLECTING or revision != snapshot.revision or snapshot.processing:
                raise ChatConflict(CONFLICT)
            # Clearing a required field is an explicit withdrawal of its old value.
            pending = (snapshot.pending_fields - changes.keys()) | {
                key for key in REQUIRED if key in changes and changes[key] is None
            }
            if not self._advance(session, snapshot, pending):
                raise ChatConflict(CONFLICT)
            model_waived = snapshot.model_waived or bool(changes.get("device"))
            self._update_draft(session, snapshot, changes, pending, model_waived=model_waived)
            draft = snapshot.draft.model_copy(update=changes)
            return _draft_preview(draft, pending, revision + 1, snapshot.conversation_id, model_waived=model_waived)

    def confirm(self, token: str | None, csrf_token: str | None, revision: int) -> ChatReply:
        with self.sessions.begin() as session:
            client = self._authorize(session, token, csrf_token)
            conversations = ConversationRepository(session)
            conversation = conversations.get_by_id(client.conversation_id)
            if conversation.state == ConversationState.COMPLETED:
                return self._confirmed_retry(session, client, revision)
            snapshot = _snapshot(client, conversation)
            if revision != snapshot.revision or snapshot.processing:
                raise ChatConflict(CONFLICT)
            preview = _draft_preview(snapshot.draft, snapshot.pending_fields, revision, snapshot.conversation_id)
            if preview.missing_fields:
                raise ChatDraftInvalid("Заполните обязательные поля заявки перед подтверждением.")
            data = TicketCreate.model_validate({
                **preview.fields.model_dump(), "conversation_id": snapshot.conversation_id,
            })
            if not self._advance(session, snapshot, snapshot.pending_fields):
                # Another confirmation of this revision may already have committed.
                session.expire_all()
                return self._confirmed_retry(session, client, revision)
            ticket = TicketRepository(session).create(data)
            conversations.update_state(snapshot.conversation_id, ConversationState.COMPLETED)
            reply = self._confirmation(ticket.customer_name, ticket.id)
            conversations.add_message(snapshot.conversation_id, MessageCreate(role=MessageRole.ASSISTANT, content=reply.message))
            return reply

    def _confirmed_retry(self, session: Session, client: ClientChatSession, revision: int) -> ChatReply:
        if client.revision == revision + 1:
            ticket = TicketRepository(session).get_by_conversation_id(client.conversation_id)
            if ticket is not None:
                return self._confirmation(ticket.customer_name, ticket.id)
        raise ChatConflict(CONFLICT)

    @staticmethod
    def _confirmation(name: str, ticket_id: int) -> ChatReply:
        return ChatReply(
            message=f"Спасибо, {name}! Ваша заявка №{ticket_id} принята. "
                    "Сотрудник сервисного центра свяжется с вами по указанному номеру.",
            state=ConversationState.COMPLETED,
            ticket_id=ticket_id,
        )

    def _authorize(self, session: Session, token: str | None, csrf_token: str | None) -> ClientChatSession:
        client = ChatSessionRepository(session).get(hash_session_token(token)) if token else None
        if client is None or csrf_token is None or not compare_digest(
            client.csrf_token.encode(), csrf_token.encode()
        ):
            raise ChatForbidden
        return client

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
        session: Session, snapshot: Snapshot, changes: dict[str, str | None], pending: frozenset[str],
        reply: str = "", *, processing: bool = False, model_waived: bool = False,
    ) -> None:
        ordinary_pending = pending - {"phone"}
        metadata = {}
        if ordinary_pending != snapshot.pending:
            metadata[PENDING_KEY] = sorted(ordinary_pending)
        asked = snapshot.asked | asked_questions(reply)
        if MODEL_QUESTION in reply:
            asked |= {MODEL_QUESTION}
        if asked != snapshot.asked:
            metadata[ASKED_KEY] = sorted(asked)
        if processing != snapshot.processing:
            metadata[PROCESSING_KEY] = True if processing else None
        if model_waived and not snapshot.model_waived:
            metadata[MODEL_WAIVED_KEY] = True
        if changes or metadata:
            ConversationRepository(session).update_draft(
                snapshot.conversation_id, TicketDraft.model_validate(changes), metadata=metadata,
            )

    def _save(self, snapshot: Snapshot, message: str, extraction: Extraction) -> ChatReply:
        pending = snapshot.pending_fields
        changes = {}
        model_waived = snapshot.model_waived
        if extraction.topic == "service":
            changes, pending = merge_grounded(snapshot.draft, snapshot.history, pending, message, extraction)
        elif not INSTRUCTION_OVERRIDE.search(message):
            # A mistaken topic classification cannot re-enable a clearly withdrawn value.
            pending |= correction_fields(message, snapshot.draft)
        reply_topic = extraction.topic
        unknown_model = reply_topic != "instruction" and snapshot.accepts_unknown_model(message)
        if snapshot.awaiting_device_reply and extraction.topic != "instruction":
            model = model_in_reply(snapshot.draft.device, message)
            if model:
                # The answer is grounded entirely in this message and the previously known type.
                changes["device"] = model
                pending -= {"device"}
                reply_topic = "service"
            elif unknown_model:
                # The model can be unknown even though the device type is still valid.
                changes.pop("device", None)
                pending -= {"device"}
        draft = snapshot.draft.model_copy(update=changes)
        if (
            reply_topic != "instruction" and "device" not in pending and generic_device(draft.device)
            and unknown_model
        ):
            model_waived = True
            reply_topic = "service"

        with self.sessions.begin() as session:
            if not self._advance(session, snapshot, pending):
                raise ChatConflict(CONFLICT)
            conversations = ConversationRepository(session)
            conversations.add_message(snapshot.conversation_id, MessageCreate(role=MessageRole.USER, content=message))
            if pending and not INSTRUCTION_OVERRIDE.search(message):
                reply_topic = "service"
            reply = self._reply(snapshot, reply_topic, draft, pending, model_waived=model_waived)
            self._update_draft(session, snapshot, changes, pending, reply.message, model_waived=model_waived)
            conversations.add_message(
                snapshot.conversation_id, MessageCreate(role=MessageRole.ASSISTANT, content=reply.message)
            )
        return reply

    @staticmethod
    def _reply(
        snapshot: Snapshot, topic: str, draft: TicketDraft, pending: frozenset[str], *, model_waived: bool,
    ) -> ChatReply:
        preview = _draft_preview(
            draft, pending, snapshot.revision + 1, snapshot.conversation_id, model_waived=model_waived,
        )
        message = OFF_TOPIC
        if topic == "service":
            missing = sorted(
                preview.missing_fields,
                key=lambda field: (field != "phone" or field not in pending, field not in pending),
            )
            message = next_questions(missing, snapshot.history, snapshot.asked) if missing else REVIEW
            if preview.awaiting_device_model:
                if MODEL_QUESTION not in snapshot.asked:
                    followup = next_questions(missing, snapshot.history, snapshot.asked, limit=1)
                    message = MODEL_QUESTION if followup == WAITING else f"{MODEL_QUESTION} {followup}"
                elif not missing:
                    message = "Если модель неизвестна, можно продолжить оформление без неё."
        return ChatReply(message=message, state=ConversationState.COLLECTING, draft=preview)
