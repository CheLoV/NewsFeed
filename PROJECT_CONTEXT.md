# Project: NewsFeed Aggregator & Telegram Publisher

## 1. Goal (high-level)
I am building a long-running (24/7) news aggregation system that:
- Collects content from multiple sources (WhatsApp, LinkedIn company pages, RSS feeds)
- Normalizes everything into a single SQLite database
- Deduplicates aggressively
- Publishes items into Telegram
- Supports expandable content (RSS summary → full article on demand)

This is NOT a demo project. It is production-oriented and must be robust.

---

## 2. Key Principles (DO NOT VIOLATE)

- SQLite is the only database (no Postgres, no Redis)
- All schema changes must be SAFE MIGRATIONS (ALTER TABLE only, no drops)
- Deduplication is CRITICAL (content_hash based)
- No overengineering: prefer simple, explicit pipelines
- Chromium / Playwright is acceptable and preferred where needed
- Multiple long-running processes are expected

---

## 3. Architecture Overview

### Long-running processes (CLI commands)

- `ingest`  
  Collects WhatsApp groups → content_items → outbox

- `linkedin`  
  Collects LinkedIn company posts via Playwright → content_items → outbox

- `rss`  
  Collects RSS feeds → content_items → outbox

- `expand`  
  Background process that:
  - Follows links for expandable sources (RSS, some LinkedIn)
  - Extracts full article text
  - Stores it in content_items.full_text

- `outbox`  
  Sends pending items to Telegram

- `tglisten`  
  Telegram listener that:
  - Listens for `/full <id>`
  - Replies with full_text if available

- `all`  
  Spawns all required processes together

---

## 4. Database (SQLite)

### Core tables

#### content_items
Stores normalized content from all sources.

Important columns:
- id (PK)
- source_type
- source_name
- source_key
- external_id
- published_at
- author
- text (summary / short text)
- url
- links
- preview
- content_hash (used for dedupe)
- raw_json

Expandable content fields:
- is_expandable (0/1)
- full_text
- full_text_source_url
- full_text_status (none | pending | done | error)
- full_text_error
- full_text_updated_at

#### outbox
Queue for Telegram sending.

Important columns:
- content_item_id
- channel
- destination
- status
- attempts
- full_text_status (used for delivery logic)

#### source_state
Stores cursors per source_key.

---

## 5. Deduplication Rules

- Primary dedupe = UNIQUE(source_type, source_key, external_id)
- Secondary dedupe = UNIQUE(source_type, source_key, content_hash)
- content_hash duplicates must NEVER be inserted
- INSERT OR IGNORE is used intentionally

---

## 6. Expandable Content Rules

- RSS items are summaries by default
- Some LinkedIn posts may link to external articles
- Expandable sources must be explicitly marked
- Full article extraction:
  - Happens in background (expand runner)
  - Is NOT done inline in RSS / LinkedIn collectors
- Telegram:
  - Initial message sends summary
  - `/full <id>` sends full_text only on demand

---

## 7. Telegram Behavior

- Bot sends formatted HTML
- Supports message splitting (4096 char limit)
- `/full <id>` command must:
  - Validate item exists
  - Validate full_text_status == done
  - Send full article text in chunks
  - Fail gracefully if not expanded yet

---

## 8. Tech Stack

- Python 3.11+
- SQLite
- Playwright (Chromium)
- requests
- BeautifulSoup (bs4)
- Telegram Bot API (HTTP)

No frameworks. No ORMs.

---

## 9. What I Expect From ChatGPT

When helping me:
- Never delete schema columns
- Always use safe migrations
- Always think in long-running processes
- Prefer clarity over cleverness
- Ask before refactoring architecture
- Assume I care about operational correctness

