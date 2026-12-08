# Threadline — Project Requirements

## 1. Project Overview

Threadline is a persistent, context-aware AI chatbot built using Python, FastAPI, Streamlit, LangChain, Google Gemini, and PostgreSQL.

The project aims to demonstrate the engineering principles behind building reliable, maintainable, and observable LLM-powered applications.

It is not intended to be a generic chatbot wrapper around an LLM API. The focus is on understanding and implementing the engineering challenges involved in conversational AI systems.

Core areas include:

- Persistent conversation and message management.
- LLM integration using LangChain.
- Prompt engineering and prompt management.
- Streaming model responses.
- Context construction and context-window management.
- Token budgeting and usage tracking.
- Conversation summarization and long-term conversational continuity.
- Database transaction management and reliability.
- LLM observability and execution tracing.
- LLM evaluation and quality measurement.
- Error handling, retries, and failure recovery.
- Automated testing and regression prevention.
- Modular backend architecture.

The objective is to build a high-quality, production-inspired application that demonstrates sound backend and LLM engineering practices.

Threadline is initially a single-user application. Authentication and multi-user support are explicitly deferred.

### 1.1 Engineering and Learning Philosophy

Threadline is also a structured engineering learning project.

The implementation should help develop a deep understanding of the problems being solved, not merely produce working code.

For every significant feature or architectural decision, follow this learning sequence:

1. **The problem:** Understand the engineering problem and why it matters.
2. **The conventional approach:** Understand how we would solve the problem using Python, SQL, or standard application code without relying on LangChain or another framework.
3. **The limitations:** Identify the shortcomings, complexity, or maintenance problems of the conventional approach.
4. **The appropriate solution:** Introduce the relevant framework, abstraction, or engineering pattern and explain why it is a better fit.
5. **Implementation:** Design and implement the solution with clear responsibilities and interfaces.
6. **Testing:** Verify normal behavior, edge cases, and failure scenarios.
7. **Trade-offs:** Understand what the solution improves and what complexity it introduces.
8. **Engineering and interview perspective:** Discuss likely senior-engineer questions, alternative designs, and how to justify the decisions.

This process applies particularly to LangChain, context engineering, summarization, evaluation, observability, streaming, and reliability.

The goal is to understand both the underlying engineering and the framework that helps solve it.

The implementation should not introduce a LangChain feature merely to demonstrate familiarity with LangChain. Every abstraction must have a clear purpose.

---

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
| Testing | pytest |
| LLM Evaluation | Evaluation datasets and appropriate evaluation tools |
| LLM Observability | LangChain callbacks and LangSmith, subject to privacy and cost considerations |

Database access will use Psycopg 3, connection pooling, and raw SQL.

SQLAlchemy and ORM-based database access are not part of the project.

The exact versions of LangChain integrations and supporting packages will be pinned and verified during implementation. Framework APIs must be checked against the installed versions rather than relying on outdated examples.

---

## 3. Application Architecture

Threadline follows a client-server architecture with a modular backend.

The backend is divided into five logical areas:

1. API layer.
2. Service layer.
3. LLM layer.
4. Database layer.
5. Evaluation and observability capabilities.

These are logical responsibilities, not a requirement to create a separate module or service for every capability.

### 3.1 Frontend — Streamlit

Responsible for:

- Chat interface and user interactions.
- Conversation list and navigation.
- Displaying conversation history.
- Sending messages to the backend.
- Displaying streamed responses incrementally.
- Loading states and error messages.
- Communicating with FastAPI through HTTP and SSE.

The frontend must never directly access PostgreSQL or contain Gemini API credentials.

### 3.2 Backend API Layer — FastAPI

Responsible for:

- Exposing conversation and message endpoints.
- Validating incoming requests.
- Returning appropriate HTTP responses.
- Handling Server-Sent Events (SSE).
- Translating service-layer results and errors into API responses.

API route handlers must remain thin.

They should delegate business operations to the service layer rather than contain database queries, transaction management, or LLM orchestration.

### 3.3 Service Layer — Business Logic and Orchestration

The service layer coordinates the application's business workflows.

| Component | Responsibility |
|---|---|
| `chat_service.py` | Main orchestrator for a complete chat turn, including normal and streaming responses. |
| `context_builder.py` | Retrieves and constructs the conversation context required for an LLM invocation. |
| `summary_service.py` | Determines when summarization is required and coordinates summary generation and persistence. |
| `conversation_service.py` | Handles conversation-level operations such as creation, listing, retrieval, renaming, and deletion. |

Architectural principles:

- `chat_service.py` determines the sequence of operations but delegates context construction, model communication, summarization, and persistence.
- `context_builder.py` prepares model input. It does not call the LLM or write to the database.
- `summary_service.py` owns summarization decisions and the summarization workflow.
- `conversation_service.py` handles conversation management independently of chat generation.
- Services coordinate repositories and other components. They do not contain raw SQL.
- Services own transaction boundaries for their workflows.
- Repositories execute database operations using supplied connections and do not commit or roll back transactions independently.

### 3.4 LLM Layer — LangChain and Gemini

The LLM layer isolates model-specific functionality from the service layer.

| Component | Responsibility |
|---|---|
| `gemini_client.py` | Configures Gemini through LangChain and exposes generation and streaming operations. |
| `prompt_loader.py` | Loads Git-managed prompt files. |
| Token utilities | Token counting and token-budget utilities where reusable or substantial. |

The LLM layer should use LangChain capabilities deliberately.

The following capabilities are candidates for implementation:

**A. Model and message abstractions**

- Integrate Gemini through the LangChain Google integration.
- Use standardized message representations such as system, human, and AI messages.
- Understand how model responses expose content, metadata, and token usage.
- Avoid coupling application services to provider-specific response formats.

**B. Prompt management**

- Use `ChatPromptTemplate` and appropriate message placeholders.
- Keep prompt content separate from Python application logic.
- Maintain separate chat and summarization prompts.
- Support consistent prompt construction.

**C. Runnable composition and LCEL**

- Learn LangChain's Runnable interface and composition model.
- Use compositions such as `prompt | model` where they simplify the implementation.
- Understand invocation, asynchronous invocation, streaming, and runnable configuration.
- Avoid unnecessary nested chains and abstractions.

**D. Async execution and streaming**

- Use asynchronous model invocation where appropriate.
- Support streaming through LangChain's streaming interfaces.
- Understand how streamed chunks differ from final model responses.
- Capture final response metadata and usage information where supported.

**E. Structured output**

- Explore structured output for operations that need predictable data rather than free-form text.
- A potential use case is conversation title generation.
- Use Pydantic models to validate structured results.
- Verify that the chosen Gemini integration supports the required structured-output behavior.

**F. Reliability**

- Configure appropriate timeouts.
- Implement controlled retries for transient failures.
- Classify errors where useful.
- Avoid retrying a partially emitted stream in a way that duplicates output.
- Handle provider-specific failures without leaking implementation details into services.

**G. Observability**

- Understand LangChain callbacks and runnable configuration.
- Capture useful metadata such as operation type, model, latency, and usage.
- Explore LangSmith tracing where appropriate.
- Keep observability independent of the business logic.

Not every capability must be introduced immediately. Each will be implemented when its underlying problem is understood and its benefit is clear.

The service layer should request model operations through the LLM client rather than configure or invoke Gemini directly.

The same LLM infrastructure will be reused by chat generation and conversation summarization, with different prompts and operation metadata.

### 3.5 Database Layer — PostgreSQL and Repositories

PostgreSQL is the primary persistent data store.

| Repository | Responsibility |
|---|---|
| `conversation_repository.py` | Reading and writing conversation records. |
| `message_repository.py` | Reading and writing messages. |
| `conversation_summary_repository.py` | Reading and writing conversation summaries and checkpoints. |
| `llm_call_repository.py` | Recording LLM invocations, token usage, execution metadata, and failures. |

Repositories are responsible only for database operations.

They must not contain business workflows, LLM calls, prompt construction, or API-specific logic.

### 3.6 Evaluation and Observability

Evaluation and observability are separate engineering concerns.

**Observability answers:**

- What happened during a model invocation?
- Which model was used?
- How long did it take?
- How many tokens were consumed?
- Did the operation fail?
- Which application operation triggered it?
- Where did the workflow spend time?

**Evaluation answers:**

- Was the generated response good?
- Did the system use the relevant conversation history?
- Did summarization preserve important information?
- Did a prompt change improve or degrade the output?
- Did a new model introduce regressions?

Both are important to building a reliable LLM application.

They will be introduced incrementally rather than implemented as a large monitoring platform.

---

## 4. Planned Project Structure

The backend should remain modular. Each file should have a clearly defined responsibility.

```text
Threadline/
│
├── backend/
│   ├── main.py
│   ├── config.py
│   │
│   ├── api/
│   │   ├── routes/
│   │   │   ├── chat.py
│   │   │   └── conversations.py
│   │   │
│   │   └── schemas/
│   │       ├── chat.py
│   │       └── conversation.py
│   │
│   ├── services/
│   │   ├── chat_service.py
│   │   ├── context_builder.py
│   │   ├── summary_service.py
│   │   └── conversation_service.py
│   │
│   ├── llm/
│   │   ├── gemini_client.py
│   │   └── prompt_loader.py
│   │
│   ├── db/
│   │   ├── database.py
│   │   ├── schema.sql
│   │   │
│   │   └── repositories/
│   │       ├── conversation_repository.py
│   │       ├── message_repository.py
│   │       ├── conversation_summary_repository.py
│   │       └── llm_call_repository.py
│   │
│   └── prompts/
│       ├── chat_prompt.txt
│       └── summarization_prompt.txt
│
├── frontend/
│   └── app.py
│
├── tests/
│   ├── repositories/
│   ├── services/
│   ├── api/
│   ├── integration/
│   └── evaluation/
│
├── evals/
│   ├── datasets/
│   └── README.md
│
├── docker-compose.yml
├── requirements.txt
├── .env
├── .gitignore
└── README.md
```

This is the planned organization, not a requirement to create all directories immediately.

Additional modules may be introduced when a component genuinely grows and warrants separation.

For example:

- A separate evaluation runner may be introduced when evaluation workflows become substantial.
- A dedicated observability module may be introduced if callback and tracing configuration grows.
- Token utilities can initially remain in `context_builder.py` and be extracted when justified.

The project should avoid unnecessary abstractions, generic frameworks, and one-file-per-function fragmentation.

### 4.1 Architecture Diagram

```mermaid
flowchart TD
    UI["Streamlit Frontend"]

    subgraph API["FastAPI Layer"]
        CHAT_API["Chat Routes"]
        CONV_API["Conversation Routes"]
        SCHEMAS["Pydantic Schemas"]
    end

    subgraph SERVICES["Service Layer"]
        CHAT["Chat Service<br/>Main Orchestrator"]
        CONTEXT["Context Builder"]
        SUMMARY["Summary Service"]
        CONV["Conversation Service"]
    end

    subgraph LLM["LLM Layer"]
        GEMINI["Gemini Client<br/>LangChain"]
        PROMPT["Prompt Loader"]
    end

    subgraph DB["Database Layer"]
        CONV_REPO["Conversation Repository"]
        MSG_REPO["Message Repository"]
        SUM_REPO["Summary Repository"]
        CALL_REPO["LLM Call Repository"]
        POSTGRES[("PostgreSQL")]
    end

    subgraph QUALITY["Quality and Observability"]
        CALLBACKS["LangChain Callbacks"]
        TRACE["Tracing and Execution Metadata"]
        EVAL["Evaluation Datasets and Tests"]
    end

    UI --> CHAT_API
    UI --> CONV_API

    CHAT_API --> SCHEMAS
    CONV_API --> SCHEMAS

    CHAT_API --> CHAT
    CONV_API --> CONV

    CHAT --> CONTEXT
    CHAT --> GEMINI
    CHAT --> SUMMARY

    CONTEXT --> MSG_REPO
    CONTEXT --> SUM_REPO

    SUMMARY --> GEMINI
    SUMMARY --> SUM_REPO
    SUMMARY --> MSG_REPO

    CONV --> CONV_REPO

    CHAT --> CONV_REPO
    CHAT --> MSG_REPO
    CHAT --> CALL_REPO

    GEMINI --> PROMPT
    GEMINI --> CALLBACKS
    CALLBACKS --> TRACE

    CONV_REPO --> POSTGRES
    MSG_REPO --> POSTGRES
    SUM_REPO --> POSTGRES
    CALL_REPO --> POSTGRES

    EVAL --> GEMINI
    EVAL --> CONTEXT
```

**Dependency rule:** API routes call services; services coordinate repositories and LLM components; repositories communicate with PostgreSQL. Evaluation code exercises the application components without becoming part of the normal chat request path.

---

## 5. Functional Requirements

### 5.1 Conversation Management

Users must be able to:

- Create new conversations.
- Maintain multiple independent conversations.
- Switch between existing conversations.
- Delete conversations.
- View a list of existing conversations.
- Automatically generate conversation titles.
- Rename conversations.
- Retrieve previous conversations.

Each conversation must have a unique UUID.

Conversation deletion will use soft deletion.

Deleted conversations must not appear in normal conversation listings or be accessible through normal conversation operations.

Conversation activity timestamp rules:

- Creating a conversation sets its initial timestamps.
- Adding a new user message refreshes `updated_at`.
- Changing the conversation title refreshes `updated_at`.
- Adding an assistant response does not refresh `updated_at`.
- Updating a conversation summary does not refresh `updated_at`.
- Recording LLM calls or retrieving messages does not refresh `updated_at`.

These rules ensure that conversation ordering reflects user activity rather than internal processing operations.

### 5.2 Persistent Message Storage

- Store user messages and assistant responses in PostgreSQL.
- Associate every message with its conversation.
- Preserve message ordering.
- Store message timestamps.
- Retrieve conversation history when a conversation is opened.
- Preserve messages across application restarts.
- Store message status where necessary, particularly for generation and streaming workflows.
- Store relevant message metadata in JSONB where appropriate.

Original messages must remain available even after conversation summarization.

### 5.3 LLM Integration

- Integrate Google Gemini through LangChain.
- Use Gemini 3.1 Flash-Lite as the initial model.
- Maintain configurable model settings.
- Load system instructions from Git-managed prompt files.
- Construct model input using the system prompt and conversation context.
- Handle model invocation errors.
- Handle API failures, rate limits, and timeouts.
- Retrieve model usage metadata where available.
- Avoid exposing API keys to the frontend.

The LLM client must provide both normal generation and streaming capabilities.

The implementation should explore appropriate LangChain capabilities, including:

- Chat model and message abstractions.
- `ChatPromptTemplate`.
- Runnable composition and LCEL.
- Asynchronous invocation.
- Streaming.
- Structured output.
- Callbacks and tracing.
- Timeouts and controlled retries.

The exact APIs and supported features must be verified against the installed LangChain Google integration version.

### 5.4 Streaming Responses

- Stream assistant responses rather than waiting for the complete response.
- Use Server-Sent Events (SSE) between FastAPI and Streamlit.
- Display generated text incrementally.
- Handle interrupted and failed streams.
- Persist completed assistant responses.
- Track the status of a generation where necessary.
- Record LLM invocation metadata, including failures.

The normal and streaming chat operations should reuse the same underlying components and business logic. They should not become two independent implementations of the entire chat workflow.

The implementation must distinguish between:

- A generation that completed successfully.
- A generation that failed before producing output.
- A generation that produced partial output but was interrupted.
- A generation that completed at the model level but failed during persistence.

The exact persistence strategy for partial streamed responses will be defined during implementation.

Interrupted generations must never be silently represented as successfully completed messages.

Retries must be designed carefully. A retry after partial output has been emitted must not cause duplicated or inconsistent responses.

### 5.5 Context Construction and Context-Window Management

The application must manage conversation context rather than sending the entire conversation to Gemini on every request.

Responsibilities of `context_builder.py`:

- Retrieve the latest stored conversation summary, if one exists.
- Retrieve messages after the summary checkpoint.
- Arrange messages in chronological order.
- Include the new user message in the model input.
- Apply a configurable context/token budget.
- Account for the system prompt and conversation history when determining available capacity.
- Retain recent messages within the available budget.
- Avoid exceeding model context limits.
- Use summarization to retain older conversational information.

General context structure:

```text
System Prompt
      |
      v
Conversation Summary (if available)
      |
      v
Original Messages After Summary Checkpoint
      |
      v
New User Message
      |
      v
Final Context Sent to the LLM
```

The context builder is responsible for preparing the model input. It does not invoke Gemini or persist messages.

Token counting should use the best available model-compatible method.

Where exact token counting is unavailable or expensive, the system should use a documented approximation with an appropriate safety margin.

The context budget must account for output-token reservations and not simply fill the entire model context window with input.

### 5.6 Conversation Summarization

Implement automatic summarization of older conversation history.

Responsibilities of `summary_service.py`:

- Determine when summarization is required.
- Identify the messages that should be included in the next summary.
- Retrieve the required original messages.
- Generate a compact summary using the summarization prompt.
- Store the updated summary and its checkpoint in PostgreSQL.
- Ensure subsequent context construction includes the latest summary and messages after its checkpoint.
- Handle summarization failures without corrupting the existing summary.

The summary checkpoint identifies the latest message included in the stored summary.

Original messages must never be deleted merely because they have been summarized.

Summarization must not run unnecessarily on every user message. Its trigger will be based on context requirements and the configured summarization policy.

The decision to execute summarization synchronously or as a background task will be finalized during implementation.

A summarization failure must not invalidate an assistant response that has already been successfully generated and persisted.

Summarization quality must also be evaluated.

Evaluation should consider whether:

- Important facts are retained.
- User preferences and relevant context are preserved.
- Important decisions and unresolved tasks are retained.
- Details are not incorrectly introduced.
- The summary remains useful for answering subsequent questions.
- Repeated summarization does not progressively lose essential information.

### 5.7 LLM Call and Token Usage Tracking

Track every relevant LLM invocation, including chat generation, summarization, and title generation where applicable.

Requirements:

- Record the model used.
- Associate the invocation with the relevant conversation.
- Associate it with a message when applicable.
- Capture input and output token usage where available.
- Record total token usage where available or derive it from available counts.
- Record invocation status.
- Record latency or execution duration.
- Record useful error information for failed invocations.
- Record the operation type, such as chat, summarization, or title generation.
- Make usage information available for inspection.
- Use token information to support context budgeting where appropriate.

LLM call logging must remain independent of prompt versioning.

A failed LLM invocation must be recorded even when no assistant message is successfully created.

This includes failures during generation or streaming.

Usage metadata may not be available for every failed invocation. Missing usage information must be handled without preventing failure logging.

The logging design must avoid storing complete prompt and response contents unnecessarily. Sensitive conversational content should not be copied into operational metadata without a clear need.

---

## 6. Database Requirements

PostgreSQL will be used as the primary persistent data store.

The database will use four tables:

1. `conversations`
2. `messages`
3. `conversation_summaries`
4. `llm_calls`

### 6.1 `conversations`

Stores conversation-level information.

Planned fields:

- `id` — UUID primary key.
- `title` — Conversation title.
- `created_at` — Creation timestamp.
- `updated_at` — Last user activity or title-change timestamp.
- `deleted_at` — Soft-deletion timestamp, nullable.

Conversation summaries are stored separately in `conversation_summaries`.

The conversations table does not need a duplicate summary column.

### 6.2 `messages`

Stores individual conversation messages.

Planned fields:

- `id` — BIGINT primary key.
- `conversation_id` — Foreign key referencing conversations.
- `role` — Message role, such as user or assistant.
- `content` — Message content.
- `status` — Message processing status where applicable.
- `metadata` — JSONB metadata where appropriate.
- `created_at` — Creation timestamp.

Messages must preserve their original content and ordering.

### 6.3 `conversation_summaries`

Stores rolling conversation summaries and their checkpoints.

Planned information:

- Summary record identifier.
- `conversation_id` — Foreign key referencing conversations.
- Summary content.
- Checkpoint identifying the latest message included in the summary.
- Creation or update timestamp.

The checkpoint is essential for determining which original messages must be included alongside the stored summary in future LLM requests.

The summary storage strategy must support updating the summary as the conversation grows without losing the ability to retrieve original messages.

Summary content and checkpoint updates must be consistent and atomic.

### 6.4 `llm_calls`

Stores metadata about individual LLM invocations.

Planned information:

- LLM call identifier.
- `conversation_id` — Associated conversation.
- `message_id` — Associated message where applicable.
- Model identifier.
- Operation type.
- Input token count.
- Output token count.
- Total token count.
- Invocation status.
- Execution duration or latency.
- Error type and message where applicable.
- Creation timestamp.

The table must support logging failed invocations, including calls that do not produce an assistant message.

LLM calls must remain independent of database prompt-version records.

### 6.5 Database Design Considerations

- Use UUIDs for conversation identifiers.
- Use BIGINT identifiers for messages.
- Use JSONB for flexible message metadata where appropriate.
- Define appropriate foreign keys and constraints.
- Add indexes for frequently queried columns.
- Preserve message ordering.
- Support efficient retrieval of messages after a summary checkpoint.
- Use soft deletion for conversations.
- Maintain consistent timestamp behavior.
- Use connection pooling to reuse PostgreSQL connections.
- Use explicit SQL queries through Psycopg 3.
- Keep database operations inside repository modules.
- Use explicit transaction boundaries in the service layer.

The pgvector extension may remain enabled in PostgreSQL, but embeddings and vector search are outside the initial scope.

---

## 7. Transaction Management and Reliability

Transaction ownership belongs to the service layer, not individual repositories.

Repositories execute the operations requested by services using the supplied database connection. They must not independently commit or roll back transactions.

### 7.1 Chat Turn Transaction Flow

A normal chat turn should follow this general sequence:

```text
1. Persist User Message
   --------------------
   Validate conversation
   Insert user message
   Update conversation activity
   COMMIT

2. Build Context
   -------------
   Retrieve summary
   Retrieve messages after checkpoint
   Construct LLM input
   Release database resources

3. Generate Response
   -----------------
   Call Gemini
   No database transaction held during model invocation

4. Persist Successful Response
   ----------------------------
   Save assistant message
   Record successful LLM invocation
   COMMIT

5. Handle Generation Failure
   -------------------------
   Open a fresh transaction
   Record failed LLM invocation
   COMMIT
   Propagate the error
```

The user message must remain persisted even if the subsequent LLM invocation fails.

The application must not hold an open database transaction while waiting for an external LLM response.

Database connections should also be released during potentially long-running model calls wherever practical.

### 7.2 Atomicity and Failure Handling

- Related database writes that must succeed together should be performed within the same transaction.
- A successfully generated assistant response and its successful LLM call record should be persisted consistently.
- A failed generation must be recorded in a new transaction after any failed transaction has been rolled back.
- Database failures must not be silently ignored.
- Existing conversation summaries must remain intact when a new summarization attempt fails.
- Summary content and its checkpoint must be updated consistently.
- Interrupted streaming generations must be handled explicitly.
- Timeouts must be configured for external model operations.
- Retries must be limited to appropriate transient failures.
- Retried operations must not create duplicate messages or inconsistent state.

### 7.3 Idempotency and Concurrent Operations

The implementation should consider:

- Duplicate requests caused by client retries.
- Two messages being submitted to the same conversation concurrently.
- Two summarization attempts trying to update the same checkpoint.
- Interrupted requests that may have completed on the server.
- Duplicate persistence caused by retrying a database operation.

A simple, appropriate mechanism should be selected when these scenarios are implemented.

Do not introduce distributed locks, queues, or complex concurrency infrastructure without a demonstrated requirement.

---

## 8. LLM Observability

Observability is a core requirement, not an optional finishing touch.

An LLM application is difficult to debug using only the final response. We need to understand what happened throughout the generation workflow.

### 8.1 Application-Level Observability

The application should provide useful visibility into:

- Chat request execution.
- Context construction duration.
- Model invocation duration.
- Summarization duration.
- Database operation failures.
- Model errors and timeouts.
- Streaming completion and interruption.
- Token consumption.
- LLM invocation status.

Structured application logs should be used where practical.

Logs should include useful correlation information, such as conversation ID and operation type, without exposing secrets or unnecessary conversational content.

### 8.2 LangChain Callbacks and Tracing

We should learn and use LangChain's callback and runnable configuration mechanisms to observe model execution.

Potential information to capture:

- Model invocation start and end.
- Operation type.
- Model identifier.
- Duration.
- Token usage.
- Errors.
- Relevant execution metadata.
- Parent/child execution relationships where applicable.

We will explore LangSmith for tracing and debugging LangChain workflows.

Tracing should help us understand:

- What input was passed to a model.
- Which prompt and components were involved.
- Where an execution failed.
- How long individual steps took.
- How much usage was incurred.
- How a multi-step workflow behaved.

Tracing configuration must be explicit.

External tracing must not be enabled blindly. We must understand what data is transmitted, apply privacy controls, and avoid sending sensitive conversation contents to an external service without making an informed decision.

Local logs and database records must remain useful even when external tracing is disabled.

### 8.3 Observability and Usage Data

The `llm_calls` table provides persistent operational records.

LangChain callbacks and tracing provide execution-level visibility.

These are complementary:

- Database records support application-level usage history and inspection.
- Tracing helps debug the internal execution of model workflows.
- Structured logs help correlate events across the application.

Do not duplicate every tracing detail into PostgreSQL.

The database should store the information that the application needs to retain and query.

### 8.4 Metrics and Operational Health

As the project matures, useful metrics should include:

- Total LLM calls.
- Successful and failed invocation counts.
- Average and percentile latency where meaningful.
- Input and output token usage.
- Summarization frequency.
- Streaming completion and interruption rates.
- Context construction duration.
- Model timeout and rate-limit frequency.

For the initial implementation, lightweight logging and persisted invocation metadata are sufficient.

A full metrics platform is not required unless the application grows enough to justify it.

---

## 9. LLM Evaluation and Quality Assurance

Evaluation is a core part of Threadline.

A model returning a response does not mean the response is correct or that the conversational system is working well.

Traditional unit tests can verify code behavior, but they cannot fully establish the quality of generated responses, summaries, or context selection.

We therefore need an evaluation approach specifically for LLM behavior.

### 9.1 Evaluation Objectives

The evaluation system should help answer:

- Does Threadline answer questions using the correct conversation context?
- Does it preserve important details across long conversations?
- Does summarization retain relevant information?
- Does the context builder include the messages necessary to answer a question?
- Do prompt changes improve or degrade output quality?
- Does a model change introduce regressions?
- Are generated structured outputs valid?
- Does the system avoid inventing details when the context does not contain an answer?

### 9.2 Evaluation Dataset

Create a small, version-controlled evaluation dataset containing representative scenarios.

The dataset should grow as new features are implemented.

Potential categories:

**A. Conversational continuity**

- Ask about a fact mentioned earlier.
- Ask about a decision made several messages ago.
- Refer to an earlier unresolved task.
- Ask a follow-up that requires understanding previous messages.

**B. Context construction**

- Verify that recent messages are included.
- Verify that messages before and after a summary checkpoint are handled correctly.
- Verify that the relevant summary is included.
- Verify that context budgeting does not discard necessary recent information.

**C. Summarization**

- Verify retention of important facts.
- Verify preservation of user preferences and decisions.
- Verify that irrelevant details are compressed.
- Verify that no unsupported facts are introduced.
- Verify continuity after multiple summarization cycles.

**D. Response quality**

- Relevance to the user's question.
- Correctness against known expected information.
- Appropriate use of supplied context.
- Avoidance of unsupported claims.
- Following the requested response format.

**E. Structured output**

- Valid schema.
- Required fields present.
- Correct data types.
- Appropriate handling of invalid or incomplete output.

### 9.3 Evaluation Methods

Use a combination of methods.

**Deterministic tests**

Where expected behavior is unambiguous, use normal assertions.

Examples:

- Required context message is present.
- Message ordering is correct.
- Checkpoint is correct.
- Structured output validates.
- A summary does not include messages beyond its checkpoint.

**Reference-based evaluation**

For selected test cases, compare model output against expected facts or expected information.

**LLM-as-a-judge**

Explore using an evaluation model to assess subjective qualities such as relevance, completeness, and faithfulness.

LLM-as-a-judge results must not be treated as unquestionable truth. Judge prompts, scoring criteria, and limitations should be understood and documented.

**Manual evaluation**

Manually inspect representative cases, particularly when developing prompts or changing summarization behavior.

Automated scores should complement, not replace, engineering judgment.

### 9.4 Regression Evaluation

A prompt or model change can improve one case while breaking another.

The evaluation dataset should be reusable so that we can compare behavior across:

- Prompt changes.
- Model changes.
- Context-building changes.
- Summarization changes.
- Token-budget changes.

We should maintain baseline results for important scenarios and investigate significant regressions before accepting a change.

Evaluation should be reproducible as far as practical, while recognizing that LLM output can vary between runs.

### 9.5 Evaluation Tooling

Start with ordinary Python tests and a simple evaluation runner.

As the evaluation suite becomes more substantial, explore LangSmith evaluation capabilities or other suitable tools.

The tool should solve an actual problem, such as managing datasets, running experiments, comparing outputs, or tracking evaluation results.

Do not add an evaluation framework merely for its name.

### 9.6 Evaluation and Testing Are Different

| Testing | LLM Evaluation |
|---|---|
| Verifies deterministic application behavior. | Measures generated output quality. |
| Uses assertions and expected values. | Uses references, scoring criteria, or evaluators. |
| Detects code and integration failures. | Detects quality and behavioral regressions. |
| Usually repeatable and deterministic. | May involve non-deterministic model outputs. |
| Example: messages are retrieved in chronological order. | Example: the answer correctly recalls a fact from earlier conversation history. |

Both are required.

---

## 10. Prompt Management

Prompts will be maintained as files within the Git repository.

Planned files:

```text
backend/
└── prompts/
    ├── chat_prompt.txt
    └── summarization_prompt.txt
```

Requirements:

- Store the chat system prompt in `chat_prompt.txt`.
- Store the summarization prompt in `summarization_prompt.txt`.
- Load prompt contents through `prompt_loader.py`.
- Use the appropriate prompt for each LLM operation.
- Use LangChain prompt abstractions to construct model messages.
- Track prompt changes through Git commits.
- Keep prompt content separate from application logic.

Git is the source of truth for prompt history.

There will be no database-managed prompt versioning, active prompt records, or prompt version activation mechanism in the MVP.

The application will use the prompt files present in the deployed code version.

LLM invocation records do not need a foreign key or direct dependency on a database prompt-version record.

Prompt changes should be evaluated against the available evaluation dataset where relevant.

---

## 11. API Requirements

FastAPI will expose backend functionality through HTTP APIs.

Planned endpoints:

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/conversations` | Create a conversation |
| GET | `/conversations` | List conversations |
| GET | `/conversations/{id}` | Retrieve a conversation |
| PATCH | `/conversations/{id}` | Rename or update conversation details |
| DELETE | `/conversations/{id}` | Soft-delete a conversation |
| GET | `/conversations/{id}/messages` | Retrieve conversation messages |
| POST | `/conversations/{id}/messages/stream` | Send a message and stream the response |

Additional endpoints may be introduced where required.

API requirements:

- Validate request payloads using Pydantic.
- Return appropriate HTTP status codes.
- Handle invalid or deleted conversation identifiers.
- Handle database and LLM errors.
- Keep API route handlers separate from business logic.
- Use SSE for streamed responses.
- Support appropriate error and completion events for streaming.
- Avoid exposing internal stack traces or sensitive provider information to clients.

API routes must delegate application operations to the service layer.

They must not directly execute repository workflows, construct prompts, or invoke Gemini.

---

## 12. Frontend Requirements

The Streamlit application should provide a clean and usable chatbot interface.

Required functionality:

- Display a conversation sidebar.
- Create new conversations.
- Switch between conversations.
- Rename conversations.
- Delete conversations.
- Display user and assistant messages.
- Stream assistant responses incrementally.
- Restore previous conversation history.
- Display loading and error states.
- Handle interrupted streaming responses appropriately.

The frontend should communicate exclusively with FastAPI for application operations.

It must not access PostgreSQL or call Gemini directly.

---

## 13. Non-Functional Requirements

### 13.1 Maintainability

- Follow a modular backend architecture.
- Separate API routes, services, LLM components, database repositories, schemas, and configuration.
- Give each module a clearly defined responsibility.
- Keep API route handlers thin.
- Keep database queries inside repositories.
- Keep model-specific implementation details inside the LLM layer.
- Avoid unnecessary abstractions and overengineering.
- Avoid large files that combine unrelated responsibilities.

### 13.2 Reliability

- Handle database connection failures.
- Handle Gemini API failures, rate limits, and timeouts.
- Handle interrupted streaming responses.
- Record failed LLM invocations.
- Avoid silently losing completed conversation messages.
- Preserve conversation history across application restarts.
- Use transaction boundaries to prevent inconsistent database state.
- Ensure summary failures do not corrupt previously stored summaries.
- Use appropriate retry policies.
- Avoid duplicate operations when requests are retried.
- Handle incomplete or invalid structured model output.

### 13.3 Performance

- Use PostgreSQL connection pooling.
- Release database transactions and connections during external LLM calls wherever practical.
- Stream responses incrementally.
- Avoid unnecessarily retrieving or sending complete conversation histories.
- Use context budgeting and summarization to control LLM input size.
- Use indexes to support frequently executed database queries.
- Monitor model latency and token usage.
- Avoid unnecessary LLM calls, especially for summarization and title generation.

### 13.4 Security and Privacy

- Keep API keys and credentials in environment variables.
- Never commit `.env` files or secrets to Git.
- Keep database access restricted to the backend.
- Do not expose Gemini credentials to the frontend.
- Do not expose the application publicly without appropriate access restrictions.
- Avoid logging API keys, credentials, or unnecessary user content.
- Understand what information is transmitted to external tracing and evaluation services.
- Apply appropriate privacy controls before enabling external observability or evaluation tools.

### 13.5 Testing

Testing should cover:

**Repository tests**
- Database CRUD operations.
- Message ordering.
- Checkpoint retrieval.
- Constraints and foreign keys.
- LLM call recording.

**Service tests**
- Conversation workflows.
- Chat turn orchestration.
- Context construction.
- Summarization decisions.
- Transaction boundaries.
- Failure handling.

**LLM integration tests**
- Prompt loading and construction.
- Model invocation.
- Async invocation.
- Streaming.
- Usage metadata extraction.
- Structured output where supported.
- Timeouts and retry behavior.

**API tests**
- Conversation endpoints.
- Chat endpoint.
- SSE behavior.
- Invalid requests.
- Error responses.

**Integration tests**
- Complete chat workflows.
- Database persistence.
- Model failure handling.
- Summary generation and recovery.
- Streaming interruption.

**Evaluation tests**
- Conversational continuity.
- Context relevance.
- Summary quality.
- Response quality.
- Prompt and model regression checks.

External model calls should be mocked in ordinary unit tests. Real model calls should be limited to explicitly controlled integration or evaluation runs.

---

## 14. Deployment Considerations

The intended deployment architecture separates the frontend, backend, and database:

- Streamlit frontend hosted independently.
- FastAPI backend hosted as a separate service.
- PostgreSQL hosted database accessible by the backend.

The frontend communicates with the deployed backend through HTTP and SSE.

Authentication is not included in this deployment phase. Any deployed instance must therefore be private or access-restricted.

Configuration and secrets must be provided through environment variables or the deployment platform's secret-management facilities.

External tracing and evaluation services must be configured deliberately, with awareness of data handling and costs.

---

## 15. Deferred Features — Not Part of the MVP

The following features are explicitly postponed.

### 15.1 Authentication and Multi-User Support

- User registration.
- Login and logout.
- JWT authentication.
- Password hashing and reset.
- User accounts.
- Multi-user access control.
- User-specific conversation isolation.
- Session management.

**Important:** Threadline is initially a single-user, private application. Authentication is deferred, not implicitly included in the MVP. Until authentication and access control are implemented, deployment must remain private or restricted.

### 15.2 Advanced Application Capabilities

- RAG and document retrieval.
- Embedding generation.
- Semantic search and vector-based memory.
- AI agents and tool calling.
- MCP integration.
- File uploads and document processing.
- Multiple LLM providers.
- Voice and image interactions.
- Advanced conversation memory beyond rolling summaries.
- Complex background processing and task queues.
- LangGraph-based orchestration.

### 15.3 Advanced Infrastructure

- Distributed tracing infrastructure.
- Dedicated metrics and dashboard platforms.
- Complex alerting systems.
- Large-scale load testing infrastructure.
- Multi-region deployment.
- Distributed caching.
- Kubernetes.
- Advanced multi-tenant observability.

These features may be introduced when the application's actual requirements justify them.

### 15.4 Important Distinction

The following are **not deferred**:

- Basic application logging.
- LLM call tracking.
- Token usage tracking.
- Model latency and failure tracking.
- A small evaluation dataset.
- Regression evaluation for important prompt and context changes.
- Basic LangChain callback and tracing exploration.

These are part of the core engineering goals, even if advanced infrastructure is postponed.

---

## 16. MVP Acceptance Criteria

The MVP will be considered functionally complete when the following workflow works reliably:

1. Open Threadline and create a conversation.
2. Send a message and receive a streamed Gemini response.
3. Store user and successfully completed assistant messages in PostgreSQL.
4. Close and reopen the application without losing conversation history.
5. Create multiple conversations and switch between them.
6. Rename and delete an existing conversation.
7. Generate and maintain conversation titles.
8. Retrieve older conversational context through stored summaries.
9. Continue a conversation without exceeding the configured context budget.
10. Track token usage for LLM interactions where usage metadata is available.
11. Record failed LLM invocations appropriately.
12. Handle common API, database, model, and streaming failures.
13. Maintain Git-managed prompts and load the prompt files used by the deployed application.
14. Preserve original messages when summaries are created or updated.
15. Maintain the agreed conversation activity timestamp behavior.
16. Apply appropriate model timeouts and controlled retry behavior.
17. Produce useful application logs and execution metadata.
18. Have a small, version-controlled evaluation dataset.
19. Evaluate important context construction and summarization behaviors.
20. Be able to compare evaluation results after relevant prompt or model changes.
21. Include automated tests for the core application workflows.

### 16.1 Engineering Quality Criteria

Functional completion alone is not sufficient.

The project should also demonstrate:

- Clear separation of concerns.
- Correct database transaction ownership.
- Appropriate use of LangChain abstractions.
- Reliable asynchronous and streaming workflows.
- Explicit failure handling.
- Useful observability.
- Repeatable LLM evaluations.
- Documented architectural trade-offs.
- Tests for important edge cases.
- An understandable codebase that can be explained during a technical interview.

---

## 17. Implementation Roadmap

Implementation should proceed in stages. Requirements and interfaces should be agreed upon before writing major components.

### Phase 1 — Database Foundation

- Finalize database schema.
- Configure PostgreSQL.
- Configure Psycopg connection pooling.
- Implement and test repositories.
- Verify transaction behavior.

### Phase 2 — LLM Foundation

- Understand LangChain chat models and message abstractions.
- Implement prompt loading.
- Configure Gemini.
- Understand and implement prompt templates.
- Implement normal model invocation.
- Implement asynchronous invocation and streaming.
- Extract usage metadata.
- Test timeouts and failure handling.

### Phase 3 — Context Engineering

- Define context requirements.
- Implement context retrieval.
- Implement chronological message construction.
- Implement summary checkpoint handling.
- Introduce token budgeting.
- Test context construction independently.

### Phase 4 — Chat Orchestration

- Finalize chat service responsibilities and interfaces.
- Implement user message persistence.
- Implement context construction integration.
- Implement model invocation.
- Implement assistant response persistence.
- Implement LLM call tracking.
- Handle failures and transaction boundaries.
- Add streaming orchestration.

### Phase 5 — Summarization and Conversation Management

- Implement summarization triggers.
- Implement summary generation and persistence.
- Handle checkpoint updates.
- Evaluate summary quality.
- Implement conversation creation, listing, retrieval, renaming, and deletion.
- Integrate title generation.

### Phase 6 — Evaluation and Observability

- Introduce structured logging.
- Integrate LangChain callbacks where useful.
- Explore LangSmith tracing with privacy controls.
- Build a representative evaluation dataset.
- Implement deterministic context and persistence tests.
- Introduce reference-based and model-assisted evaluation where appropriate.
- Establish baseline results.
- Test prompt and model changes for regressions.

Some basic logging and LLM call tracking will be implemented earlier, alongside the components they support. This phase consolidates and improves those capabilities.

### Phase 7 — API and Frontend

- Implement FastAPI endpoints.
- Implement SSE response handling.
- Integrate the Streamlit frontend.
- Test complete user workflows.
- Handle frontend interruption and error states.

### Phase 8 — Integration, Reliability, and Cleanup

- Run complete integration tests.
- Verify database consistency.
- Test model and database failures.
- Test interrupted streams.
- Review observability and evaluation coverage.
- Review code organization and documentation.
- Prepare deployment configuration.

---

## 18. Implementation Rules

Before implementing a major component:

1. Define its responsibilities and requirements.
2. Identify the operations it owns and those delegated to other components.
3. Understand the underlying problem.
4. Explore the conventional solution without a framework.
5. Identify the limitations of that approach.
6. Select the appropriate solution and justify the choice.
7. Agree on public functions and interfaces.
8. Define transaction boundaries and failure behavior where applicable.
9. Implement and test the component before moving to the next one.
10. Discuss trade-offs and relevant interview questions.

### 18.1 Learning Rules

- Do not assume prior knowledge of LangChain.
- Explain unfamiliar concepts before using them in implementation.
- Use concrete examples rather than relying only on definitions.
- Explain what the framework does internally at a conceptual level.
- Distinguish between Python capabilities and LangChain capabilities.
- Explain when a plain Python implementation is sufficient.
- Explain why a framework abstraction is useful when we choose one.
- Verify APIs against the installed package versions.
- Do not copy deprecated or outdated LangChain examples.
- Avoid introducing multiple new concepts at once.

### 18.2 Engineering Rules

- Prefer clear, simple designs over unnecessary abstractions.
- Do not overengineer for hypothetical scale.
- Do not hide important behavior behind unnecessary helper functions.
- Keep transaction ownership explicit.
- Keep external network calls outside database transactions.
- Use tests to protect important behavior.
- Use evaluation to protect generated-output quality.
- Use observability to make failures diagnosable.
- Document non-obvious decisions and trade-offs.
- Do not repeatedly rewrite components because their requirements were not established beforehand.

### 18.3 Quality Bar

Threadline should demonstrate more than the ability to call an LLM.

It should demonstrate an understanding of:

- How conversational state is persisted.
- How context is selected and constructed.
- How long conversations remain usable.
- How summarization preserves relevant information.
- How streaming and asynchronous execution work.
- How LLM failures are handled.
- How model usage and execution are observed.
- How generated output quality is evaluated.
- How changes are tested for regressions.
- How application components are designed and separated.

The goal is to be able to explain not only **what was implemented**, but also **what problem it solves, why this design was selected, what alternatives exist, and what trade-offs were accepted**.

---

## 19. Project Scope and Final Philosophy

Threadline is a learning-oriented, production-inspired conversational AI application.

It prioritizes strong backend engineering and meaningful LLM engineering rather than feature count.

The project should develop practical understanding of:

- Backend API design.
- Database design and persistence.
- Connection pooling and transaction management.
- Modular service architecture and orchestration.
- LangChain and LLM integration.
- Prompt engineering.
- Streaming and asynchronous execution.
- Context engineering and token budgeting.
- Conversation summarization.
- LLM reliability and failure handling.
- Observability and tracing.
- LLM evaluation and regression testing.

The goal is not to implement every possible chatbot feature or use every feature offered by LangChain.

The goal is to build a reliable, well-engineered conversational application and understand the reasoning behind every important decision.

**Scope rule:** Complete and stabilize the core MVP before introducing deferred features.

**Learning rule:** Understand the problem before learning the framework solution.

**Engineering rule:** Choose abstractions because they solve real problems, not because they look impressive.

**Quality rule:** A feature is not complete merely because it works once. It should have appropriate tests, failure handling, observability, and evaluation where relevant.

**Final objective:** Build a project that demonstrates the ability to design, implement, debug, evaluate, and explain a serious LLM-powered backend system.






FUTURE work::::
Build Threadline in stages, where each stage teaches you a real engineering concept.
1. Stage 1 — Reliable LLM chat (current work)
   
   Gemini integration, streaming, prompt management, token accounting, context building, summarization, error handling.
2. Stage 2 — Tool calling and agent loop
   
   Give the model a few tools, such as calculator, web search and file search.
   
   Learn function calling, tool schemas, execution, tool results, multi-step reasoning loops and iteration limits.
3. Stage 3 — Agent Skills
   
   Let users add reusable capabilities and workflows. Learn skill discovery, progressive disclosure and loading SKILL.md instructions only when needed. 
   Cloudflare Agents docs+1
4. Stage 4 — MCP
   
   Build an MCP client so Threadline can connect to external MCP servers. Later, build your own MCP server to expose Threadline capabilities to other AI applications.
   
   MCP standardizes access to tools, resources and prompts; it isn't an agent by itself. 
   GitHub+1
5. Stage 5 — Advanced assistant capabilities
   
   RAG, long-term memory, multimodal input, planning, human approval, background tasks and multi-agent workflows where justified.




## Retrieval Over Conversation History (Future Feature)

**Goal:** Enable users to ask questions about discussions from much earlier in a conversation without relying solely on the compressed conversation summary.

### Proposed Design

Use three complementary layers:

1. **Conversation Summary**
   - Maintain a continuously updated summary of older conversation history.
   - Include it in the LLM context to provide high-level continuity.
   - Preserve important discussions, decisions, constraints, progress and pending tasks.

2. **Semantic Message Retrieval**
   - Generate embeddings for original conversation messages.
   - Store embeddings in PostgreSQL using pgvector.
   - When a user asks about something discussed earlier, perform semantic similarity search to identify relevant historical messages.
   - Retrieve the original messages using their IDs rather than relying on summary text alone.

3. **Original Message Access**
   - Original messages remain permanently stored and act as the source of truth.
   - Fetch relevant messages when the summary or retrieved information is insufficient.
   - Include the retrieved messages as evidence in the LLM prompt.
   - Preserve message IDs as references so answers can be traced back to the original discussion.

### Example Workflow

User: "What database did we decide to use for this project three weeks ago?"

1. The application receives the question along with the current conversation summary.
2. Semantic search identifies older messages discussing the database decision.
3. The application fetches the relevant original messages from PostgreSQL.
4. The retrieved messages are added to the LLM context.
5. The LLM answers using the original discussion as evidence.

### Future Agent Integration

Initially, implement retrieval as a conventional application pipeline:

`User Query → Embedding Search → Fetch Original Messages → Construct Context → LLM Response`

Later, expose conversation-history retrieval as an agent tool (e.g. `search_conversation_history`), allowing the agent to decide when it needs to search older discussions and retrieve additional evidence.

### Important Principles

- Summarization and retrieval solve different problems; both are required.
- Summaries provide compressed conversational continuity.
- Semantic retrieval makes older original messages accessible.
- Original messages must never be deleted or replaced by summaries.
- Retrieved information should retain source message references for traceability.
- Avoid loading the entire conversation history into every LLM request.

**Implementation priority:** After the basic conversation summarization pipeline is complete, implement semantic retrieval using embeddings and pgvector. Agent-driven retrieval can be introduced later.