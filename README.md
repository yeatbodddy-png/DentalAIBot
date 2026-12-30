# 🦷 Dental Clinic AI Assistant Bot (`DentalBot`)

A full-featured commercial Telegram bot for a dental clinic in Almaty, powered by Artificial Intelligence (Groq API), vector knowledge base retrieval (RAG via ChromaDB), a dual-mode scheduling engine (rolling local SQLite schedule + 1C/CRM integration layer), end-to-end `async/await` concurrency, automated 24-hour patient appointment reminders, self-service rescheduling and cancellation, pre-visit triage/anamnesis, anti-spam & rate-limiting guards, configurable guest amenities, owner analytics with CSV export, multimodality (text, images, voice messages), a smart pricing calculator in Kazakhstani Tenge (₸), interactive paginated online booking, white-label clinic configuration, encrypted personal data storage, and a protected reception admin dashboard.

> **Language:** English | [🇷🇺 Русская версия](README_RU.md)

---

## 🚀 Key Features

- **⚡ Full Asynchronous Architecture (`async/await`) & Instant First Response:** Message handlers, database operations, CRM/schedule synchronization, the background notification scheduler, analytics tracking, and Telegram polling are built entirely on `asyncio` coroutines. Blocking calls to Groq and vector search are offloaded to background threads (`run_in_executor`), while startup warmup (`warmup_ai_services`) preloads embeddings and the search index—ensuring fast responses right from the user's very first message without cold-start delays.
- **🤝 Empathetic AI Acting Like a Real Clinic Receptionist:** Rather than giving generic or robotic replies, the bot communicates warmly, attentively, and to the point—just like an experienced reception specialist and dental consultant of the clinic. It understands procedures, reassures anxious patients, and strictly follows business guardrails: bookings are only processed via the interactive keyboard ("📅 Записаться"), raw schedule dumps are prevented in chat, and requests for discounts, promotions, or special terms are routed directly to reception with the clinic's phone number.
- **🏢 Quick White-Label Clinic Setup (`.env` & Amenities Config):** Clinic name, city, address, working hours, reception phone number, and schedule backend are configurable via environment variables (`CLINIC_NAME`, `CLINIC_CITY`, `CLINIC_ADDRESS`, `CLINIC_WORK_HOURS`, `CLINIC_PHONE`, `SCHEDULE_BACKEND`, `LOCAL_SCHEDULE_DB`), while guest amenities (`CLIENT_AMENITIES` in `dental_data.py`: parking, Wi-Fi, coffee/tea, payment methods, kids zone) are injected strictly into the AI prompt via `build_amenities_prompt_block()` to prevent hallucinated perks.
- **🧠 Context-Aware Dual Personas:** Seamless switching between **Administrator** (pricing consultations, cost estimates, booking guidance) and **Doctor-Consultant** (expert medical recommendations and treatment cost orientation).
- **🔍 Retrieval-Augmented Generation (RAG):** Pulls relevant clinic and service details from a local **ChromaDB** vector store with startup warmup, thread-safe initialization, and timeout protection.
- **🧮 Smart Cost Estimator:** Knows the clinic's exact price list in **Kazakhstani Tenge (₸)** and automatically calculates combined estimates for multi-procedure treatment plans.
- **📍 Localization & Almaty Timezone (`GMT+5` / `Asia/Almaty`):** Tailored to the clinic's physical location in **Almaty** and anchored to `Asia/Almaty` (`+05:00`) for visit timestamps, 24-hour background reminders, analytics filtering, AI time context, rolling schedule windows, and 1C/CRM requests—regardless of the host machine's system timezone.
- **🔐 Personal Data Encryption, Consent & Clean Logs:**
  - Sensitive patient fields (`patient_info` and `phone`) in the `appointments` table are encrypted in `clinic.db` using `cryptography.fernet` with `DB_ENCRYPTION_KEY` from `.env` (with a startup check/warning if unset) and decrypted on read while preserving backward compatibility with legacy rows.
  - Explicit personal data processing consent is shown before phone submission, phone numbers are validated (`SpamGuard.normalize_phone`), and console logs mask phone numbers via `mask_phone`.
- **🛡️ Anti-Spam & Abuse Protection (`anti_spam.py`):** Multi-tier `SpamGuard` with burst protection, per-minute AI/booking rate limits, temporary cooldown bans on repeated strikes, active booking caps, phone format validation, and admin-only isolation (`_is_admin`).
- **📋 Interactive Service Catalog:** Sends a `.webp` price list graphic paired with a structured breakdown of service categories.
- **📅 Interactive Online Booking, Rolling Weekly Schedule & 1C / CRM Integration:**
  - **Rolling 7-Day Schedule (`local_schedule.py`):** Computes dates dynamically from `Asia/Almaty` today (`+0` to `+6` days) so weeks roll forward automatically without stale dates, filters out past hours on the current day, atomically reserves slots via `BEGIN IMMEDIATE` and a partial unique index on active statuses, releases slots on cancel/reschedule, and prunes old records (`cleanup_old_records`).
  - **Pre-Visit Triage / Anamnesis:** Captures visit goal (acute pain, planned checkup/treatment, consultation) and optional allergies, pregnancy, or medical notes before requesting the phone number, storing them in `clinic.db` and forwarding them to admins.
  - **Patient Self-Service Reschedule & Cancel:** In **«📋 Мои записи»**, patients can cancel an appointment or reschedule to another open slot with automatic slot release/re-lock, backend sync (`sync_reschedule_booking_in_crm` / `sync_cancel_booking_in_crm`), and admin notifications.
  - **Dual Backend Connector (`crm_service.py`):** Supports `SCHEDULE_BACKEND=local` (default SQLite rolling schedule in `bot_database.db`) and `SCHEDULE_BACKEND=crm` (external 1C/MIS with paginated doctors, live slots, optional `none`/`basic`/`bearer` auth, `Asia/Almaty` metadata, and retries on transient `500`/`502`/`503`/`504` errors, bundled with `mock_1c_server.py`).
  - **One-Tap Contact Collection:** Collects patient phone numbers effortlessly via Telegram's `request_contact` button or numeric input.
  - **Double-Booking Protection:** Booked slots are locked atomically via `asyncio.Lock` and `PRAGMA busy_timeout` in SQLite, guarded against duplicate active bookings per user/slot, and checked against `409 Conflict` in CRM.
- **⏰ Downtime-Safe 24-Hour Appointment Reminders:** A background worker (`reminder_24h_worker`) checks upcoming active visits in `clinic.db` using Almaty time (`GMT+5`). When within the 24-hour window, it sends a reminder and sets `reminded_24h = 1`; if the bot was offline and a visit is already past/stale, it marks `reminded_24h = -1` (`mark_24h_missed`) to prevent old reminder spam on startup.
- **📊 Owner Analytics & CSV Export:** Tracks funnel events (`bot_start`, `ai_price_question` by service topic, `booking_started`, `slot_selected`, `booking_completed`) and provides an owner dashboard in `/admin` with period filters (**7 days**, **30 days**, **All time**), conversion metrics, top requested services, top doctors, and Excel-ready CSV export (`;` delimiter, UTF-8 BOM, masked phones).
- **🔒 Reception Admin Dashboard & Ops Alerts:**
  - Hidden `/admin` command restricted to authorized clinic staff via `ADMIN_IDS`, plus a 7-day slot manager (`schedule_handlers.py`) to block walk-in slots (`held_walkin`) or release them.
  - Lists active bookings with patient names, `@username` handles, phone numbers, and triage notes, with one-click cancellation that releases the slot, syncs with the schedule/CRM backend, and notifies the patient.
  - Operational alerts (`send_ops_alert` with cooldown) notify admins on critical worker, polling, or Groq outage errors.
- **🎤 Voice Message Support (Whisper):** Transcribes audio messages using Groq's `whisper-large-v3-turbo` model with speech quality checks and a graceful fallback to text input when audio is unclear.
- **🧹 Memory Management:** Clears conversation context within the current persona via `/reset`.
- **🛡️ Resilient Delivery & Failover:** Expanded token budget to prevent mid-sentence cutoffs, safe delivery of long replies with plain-text fallback if Telegram rejects Markdown formatting, generation timeouts, and automatic failover across backup Groq models during delays or rate limits.

---

## 🧪 Reliability & Stress Testing

The system has been verified under realistic commercial stress scenarios with zero critical crashes, database corruption, or lost appointments:

- **Slot Race Condition Protection:** When multiple users attempt to book the exact same doctor slot simultaneously, only one booking succeeds in `clinic.db` and `bot_database.db` while duplicates are rejected atomically and blocked by `409 Conflict` in 1C—with zero `database is locked` errors.
- **1C Latency & `500`/`503` Fault Tolerance:** Under simulated 6-second 1C delays and `500`/`503` server errors, the bot remains responsive, continues answering other patients in parallel, and retries transient CRM failures gracefully.
- **Extended Multi-Turn Sessions (18+ Messages):** Maintains conversational coherence across persona switches (`👩‍⚕️ Администратор` ↔ `🦷 Doctor-Consultant`), accurately computes multi-item Tenge (₸) estimates, and strictly enforces clinic guardrails.
- **Concurrent Patient Load (10 Simultaneous Users):** Handles parallel patient inquiries reliably through automatic Groq model failover; for peak commercial traffic (20+ simultaneous requests per minute), capacity scales seamlessly by upgrading to Groq's paid `Developer tier` (higher TPM/RPM limits) with zero code changes required.

---

## 🛠 Tech Stack

- **Language:** Python 3.10+ (`asyncio`, `async/await`, `zoneinfo` with `Asia/Almaty`)
- **Security & Encryption:** `cryptography` (`Fernet`) — encrypts sensitive fields (`patient_info`, `phone`) before storing in `clinic.db` using `DB_ENCRYPTION_KEY` from `.env`, plus phone masking (`mask_phone`), phone validation, and `SpamGuard` rate limiting.
- **Databases & Vector Search:**
  - **SQLite (`aiosqlite`)** (`clinic.db` & `bot_database.db`) — non-blocking storage for appointments, encrypted patient/phone data, visit timestamps (`appointment_dt`), triage (`anamnesis`), booking status (`status`), reminder states (`reminded_24h`), funnel events (`analytics_events`), rolling specialist schedules, and slot locks with `asyncio.Lock`, `PRAGMA busy_timeout`, `WAL` mode, and `AUTOINCREMENT`.
  - **ChromaDB** + `sentence-transformers` (`all-MiniLM-L6-v2`) — local vector knowledge base for RAG retrieval with thread-safe initialization.
- **Integration & APIs:**
  - `aiohttp` — asynchronous HTTP client with session pooling, optional auth, `Asia/Almaty` (`+05:00`) timezone headers/parameters, and retry logic for two-way 1C/CRM synchronization.
  - `FastAPI` + `Uvicorn` (`mock_1c_server.py`) — optional local 1C simulator for testing `SCHEDULE_BACKEND=crm`, doctor pagination, live availability slots, and `409` booking conflicts.
- **Libraries:**
  - `pyTelegramBotAPI` (`AsyncTeleBot`) — asynchronous Telegram bot framework, inline keyboards, and access control.
  - `Groq API` — LLMs (`llama-3.3-70b`, `openai/gpt-oss-20b`, `qwen/...`, `llama-...`) and `whisper-large-v3-turbo` for speech-to-text.
  - `python-dotenv` — secure environment variable management.

---

## 📂 Project Structure

```text
DentalBot/
│
├── main.py             # Entry point, AI service warmup, downtime-safe 24h reminder worker (GMT+5), ops alerts, and polling
├── handlers.py         # Async handlers for commands, pagination, triage, booking, reschedule/cancel, voice, text, analytics, and /admin
├── schedule_handlers.py# 7-day specialist/day/slot picker and admin walk-in slot blocking/releasing callbacks
├── local_schedule.py   # Rolling Asia/Almaty schedule engine (specialists, weekly templates, atomic reservations, cleanup)
├── anti_spam.py        # Multi-tier rate limiting, temporary cooldown bans, and phone normalization guard
├── analytics_service.py# Funnel tracking, service topic detection, owner metrics (7d/30d/all-time), and Excel CSV export
├── ai_service.py       # Groq API integration, warmup, model timeout/failover, amenities injection, RAG, and vision analysis
├── rag_service.py      # Thread-safe ChromaDB initialization and vector knowledge search
├── crm_service.py      # Dual-backend scheduling layer (local SQLite rolling schedule or 1C/CRM HTTP sync with retries)
├── mock_1c_server.py   # Optional local 1C simulator (50 doctors, live slots, 409 conflict validation)
├── database.py         # Async SQLite manager via aiosqlite with Fernet PII encryption, triage, statuses, reminders, and slot locks
├── dental_data.py      # Clinic knowledge base (white-label clinic info, CLIENT_AMENITIES config, price list, working hours)
├── utils.py            # Almaty timezone helpers (GMT+5), safe async message delivery, and utilities
├── config.py           # White-label clinic config, API keys, admin IDs, and persona system prompts with business guardrails
├── photos/             # Media assets (service price list in .webp format)
├── chroma_db/          # Local ChromaDB vector storage (auto-generated)
├── clinic.db           # Primary SQLite DB with encrypted PII, bookings, and analytics events (auto-generated)
├── bot_database.db     # Local rolling schedule SQLite DB when SCHEDULE_BACKEND=local (auto-generated)
├── .env.example        # Environment variables template
└── .gitignore          # Ignored files (protects tokens, databases, vector stores, and caches)
