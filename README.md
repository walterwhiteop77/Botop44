# GuardBot – Telegram group management & paid membership bot (Python + MongoDB)

Two cleanly separated systems in one bot:
1. **Worker Restriction Control**: Authorised **workers** log in (Login ID + Secret Key) to temporarily toggle a group's **"Restrict saving content"** ON/OFF (auto-re-enables after 5 minutes, daily OFF unlock limit).
2. **Paid Monthly & One-Time Membership (Google Pay Recharge Code & Amazon Gift Card)**: Regular users submit a redeem code via `/buy` or **Buy Membership** → Admins set **Monthly** and **One-Time (Lifetime)** prices in `/admin` → **💰 Set Prices** (`/setprice`) and verify codes in a dedicated **Admin Review Channel** → Bot sends a **single-user (1-use) join link** → Bot tracks monthly durations and **automatically removes expired monthly members** while keeping one-time lifetime members active. Paid members get **member-only group access** and never receive worker or admin privileges.

## Features
- **Payments, Pricing Panel & Subscriptions**:
  - Dedicated **Admin Pricing Panel** (`/admin` → **💰 Set Prices** or `/setprice`) to set and toggle prices for **Monthly Subscription** (customizable days, default 30d) and **One-Time Subscription** (lifetime access, no expiry), plus custom extra plans
  - Supports **Google Pay Recharge Code** and **Amazon Gift Card**
  - Duplicate-code protection + immediate deletion of user's code message
  - Dedicated Admin Review Channel (`PAYMENT_CHANNEL_ID` or `/setpaychannel`) with one-tap **✅ Verify & Send Join Link** and **❌ Reject** buttons
  - Issues true single-user (`member_limit=1`), 24h expiring invite links
  - Strict role isolation: subscribers are regular group members only (cannot access Worker Verify or `/admin`)
  - Automated expiry analyzer: sends 24h renewal warning DM and automatically kicks expired monthly members (allowing rejoin upon renewal); skips one-time lifetime members safely
- **Worker Verification & Restriction Toggle**:
  - Verify button → Login ID → Secret Key (auto-deleted, non-blocking bcrypt hash, lockout after 5 wrong tries)
  - Per-group ON/OFF buttons, live Telegram status sync, restart-safe auto-ON timer, helper userbot peer-cache warmup
- **Admin Panel & Group Tools**:
  - Manage workers, admins (owner-only), groups, payments, plans, subscribers, helper account, and logs
  - Group commands: `/register`, `/status`, `/ban`, `/unban`, `/kick`, `/mute [min]`, `/unmute`, `/warn`, `/unwarn`, `/pin`, `/unpin`, `/del`, `/purge`, `/lock`, `/unlock`, `/rules`, `/setrules`, welcome messages

## Setup
1. Create a bot with @BotFather → `BOT_TOKEN`. Get `API_ID`/`API_HASH` from https://my.telegram.org.
2. Create a free MongoDB Atlas cluster → `MONGO_URI` (allow access from `0.0.0.0/0`).
3. Put your Telegram user ID (from @userinfobot) in `OWNER_IDS`.
4. Copy `.env.example` to `.env` and fill it in.
5. Add the bot to your target group(s) as **admin** with **Change group info**, **Ban users**, **Delete messages**, **Pin messages**, **Invite users via link**, and **Add new admins**. Send `/register` in the group.
6. Create a private **Admin Review Channel**, add the bot as admin (with Post/Edit messages), and either set `PAYMENT_CHANNEL_ID` in `.env` or run `/setpaychannel` inside the channel (or set it via `/admin` → **Payments & Subscriptions**).
7. Set up your helper userbot in `/admin` → **🤖 Helper account** (`/userbot`).

## Run
- **VPS / local:** `pip install -r requirements.txt && python -m bot`
- **Render:** New → Web Service from this repo (Docker). Add env vars. Health check `/health`. (On free tier, ping `/health` every ~10 min to keep polling & expiry checks active.)
- **Koyeb:** Deploy from GitHub with the Dockerfile, set env vars, port `8080`.
- **Heroku-style hosts:** `Procfile` included (`worker: python -m bot`).
