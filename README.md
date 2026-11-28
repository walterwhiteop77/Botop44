# GuardBot – Telegram group management & paid membership bot (Python + MongoDB)

Two cleanly separated systems in one bot:
1. **Worker Restriction Control**: Authorised **workers** log in (Login ID + Secret Key) to temporarily toggle a group's **"Restrict saving content"** ON/OFF (auto-re-enables after 5 minutes, daily OFF unlock limit).
2. **Paid MBBS Subscription System (Amazon Gift Card & Google Play Recharge Code)**: Users tap **Buy Subscription** → select **MBBS 1st / 2nd / 3rd / 4th Year** (each toggleable ON/OFF by admin) → see **Demo** (separate URL per year), **Buy**, and **Choose Payment Method** → select **Amazon Gift Card** or **Google Play Recharge Code** → submit their code (with a separate admin-configurable **"How to Buy"** inline link button for each payment method) → Admins verify in the **Admin Review Channel** → Bot sends a **single-user (1-use) join link** (strict member-only isolation; monthly plans auto-remove on expiry while one-time plans stay lifetime).
3. **Livegram-Style Live Support ("Talk with Admin")**: Users tap **Talk with Admin** (`/support`) to send texts, photos, or files directly to admins; admins simply swipe/reply to any forwarded message (or tap Reply) to answer directly in the user's DM.

## Features
- **MBBS Course Flow, Pricing Panel & Subscriptions**:
  - 4 MBBS Year inline buttons (**MBBS 1st Year** to **MBBS 4th Year**), each individually toggleable ON/OFF, with completely separate per-year Demo links (`/admin` → **📚 MBBS Years & Demo** or `/setdemo 1..4 <url>`) and target group mapping
  - Year view with 3 inline buttons: **🎬 Demo**, **💎 Buy** (Monthly / One-Time), and **💳 Choose Payment Method** (**🎁 Amazon Gift Card** / **💳 Google Play Recharge Code**)
  - Submit Code screen includes a separate payment-method-specific **❓ How to Buy Amazon Gift Card** or **❓ How to Buy Google Play Recharge Code** inline link button configurable via `/admin` → **📝 Texts & Links** or `/setguide <amazon|gpay> <https://...|clear>`
  - Dedicated **Admin Pricing Panel** (`/admin` → **💰 Set Prices** or `/setprice`) to set and toggle prices for **Monthly** (customizable days, default 30d) and **One-Time** (lifetime, no expiry) subscriptions
  - Admin-editable **Start Text**, **Help Text**, **Buy Header**, **Payment Instructions**, **Amazon How-to-Buy Link**, **Google Play How-to-Buy Link**, and **Support Welcome Text** inside `/admin` → **📝 Texts & Links**
  - Dedicated Admin Review Channel (`PAYMENT_CHANNEL_ID` or `/setpaychannel`) with one-tap **✅ Verify & Send Join Link**, **❌ Reject**, and **🚫 Revoke Link & Remove Member** buttons (plus `/revoke <user_id>`), issuing tracked `member_limit=1` links that are revoked immediately on Telegram (`revoke_chat_invite_link`) while kicking the user from the group/channel with immediate effect if already joined
  - Automated expiry analyzer: sends 24h renewal warning DM, revokes unused invite links, and automatically kicks expired monthly members; skips one-time lifetime members safely
- **Livegram-Style Talk with Admin (`/support`)**:
  - Relays user messages & media to Owner/Admin DMs or a dedicated support group (`/setsupportchat` / `SUPPORT_CHAT_ID`)
  - Admins swipe/reply directly to forwarded messages or tap **💬 Reply**, and can block/unblock abusive users
- **Worker Verification & Restriction Toggle**:
  - Verify button → Login ID → Secret Key (auto-deleted, non-blocking bcrypt hash, lockout after 5 wrong tries)
  - Per-group ON/OFF buttons, live Telegram status sync, restart-safe auto-ON timer, helper userbot peer-cache warmup
- **Admin Panel & Group Tools**:
  - Manage workers, admins (owner-only), groups, MBBS years, texts & links, payments, prices, subscribers, live support, helper account, and logs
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
