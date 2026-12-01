# UI design

The approved mockup (two screens: desktop and phone) was made on a Claude
design canvas. Its sources are in `docs/design/mockup/`; they use the canvas's
component format (`{{holes}}`, `<sc-for>`, `<sc-if>`), so read them as an HTML
reference, not as code to ship. The mockup copy is Russian with sample data.

Feel: somewhere between Datadog, a mission control room and an aircraft
cockpit. Dark, dense, calm when all is well; color only means state.

## Desktop layout (top to bottom)

1. **Header.** Product name, "N sources · M providers · sync HH:MM:SS",
   UTC time, local time and date, command palette button (Cmd/Ctrl+K).
2. **Annunciator panel.** A row of tiles, cockpit style. A tile is lit only
   when it needs action, otherwise dim.
   - Waiting for input: count of `waiting` runs (amber, lit when > 0)
   - Error: count of `failed` runs (red, lit when > 0)
   - Next finish: the soonest ETA among working runs
   - Per provider: spend-limit percent, or prepaid balance
   - Sources: "ok", or the failing source (red)
   Data: `GET /api/overview`.
3. **Agents.** A grid of cards, one per active or recently failed run
   (`GET /api/runs?active=true`), live via SSE `run.updated`. Legend of state
   colors and provider colors in the panel header.
   - **Collapsed card:** state dot, name, harness chip, location chip
     (local/cloud), state label, chevron; the current message in the state's
     text color; a segmented phase bar (one segment per phase, colored by
     phase state); "phase 3/5 · <current phase> · N done" and "ETA ..."; model
     chips with a provider color square; elapsed time and total tokens.
   - **Expanded card** (click the header; the card spans the full grid row):
     three columns: Phases (state, number, name, duration), Models (model,
     tokens, role, provider), Process (pid, host, cwd, branch, start, tokens
     in/out, cost); then "Last output" (monospace, the run's `log_tail`); then
     actions: Answer the agent, Open terminal, Full log, Stop (actions need
     backend support; see roadmap).
   - Card border and background follow the state (see tokens).
4. **Bottom row.**
   - **Usage · providers** (wide): Today / 7 days / Month toggle
     (`GET /api/usage?period=today|7d|30d`). One card per provider: tokens
     today, cost, limit or balance bar, per-model bars. A dashed "Connect a
     provider" card. A 7-day stacked bar chart by provider.
   - **Event feed** (narrow): time + text, colored by level, "● live".
     `GET /api/events`, then SSE `event.created`.

The page is fluid with a max width of 1440 px; panels wrap and stack on narrow
screens.

## Phone

A summary, not the full desktop: header with time and sync; three annunciator
tiles (waiting, error, limit); "Waiting for you" cards with phase bar, ETA and
44 px Answer / Details buttons; a compact "Working" list with phase and ETA;
tokens today per provider; a bottom tab bar (Overview, Agents, Usage, Feed).

## Tokens

| Token | Value | Use |
|---|---|---|
| background | `#0B0E12` | page |
| panel | `#12161C` | panels, dim tiles |
| border | `#1F2630` | panel and card borders, empty bar track |
| control border | `#2A3340` | buttons, chips |
| text | `#E6EAF0` | primary text |
| muted | `#8A94A3` | labels, secondary |
| faint | `#7D8794` | timestamps (passes 4.5:1 on panel) |
| working | `#4CC9F0` | dot, active phase |
| waiting | `#F5A524` dot/border, `#FFC861` text, `#17140C` card bg, `#2A1F08` lit tile |
| review / done | `#3DD68C` dot, `#7EE2B0` text, `#0E1612` card bg, `#1E4A34` border |
| failed | `#F26D6D` dot/border, `#FF9A9A` text, `#160F11` card bg, `#5A2226` card border, `#2A0F10` lit tile |
| provider: Anthropic | `#E08A65` | chips, bars |
| provider: Moonshot | `#A78BFA` | chips, bars |

Type: Inter for text, JetBrains Mono for numbers, ids, labels and logs
(tabular figures). Labels are small uppercase monospace with letter spacing.
Both fonts cover Cyrillic. Weights 400/500/600. Touch targets at least 44 px
on the phone.

Rules: no gradients or glows; color encodes state only, never decoration;
states that must be told apart also differ in lightness; real buttons and
labels for accessibility.

## Mapping to the API

| UI element | Source |
|---|---|
| annunciators | `/api/overview` (`counts`, `next_finish`, `alerts`, `balances`, `sources`) |
| agent cards | `/api/runs?active=true`; derived fields `tokens`, `phases_done`, `current_phase_name`, `eta_estimated` |
| expanded card | the same run; `phases`, `models`, `pid`, `host`, `cwd`, `branch`, `log_tail` |
| provider panel | `/api/usage?period=...` (provider → source → models), `/api/balances` |
| event feed | `/api/events`, SSE `event.created` |
| live updates | SSE `/api/stream`: `run.updated`, `event.created`, `usage.updated`, `balance.updated`, `alerts.updated` |

Run states map to labels: `working` → working, `waiting` → waiting for input,
`review` → ready for review, `failed` → error, `done` → finished.
