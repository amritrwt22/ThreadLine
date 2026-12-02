# Threadline

A persistent, context-aware AI chatbot built with Python, FastAPI, Streamlit, LangChain, Google Gemini and PostgreSQL.

Threadline explores the engineering concepts behind conversational AI applications, including persistent conversations, context management, token budgeting, conversation summarization and streaming LLM responses.

## Tech Stack

- **Language:** Python
- **Backend:** FastAPI
- **Frontend:** Streamlit
- **LLM:** Google Gemini
- **LLM Framework:** LangChain
- **Database:** PostgreSQL
- **Database Containerization:** Docker
- **Database Management:** DBeaver
- **API Communication:** REST and Server-Sent Events (SSE)

## Architecture

Threadline follows a client-server architecture.

- Streamlit handles the user interface.
- FastAPI exposes APIs and handles application logic.
- LangChain manages LLM interaction.
- Gemini generates AI responses.
- PostgreSQL persists conversations, messages and summaries.

The frontend communicates with the backend through HTTP APIs. It does not directly access the database or invoke Gemini.

## Project Structure

```text
threadline/
│
├── backend/
│   ├── api/
│   ├── core/
│   ├── db/
│   ├── models/
│   ├── schemas/
│   ├── services/
│   └── main.py
│
├── frontend/
│   └── app.py
│
├── tests/
│
├── docker-compose.yml
├── requirements.txt
├── .env
├── .env.example
├── .gitignore
└── README.md
```

### Backend Directory Explained

The backend is divided into modules based on their responsibilities. Each directory has a specific purpose.

#### 1. `backend/api/` — API Routes

Contains FastAPI route handlers.

These functions receive HTTP requests, validate incoming data, invoke the appropriate service and return HTTP responses.

Responsibilities:
- Define API endpoints.
- Handle HTTP methods such as GET, POST, PATCH and DELETE.
- Receive request parameters and payloads.
- Invoke service-layer functions.
- Return appropriate responses and status codes.
- Handle HTTP-specific errors.

Example endpoints:
- `POST /conversations`
- `GET /conversations`
- `POST /conversations/{id}/messages/stream`

This directory should not contain complex business logic or direct LLM orchestration.

#### 2. `backend/core/` — Application Configuration

Contains application-wide configuration and shared infrastructure settings.

Responsibilities:
- Load environment variables.
- Manage application settings.
- Configure API keys and external service settings.
- Define shared constants.
- Configure logging.

Example:
- Database connection URL configuration.
- Gemini API configuration.
- Application environment settings.

#### 3. `backend/db/` — Database Connectivity

Contains database connection and session management code.

Responsibilities:
- Create the SQLAlchemy database engine.
- Configure database sessions.
- Provide database session dependencies to FastAPI.
- Manage database initialization.
- Support database transactions and connection lifecycle.

This directory handles how the application connects to PostgreSQL.

#### 4. `backend/models/` — Database Models

Contains SQLAlchemy ORM models representing database tables.

Responsibilities:
- Define database tables.
- Define columns and their data types.
- Define primary and foreign keys.
- Define relationships between tables.
- Define database constraints.

Planned models:
- `Conversation`
- `Message`
- `PromptVersion`

A model represents how data is structured and stored in PostgreSQL.

#### 5. `backend/schemas/` — API Data Schemas

Contains Pydantic schemas that define the structure of incoming requests and outgoing API responses.

Responsibilities:
- Validate incoming request data.
- Define API response structures.
- Enforce data types and validation rules.
- Separate API contracts from database models.

Examples:
- `ConversationCreate`
- `ConversationResponse`
- `MessageCreate`
- `MessageResponse`

**Difference between models and schemas:**

- Models represent database tables.
- Schemas represent API request and response data.

#### 6. `backend/services/` — Business Logic

Contains the actual application logic.

Responsibilities:
- Implement conversation management.
- Implement message persistence operations.
- Construct LLM prompts.
- Invoke LangChain and Gemini.
- Retrieve conversation history.
- Manage context windows.
- Summarize older conversation history.
- Track token usage.
- Coordinate database operations and LLM calls.

Services should be reusable and independent of HTTP-specific details wherever practical.

#### 7. `backend/main.py` — Application Entry Point

The entry point of the FastAPI application.

Responsibilities:
- Create the FastAPI application instance.
- Register API routers.
- Configure middleware.
- Configure application lifecycle events.
- Expose the application to Uvicorn.

The application will be started using Uvicorn.

### Frontend Directory

#### `frontend/`

Contains the Streamlit user interface.

Responsibilities:
- Render the chat interface.
- Display conversation history.
- Manage the selected conversation in the UI.
- Accept user messages.
- Communicate with FastAPI.
- Display streamed AI responses.
- Show loading states and errors.

The frontend should not contain database operations or Gemini API credentials.

### Tests Directory

#### `tests/`

Contains automated tests.

Planned test areas:
- API endpoint tests.
- Service-layer tests.
- Database operation tests.
- Context management tests.
- Prompt construction tests.

### Root-Level Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | Configure and run PostgreSQL using Docker |
| `requirements.txt` | Python project dependencies |
| `.env` | Local environment variables and secrets |
| `.env.example` | Example environment variable configuration without real secrets |
| `.gitignore` | Files and directories Git should ignore |
| `README.md` | Project documentation |

## Request Flow

When a user sends a chat message:

1. Streamlit sends an HTTP request to FastAPI.
2. An API route receives the request.
3. A Pydantic schema validates the incoming payload.
4. The service layer retrieves the relevant conversation history.
5. Context management constructs the model input.
6. LangChain invokes Gemini.
7. The backend streams the generated response to Streamlit.
8. The completed response is persisted in PostgreSQL.

## Planned Features

- Multiple independent conversations.
- Persistent conversation and message storage.
- Streaming Gemini responses.
- Automatic conversation titles.
- Conversation history retrieval.
- Context window management.
- Token usage tracking.
- Incremental conversation summarization.
- Versioned system prompts.

## Deferred Features

The following features are intentionally postponed until the core application is complete:

- User registration and authentication.
- JWT-based authentication.
- Multi-user access control.
- User-specific conversation isolation.
- Password reset and session management.
- Retrieval-Augmented Generation (RAG).
- Vector databases.
- AI agents and tool calling.
- File uploads and document processing.
- Multiple LLM providers.

## Development Setup

Local development will use:

- Python virtual environment.
- PostgreSQL running through Docker Compose.
- FastAPI running through Uvicorn.
- Streamlit running independently.
- DBeaver for database inspection.

See the project requirements document for detailed functional and non-functional requirements.

## Project Philosophy

Threadline is a learning-oriented, production-inspired application.

The objective is to understand the engineering decisions behind conversational AI systems and implement them through a small, maintainable application rather than unnecessarily expanding the project scope.