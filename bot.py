import email
import imaplib
import json
import logging
import os
import smtplib
from dataclasses import dataclass
from email.header import decode_header
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes

load_dotenv()

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

IMPORTANT_KEYWORDS = {
    "важно",
    "important",
    "срочно",
    "urgent",
    "critical",
    "deadline",
    "дедлайн",
    "invoice",
    "счет",
    "оплата",
    "payment",
    "security",
    "пароль",
    "password",
    "verify",
}


@dataclass
class Settings:
    telegram_token: str
    telegram_chat_id: int
    check_interval_seconds: int
    min_importance_score: int
    imap_host: str
    imap_port: int
    imap_user: str
    imap_password: str
    imap_mailbox: str
    important_senders: set[str]
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    smtp_from: str
    smtp_use_ssl: bool
    seen_messages_file: Path


def load_settings() -> Settings:
    telegram_token = os.getenv("TELEGRAM_TOKEN", "").strip()
    chat_id_raw = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not telegram_token:
        raise ValueError("TELEGRAM_TOKEN не задан в .env")
    if not chat_id_raw:
        raise ValueError("TELEGRAM_CHAT_ID не задан в .env")

    imap_host = os.getenv("IMAP_HOST", "").strip()
    imap_user = os.getenv("IMAP_USER", "").strip()
    imap_password = os.getenv("IMAP_PASSWORD", "").strip()
    if not imap_host or not imap_user or not imap_password:
        raise ValueError("IMAP_HOST, IMAP_USER и IMAP_PASSWORD должны быть заданы в .env")

    try:
        telegram_chat_id = int(chat_id_raw)
    except ValueError as error:
        raise ValueError("TELEGRAM_CHAT_ID должен быть числом") from error

    senders = {
        sender.strip().lower()
        for sender in os.getenv("IMPORTANT_SENDERS", "").split(",")
        if sender.strip()
    }

    smtp_password_raw = os.getenv("SMTP_PASSWORD", "").strip() or imap_password
    imap_password_normalized = normalize_app_password(imap_password)
    smtp_password_normalized = normalize_app_password(smtp_password_raw)

    return Settings(
        telegram_token=telegram_token,
        telegram_chat_id=telegram_chat_id,
        check_interval_seconds=int(os.getenv("CHECK_INTERVAL_SECONDS", "300")),
        min_importance_score=int(os.getenv("MIN_IMPORTANCE_SCORE", "2")),
        imap_host=imap_host,
        imap_port=int(os.getenv("IMAP_PORT", "993")),
        imap_user=imap_user,
        imap_password=imap_password_normalized,
        imap_mailbox=os.getenv("IMAP_MAILBOX", "INBOX"),
        important_senders=senders,
        smtp_host=os.getenv("SMTP_HOST", "").strip() or imap_host,
        smtp_port=int(os.getenv("SMTP_PORT", "465")),
        smtp_user=os.getenv("SMTP_USER", "").strip() or imap_user,
        smtp_password=smtp_password_normalized,
        smtp_from=os.getenv("SMTP_FROM", "").strip() or imap_user,
        smtp_use_ssl=os.getenv("SMTP_USE_SSL", "true").strip().lower() in {"1", "true", "yes"},
        seen_messages_file=Path(os.getenv("SEEN_MESSAGES_FILE", "seen_messages.json")),
    )


def load_seen_messages(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except json.JSONDecodeError:
        logger.warning("Файл %s поврежден, начинаю с пустого состояния", path)
    return {}


def save_seen_messages(path: Path, seen_messages: dict[str, str]) -> None:
    path.write_text(json.dumps(seen_messages, ensure_ascii=False, indent=2), encoding="utf-8")


def decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    chunks: list[str] = []
    for part, encoding in decode_header(value):
        if isinstance(part, bytes):
            chunks.append(part.decode(encoding or "utf-8", errors="replace"))
        else:
            chunks.append(part)
    return "".join(chunks)


def normalize_app_password(value: str) -> str:
    compact = value.replace(" ", "")
    if len(compact) == 16 and len(value) >= 16:
        return compact
    return value


def extract_plain_text(msg: email.message.Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            if content_type == "text/plain" and "attachment" not in (part.get("Content-Disposition") or ""):
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                return payload.decode(charset, errors="replace")
        return ""
    payload = msg.get_payload(decode=True) or b""
    charset = msg.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace")


def email_importance_score(
    subject: str,
    sender: str,
    body_text: str,
    flags: set[str],
    settings: Settings,
) -> int:
    score = 0
    subject_l = subject.lower()
    body_l = body_text.lower()
    sender_l = sender.lower()
    text_blob = f"{subject_l} {body_l}"

    if any(word in text_blob for word in IMPORTANT_KEYWORDS):
        score += 1
    if any(s in sender_l for s in settings.important_senders):
        score += 2
    if "\\Flagged" in flags:
        score += 2
    if "re:" not in subject_l and "fwd:" not in subject_l:
        score += 1

    return score


def format_message(subject: str, sender: str, score: int) -> str:
    return (
        "Важное письмо:\n"
        f"От: {sender or 'Неизвестный отправитель'}\n"
        f"Тема: {subject or 'Без темы'}\n"
        f"Оценка важности: {score}"
    )


def send_email_via_smtp(
    settings: Settings,
    recipient: str,
    subject: str,
    body: str,
) -> None:
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(body)

    errors: list[str] = []
    attempts = [
        (settings.smtp_host, settings.smtp_port, settings.smtp_use_ssl),
        ("smtp.gmail.com", 587, False),
    ]

    for host, port, use_ssl in attempts:
        try:
            if use_ssl:
                with smtplib.SMTP_SSL(host, port, timeout=45) as smtp:
                    smtp.login(settings.smtp_user, settings.smtp_password)
                    smtp.send_message(message)
                    return
            else:
                with smtplib.SMTP(host, port, timeout=45) as smtp:
                    smtp.ehlo()
                    smtp.starttls()
                    smtp.ehlo()
                    smtp.login(settings.smtp_user, settings.smtp_password)
                    smtp.send_message(message)
                    return
        except Exception as error:  # noqa: BLE001
            errors.append(f"{host}:{port} ({'SSL' if use_ssl else 'STARTTLS'}) -> {error}")

    raise RuntimeError("SMTP send failed; attempts: " + " | ".join(errors))


def fetch_important_unseen_emails(
    settings: Settings,
    seen_messages: dict[str, str],
    limit: int = 30,
) -> list[tuple[str, str, str, int]]:
    important: list[tuple[str, str, str, int]] = []
    mailbox_key = settings.imap_mailbox
    last_uid = int(seen_messages.get(mailbox_key, "0"))
    highest_uid = last_uid

    with imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port) as mail:
        mail.login(settings.imap_user, settings.imap_password)
        status, _ = mail.select(settings.imap_mailbox, readonly=True)
        if status != "OK":
            raise RuntimeError(f"Не удалось открыть mailbox {settings.imap_mailbox}")

        status, data = mail.uid("SEARCH", None, f"(UID {last_uid + 1}:* UNSEEN)")
        if status != "OK":
            raise RuntimeError("Не удалось получить список писем")

        uids = data[0].split()
        if not uids:
            return []

        for uid_bytes in uids[-limit:]:
            uid = uid_bytes.decode("utf-8")
            uid_num = int(uid)
            if uid_num > highest_uid:
                highest_uid = uid_num

            status, fetched = mail.uid("FETCH", uid, "(RFC822 FLAGS)")
            if status != "OK" or not fetched or fetched[0] is None:
                continue

            raw_email = fetched[0][1]
            meta = fetched[0][0].decode("utf-8", errors="ignore")
            flags: set[str] = set()
            if "FLAGS (" in meta:
                flag_block = meta.split("FLAGS (", 1)[1].split(")", 1)[0]
                flags = set(flag_block.split())

            msg = email.message_from_bytes(raw_email)
            subject = decode_mime_header(msg.get("Subject"))
            sender = decode_mime_header(msg.get("From"))
            body_text = extract_plain_text(msg)[:5000]

            score = email_importance_score(subject, sender, body_text, flags, settings)
            if score >= settings.min_importance_score:
                important.append((uid, subject, sender, score))

    seen_messages[mailbox_key] = str(highest_uid)
    return important


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Я подключен к почте по IMAP и буду присылать важные письма.\n"
        "Команды:\n"
        "/important - проверить важные непрочитанные письма\n"
        "/check - принудительная проверка\n"
        "/sendmail email | тема | текст - отправить письмо"
    )


async def send_important(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    seen_messages: dict[str, str] = context.application.bot_data["seen_messages"]

    try:
        important = fetch_important_unseen_emails(settings, seen_messages, limit=30)
        save_seen_messages(settings.seen_messages_file, seen_messages)
    except Exception as error:  # noqa: BLE001
        logger.exception("Mail check failed")
        await update.message.reply_text(f"Ошибка проверки почты: {error}")
        return

    if not important:
        await update.message.reply_text("Новых важных писем не найдено.")
        return

    lines = ["Найдены важные письма:"]
    for _, subject, sender, score in important[:10]:
        lines.append(f"- [{score}] {subject or 'Без темы'} ({sender or 'Неизвестно'})")
    await update.message.reply_text("\n".join(lines))


async def important(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_important(update, context)


async def check(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await send_important(update, context)


async def sendmail(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    chat_id = update.effective_chat.id if update.effective_chat else None
    if chat_id != settings.telegram_chat_id:
        await update.message.reply_text("Отправка писем разрешена только владельцу бота.")
        return

    payload = " ".join(context.args).strip()
    parts = [part.strip() for part in payload.split("|", 2)]
    if len(parts) != 3 or not all(parts):
        await update.message.reply_text(
            "Формат: /sendmail email@example.com | Тема письма | Текст письма"
        )
        return

    recipient, subject, body = parts
    try:
        send_email_via_smtp(settings, recipient=recipient, subject=subject, body=body)
    except Exception as error:  # noqa: BLE001
        logger.exception("SMTP send failed")
        await update.message.reply_text(f"Не удалось отправить письмо: {error}")
        return

    await update.message.reply_text(f"Письмо отправлено на {recipient}")


async def periodic_mail_check(context: ContextTypes.DEFAULT_TYPE) -> None:
    settings: Settings = context.application.bot_data["settings"]
    seen_messages: dict[str, str] = context.application.bot_data["seen_messages"]

    try:
        important = fetch_important_unseen_emails(settings, seen_messages, limit=50)
        if important:
            for _, subject, sender, score in important:
                await context.bot.send_message(
                    chat_id=settings.telegram_chat_id,
                    text=format_message(subject, sender, score),
                )
            logger.info("Sent %d important email notifications", len(important))
        save_seen_messages(settings.seen_messages_file, seen_messages)
    except Exception:  # noqa: BLE001
        logger.exception("Background mail check failed")


def main() -> None:
    settings = load_settings()
    app = ApplicationBuilder().token(settings.telegram_token).build()

    app.bot_data["settings"] = settings
    app.bot_data["seen_messages"] = load_seen_messages(settings.seen_messages_file)

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("important", important))
    app.add_handler(CommandHandler("check", check))
    app.add_handler(CommandHandler("sendmail", sendmail))
    app.job_queue.run_repeating(periodic_mail_check, interval=settings.check_interval_seconds, first=10)

    logger.info("Email Telegram bot started")
    app.run_polling()


if __name__ == "__main__":
    main()
