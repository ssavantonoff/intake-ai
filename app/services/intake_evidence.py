import re

from app.models.enums import TicketCategory

# These expressions establish the requested service, not the cause or repairability.
INTENTS = {
    TicketCategory.CONSULTATION: re.compile(
        r"\b(?:консультаци\w*|проконсультируйте|подскажите|сколько\s+(?:это\s+)?стоит|"
        r"во\s+сколько\s+обойд[её]тся|как\s+узнать|цен[ауеы]|стоимость|можно\s+ли|возможно\s+ли|как\s+(?:самому|самой|лучше))\b", re.I
    ),
    TicketCategory.DIAGNOSTICS: re.compile(
        r"\b(?:диагностик\w*|продиагностируйте|посмотр(?:ите|еть)\s*,?\s+почему|(?:выяснить|понять|узнать|определить)\s+(?:в\s+ч[её]м\s+)?причину)\b", re.I
    ),
    TicketCategory.REPAIR: re.compile(
        r"\b(?:ремонт\w*|почин\w*|отремонтиру\w*|замен(?:а|ить|ите)|восстановить|привести\s+в\s+рабочее\s+состояние)\b", re.I
    ),
    TicketCategory.MAINTENANCE: re.compile(
        r"\b(?:обслуживани\w*|профилактик\w*|чистк\w*|почистить|почистите|(?:убрать|удалить)\s+пыль)\b", re.I
    ),
    TicketCategory.OTHER: re.compile(r"\b(?:утилиз\w*|перенос\s+данных|другая\s+услуга)\b", re.I),
}
NEGATION_BEFORE = re.compile(
    r"\b(?:не|без|отказываюсь\s+от)\s+(?:(?:нужн\w*|хочу|надо|хотел\w*\s+бы)\s+)?$", re.I
)
NEGATION_AFTER = re.compile(
    r"^\s+(?:(?:мне|уже|больше)\s+){0,3}не\s+(?:нуж\w*|надо|треб\w*|интересу\w*)\b", re.I
)
CORRECTION = re.compile(
    r"\b(?:поправк\w*|исправл\w*|исправьте|ошиб(?:к\w*|ся|лась)|на\s+самом\s+деле|"
    r"точнее|перепутал[аи]?|поменя(?:ть|йте)|измен(?:ить|ите)|смен(?:ить|ите)|уточн(?:ю|ение)|передумал[аи]?|вместо|замените|"
    r"уберите|удалите|вычеркните|отмен(?:яю|ите|ить)|отказываюсь|отзываю|не\s+записывайте)\b|(?:^|[.!?])\s*нет\s*[,.:]", re.I
)
FIELD_WORDS = {
    "customer_name": re.compile(r"\b(?:имя|зовут|зовите|обращаться|представил\w*)\b", re.I),
    "device": re.compile(r"\b(?:устройств\w*|модел[ьиь]|марк\w*|аппарат\w*)\b", re.I),
    "description": re.compile(r"\b(?:симптом\w*|описани\w*|поломк\w*|неисправност\w*|обстоятельств\w*)\b", re.I),
    "category": re.compile(r"\b(?:цель|услуг\w*|категори\w*|запрос)\b", re.I),
}
RETRACTION = re.compile(
    r"\b(?:неверн\w*|неправильн\w*|ошибочн\w*|"
    r"не\s+(?:мо[йяё]|актуальн\w*|верн\w*|правильн\w*|нуж\w*|тот|та|то|обращайтесь|записывайте|подтверждаю)|"
    r"указан\w*\s+с\s+ошибк\w*|больше\s+не\s+используйте|не\s+соответствует\s+действительности)\b", re.I
)
WITHDRAWAL_COMMAND = re.compile(r"\b(?:уберите|удалите|вычеркните|отмен(?:яю|ите|ить)|отказываюсь|отзываю|не\s+записывайте)\b", re.I)
NAME_CLAIM = re.compile(
    r"\b(?:[Мм]еня\s+зовут|[Зз]овите\s+меня|(?:[Мм]о[её]\s+)?[Ии]мя\s*[:—-]?)\s+"
    r"(?P<name>[А-ЯЁA-Z][а-яёa-z]+(?:[- ][А-ЯЁA-Z][а-яёa-z]+){0,2})(?=$|\s*[,.:;!?])"
)
REQUEST = re.compile(
    r"\b(?:хочу|хотел\w*\s+бы|нуж\w*|надо|прошу|можете|пожалуйста|давайте|"
    r"хотелось\s+бы|интересует|подскажите|сколько|можно\s+ли|возможно\s+ли|стоимость)\b", re.I
)
ACTION = re.compile(
    r"\b(?:проконсультируйте|продиагностируйте|подскажите|почините|отремонтируйте|"
    r"замените|почистите|посмотрите\s*,?\s+почему|(?:выяснить|понять|узнать|определить)\s+(?:в\s+ч[её]м\s+)?причину)\b", re.I
)


def negated_intent(clause: str, category: TicketCategory) -> bool:
    return any(
        NEGATION_BEFORE.search(clause[:match.start()]) or NEGATION_AFTER.match(clause[match.end():])
        for match in INTENTS[category].finditer(clause)
    )


def requested_categories(line: str) -> set[TicketCategory]:
    # In a question about feasibility or price, a named repair is the subject of consultation.
    requested = set()
    for clause in re.split(r"[.!?;\n]+", line):
        explicit = bool(REQUEST.search(clause) or ACTION.search(clause))
        hits = {
            category for category, pattern in INTENTS.items()
            if any(
                (explicit or not clause[:match.start()].strip(" ,:—") and not clause[match.end():].strip(" ,:—"))
                and not NEGATION_BEFORE.search(clause[:match.start()])
                and not NEGATION_AFTER.match(clause[match.end():])
                for match in pattern.finditer(clause)
            )
        }
        if TicketCategory.CONSULTATION in hits and (
            "?" in line or re.search(r"\b(?:можно\s+ли|сколько|стоит|стоимость|подскажите)\b", clause, re.I)
        ):
            hits = {TicketCategory.CONSULTATION}
        requested.update(hits)
    return requested
