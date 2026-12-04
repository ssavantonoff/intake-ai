import re
from dataclasses import dataclass
from hmac import compare_digest

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.ai.provider import AIInvalidResponse, AIProvider, ChatTurn, Extraction
from app.models import ClientChatSession
from app.models.enums import ConversationState, MessageRole, TicketPriority
from app.repositories.chat_sessions import ChatSessionRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.tickets import TicketRepository
from app.schemas.chat import ChatHistory, ChatMessageRead, ChatReply, MessageCreate
from app.schemas.ticket import TicketCreate, TicketDraft
from app.security import generate_token, hash_session_token
from app.services.device_names import device_from_quote, quoted_device
from app.services.phone import mentions_phone_correction, normalize_phone, phone_is_quoted
from app.services.urgency import read_priority

QUESTIONS = {
    "device": "Какое устройство требует обслуживания?",
    "description": "Что произошло с устройством и как проявляется неисправность?",
    "customer_name": "Как к вам обращаться?",
    "phone": "Укажите контактный телефон, например +7 (900) 123-45-67.",
    "category": "Вам нужен ремонт, диагностика, обслуживание, консультация или другой вид помощи?",
}
OFF_TOPIC = "Я могу помочь с заявкой в сервисный центр. Расскажите, с чем нужна помощь."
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
            result = await self.provider.extract(message, history=snapshot.history, draft=snapshot.draft)
            try:
                extraction = Extraction.from_model_output(result)
            except ValidationError:
                raise AIInvalidResponse from None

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
                history=tuple(
                    ChatTurn(item.role, item.content)
                    for item in conversations.recent_messages(conversation.id, 12)
                ),
            )

    def _save(self, snapshot: Snapshot, message: str, extraction: Extraction) -> ChatReply:
        phone_needs_correction = snapshot.phone_needs_correction
        changes = {}
        if extraction.topic == "service":
            changes, phone_needs_correction = merge_extraction(snapshot, message, extraction)
        draft = snapshot.draft.model_copy(update=changes)

        with self.sessions.begin() as session:
            if not ChatSessionRepository(session).advance(
                token_hash=snapshot.token_hash,
                conversation_id=snapshot.conversation_id,
                revision=snapshot.revision,
                phone_needs_correction=phone_needs_correction,
            ):
                raise ChatConflict(CONFLICT)
            conversations = ConversationRepository(session)
            if changes:
                conversations.update_draft(snapshot.conversation_id, TicketDraft.model_validate(changes))
            conversations.add_message(snapshot.conversation_id, MessageCreate(role=MessageRole.USER, content=message))
            reply = self._reply(session, snapshot, extraction.topic, draft, phone_needs_correction)
            conversations.add_message(
                snapshot.conversation_id, MessageCreate(role=MessageRole.ASSISTANT, content=reply.message)
            )
        return reply

    def _reply(
        self, session: Session, snapshot: Snapshot, topic: str, draft: TicketDraft, phone_needs_correction: bool
    ) -> ChatReply:
        if topic != "service":
            return ChatReply(message=OFF_TOPIC, state=ConversationState.COLLECTING)

        phone = normalize_phone(draft.phone or "")
        missing = [field for field in QUESTIONS if not (phone if field == "phone" else getattr(draft, field))]
        if phone_needs_correction:
            missing = ["phone", *(field for field in missing if field != "phone")]
        if missing:
            question = " ".join(QUESTIONS[field] for field in missing[:2])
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


def merge_extraction(
    snapshot: Snapshot, message: str, extraction: Extraction
) -> tuple[dict[str, str], bool]:
    draft = snapshot.draft
    changes: dict[str, str] = {}
    name = extraction.customer_name
    if name and name.quote in message and name.value.casefold() in name.quote.casefold() and (
        draft.customer_name is None or name.correction
    ):
        changes["customer_name"] = name.value

    device = extraction.device
    if device and device.quote in message and (draft.device is None or device.correction):
        wording = quoted_device(device.value, device.quote)
        if wording is not None:
            changes["device"] = wording
    evidence = extraction.device_evidence
    if evidence and (draft.device is None or evidence.correction):
        wording = device_from_quote(evidence.quote, message)
        if wording is not None:
            changes["device"] = wording

    phone = extraction.phone
    correction_requested = extraction.phone_correction_pending or mentions_phone_correction(message) or bool(
        phone and phone.correction
    )
    needs_phone = snapshot.phone_needs_correction or correction_requested
    if phone and (draft.phone is None or needs_phone or phone.correction):
        canonical = normalize_phone(phone.value)
        quote_present = phone.quote in message
        repeats_old = correction_requested and canonical == draft.phone and normalize_phone(message) != canonical
        if canonical and quote_present and phone_is_quoted(canonical, phone.quote) and not repeats_old:
            changes["phone"] = canonical
            needs_phone = False
        elif phone.correction or quote_present:
            needs_phone = True

    description = extraction.description
    if description and description.quote in message:
        if not draft.description or description.correction:
            changes["description"] = description.quote
        elif description.quote.casefold() not in draft.description.casefold():
            combined = f"{draft.description}\n{description.quote}"
            if len(combined) <= 5000:
                changes["description"] = combined

    category = extraction.category
    if category and (
        category.quote in message or category.quote in (draft.description or "")
    ) and (draft.category is None or (category.correction and category.quote in message)):
        changes["category"] = category.value

    stated_priority = read_priority(message)
    if stated_priority.value is not None:
        changes["priority"] = stated_priority.value
    elif not stated_priority.ambiguous:
        priority = extraction.priority
        if priority and priority.quote in message and (
            draft.priority in (None, TicketPriority.UNSPECIFIED) or priority.correction
        ):
            changes["priority"] = priority.value

    return changes, needs_phone
