# GuardBot – Telegram group management bot (Python + MongoDB)

Main feature: authorised **workers** log in to the bot (Login ID + Secret Key) and turn the group's
**"Restrict saving content"** ON/OFF. When a worker turns it OFF, it turns **back ON automatically after 5 minutes**, and each worker can toggle
only **3 times a day**. Admins change all of this from inside the bot (`/admin`).

## Features
- Verify button → Login ID → Secret Key (message auto-deleted, bcrypt-hashed in DB, lockout after 5 wrong tries)
- Login sessions with expiry, optional binding of a worker to one Telegram account (`/bindworker`)
- Per-group ON/OFF buttons, live status & countdown, restart-safe auto-ON timer, case-insensitive Login IDs
- Admin panel: add/disable/delete workers, reset usage, change auto-off time, daily limit, session time,
  warn limit, welcome text, add admins, view groups & logs
- Group tools: /register /status /ban /unban /kick /mute [min] /unmute /warn /unwarn /pin /unpin /del /purge
  /lock /unlock /rules /setrules, welcome messages

## Setup
1. Create a bot with @BotFather → `BOT_TOKEN`. Get `API_ID`/`API_HASH` from https://my.telegram.org.
2. Create a free MongoDB Atlas cluster → `MONGO_URI` (allow access from 0.0.0.0/0).
3. Put your Telegram user ID (get it from @userinfobot) in `OWNER_IDS`.
4. Copy `.env.example` to `.env` and fill it in.
5. Add the bot to your group as **admin** with "Change group info", "Ban users", "Delete messages", "Pin messages".
   Send `/register` in the group.
6. In DM with the bot: `/admin` → **Add worker** → `worker1 MySecret123 Rahul`.
7. The worker opens the bot → **Verify** → enters `worker1` → `MySecret123` → taps ON/OFF.

## Helper account (required for the restriction toggle)
Telegram bots cannot change "Restrict saving content", so a normal (spare) Telegram account does it:
1. `/admin` → **🤖 Helper account** (or `/userbot`) → **Login helper account**.
2. Send its phone number (`+91...`), then the login code **with spaces** (`1 2 3 4 5`), then the 2FA password if it has one.
3. Tap **Add helper as admin in all groups** (the bot needs the "Add new admins" right). New groups do this on `/register`.
The session is saved in MongoDB and restored automatically after restarts. `SESSION_STRING` env still works as an alternative.

## Run
- **VPS / local:** `pip install -r requirements.txt && python -m bot`
- **Render:** New → Web Service from this repo (Docker). Add env vars. Health check `/`.
- **Koyeb:** Deploy from GitHub with the Dockerfile, set env vars, port 8080.
- **Heroku-style hosts:** `Procfile` included (`worker: python -m bot`).

Bot uses long polling, so no webhook setup is needed. Keep one instance running only.
