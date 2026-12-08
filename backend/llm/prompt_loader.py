"""
backend/llm/prompt_loader.py

Loads and prepares LangChain prompt templates for Threadline.

RESPONSIBILITIES

1. Load system instructions from text files in backend/prompts/.
2. Construct reusable ChatPromptTemplate objects for:
   - Chat interactions.
   - Conversation summarization.
3. Cache the constructed templates to avoid repeatedly reading
   and parsing the same prompt files.

DESIGN DECISIONS

1. Prompt Storage
   Actual system instructions are stored in plain .txt files.
   This keeps prompt content separate from Python application logic.

2. Message Structure
   LangChain ChatPromptTemplate defines the message structure and
   the placeholders that receive runtime data.

3. File Resolution
   Prompt paths are resolved relative to this module rather than
   the application's current working directory.

4. Lazy Loading
   Templates are loaded only when their respective getter functions
   are first called.

5. Caching
   functools.lru_cache stores the constructed templates for reuse.
   Prompt changes require an application restart to take effect.

BOUNDARIES

This module does not:
- Fetch conversation history or messages from the database.
- Decide which messages should be included in a prompt.
- Fill template placeholders with runtime data.
- Invoke the Gemini model.
- Manage chat or summarization workflows.
"""

from functools import lru_cache
from pathlib import Path

from langchain_core.messages import SystemMessage
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder


# ----------------------------------------------------------
# Prompt File Locations
# ----------------------------------------------------------

# Resolve the prompts directory relative to this module.
# This avoids depending on the application's working directory.
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

CHAT_PROMPT_FILE = "chat_prompt.txt"
SUMMARIZATION_PROMPT_FILE = "summarization_prompt.txt"


# ----------------------------------------------------------
# Internal Prompt Loading
# ----------------------------------------------------------

def _load_prompt_file(filename: str) -> str:
    """
    Read and return the contents of a prompt text file.

    Args:
        filename: Name of the prompt file inside PROMPTS_DIR.

    Returns:
        Prompt instructions as a string.

    Raises:
        FileNotFoundError: If the requested prompt file does not exist.
        ValueError: If the prompt file is empty.
    """

    prompt_path = PROMPTS_DIR / filename

    try:
        prompt_text = prompt_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"Prompt file not found: {prompt_path}"
        ) from exc

    if not prompt_text.strip():
        raise ValueError(f"Prompt file is empty: {prompt_path}")

    return prompt_text.strip()


# ----------------------------------------------------------
# Chat Prompt
# ----------------------------------------------------------

@lru_cache(maxsize=1)
def get_chat_prompt() -> ChatPromptTemplate:
    """
    Load and return the reusable chat prompt template.

    Message structure:
        1. System instructions loaded from chat_prompt.txt.
        2. Existing conversation summary inserted through 'summary'.
        3. Previous conversation messages inserted through 'history'.
        4. Current user message inserted through 'input'.

    Returns:
        A cached ChatPromptTemplate.

    Runtime variables:
        summary: Existing conversation summary, or an empty string.
        history: Sequence of previous LangChain messages.
        input: Current user message.
    """

    system_instructions = _load_prompt_file(CHAT_PROMPT_FILE)

    return ChatPromptTemplate.from_messages([
        # SystemMessage keeps the loaded instructions literal.
        # Braces inside the text are not interpreted as template variables.
        SystemMessage(content=system_instructions),

        # Provide the existing conversation summary as historical context.
        ("human", "Previous conversation summary:\n{summary}"),

        # Insert the previous conversation history at runtime.
        MessagesPlaceholder(variable_name="history"),

        # Insert the current user message at runtime.
        ("human", "{input}"),
    ])


# ----------------------------------------------------------
# Summarization Prompt
# ----------------------------------------------------------

@lru_cache(maxsize=1)
def get_summarization_prompt() -> ChatPromptTemplate:
    """
    Load and return the reusable summarization prompt template.

    Message structure:
        1. System instructions loaded from summarization_prompt.txt.
        2. Existing conversation summary inserted through
           'existing_summary'.
        3. Messages selected for summarization inserted through
           'messages_to_summarize'.

    Returns:
        A cached ChatPromptTemplate.

    Runtime variables:
        existing_summary: Previously generated conversation summary.
        messages_to_summarize: Sequence of messages to summarize.
    """

    system_instructions = _load_prompt_file(
        SUMMARIZATION_PROMPT_FILE
    )

    return ChatPromptTemplate.from_messages([
        # System instructions define the summarization task.
        SystemMessage(content=system_instructions),

        # Provide the existing summary as context for an incremental update.
        ("human", "Existing conversation summary:\n{existing_summary}"),

        # Insert the new conversation messages to be summarized.
        MessagesPlaceholder(variable_name="messages_to_summarize"),
    ])