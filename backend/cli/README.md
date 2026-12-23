# ThreadLine CLI Architecture

Welcome to the **ThreadLine CLI**, a modern, full-screen terminal user interface (TUI) inspired by AI developer tools like Claude Code, styled with an **Aizen Purple** aesthetic.

---

## **Architectural Diagram**

```text
 [ User in Terminal ]
        │
        │ (Types command or message)
        ▼
┌─────────────────────────────────────────────────────────────┐
│ backend/cli/main.py                                         │
│  - Application entry point                                  │
│  - Instantiates & runs ThreadLineApp                        │
└──────────────────────────────┬──────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────┐
│ backend/cli/app.py (Textual TUI Root Application)           │
│  - Composes full screen layout                              │
│  - Routes user events & dispatches commands                 │
│                                                             │
│         Uses UI Components             Applies Styles       │
│              │                               │              │
│              ▼                               ▼              │
│     ┌──────────────────┐           ┌──────────────────┐     │
│     │ widgets.py       │           │ styles.py        │     │
│     │  - ChatInput     │           │  - AIZEN_PURPLE  │     │
│     │  - Custom Widgets│           │  - CLI_THEME     │     │
│     └──────────────────┘           └──────────────────┘     │
│                                                             │
│    ├── If Command Submitted:                                │
│    │     - Calls discrete functions in commands.py          │
│    │     - Updates active conversation state                  │
│    │                                                        │
│    └── If Chat Message Submitted:                           │
│          - Delegates to Chat Service / LLM                  │
└──────┬──────────────────────────────────────────────────────┘
       │
       │ (Imports & Calls discrete command functions)
       ▼
┌─────────────────────────────────────────────────────────────┐
│ backend/cli/commands.py (Command Controllers)               │
│  - cmd_list_conversations()                                 │
│  - cmd_create_conversation()                                │
│  - cmd_select_conversation()                                │
└──────┬──────────────────────────────────────────────────────┘
       │
       │ (Acquires connection & calls repository functions)
       ▼
┌─────────────────────────────────────────────────────────────┐
│ backend/db/repositories/conversation_repository.py          │
│  - list_conversations(), create_conversation(), get_conv()  │
└─────────────────────────────────────────────────────────────┘
```

---

## **Module Breakdown & Responsibilities**

### **1. `main.py` (Bootstrap Launcher)**
- **Role**: Thin entry point script.
- **Responsibilities**: 
  - Imports `ThreadLineApp`.
  - Sets up global exception handling and graceful shutdown on `KeyboardInterrupt` (`Ctrl+C`).
  - Boots the Textual application event loop.

### **2. `app.py` (TUI Root Application)**
- **Role**: Textual Application controller.
- **Responsibilities**:
  - Manages the full-screen layout (`Header`, scrollable `RichLog`, footer input).
  - Handles key bindings and input submissions (`on_input_submitted`).
  - Delegates slash-commands (`/list`, `/new`, `/select`) directly to discrete controller functions in `commands.py`.
  - Manages active conversation session state (`self.current_conversation_id`).

### **3. `widgets.py` (Reusable TUI Components)**
- **Role**: Encapsulated Textual widget definitions.
- **Responsibilities**:
  - Defines interactive components like `ChatInput` with reactive borders that dynamically shift color based on command vs. chat mode.

### **4. `styles.py` (Design System)**
- **Role**: Centralized styling constants and color themes.
- **Responsibilities**:
  - Defines the **Aizen Purple** palette (`#9B30FF`).
  - Provides Rich `Theme` objects and border formatting constants to ensure consistent visual branding across `app.py` and `widgets.py`.

### **5. `commands.py` (Command Controllers & Data Providers)**
- **Role**: Pure business logic and database operation bridge.
- **Responsibilities**:
  - Exposes discrete functions for each command (`cmd_list_conversations`, `cmd_create_conversation`, `cmd_select_conversation`).
  - Acquires database connections from the shared connection pool.
  - Manages short transaction boundaries (`conn.transaction()`) for writes.
  - Contains **zero UI code**, ensuring complete decoupling from Textual/Rich.






### __The UX Walk-through__

#### __1. Main Chat Mode (The Default Screen)__

- __Visuals__: You see your `RichLog` (chat history) and the `ChatInput` at the bottom.
- __Input__: You type `/list` or `/new`.
- __Logic__: `app.py` catches the input and dispatches to `commands.py`.

#### __2. The `/list` Selection Flow__

- __Step A__: You type `/list`.
- __Step B__: `app.py` hides the Chat Log and displays a simple list of conversations directly on the screen.
- __Step C__: You use your __Arrow Keys__ to move up and down through the list. (No mouse needed).
- __Step D__: You press __Enter__.
- __Step E__: The app instantly closes the list, clears the screen, re-renders the Chat Log with the history of the conversation you just picked, and updates the prompt to `[Conversation Name] >`.

#### __3. The `/new` Flow__

- __Step A__: You type `/new`.
- __Step B__: The prompt prefix changes to `[Enter New Title] >`.
- __Step C__: You type the name (e.g., "Fix database bug") and press __Enter__.
- __Step D__: The app creates the record via `commands.py`, switches your context to that new ID, and puts you immediately into the chat.



Dependency Order (Bottom-Up Implementation)
Order	Module	Depends On	Why?
1	backend/db/repositories/...	(Base)	These are the foundation for database logic.
2	backend/cli/styles.py	(None)	Pure data/constants; no imports from other modules.
3	backend/cli/widgets.py	styles.py	Requires theme constants for styling components.
4	backend/cli/commands.py	db/repositories	Requires repository logic to fetch/write data.
5	backend/cli/app.py	commands.py, styles.py, widgets.py	Orchestrates the UI using widgets, styles, and command controllers.
6	backend/cli/main.py	app.py	The launcher; just boots the App class.
