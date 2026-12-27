
"""
backend/main.py — FastAPI application entry point.

This file creates the FastAPI application and connects the different
parts of the backend.

RESPONSIBILITIES

    1. Create the application's PostgreSQL connection pool.
    2. Manage the connection pool lifecycle.
    3. Initialize and manage the Gemini LLM client.
    4. Register API routers.
    5. Expose basic application-level endpoints.

APPLICATION LIFECYCLE

    When Uvicorn starts:
        - FastAPI runs the startup portion of lifespan().
        - The PostgreSQL connection pool is opened.
        - The Gemini client is initialized and stored in app.state.

    While the application is running:
        - API requests use database connections from the application pool.
        - Connections are returned to the pool after each request.
        - Services access the shared Gemini client through app.state.

    When Uvicorn shuts down:
        - FastAPI runs the shutdown portion of lifespan().
        - The Gemini client is closed.
        - The connection pool is closed.

ROUTE REGISTRATION

    FastAPI maintains a list of routes and their corresponding handlers.

    Routes can be registered directly in this file using decorators
    such as @app.get(), or mounted from separate router modules
    using app.include_router().

    We keep route handlers in separate files as the application grows.
    This file acts as the central place that assembles the application.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request

from backend.core.config import get_settings
from backend.db.database import create_pool, open_pool, close_pool, get_connection
from backend.llm.gemini_langchain_client import GeminiLangChainClient


# ---------------------------------------------------------------------------
# APPLICATION LIFECYCLE
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manage resources used throughout the application's lifetime.

    FastAPI calls this function when the application starts and stops.

    Everything before yield runs during startup.
    Everything after yield runs during shutdown.

    The connection pool and Gemini client are created for this
    application instance and stored in app.state for reuse.
    """

    # STARTUP
    # Load settings from .env (database URL, Gemini key/model).
    settings = get_settings()
    # Create an application-specific connection pool.
    # Store the pool in app.state so all routers can access the same pool through request.app.state.pool without importing it from main.py,
    # avoiding circular imports between main.py and router modules.
    app.state.pool = create_pool(settings)

    # Open the pool before accepting requests.
    open_pool(app.state.pool)

    try:
        # Initialize the Gemini client once for this application instance.
        # Store it in app.state so services can reuse the same client.
        app.state.gemini_client = GeminiLangChainClient(settings)

        try:
            yield
        finally:
            # SHUTDOWN
            # Close the Gemini client and release its underlying resources.
            await app.state.gemini_client.aclose()

    finally:
        # Close the application's connection pool.
        close_pool(app.state.pool)


# ---------------------------------------------------------------------------
# FASTAPI APPLICATION
# ---------------------------------------------------------------------------

# Create the application instance.
#
# lifespan=lifespan tells FastAPI to execute our lifecycle function
# during application startup and shutdown.

app = FastAPI(
    title="Threadline API",
    description="Backend API for the Threadline conversational AI application.",
    version="0.1.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# HEALTH CHECK
# ---------------------------------------------------------------------------

@app.get("/health")
async def health():
    """
    Basic application health check.

    Returns HTTP 200 when the FastAPI application is running.

    Note:
        This currently checks application availability only.
        It does not verify PostgreSQL connectivity.
    """

    return {"status": "ok"}


# ---------------------------------------------------------------------------
# ROUTER REGISTRATION
# ---------------------------------------------------------------------------

# API routers will be imported and registered here as we implement them.
#
# Routers can access the application's connection pool through
# request.app.state.pool.
#
# We avoid importing the pool from main.py inside routers because that
# would create unnecessary coupling and could cause circular imports.


# ---------------------------------------------------------------------------
# DATABASE HEALTH CHECK
# ---------------------------------------------------------------------------

@app.get("/health/db")
def database_health(request: Request):
    """
    Check whether PostgreSQL is reachable through the connection pool.
    """

    pool = request.app.state.pool

    for conn in get_connection(pool):
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
            result = cur.fetchone()

        return {"database": "connected", "result": result[0]}
