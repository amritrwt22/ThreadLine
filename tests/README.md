# Threadline — Testing and Verification Plan

## 1. Purpose

This directory contains the automated tests and verification documentation for Threadline.

The purpose of testing is to establish that individual components work correctly and that they integrate reliably with the rest of the application.

We will not consider a component complete merely because its code has been written or committed.

Before moving to the next development phase, we must verify the current components through appropriate tests.

This document tracks the verification of Threadline's database foundation first. Additional testing plans will be added as application components are implemented.

## 2. Testing Approach

We will use two primary testing approaches.

### 2.1 Unit Testing

Unit tests verify a component in isolation.

Dependencies can be replaced with controlled test doubles when appropriate.

Examples:

- Testing configuration validation.
- Testing independent utility functions.
- Testing application logic without requiring an actual external service.

### 2.2 Integration Testing

Integration tests verify that multiple components work together correctly.

For database-related functionality, we will use a real PostgreSQL test database.

Examples:

- Executing actual repository SQL queries.
- Verifying database constraints.
- Testing connection pool behavior.
- Testing transaction commit and rollback.
- Verifying that repository operations persist the expected records.

Mocking PostgreSQL is not sufficient to establish that our SQL queries and database interactions work correctly.

### 2.3 Testing Principles

- Use pytest as the primary testing framework.
- Use a dedicated test database, separate from the development database.
- Never run destructive test setup against a production database.
- Prefer testing actual behavior over implementation details.
- Keep tests independent so that they can run in any order.
- Use controlled test data and clean it up appropriately.
- Test normal behavior, edge cases, and failure scenarios.
- Do not hide failures by weakening assertions.
- Record verification results in this document.

## 3. Database Foundation — Verification Checklist

The database foundation consists of:

- `backend/config.py`
- `backend/main.py`
- `backend/db/database.py`
- `backend/db/schema.sql`
- `backend/db/repositories/conversation_repository.py`
- `backend/db/repositories/message_repository.py`
- `backend/db/repositories/conversation_summary_repository.py`
- `backend/db/repositories/llm_call_repository.py`

We will verify these components in the following order.

---

## Step 0 — Inspect the Existing Setup

**Objective:** Understand the current database configuration before running tests.

Verify:

- [ ] Identify how database configuration is loaded.
- [ ] Identify the PostgreSQL connection settings.
- [ ] Identify how the connection pool is initialized.
- [ ] Identify how the connection pool is closed.
- [ ] Identify how `schema.sql` is applied.
- [ ] Inspect the existing Docker Compose database configuration.
- [ ] Determine how to create and connect to a separate test database.

**Important:** We must understand the existing implementation before deciding how to initialize or reset the test database.

**Expected outcome:** A clear understanding of how Threadline connects to PostgreSQL and how its database schema is initialized.

## Step 1 — Verify Application Configuration

**Component:** `backend/config.py`

**Objective:** Verify that application settings are loaded and validated correctly.

Checks:

- [ ] Valid configuration loads successfully.
- [ ] Required environment variables are handled correctly.
- [ ] Default values are applied correctly.
- [ ] Values with specific types are parsed correctly.
- [ ] Missing or invalid required settings produce appropriate errors.
- [ ] Configuration can be tested without exposing real credentials.

**Testing approach:** Unit tests using controlled environment variables.

**Expected outcome:** Configuration errors are detected clearly rather than appearing later as unexpected database connection failures.

## Step 2 — Verify PostgreSQL and Database Schema

**Components:**

- PostgreSQL instance.
- `backend/db/schema.sql`

**Objective:** Verify that the database exists and the schema can be created successfully.

### 2.1 Database connectivity

- [ ] PostgreSQL starts successfully.
- [ ] The application can connect to the intended database.
- [ ] A basic SQL query such as `SELECT 1` executes successfully.
- [ ] The connection can be closed cleanly.

### 2.2 Schema creation

Apply the existing `schema.sql` to the dedicated test database.

Verify:

- [ ] `conversations` table exists.
- [ ] `messages` table exists.
- [ ] `conversation_summaries` table exists.
- [ ] `llm_calls` table exists.
- [ ] Expected columns and data types exist.
- [ ] Primary keys are defined correctly.
- [ ] Foreign keys are defined correctly.
- [ ] NOT NULL and other required constraints exist.
- [ ] Indexes are created correctly.
- [ ] Soft-deletion fields and nullable fields behave as intended.
- [ ] Summary checkpoints reference the intended message records.
- [ ] LLM call records support failed calls without an assistant message.

**Expected outcome:** PostgreSQL contains the schema expected by the application, with the required relationships and constraints.

## Step 3 — Verify the Database Connection Pool

**Component:** `backend/db/database.py`

**Objective:** Verify that the application can acquire, use, release, and close pooled database connections.

Checks:

- [ ] Connection pool initializes successfully.
- [ ] A connection can be acquired from the pool.
- [ ] A SQL query executes through the acquired connection.
- [ ] The connection is returned to the pool after use.
- [ ] A connection can be acquired again and reused.
- [ ] Pool shutdown closes its resources properly.
- [ ] Connection acquisition failures are handled appropriately.

Where applicable, also verify that pool configuration such as minimum size, maximum size, and acquisition timeout behaves as expected.

**Expected outcome:** The connection pool manages database connections correctly without leaking resources.

## Step 4 — Verify FastAPI Application Lifecycle

**Component:** `backend/main.py`

**Objective:** Verify that the application manages database resources correctly during startup and shutdown.

Checks:

- [ ] FastAPI application initializes successfully.
- [ ] Application startup initializes the database resources.
- [ ] The application can access the initialized connection pool.
- [ ] Application shutdown closes database resources.
- [ ] Startup failures are handled appropriately.
- [ ] Repeated application startup and shutdown in tests do not leave resources open.

**Testing approach:** Application lifecycle integration tests using the appropriate FastAPI testing utilities.

**Expected outcome:** Database resources have a predictable lifecycle tied to the application lifecycle.

## Step 5 — Verify Conversation Repository

**Component:** `conversation_repository.py`

**Objective:** Verify conversation persistence and retrieval against real PostgreSQL.

Checks:

- [ ] Create a conversation.
- [ ] Retrieve a conversation using its ID.
- [ ] List existing conversations.
- [ ] Rename a conversation.
- [ ] Soft-delete a conversation.
- [ ] Deleted conversations are excluded from normal listings.
- [ ] Deleted conversations cannot be retrieved through normal operations.
- [ ] Multiple conversations remain independent.
- [ ] Creation and update timestamps behave correctly.
- [ ] Title changes update `updated_at`.
- [ ] Reads do not unintentionally modify conversation activity.

**Expected outcome:** Conversation records behave according to the application's functional requirements.

## Step 6 — Verify Message Repository

**Component:** `message_repository.py`

**Objective:** Verify persistent message storage and retrieval.

Checks:

- [ ] Insert a user message.
- [ ] Insert an assistant message.
- [ ] Retrieve a message using its ID.
- [ ] Retrieve messages belonging to a conversation.
- [ ] Verify chronological message ordering.
- [ ] Retrieve messages using the required pagination or limiting behavior.
- [ ] Retrieve messages after a supplied summary checkpoint.
- [ ] Verify messages from different conversations are not mixed.
- [ ] Verify metadata and status fields behave correctly.
- [ ] Verify foreign-key constraints for conversation ownership.

**Expected outcome:** Messages are persisted and retrieved correctly, with reliable ordering and checkpoint-based retrieval.

## Step 7 — Verify Conversation Summary Repository

**Component:** `conversation_summary_repository.py`

**Objective:** Verify summary persistence and checkpoint management.

Checks:

- [ ] Create or save a conversation summary.
- [ ] Retrieve the stored summary.
- [ ] Retrieve the latest summary for a conversation.
- [ ] Update an existing summary.
- [ ] Verify the checkpoint is stored correctly.
- [ ] Verify the summary and checkpoint remain consistent.
- [ ] Verify summaries belonging to different conversations remain independent.
- [ ] Verify invalid checkpoint references are handled according to the schema.
- [ ] Verify original messages remain available after summarization.

**Expected outcome:** Summary content and its checkpoint can be persisted and retrieved consistently.

## Step 8 — Verify LLM Call Repository

**Component:** `llm_call_repository.py`

**Objective:** Verify that successful and failed model invocations can be recorded.

Checks:

- [ ] Record a successful LLM invocation.
- [ ] Record a failed LLM invocation.
- [ ] Record model information.
- [ ] Record the operation type where supported.
- [ ] Record input token usage.
- [ ] Record output token usage.
- [ ] Record total token usage.
- [ ] Record invocation status.
- [ ] Record execution duration.
- [ ] Record error information for failed invocations.
- [ ] Allow a nullable `message_id` for calls that did not produce an assistant message.
- [ ] Retrieve LLM call records where supported.

**Important consistency check:** Verify that the repository's SQL correctly handles the `total_tokens` field defined in `schema.sql`.

Usage metadata may be unavailable for failed calls. Such calls must still be recordable.

**Expected outcome:** LLM invocation metadata can be persisted for both successful and failed operations.

## Step 9 — Verify Transaction Behavior

**Components:** Repositories and database connection management.

**Objective:** Verify the transaction ownership principles used throughout Threadline.

Repositories execute SQL operations. Services own the overall transaction lifecycle.

Checks:

- [ ] Repository methods do not independently commit transactions.
- [ ] Repository methods do not independently roll back transactions.
- [ ] Multiple repository operations can participate in one transaction.
- [ ] Committing persists all intended writes.
- [ ] Rolling back undoes all writes in the transaction.
- [ ] A failure during related database writes does not leave partial state.
- [ ] Connections remain usable after successful and failed transactions, as appropriate.

**Important test scenario:**

1. Begin a transaction.
2. Insert a conversation.
3. Insert a message belonging to that conversation.
4. Roll back the transaction.
5. Verify that neither record exists.

This establishes that the repositories respect transaction ownership.

**Expected outcome:** The database layer supports the transaction boundaries required by the service layer.

## Step 10 — Run the Complete Database Test Suite

**Objective:** Verify that all database-related tests pass together.

Checks:

- [ ] All repository tests pass.
- [ ] Connection pool tests pass.
- [ ] Schema verification passes.
- [ ] Application lifecycle tests pass.
- [ ] Transaction tests pass.
- [ ] Tests do not depend on execution order.
- [ ] Tests clean up their data appropriately.
- [ ] Tests can be run repeatedly without unexpected failures.

**Expected outcome:** The database foundation works reliably as an integrated system.

---

## 4. Planned Test Organization

As we implement the tests, the directory will grow into approximately the following structure:

```text
tests/
│
├── README.md
│
├── conftest.py
│
├── unit/
│   └── test_config.py
│
├── integration/
│   ├── test_app_lifecycle.py
│   │
│   └── database/
│       ├── test_schema.py
│       ├── test_database.py
│       ├── test_conversation_repository.py
│       ├── test_message_repository.py
│       ├── test_conversation_summary_repository.py
│       └── test_llm_call_repository.py
```

This is the intended organization, not a requirement to create all the files immediately.

We will add test files when we reach the corresponding verification step.

`conftest.py` will contain shared pytest fixtures, such as test database setup and connection management, once we have established the correct testing strategy.

## 5. Verification Tracking

We will use the checklist in this document to record progress.

A step should only be marked complete after:

1. The verification has actually been performed.
2. The expected behavior has been observed.
3. Any discovered issues have been fixed.
4. The relevant automated tests pass, where applicable.

A component being implemented or committed does not count as verification.

When a test fails, we should investigate the underlying problem rather than simply changing the test to make it pass.

## 6. Definition of Done — Database Foundation

The database foundation can be considered verified when:

- Configuration loads and validates correctly.
- PostgreSQL connectivity works.
- All required schema objects are present.
- Connection pooling works and releases resources correctly.
- FastAPI manages database lifecycle correctly.
- All four repositories pass their integration tests.
- Transaction ownership and rollback behavior are verified.
- The complete database test suite passes repeatedly.

Only then will we close Phase 1 and begin implementing the chat service.

---

## 7. Future Testing Areas

As Threadline develops, we will extend this testing structure to cover:

- Context builder tests.
- Chat service tests.
- Summarization tests.
- LLM client and integration tests.
- Prompt construction tests.
- Streaming and SSE tests.
- Conversation service tests.
- API tests.
- End-to-end integration tests.
- LLM evaluation datasets and regression tests.

LLM evaluation is distinct from ordinary software testing. It will have its own datasets, evaluation criteria, and execution workflow.

These areas will be documented when their corresponding components are designed.