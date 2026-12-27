# Future Features

Ideas parked for later. Importance decides implementation order:
High = do soon, Medium = after core is solid, Low = nice to have.
Add new ideas at the bottom with importance; reorder when priorities change.

## Features

1. **Skills/rules per conversation + global rules** — custom instructions
   globally (all chats) and per conversation (override). Importance: High.
2. **Modes** — preset profiles like coding mode, design mode, writing mode
   that swap system instructions/formatting in one switch.
   Importance: High.
3. **Pause/stop generation** — stop button during streaming; partial reply
   kept, turn marked failed. Importance: High.
4. **429 quota handling** — parse quota type (RPM/TPM/RPD) + retry time,
   suggest model switch, never auto-switch. Importance: Medium.
5. **Context budget + /compact** — cap prompt size, manual compaction,
   no silent dropping. Importance: Medium.
6. **Docker Compose packaging** — 2-command setup, first-run API-key
   wizard, /settings. Importance: Medium.
7. **Tools/MCP support** — tool calling rounds with per-turn budgets;
   RepoLens as remote MCP server later. Importance: Low.
