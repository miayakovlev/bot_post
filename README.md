# Telegram bot for important email alerts

This bot checks your mailbox via IMAP, detects important unread emails, and sends alerts to your Telegram chat.

## What the bot does

- Connects to your personal email over IMAP (works on mac with iCloud/Gmail/etc.)
- Checks unread emails every few minutes
- Scores email importance by simple signals:
  - keywords in subject/body (`важно`, `urgent`, `invoice`, etc.)
  - sender is in `IMPORTANT_SENDERS`
  - email is flagged in mail client
- Sends Telegram alerts only for emails with score `>= MIN_IMPORTANCE_SCORE`
- Supports Telegram commands:
  - `/start`
  - `/important` (checks important unread emails)
  - `/check` (manual force check)
  - `/sendmail email | subject | text` (send outgoing email)

## 1) Prepare Python environment

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 2) Create Telegram bot and get chat ID

1. Create bot via [@BotFather](https://t.me/BotFather), copy token.
2. Send any message to your bot in Telegram.
3. Open this URL (replace `<TOKEN>`):
   - `https://api.telegram.org/bot<TOKEN>/getUpdates`
4. Find `chat.id` in response JSON.

## 3) Configure environment variables

```bash
cp .env.example .env
```

Then edit `.env`:

- `TELEGRAM_TOKEN` - token from BotFather
- `TELEGRAM_CHAT_ID` - your numeric chat ID
- `IMAP_HOST` - mail IMAP server (iCloud: `imap.mail.me.com`, Gmail: `imap.gmail.com`)
- `IMAP_USER` - your email address/login
- `IMAP_PASSWORD` - app-specific password (recommended), not main account password
- `IMAP_MAILBOX` - usually `INBOX`
- `IMPORTANT_SENDERS` - comma-separated list of priority senders
- `MIN_IMPORTANCE_SCORE` - threshold (1..4, recommended 2)
- `SMTP_HOST` - SMTP server (Gmail: `smtp.gmail.com`)
- `SMTP_PORT` - SMTP port (`465` for SSL)
- `SMTP_USER` - SMTP login
- `SMTP_PASSWORD` - SMTP app password
- `SMTP_FROM` - sender address
- `SMTP_USE_SSL` - `true` or `false` (for Gmail use `true`)

## 4) Run bot

```bash
source venv/bin/activate
python bot.py
```

## Notes

- Keep `.env` private.
- For iCloud and Gmail, use app passwords.
- If token was hardcoded in source before, rotate it in BotFather (`/revoke` and create a new one).

## Sending an email from Telegram

Use command:

```text
/sendmail recipient@example.com | Subject text | Message body
```

Example:

```text
/sendmail test@example.com | Reminder | Please review the document today.
```
