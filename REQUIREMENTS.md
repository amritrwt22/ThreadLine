# Threadline — Project Requirements

## 1. Project Overview

Threadline is a persistent, context-aware AI chatbot built using Python, FastAPI, Streamlit, LangChain, Google Gemini, and PostgreSQL.

The project focuses on understanding and implementing the engineering challenges behind conversational AI applications, particularly:

- Persistent conversation management.
- LLM integration and response streaming.
- Context-window management.
- Token budgeting and usage tracking.
- Conversation summarization.
- Backend architecture and reliability.

The objective is to build a maintainable, production-inspired application without unnecessarily expanding its scope.

## 2. Technology Stack

| Component | Technology |
|---|---|
| Language | Python |
| Backend | FastAPI |
| Frontend | Streamlit |
| LLM | Google Gemini (Gemini 3.1 Flash-Lite) |
| LLM Framework | LangChain |
| Database | PostgreSQL 16 |
| Database Driver | Psycopg 3 |
| Connection Pooling | Psycopg Connection Pool |
| Vector Extension | pgvector (future use only) |
| API Communication | REST and Server-Sent Events (SSE) |
| Data Validation | Pydantic |
| Configuration | Pydantic Settings |
| Containerization | Docker Compose |

Database access will use Psycopg 3, connection pooling, and raw SQL. SQLAlchemy and ORM-based database access are not part of the project.

## 3. Application Architecture

Threadline follows a client-server architecture.

### Frontend — Streamlit

Responsible for:
- Chat interface and user interactions.
- Conversation list and navigation.
- Displaying conversation history.
- Sending messages to the backend.
- Displaying streamed responses.
- Loading states and error messages.

### Backend — FastAPI

Responsible for:
- Conversation APIs.
- Message APIs.
- Database operations.
- LLM orchestration.
- Context construction and management.
- Prompt management.
- Response streaming.
- Token usage tracking.

### LLM Layer — LangChain and Gemini

Responsible for:
- Model configuration.
- Prompt construction and invocation.
- Streaming model responses.
- Retrieving model usage metadata where available.

### Database — PostgreSQL

Responsible for persistent storage of:
- Conversations.
- Messages.
- Conversation summaries.
- Prompt versions.
- Token usage and relevant metadata.

The frontend must never directly access PostgreSQL or expose Gemini API credentials.

## 4. Functional Requirements

### 4.1 Conversation Management

Users must be able to:

- Create new conversations.
- Maintain multiple independent conversations.
- Switch between existing conversations.
- Delete conversations.
- View a list of existing conversations.
- Automatically generate conversation titles.
- Retrieve previous conversations.

Each conversation must have a unique UUID.

### 4.2 Persistent Message Storage

- Store user messages and assistant responses in PostgreSQL.
- Associate every message with its conversation.
- Preserve message ordering.
- Store message timestamps.
- Retrieve conversation history when a conversation is opened.
- Preserve messages across application restarts.
- Store relevant message metadata, including token usage and status where applicable.

Original messages must remain available even after conversation summarization.

### 4.3 LLM Integration

- Integrate Google Gemini through LangChain.
- Use Gemini 3.1 Flash-Lite as the initial model.
- Maintain configurable model settings.
- Construct prompts using system instructions and conversation context.
- Handle model invocation errors.
- Handle API failures and rate limits.
- Avoid exposing API keys to the frontend.

### 4.4 Streaming Responses

- Stream assistant responses instead of waiting for the complete response.
- Use Server-Sent Events (SSE) between FastAPI and Streamlit.
- Display generated text incrementally.
- Handle interrupted or failed streams.
- Persist completed assistant responses.
- Track the status of messages where necessary.

### 4.5 Context Window Management

The application must manage conversation context rather than sending the entire conversation to Gemini on every request.

Requirements:

- Retrieve relevant recent conversation messages.
- Maintain a configurable context/token budget.
- Account for system prompts and conversation history when constructing model input.
- Retain recent messages within the available budget.
- Avoid exceeding model context limits.
- Handle older conversation history through summarization.

### 4.6 Conversation Summarization

Implement automatic summarization of older conversation history.

Requirements:

- Identify older messages when the context budget requires it.
- Generate a compact summary of older conversation content.
- Store the summary in PostgreSQL.
- Use the summary when constructing future prompts.
- Combine the summary with recent original messages.
- Preserve all original messages in the database.
- Update summaries as conversations grow.

The goal is to maintain conversational continuity without repeatedly sending the entire message history to the model.

### 4.7 Token Usage Tracking

Track token consumption for LLM interactions.

Requirements:

- Capture input and output token usage where available.
- Associate usage with the relevant conversation and message.
- Store usage information in PostgreSQL.
- Make token usage available for inspection.
- Use token information to support context budgeting.

### 4.8 Prompt Management

Implement lightweight system prompt versioning.

Requirements:

- Store system prompt versions.
- Maintain a record of the active prompt.
- Allow the application to use a selected prompt version.
- Associate LLM interactions with the prompt version used where practical.

This is intended to support controlled prompt changes without introducing a complex prompt-management platform.

## 5. Database Requirements

PostgreSQL will be used as the primary persistent data store.

### Planned Tables

#### `conversations`

Stores conversation-level information.

Planned fields:
- `id` — UUID primary key.
- `title` — Conversation title.
- `summary` — Latest conversation summary.
- `created_at` — Creation timestamp.
- `updated_at` — Last updated timestamp.

#### `messages`

Stores individual conversation messages.

Planned fields:
- `id` — BIGINT primary key.
- `conversation_id` — Foreign key referencing conversations.
- `role` — Message role, such as user or assistant.
- `content` — Message content.
- `status` — Message processing status where applicable.
- `metadata` — JSONB metadata, including token usage where applicable.
- `created_at` — Creation timestamp.

#### `prompt_versions`

Stores versioned system prompts.

Planned fields:
- `id` — Primary key.
- `version` — Prompt version identifier.
- `content` — System prompt content.
- `is_active` — Whether the prompt is active.
- `created_at` — Creation timestamp.

### Database Design Considerations

- Use UUIDs for conversation identifiers.
- Use BIGINT identifiers for messages.
- Use JSONB for flexible message metadata.
- Define appropriate foreign keys and constraints.
- Use cascading deletion for messages belonging to a deleted conversation.
- Add indexes for frequently queried columns.
- Maintain timestamps for conversation and message operations.
- Use connection pooling to reuse PostgreSQL connections.
- Use explicit SQL queries through Psycopg 3.

The pgvector extension may remain enabled in PostgreSQL, but embeddings and vector search are outside the initial scope.

## 6. API Requirements

FastAPI will expose the backend functionality through HTTP APIs.

Planned endpoints include:

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/conversations` | Create a conversation |
| GET | `/conversations` | List conversations |
| GET | `/conversations/{id}` | Retrieve a conversation |
| DELETE | `/conversations/{id}` | Delete a conversation |
| GET | `/conversations/{id}/messages` | Retrieve conversation messages |
| POST | `/conversations/{id}/messages/stream` | Send a message and stream the response |

Additional endpoints may be introduced where required.

API requirements:

- Validate request payloads using Pydantic.
- Return appropriate HTTP status codes.
- Handle invalid conversation identifiers.
- Handle database and LLM errors.
- Keep API route handlers separate from business logic.
- Use SSE for streamed responses.

## 7. Frontend Requirements

The Streamlit application should provide a clean and usable chatbot interface.

Required functionality:

- Display a conversation sidebar.
- Create new conversations.
- Switch between conversations.
- Delete conversations.
- Display user and assistant messages.
- Stream assistant responses.
- Restore previous conversation history.
- Display loading and error states.

The frontend should communicate exclusively with FastAPI for application operations.

## 8. Non-Functional Requirements

### Maintainability
- Follow modular backend architecture.
- Separate API routes, services, database access, schemas, and configuration.
- Avoid unnecessary coupling between frontend and backend.
- Keep database queries and business logic out of API route handlers.

### Reliability
- Handle database connection failures.
- Handle Gemini API failures and rate limits.
- Handle interrupted streaming responses.
- Avoid silently losing completed conversation messages.
- Preserve conversation history across restarts.

### Performance
- Use PostgreSQL connection pooling.
- Stream responses incrementally.
- Avoid unnecessarily retrieving or sending complete conversation histories.
- Use context budgeting and summarization to control LLM input size.

### Security
- Keep API keys and credentials in environment variables.
- Never commit `.env` or secrets to Git.
- Keep database access restricted to the backend.
- Do not expose the application publicly without appropriate access restrictions.

### Testing
- Test API endpoints.
- Test database operations.
- Test conversation management.
- Test context construction and summarization.
- Test prompt construction.
- Test important streaming and error-handling workflows.

## 9. Deferred Features — Not Part of the MVP

The following features are explicitly postponed.

### Authentication and Multi-User Support

- User registration.
- Login and logout.
- JWT authentication.
- Password hashing and reset.
- User accounts.
- Multi-user access control.
- User-specific conversation isolation.
- Session management.

**Important:** Threadline is initially a single-user, private application. Authentication is deferred, not implicitly included in the MVP. Until authentication and access control are implemented, deployment must remain private or restricted.

### Other Deferred Features

- RAG and document retrieval.
- Embedding generation.
- Semantic search and vector-based memory.
- AI agents and tool calling.
- MCP integration.
- File uploads and document processing.
- Multiple LLM providers.
- Voice and image interactions.
- Advanced analytics and monitoring.
- Response regeneration.

These features can be considered after the core application is complete.

## 10. MVP Acceptance Criteria

The MVP will be considered functionally complete when the following workflow works reliably:

1. Open Threadline and create a conversation.
2. Send a message and receive a streamed Gemini response.
3. Store both user and assistant messages in PostgreSQL.
4. Close and reopen the application without losing conversation history.
5. Create multiple conversations and switch between them.
6. Delete an existing conversation.
7. Generate and maintain conversation titles.
8. Retrieve older conversational context through stored summaries.
9. Continue a conversation without exceeding the configured context budget.
10. Track token usage for LLM interactions where usage metadata is available.
11. Handle common API, database, and model failures appropriately.
12. Maintain prompt versions and use the active prompt.

## 11. Deployment Considerations

The intended deployment architecture separates the frontend, backend, and database:

- Streamlit frontend hosted independently.
- FastAPI backend hosted as a separate service.
- PostgreSQL hosted database accessible by the backend.

The frontend communicates with the deployed backend through HTTP and SSE.

Authentication is not included in this deployment phase. Any deployed instance must therefore be private or access-restricted.

## 12. Project Scope and Philosophy

Threadline is a learning-oriented, production-inspired application.

The project prioritizes understanding and implementing:

- Backend API design.
- Database design and persistence.
- Connection pooling and transaction management.
- LLM orchestration.
- Streaming responses.
- Context-window management.
- Token budgeting.
- Conversation summarization.
- Error handling and testing.

The goal is not to build every possible chatbot feature. The goal is to build a reliable conversational application with a well-designed backend and a clear understanding of the engineering decisions behind it.

**Scope rule:** Complete and stabilize the core MVP before introducing deferred features.