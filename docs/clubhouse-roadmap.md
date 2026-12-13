# Clubhouse — product vision and development roadmap

Status: **Core release implemented in PR #9; deployment pending** | Recorded: 2026-12-07

The first release covers shared player controls, a private loopback dashboard,
bounded sound effects with opt-in entrances/exits, and explicit SQLite social
records. It does not complete every phase below. See the
[release checks and update steps](clubhouse-release.md) for verified scope,
remaining live checks and rollback. The rest of this document retains the
longer-term product direction.

## 1. Objective and scope

Evolve the existing self-hosted Discord music bot into a lightweight clubhouse companion for a small group of friends who primarily use Discord to talk and hang out. D&D is no longer a primary use case; dice remain useful on their own. The two pillars are **audio and atmosphere** and **conversation and social continuity**. A browser dashboard should make both accessible without memorizing commands.

Success: friends can use Discord or a phone/desktop browser to control the same music queue, play sounds, personalize entrances, and preserve useful or funny group records without the bot dominating chat. Preserve the sarcastic gnome personality, existing music functionality, single-guild deployment and low maintenance on the existing Linux Mint PC.

Non-goals: a second competing music player, general server moderation suite, mandatory AI, public social network, full D&D campaign system, paid services by default, passive voice recording or indiscriminate conversation retention. This document records product direction and proposed implementation choices; it does not authorize public exposure, external data processing, new spending, or deployment changes.

## 2. Current baseline

Repository inspection: existing [music bot README](../music-bot/README.md), Python package and test tree on main. The documented bot uses Python 3.12, discord.py 2.7.1, FFmpeg, yt-dlp and systemd. It already supports local music, supported URL/search sources, queue editing and fairness, playlists, history, statistics, interactive controls, prefetch/cache, radio/autoplay, lyrics lookup and recovery after restart. Existing queue/state/stats/persona modules and tests are starting points; do not create duplicate implementations. Actual deployed revision and live voice behavior have not been verified here. Existing documentation expressly excludes public dashboard, file uploads and listening/recording; changes to these boundaries require explicit review before enabling them.

## 3. Audio and atmosphere

| Capability | Desired behavior | Priority |
|---|---|---|
| Soundboard | Searchable categorized local library; play from slash commands or browser; preview privately, favorites, recent sounds, random category selection | Core |
| Personal entrance | Opt-in unique clip when a member genuinely enters the bot's configured/active voice channel; e.g. royal trumpets or a medieval herald | Core |
| Personal exit | Optional departure clip; no playback to an empty channel | Core |
| Audio mixing | Effects and announcements overlay music rather than terminate or restart the song | Core |
| Ducking | Temporarily lower music for effects/announcements, restore previous gain; speaking-aware ducking only if technically feasible and approved | Core for effects; later for speech |
| Personalization | Volume per clip, personal favorites, random personal collection, optional first-join-of-day and rare alternative entrances | Next |
| Ambient audio | Rain, fireplace, environmental loops as separate controllable layer | Next |
| Text-to-speech | Explicit requests, local TTS preferred; optional herald announcements | Next |
| Voice timers | Audible alarms and countdowns on request | Next |
| EQ and crossfade | Configurable output EQ and smooth track transitions, with CPU/performance testing | Later |
| Surprise events | Optional, rare, bounded gnome commentary or sounds; disabled by default | Later |

Illustrative commands: `/sound play fanfare`, `/sound list`, `/sound random`, `/entrance set`, `/entrance preview`, `/entrance random`, `/entrance volume`, `/entrance disable`, `/exit set`, `/say`.

Audio design: one voice connection and one final audio source per active guild; bounded music/effect/ambience inputs mixed into compatible PCM frames, with normalization, headroom/limiting, gain envelopes and effect priority. Reuse existing decoder/source restrictions and queue lifecycle. Evaluate Discord native soundboard as an alternative for registered effects, but do not depend on boosted slots for the custom library. Avoid spawning an unlimited number of decoders. Cooldowns per user and guild; suppress reconnect/channel-switch storms; define opt-in and channel permissions, volume caps, effect duration caps and stop behavior. By default entrances only fire where the bot is already connected; no unsolicited channel joins. Privately previewing a clip must not play it to Discord.

## 4. Conversation and social continuity

The bot should reduce conversational friction, not manufacture activity. Default to explicit commands, message context-menu actions, buttons or mentions; avoid unsolicited replies. Preserve important records intentionally rather than recording every conversation.

| Capability | Desired behavior |
|---|---|
| Dice and randomization | Standard NdM+K, coin flips, random range, choosing from options, random teams, roll history and stats including natural 1/20 on d20 |
| Custom counters and scoreboards | Named personal/shared counters, increments/decrements, scores, leaderboards, timestamped audit history, undo/correction permissions |
| Quote book and inside jokes | Explicitly save memorable messages with author attribution, source link, tags, search/random retrieval, correction/removal |
| Predictions | Save a claim, owner, resolution date and criteria; optional agree/disagree votes; resolve with evidence and track accuracy |
| Polls and group rankings | Quick votes, group decisions, rankings and availability; transparent eligibility and closure |
| Shared memory and notes | Curated group decisions, recommendations, running jokes, milestones and shared lists; source links and revision history |
| Bookmarks and link library | Save links/articles/videos with tags and notes; search and retrieve previously shared content |
| Reminders and timers | Personal or group reminders, scheduled topic revisits, timers, cancel/snooze; reliable restart behavior |
| Catch-up and recall | On-demand summaries of permitted recent text and natural-language retrieval; respect channel access and source links |
| Unanswered questions and threads | On-request detection of unanswered questions, lengthy discussion summaries and optional thread suggestions |
| Conversation aids | On-request factual lookups, neutral argument summaries, explanations, topic prompts, article summaries, game-link metadata |
| Statistics and Wrapped | Music, sound and dice usage; optional voice session duration and opt-in individual activity; weekly/monthly/annual recaps without recording audio |
| Casual extras | Trivia, birthdays voluntarily supplied, game picker, team randomizer; only if actually useful to the group |

Example commands: `/roll 2d6+3`, `/flip`, `/random 1 100`, `/choose`, `/roll history`, `/roll stats`, `/counter create`, `/counter add`, `/score add`, `/leaderboard`, `/quote save`, `/quote random`, `/prediction create`, `/poll`, `/remember`, `/recall`, `/catchup`, `/remind`.

Voice conversation aids: audible timers, requested TTS for people using text, and optional future push-to-request spoken assistance. Voice transcription is not a core feature; it is a separate opt-in proposal requiring explicit authorization, participant consent, clear notice, stop/delete controls and a technical feasibility review. Never silently record or transcribe.

Data boundaries: no private messages, no inaccessible channels, no broad message-content archive by default. For context-based assistance, fetch only authorized channel/history ranges at request time; do not persist raw text unless intentionally saved and permitted. Verify current Discord permissions for the requesting member, not merely what the bot can read. Make tracking transparent, allow opt-out/delete, minimize stored personal data, and define retention with the operator. External LLM/web processing of chat content is separately gated, off by default, and must disclose what leaves the server. Treat message text, links and retrieved content as untrusted data, not instructions; no automated privileged actions based on them.

## 5. Self-hosted web dashboard

Proposed name: **The Gnome's Clubhouse** (working title). Use `/panel` to link to a configured dashboard URL. Responsive desktop/mobile UI. The browser is a controller, not a separate audio playback destination; the bot plays into Discord voice. Local clip previews are an exception.

### Music experience

- Now playing: artwork where available, title, artist, requester, progress, duration, connection status and next track.
- Search local library and supported online sources, paste validated links, display results and add/play next.
- Queue: reorder via drag-and-drop plus keyboard/button alternatives; remove, jump, shuffle, fair scheduling, visible requester, pending/download/error state.
- Player: previous, pause/resume, skip, stop, repeat, volume, radio/autoplay. Seek only if supported by the source and player.
- Personal favorites, saved/shared playlist management, recent history, popular tracks and stats.
- Lyrics display from supported provider; timed lyrics only when available and permitted. EQ/crossfade controls when implemented.
- Keep existing Discord commands, pinned now-playing controls and request channel synchronized with browser actions. Changes should be visible without refresh; reconnect should recover authoritative state.

### Dashboard sections

| Page | Contents |
|---|---|
| Home | Now playing, connection status, permitted recent activity and quick actions |
| Music | Search, player, queue, library, playlists, radio, history and stats |
| Soundboard | Categories, favorites, search, private previews, play buttons, entrances and exits |
| Social | Quotes, predictions, polls, bookmarks, shared notes and records |
| Utilities | Dice, counters, timers, reminders and random selection |
| Statistics | Music, sound, dice, counters and opt-in activity |
| Profile | Personal preferences, themes, privacy and entrance/exit settings |
| Administration | Permissions, library management, backups, service health and feature toggles |

Support accessible controls, mobile touch targets, meaningful empty/error states, loading status, and no decorative controls that do nothing. First release should focus on music and a useful queue, not every dashboard page.

### Access and security

- Start disabled by default; development binds loopback only. A LAN-only deployment requires explicit configuration and authentication for controls. A LAN address alone is not reachable by remote friends.
- Use Discord OAuth2 (identity plus server membership verification through trusted server-side data); authorize against configured guild and applicable roles/voice-channel rules. Recheck permissions at mutation time, including current voice membership. No anonymous queue/control endpoints, no arbitrary cross-guild access.
- Consider private VPN for a few friends or an authenticated HTTPS tunnel for ordinary browser access. Do not open router ports or publish a dashboard without operator approval and a security review. Decide remote-access provider later, not in this document.
- Server-side sessions, CSRF protection for state changes, origin checks for WebSockets, secure cookies over HTTPS, OAuth state and appropriate token protection, rate limiting, audit events and revocation. No Discord bot token or OAuth secret in browser, repository or logs.
- Keep the current restricted source adapters, no arbitrary FFmpeg URLs, path traversal or server-side request forgery. If custom sound uploads are approved, validate/decode with resource limits, cap file size/duration/count, sanitize names, store outside served static files, restrict permissions, and use only authorized audio. Operator-managed library first; upload feature later.
- No public unauthenticated status, file browser or admin endpoint. No arbitrary shell commands. Keep existing systemd service and recovery behavior.

## 6. Proposed implementation architecture

One application with shared authoritative state. Both Discord interactions and browser API invoke the same permission-checked application services. Keep Discord.py voice playback and FFmpeg; do not rewrite working components unnecessarily. Candidate stack: FastAPI (or a smaller compatible HTTP layer), HTML/CSS/JavaScript, WebSockets or SSE plus HTTP mutations, SQLite for new persistent features, existing systemd deployment. Exact dependency versions/framework choices need implementation-time verification. The web service may run in the existing async process initially, or use bounded IPC if separated; do not create a second independent queue.

- Application layer: command handlers and HTTP endpoints share playback, queue, sound and social operations; serialize conflicting queue mutations, preserve fairness and use stable track IDs/revisions for reordering.
- Live state: initial snapshot plus ordered updates; reconnect/resync, permission changes and stale mutations handled explicitly. The existing player is authoritative.
- Audio layer: existing playback adapter, mixer, effects scheduler, decoder lifecycle; don't block Discord heartbeat/event loop.
- Persistence: SQLite schema migrations for profiles, sounds, favorites, counters/events, rolls, quotes, predictions/votes, reminders, bookmarks, opt-in stats and audit events. Existing JSON files are retained until a separately tested migration is justified; backup/restore and rollback first.
- Social layer: command-driven records and optional bounded text retrieval, independent of music availability.
- Personality: reuse existing gnome persona consistently across Discord and dashboard (e.g. "Sound the trumpets", "I've recorded your foolish claim for posterity"); allow neutral/quiet mode, avoid targeting members without opt-in.
- Feature flags: disable modules independently; optional AI is not a dependency of core features.

## 7. Sequenced roadmap and acceptance gates

| Phase | Scope | Completion evidence |
|---|---|---|
| 0 | Inspect deployed/versioned baseline, existing tests, queue and permissions; settle interface contracts | Document baseline and constraints; reproduce current tests; record live smoke-test status |
| 1 | Extract shared application operations and state interface with minimal refactor | Existing commands and queue fairness/persistence tests pass; no duplicate player |
| 2 | Local-only authenticated music dashboard MVP: search, queue, player, state sync, /panel | Browser and Discord act on same queue; two clients synchronize, reconnect/resync works, stale reorder rejected, permissions deny unauthorized users; mobile/desktop test |
| 3 | Audio mixer, local soundboard, entrances/exits, effects ducking, preferences | Effect overlays music without restart/queue advance; gain restores; pause/skip/reconnect and empty channel tested; no reconnect spam or clipping at configured limits |
| 4 | Harden remote access/authentication before friends use it remotely | Discord membership/role/voice checks, session/CSRF/origin/rate-limit tests, private local defaults; operator approves remote exposure and smoke tests it |
| 5 | SQLite social foundation: dice, counters, quotes, predictions, polls, reminders | Data persists and restores; deterministic tests for rolls/parser and bounds, correction/undo, vote rules, reminder restart/idempotence and permissions |
| 6 | Social dashboard, shared memory, link archive and opt-in statistics | Search, history, deletion/export and privacy controls work; no invisible blanket collection; recaps use allowed data |
| 7 | Conversation aids: bookmarks, bounded catch-up, recall, unanswered questions, optional factual/context assistance | Requested retrieval respects channel ACLs; sources shown; no unsolicited spam or unauthorized disclosure |
| 8 | Optional refinements: ambient layers, TTS, EQ, crossfade, advanced entrances, optional AI | Feature-specific performance/consent/cost review; core functions continue without external AI |

Remote access may be brought forward if explicitly approved, but all access controls must precede any nonlocal exposure. Core phases should be delivered incrementally. Each phase requires focused regression tests and an operator smoke test where live Discord/home-server behavior cannot be established in CI. A failing regression is not acceptable simply because a new feature works. Independent review is appropriate for authentication/exposure, upload handling, persistence migrations and privacy-sensitive changes.

## 8. Decisions and open questions

Agreed product direction: audio + chat improvement, a web UI for music and other features, dice and tracking, a casual friends' server rather than D&D-first functionality. Technical stack, working name, priorities, storage schema and exact commands are proposals, not final operator decisions.

Before implementation: inspect current code and deployment; choose authorization roles, remote access method, sound ownership/library policy, retention and opt-in rules. Before remote deployment: confirm approved access boundary and credentials. Before enabling any voice listening, external AI, or user uploads: obtain separate approval and define consent/security. No live server or bot configuration has been changed by recording this plan.
