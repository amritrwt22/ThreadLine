
"""
backend/main.py — FastAPI application entry point.

This file creates the FastAPI application and connects the different
parts of the backend.

RESPONSIBILITIES

    1. Create the FastAPI application instance.
    2. Manage the PostgreSQL connection pool lifecycle.
    3. Register API routers.
    4. Expose basic application-level endpoints.

APPLICATION LIFECYCLE

    When Uvicorn starts:
        - FastAPI runs the startup portion of lifespan().
        - The PostgreSQL connection pool is opened.

    While the application is running:
        - API requests use database connections from the pool.
        - Connections are returned to the pool after each request.

    When Uvicorn shuts down:
        - FastAPI runs the shutdown portion of lifespan().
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

from fastapi import FastAPI

from backend.db.database import open_pool, close_pool, get_connection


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

    We use it to open and close the PostgreSQL connection pool.

    The pool is created with open=False in database.py, so importing
    that module does not immediately establish database connections.
    """

    # STARTUP
    # Open the PostgreSQL connection pool before accepting requests.
    open_pool()

    yield

    # SHUTDOWN
    # Release the pool's connections when the application stops.
    close_pool()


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
# Example (to be added later):
#
# from backend.api.routers import conversations
# app.include_router(conversations.router, prefix="/api/conversations")

@app.get("/health/db")
def database_health():
    """
    Check whether PostgreSQL is reachable through the connection pool.
    """

    for conn in get_connection():
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
            result = cur.fetchone()

        return {"database": "connected", "result": result[0]}
    
    
    
    
    
    
    
    
    