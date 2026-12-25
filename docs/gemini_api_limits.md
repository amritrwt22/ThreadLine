# Gemini API Limits and Quota Design

Status: design decisions recorded 2026-12-24. Model switching and 429
handling are planned; tools/MCP/agents are future work, documented here so
the design stays quota-safe when they arrive. Text-output models only for now.

## Free-tier limits (per project, Google AI Studio)

Last verified: 2026-12-24. Limits vary by project and change over time;
Google does not publish a stable table and there is **no API** to fetch
quota or limits from AI Studio (dashboard only:
<https://aistudio.google.com/rate-limit>).

| Model | RPM | TPM (input) | RPD |
| --- | --- | --- | --- |
| Gemini 3.1 Flash-Lite | 15 | 250,000 | 500 |
| Gemini 3.5 Flash-Lite | 15 | 250,000 | 500 |
| Gemini 3.8 / 3.6 Flash | 5 | 250,000 | 20 |
| Pro models | 0 | 0 | 0 (not on free tier) |

- RPM = requests per minute, TPM = input tokens per minute,
  RPD = requests per day (resets midnight Pacific).
- Limits apply per project, not per API key.
- One prompt near 250k tokens exhausts the whole minute's TPM quota.

## Design rules

1. **Default model is Flash-Lite** for chat and summarization
   (500 RPD). Flash (20 RPD) is used only when the user picks it;
   never auto-used.
2. **Model switching**: `/model` command lists configured models and
   switches instantly. On quota exhaustion the app *suggests* switching
   (e.g. 3.1 Flash-Lite <-> 3.5 Flash-Lite, separate quotas) and never
   switches silently. The user's prompt is preserved and resent on yes.
3. **429 is ground truth.** Parse the error and show exactly which quota
   was exhausted (RPM, TPM, or RPD) and the exact retry time: seconds
   for per-minute limits, hours for daily limits. No automatic retry:
   retrying 429s burns RPD.
4. **Limits config**: RPM/TPM/RPD per model live in one config place
   with a `last_verified` date. If older than 30 days, warn and link to
   AI Studio. Config is for display/suggestion only; a 429 response
   always overrides it, so stale config can never block the user wrongly.
5. **Stay lean**: no local quota counters or pending-quota display.
   They would miss calls made by other apps on the same project and
   give wrong information. The 429 message plus the AI Studio link is
   the honest version.
6. **Avoid wasteful calls**: `count_tokens` is itself an API request
   eating RPM/RPD. Prefer the `ceil(chars / 4)` estimate and exact
   usage metadata from responses.
7. **Small context is the biggest lever.** Rolling summarization
   (trigger > 4,000 unsummarized tokens, retain ~2,000) keeps a normal
   prompt around 5k tokens, about 2% of the TPM quota. Never silently
   drop messages from context to fit; if summarization fails, warn
   visibly. (A prompt budget cap and `/compact` command were discussed
   2026-12-24 but not yet locked.)

## Future: tools, MCP, agents

Not implemented yet; tools are planned soon after chat. Quota math:

- Each tool round re-sends the full context plus the tool result.
  5 rounds at ~12k context = ~60k TPM and 5 RPM: fine on Flash-Lite.
  10 rounds = ~120k TPM and 10 RPM: still workable, roughly one such
  turn per minute.
- Multi-agent runs multiply calls: 3 agents x 5 rounds = 15 RPM and
  ~180k TPM in one minute, and 500 RPD gone in ~30 such tasks/day.
  Multi-agent on the free API is demo-scale, not heavy use.
- Single agent + tools is workable with discipline:
  - Flash-Lite default, Flash reserved for user choice.
  - Small context budget; truncate or summarize tool outputs before
    feeding them back.
  - Cap tool rounds per turn (around 8) and enforce a per-turn
    token/RPM budget with a graceful stop.
  - Sequential agents, not parallel, until a paid tier exists.
  - Fall back across Flash-Lite models on quota exhaustion, with the
    user's consent (rule 2).
