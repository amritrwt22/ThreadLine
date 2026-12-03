# Threadline

A persistent, context-aware AI chatbot built with Python, FastAPI, Streamlit, LangChain, Google Gemini, and PostgreSQL.

Threadline explores the engineering concepts behind conversational AI applications, including persistent conversations, context management, token budgeting, conversation summarization, and streaming LLM responses.

The goal is to build a maintainable, backend-driven conversational AI application while understanding the engineering decisions behind each component.

## Tech Stack

| Component | Technology |
|---|---|
| Language | Python |
| Backend | FastAPI |
| Frontend | Streamlit |
| LLM | Google Gemini |
| LLM Framework | LangChain |
| Database | PostgreSQL 16 |
| Database Driver | Psycopg 3 |
| Connection Pooling | Psycopg Connection Pool |
| Vector Extension | pgvector (reserved for future use) |
| Database Containerization | Docker Compose |
| Database Management | DBeaver |
| API Communication | REST and Server-Sent Events (SSE) |
| Data Validation | Pydantic |
| Configuration | Pydantic Settings |

## Architecture

Threadline follows a client-server architecture with a modular backend.

The frontend and backend are independent components that communicate through HTTP APIs.

### High-Level Architecture

```text
                 USER
                   |
                   v
          +------------------+
          |    Streamlit     |
          |    Frontend      |
          +------------------+
                   |
             HTTP / SSE
                   |
                   v
          +------------------+
          |     FastAPI      |
          |     Backend      |
          +------------------+
                   |
          +--------+---------+
          |                  |
          v                  v
   +-------------+    +---------------+
   |   Services  |    |  PostgreSQL   |
   |             |    |               |
   | Conversation|    | Conversations |
   | Context     |    | Messages      |
   | Prompt      |    | Summaries     |
   | LLM         |    | Prompt Versions|
   +-------------+    +---------------+
          |
          v
   +-------------+
   |  LangChain  |
   +-------------+
          |
          v
   +-------------+
   |   Gemini    |
   +-------------+
```

### Component Responsibilities

- **Streamlit:** Handles the chat interface and user interactions.
- **FastAPI:** Exposes APIs and coordinates application logic.
- **Services:** Handle conversation management, context construction, prompt management, and LLM orchestration.
- **LangChain:** Manages interaction with the language model.
- **Google Gemini:** Generates AI responses.
- **Psycopg 3:** Handles PostgreSQL connectivity, SQL execution, and connection pooling.
- **PostgreSQL:** Persists conversations, messages, summaries, and other application data.

The frontend never connects directly to PostgreSQL or invokes Gemini. All application operations go through the FastAPI backend.

## Project Structure

```text
threadline/
│
├── backend/
│   ├── api/
│   │
│   ├── core/
│   │
│   ├── db/
│   │
│   ├── models/
│   │
│   ├── schemas/
│   │
│   ├── services/
│   │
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

## Backend Directory Explained

The backend is organized into modules based on their responsibilities. Each directory has a specific purpose.

### 1. `backend/api/` — API Routes

Contains FastAPI route handlers.

These functions receive HTTP requests, validate incoming data, invoke the appropriate service, and return HTTP responses.

Responsibilities:

- Define API endpoints.
- Handle HTTP methods such as GET, POST, PATCH, and DELETE.
- Receive request parameters and payloads.
- Invoke service-layer functions.
- Return appropriate responses and status codes.
- Handle HTTP-specific errors.
- Expose streaming endpoints using Server-Sent Events (SSE).

Example endpoints:

- `POST /conversations`
- `GET /conversations`
- `GET /conversations/{id}`
- `DELETE /conversations/{id}`
- `POST /conversations/{id}/messages/stream`

API routes should remain lightweight. Complex business logic, database queries, and LLM orchestration belong in their respective layers.

### 2. `backend/core/` — Application Configuration

Contains application-wide configuration and shared infrastructure settings.

Responsibilities:

- Load environment variables.
- Manage application settings.
- Configure API keys and external service settings.
- Define shared constants.
- Configure logging.

Examples:

- Database connection URL.
- Gemini API configuration.
- Application environment settings.
- Logging configuration.

Secrets and environment-specific configuration must be loaded from environment variables rather than hardcoded in the application.

### 3. `backend/db/` — Database Connectivity

Contains PostgreSQL connection and connection pool management code.

Threadline uses Psycopg 3 with raw SQL instead of an Object-Relational Mapper (ORM).

Responsibilities:

- Configure the Psycopg connection pool.
- Provide database connections to FastAPI endpoints.
- Manage connection acquisition and release.
- Handle database transactions.
- Manage connection pool startup and shutdown.

Database queries are executed using SQL and Psycopg cursors.

Connection pooling allows the application to reuse existing database connections instead of establishing a new connection for every request.

### 4. `backend/models/` — Domain Models

Contains Python models representing the application's core domain entities, where needed.

Responsibilities:

- Represent conversations and messages as Python objects.
- Define domain-level data structures.
- Separate application data representation from database access.

Planned domain entities:

- `Conversation`
- `Message`
- `PromptVersion`

Database tables, columns, relationships, and constraints are managed through SQL schema definitions and raw SQL queries rather than ORM models.

### 5. `backend/schemas/` — API Data Schemas

Contains Pydantic schemas that define the structure of incoming requests and outgoing API responses.

Responsibilities:

- Validate incoming request data.
- Define API response structures.
- Enforce data types and validation rules.
- Separate API contracts from internal application representations.

Examples:

- `ConversationCreate`
- `ConversationResponse`
- `MessageCreate`
- `MessageResponse`

**Difference between models and schemas:**

- Domain models represent application entities and their data.
- Schemas define the structure and validation rules of API requests and responses.

### 6. `backend/services/` — Business Logic

Contains the core application logic.

Responsibilities:

- Implement conversation management.
- Implement message persistence operations.
- Construct LLM prompts.
- Invoke LangChain and Gemini.
- Retrieve conversation history.
- Manage context windows and token budgets.
- Summarize older conversation history.
- Track token usage.
- Coordinate database operations and LLM calls.

Services should be reusable and independent of HTTP-specific details wherever practical.

### 7. `backend/main.py` — Application Entry Point

The entry point of the FastAPI application.

Responsibilities:

- Create the FastAPI application instance.
- Register API routers.
- Configure middleware.
- Manage application lifecycle events.
- Initialize and close the database connection pool.
- Expose the application to Uvicorn.

The application will be started using Uvicorn.

## Frontend Directory

### `frontend/` — Streamlit User Interface

Contains the Streamlit frontend.

Responsibilities:

- Render the chat interface.
- Display the conversation list.
- Allow users to create, switch, and delete conversations.
- Display conversation history.
- Accept user messages.
- Communicate with the FastAPI backend.
- Display streamed AI responses.
- Show loading states and errors.

The frontend acts as a client of the backend. It should not contain database operations, business logic, or Gemini API credentials.

## Tests Directory

### `tests/` — Automated Testing

Contains automated tests for the application's components.

Planned test areas:

- API endpoint tests.
- Service-layer tests.
- Database operation tests.
- Conversation management tests.
- Context management tests.
- Prompt construction tests.
- Streaming response tests.

Tests should help verify both individual components and important application workflows.

## Root-Level Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | Configure and run PostgreSQL using Docker Compose |
| `requirements.txt` | Python project dependencies |
| `.env` | Local environment variables and secrets |
| `.env.example` | Example environment variable configuration without real secrets |
| `.gitignore` | Files and directories Git should ignore |
| `README.md` | Project documentation |

## Request Flow

When a user sends a chat message, the following workflow takes place:

1. Streamlit sends an HTTP request to FastAPI.
2. An API route receives the request.
3. A Pydantic schema validates the incoming payload.
4. The service layer retrieves the relevant conversation history from PostgreSQL.
5. Context management constructs the model input within the available token budget.
6. LangChain invokes Google Gemini.
7. The backend streams the generated response to Streamlit using SSE.
8. The completed response is persisted in PostgreSQL.
9. The frontend displays the response to the user.

## Planned Features

The core application will focus on the following capabilities:

### Conversation Management

- Create multiple independent conversations.
- Generate unique conversation IDs.
- Switch between conversations.
- Delete conversations.
- Generate conversation titles.
- Persist conversation history.

### LLM Integration

- Integrate Google Gemini through LangChain.
- Stream generated responses.
- Maintain configurable system prompts.
- Track token usage.

### Context Management

- Retrieve relevant conversation history.
- Manage model context windows.
- Implement token budgeting.
- Summarize older conversation history.
- Preserve original messages while maintaining compact summaries.

### Prompt Management

- Maintain versioned system prompts.
- Separate system instructions from conversation messages.
- Track which prompt version is used.

### Backend Reliability

- Use database connection pooling.
- Manage database transactions.
- Handle API and LLM errors.
- Validate incoming requests.
- Test important application workflows.

## Deferred Features

The following features are intentionally postponed until the core application is complete.

- User registration and authentication.
- JWT-based authentication.
- Multi-user access control.
- User-specific conversation isolation.
- Password reset and session management.
- Retrieval-Augmented Generation (RAG).
- Embedding generation and vector search.
- AI agents and tool calling.
- Model Context Protocol (MCP) integration.
- File uploads and document processing.
- Multiple LLM providers.
- Voice and image interactions.
- Advanced analytics and monitoring.

The PostgreSQL deployment uses the pgvector-enabled image so vector capabilities can be explored later without changing the database image. Embeddings and vector search are not part of the initial implementation.

**Deployment note:** Authentication and user isolation are deferred. Until they are implemented, the application must remain private or otherwise access-restricted.

## Development Setup

Local development uses the following tools:

- Python virtual environment for dependency isolation.
- PostgreSQL running through Docker Compose.
- Psycopg 3 for database connectivity.
- FastAPI running through Uvicorn.
- Streamlit running independently.
- DBeaver for database inspection and SQL execution.

Environment-specific values and API keys are configured through `.env`. The `.env.example` file provides a template for setting up the project on another machine.

See the project requirements document for detailed functional and non-functional requirements.

## Project Philosophy

Threadline is a learning-oriented, production-inspired application.

The objective is to understand the engineering decisions behind conversational AI systems and implement them through a small, maintainable application.

The focus is on:

- Clear separation of responsibilities.
- Explicit database operations using SQL.
- Reliable conversation persistence.
- Efficient context management.
- Streaming LLM interactions.
- Maintainable backend architecture.
- Testing and handling failure scenarios.

Rather than unnecessarily expanding the scope, Threadline prioritizes building a reliable core application and understanding the engineering behind it.