from __future__ import annotations

import ast
import asyncio
import logging
import re

from typing import Any, TypedDict

from langgraph.graph import StateGraph, START, END

# ============================================================
# IMPORT EXISTING AGENT FUNCTIONS
# ============================================================

from agents.brauzer_agent import chat_brauzer_agent
from agents.document_agent import chat_document_agent
from agents.searcher_agent import chat_search_agent
from agents.supervisior_agent import chat_supervision_agent


# ============================================================
# LOGGING
# ============================================================

logger = logging.getLogger(__name__)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


# ============================================================
# STATE
# ============================================================

class SupervisorState(TypedDict, total=False):
    # User input
    user_request: str
    thread_id: str

    # Supervisor output
    supervisor_response: dict[str, str]

    # Agent results
    browser_result: Any
    searcher_result: Any
    document_result: Any

    # Separate error fields for parallel nodes
    supervisor_error: str
    browser_error: str
    searcher_error: str
    document_error: str

    # Collected results
    collected_results: dict[str, Any]

    # Final answer
    final_response: str


# ============================================================
# CONSTANTS
# ============================================================

REQUIRED_KEYS = (
    "breauzer_agent_task",
    "document_agent_task",
    "searcher_agent_task",
    "direct_response",
)


# ============================================================
# HELPER: EXTRACT TEXT
# ============================================================

def extract_text(result: Any) -> str:
    """
    Extract text from a string or LangChain agent response.
    """

    if isinstance(result, str):
        return result

    if isinstance(result, dict):
        messages = result.get("messages", [])

        if messages:
            last_message = messages[-1]

            if isinstance(last_message, dict):
                content = last_message.get("content", "")
            else:
                content = getattr(last_message, "content", "")

            if isinstance(content, str):
                return content

            if isinstance(content, list):
                parts = []

                for item in content:
                    if isinstance(item, str):
                        parts.append(item)

                    elif isinstance(item, dict):
                        text_value = item.get("text")

                        if text_value:
                            parts.append(str(text_value))

                return "\n".join(parts)

        return str(result)

    content = getattr(result, "content", None)

    if isinstance(content, str):
        return content

    return str(result)


# ============================================================
# HELPER: PARSE SUPERVISOR OUTPUT
# ============================================================

def parse_supervisor_output(raw_output: Any) -> dict[str, str]:
    """
    Parse the Supervisor response.

    Expected format:

    response = {
        "breauzer_agent_task": "",
        "document_agent_task": "",
        "searcher_agent_task": "",
        "direct_response": ""
    }
    """

    text = extract_text(raw_output).strip()

    # Remove Markdown code fences.
    text = re.sub(
        r"^\s*```(?:python)?\s*",
        "",
        text,
    )

    text = re.sub(
        r"\s*```\s*$",
        "",
        text,
    )

    try:
        module = ast.parse(text, mode="exec")

    except SyntaxError:
        # Try to extract a response assignment from surrounding text.
        match = re.search(
            r"response\s*=\s*(\{[\s\S]*\})",
            text,
        )

        if not match:
            raise ValueError(
                "Supervisor did not return a valid dictionary."
            )

        module = ast.parse(
            match.group(1),
            mode="exec",
        )

    if not module.body:
        raise ValueError(
            "Supervisor returned an empty response."
        )

    last_statement = module.body[-1]

    if isinstance(last_statement, ast.Assign):
        value_node = last_statement.value

    elif isinstance(last_statement, ast.Expr):
        value_node = last_statement.value

    else:
        raise ValueError(
            "Expected response = {...} or a dictionary literal."
        )

    parsed = ast.literal_eval(value_node)

    if not isinstance(parsed, dict):
        raise ValueError(
            "Supervisor output must be a dictionary."
        )

    normalized: dict[str, str] = {}

    for key in REQUIRED_KEYS:
        value = parsed.get(key, "")

        if value is None:
            value = ""

        if not isinstance(value, str):
            raise TypeError(
                f"'{key}' must be a string, "
                f"received {type(value).__name__}."
            )

        normalized[key] = value.strip()

    return normalized


# ============================================================
# NODE 1: SUPERVISOR NODE
# ============================================================

async def supervisor_node(
    state: SupervisorState,
) -> dict:

    user_request = state.get(
        "user_request",
        "",
    ).strip()

    thread_id = state.get(
        "thread_id",
        "default_thread",
    )

    if not user_request:
        return {
            "supervisor_response": {
                "breauzer_agent_task": "",
                "document_agent_task": "",
                "searcher_agent_task": "",
                "direct_response": "Iltimos, so'rovingizni kiriting.",
            }
        }

    logger.info("SUPERVISOR NODE STARTED")

    try:
        # Existing Supervisor function is synchronous.
        # Run it in a separate thread.

        raw_output = await asyncio.to_thread(
            chat_supervision_agent,
            user_request,
            thread_id,
        )

        response = parse_supervisor_output(raw_output)

        logger.info("SUPERVISOR NODE COMPLETED")

        return {
            "supervisor_response": response,
        }

    except Exception as exc:
        logger.exception("SUPERVISOR NODE ERROR")

        error_message = (
            f"Supervisor xatoligi: {type(exc).__name__}: {exc}"
        )

        return {
            "supervisor_response": {
                "breauzer_agent_task": "",
                "document_agent_task": "",
                "searcher_agent_task": "",
                "direct_response": error_message,
            },
            "supervisor_error": error_message,
        }


# ============================================================
# NODE 2: ROUTER NODE
# ============================================================

async def router_node(
    state: SupervisorState,
) -> dict:

    response = state.get(
        "supervisor_response",
        {},
    )

    browser_task = response.get(
        "breauzer_agent_task",
        "",
    ).strip()

    document_task = response.get(
        "document_agent_task",
        "",
    ).strip()

    searcher_task = response.get(
        "searcher_agent_task",
        "",
    ).strip()

    has_agent_tasks = any(
        (
            browser_task,
            document_task,
            searcher_task,
        )
    )

    if not has_agent_tasks:
        logger.info("ROUTER: DIRECT RESPONSE")
    else:
        logger.info("ROUTER: AGENT EXECUTION")

    # Router does not need to update state.
    return {}


# ============================================================
# CONDITIONAL ROUTING FUNCTION
# ============================================================

def dispatch_agents(
    state: SupervisorState,
) -> str | list[str]:

    response = state.get(
        "supervisor_response",
        {},
    )

    browser_task = response.get(
        "breauzer_agent_task",
        "",
    ).strip()

    document_task = response.get(
        "document_agent_task",
        "",
    ).strip()

    searcher_task = response.get(
        "searcher_agent_task",
        "",
    ).strip()

    has_agent_tasks = any(
        (
            browser_task,
            document_task,
            searcher_task,
        )
    )

    if not has_agent_tasks:
        return "direct_response_node"

    # These two nodes will run in parallel.
    # Each node checks whether its own task is empty.

    return [
        "browser_node",
        "searcher_node",
    ]


# ============================================================
# NODE 3: DIRECT RESPONSE NODE
# ============================================================

async def direct_response_node(
    state: SupervisorState,
) -> dict:

    response = state.get(
        "supervisor_response",
        {},
    )

    direct_response = response.get(
        "direct_response",
        "",
    ).strip()

    logger.info("DIRECT RESPONSE NODE")

    if not direct_response:
        direct_response = (
            "So'rovingiz bo'yicha maxsus agent vazifasi "
            "aniqlanmadi. Iltimos, so'rovingizni aniqlashtiring."
        )

    return {
        "final_response": direct_response,
    }


# ============================================================
# NODE 4: BROWSER NODE
# ============================================================

async def browser_node(
    state: SupervisorState,
) -> dict:

    response = state.get(
        "supervisor_response",
        {},
    )

    task = response.get(
        "breauzer_agent_task",
        "",
    ).strip()

    if not task:
        logger.info("BROWSER AGENT SKIPPED")

        return {
            "browser_result": "",
            "browser_error": "",
        }

    logger.info("BROWSER AGENT STARTED")

    try:
        result = await chat_brauzer_agent(task)

        logger.info("BROWSER AGENT COMPLETED")

        return {
            "browser_result": result,
            "browser_error": "",
        }

    except Exception as exc:
        logger.exception("BROWSER AGENT ERROR")

        return {
            "browser_result": "",
            "browser_error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }


# ============================================================
# NODE 5: SEARCHER NODE
# ============================================================

async def searcher_node(
    state: SupervisorState,
) -> dict:

    response = state.get(
        "supervisor_response",
        {},
    )

    task = response.get(
        "searcher_agent_task",
        "",
    ).strip()

    if not task:
        logger.info("SEARCHER AGENT SKIPPED")

        return {
            "searcher_result": "",
            "searcher_error": "",
        }

    logger.info("SEARCHER AGENT STARTED")

    try:
        result = await chat_search_agent(task)

        logger.info("SEARCHER AGENT COMPLETED")

        return {
            "searcher_result": result,
            "searcher_error": "",
        }

    except Exception as exc:
        logger.exception("SEARCHER AGENT ERROR")

        return {
            "searcher_result": "",
            "searcher_error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }


# ============================================================
# NODE 6: COLLECT RESULTS NODE
# ============================================================

async def collect_results_node(
    state: SupervisorState,
) -> dict:

    browser_result = state.get(
        "browser_result",
        "",
    )

    searcher_result = state.get(
        "searcher_result",
        "",
    )

    collected_results = {
        "browser_result": browser_result,
        "searcher_result": searcher_result,
    }

    logger.info("COLLECT RESULTS NODE COMPLETED")

    return {
        "collected_results": collected_results,
    }


# ============================================================
# NODE 7: DOCUMENT NODE
# ============================================================

async def document_node(
    state: SupervisorState,
) -> dict:

    response = state.get(
        "supervisor_response",
        {},
    )

    document_task = response.get(
        "document_agent_task",
        "",
    ).strip()

    if not document_task:
        logger.info("DOCUMENT AGENT SKIPPED")

        return {
            "document_result": "",
            "document_error": "",
        }

    logger.info("DOCUMENT AGENT STARTED")

    collected_results = state.get(
        "collected_results",
        {},
    )

    browser_result = collected_results.get(
        "browser_result",
        "",
    )

    searcher_result = collected_results.get(
        "searcher_result",
        "",
    )

    full_document_task = f"""
{document_task}

==================================================
BROWSER AGENT RESULT
==================================================

{browser_result if browser_result else "No browser result was provided."}

==================================================
SEARCHER AGENT RESULT
==================================================

{searcher_result if searcher_result else "No search result was provided."}

==================================================
INSTRUCTIONS
==================================================

Use the results above when they are relevant to the document task.

Do not invent missing information.

If relevant information is unavailable, mention that clearly.
"""

    try:
        result = await chat_document_agent(
            full_document_task
        )

        logger.info("DOCUMENT AGENT COMPLETED")

        return {
            "document_result": result,
            "document_error": "",
        }

    except Exception as exc:
        logger.exception("DOCUMENT AGENT ERROR")

        return {
            "document_result": "",
            "document_error": (
                f"{type(exc).__name__}: {exc}"
            ),
        }


# ============================================================
# NODE 8: FINAL RESPONSE NODE
# ============================================================

async def final_response_node(
    state: SupervisorState,
) -> dict:

    browser_result = state.get(
        "browser_result",
        "",
    )

    searcher_result = state.get(
        "searcher_result",
        "",
    )

    document_result = state.get(
        "document_result",
        "",
    )

    parts: list[str] = []

    # Browser result
    if browser_result:
        parts.append(
            "# BROWSER AGENT NATIJASI\n\n"
            + str(browser_result)
        )

    # Searcher result
    if searcher_result:
        parts.append(
            "# SEARCHER AGENT NATIJASI\n\n"
            + str(searcher_result)
        )

    # Document result
    if document_result:
        parts.append(
            "# DOCUMENT AGENT NATIJASI\n\n"
            + str(document_result)
        )

    # Collect individual errors.
    errors = {
        "Supervisor": state.get("supervisor_error", ""),
        "Browser Agent": state.get("browser_error", ""),
        "Searcher Agent": state.get("searcher_error", ""),
        "Document Agent": state.get("document_error", ""),
    }

    error_lines = [
        f"- {agent_name}: {error}"
        for agent_name, error in errors.items()
        if error
    ]

    if error_lines:
        parts.append(
            "# XATOLIKLAR\n\n"
            + "\n".join(error_lines)
        )

    if not parts:
        final_response = (
            "Agentlar tomonidan natija qaytarilmadi."
        )
    else:
        final_response = "\n\n".join(parts)

    logger.info("FINAL RESPONSE NODE COMPLETED")

    return {
        "final_response": final_response,
    }


# ============================================================
# 9. CREATE GRAPH BUILDER
# ============================================================

graph_builder = StateGraph(SupervisorState)


# ============================================================
# 10. ADD NODES
# ============================================================

graph_builder.add_node(
    "supervisor_node",
    supervisor_node,
)

graph_builder.add_node(
    "router_node",
    router_node,
)

graph_builder.add_node(
    "direct_response_node",
    direct_response_node,
)

graph_builder.add_node(
    "browser_node",
    browser_node,
)

graph_builder.add_node(
    "searcher_node",
    searcher_node,
)

graph_builder.add_node(
    "collect_results_node",
    collect_results_node,
)

graph_builder.add_node(
    "document_node",
    document_node,
)

graph_builder.add_node(
    "final_response_node",
    final_response_node,
)


# ============================================================
# 11. ADD EDGES
# ============================================================

# START -> SUPERVISOR
graph_builder.add_edge(
    START,
    "supervisor_node",
)

# SUPERVISOR -> ROUTER
graph_builder.add_edge(
    "supervisor_node",
    "router_node",
)

# ROUTER -> DIRECT RESPONSE OR PARALLEL AGENTS
graph_builder.add_conditional_edges(
    "router_node",
    dispatch_agents,
    {
        "direct_response_node": "direct_response_node",
        "browser_node": "browser_node",
        "searcher_node": "searcher_node",
    },
)

# DIRECT RESPONSE -> END
graph_builder.add_edge(
    "direct_response_node",
    END,
)

# BROWSER + SEARCHER -> COLLECT RESULTS
# LangGraph waits for both parallel branches.
graph_builder.add_edge(
    ["browser_node", "searcher_node"],
    "collect_results_node",
)

# COLLECT RESULTS -> DOCUMENT
graph_builder.add_edge(
    "collect_results_node",
    "document_node",
)

# DOCUMENT -> FINAL RESPONSE
graph_builder.add_edge(
    "document_node",
    "final_response_node",
)

# FINAL RESPONSE -> END
graph_builder.add_edge(
    "final_response_node",
    END,
)


# ============================================================
# 12. COMPILE GRAPH
# ============================================================

supervisor_graph = graph_builder.compile()


# ============================================================
# 13. RUN SUPERVISOR GRAPH
# ============================================================

async def run_supervisor(
    request: str,
    thread_id: str = "default_thread",
) -> str:

    initial_state: SupervisorState = {
        "user_request": request,
        "thread_id": thread_id,
    }

    result = await supervisor_graph.ainvoke(
        initial_state
    )

    return result.get(
        "final_response",
        "Natija topilmadi.",
    )


# ============================================================
# 14. CLI
# ============================================================
#
# async def main():
#
#     print("=" * 60)
#     print("SUPERVISOR MULTI-AGENT SYSTEM")
#     print("=" * 60)
#
#     while True:
#         try:
#             request = input("\nREQUEST: ").strip()
#
#             if request.lower() in ("exit", "quit"):
#                 print("System stopped.")
#                 break
#
#             if not request:
#                 continue
#
#             result = await run_supervisor(
#                 request=request,
#                 thread_id="daston8747",
#             )
#
#             print("\n" + "=" * 60)
#             print("FINAL RESPONSE")
#             print("=" * 60)
#             print(result)
#
#         except KeyboardInterrupt:
#             print("\nSystem stopped.")
#             break
#
#         except Exception as exc:
#             logger.exception("GRAPH EXECUTION ERROR")
#
#             print(
#                 f"\nERROR: {type(exc).__name__}: {exc}"
#             )
#

# ============================================================
# 15. RUN
# ============================================================
#
# if __name__ == "__main__":
#     asyncio.run(main())

# from IPython.display import Image, display
#
# graph_image = supervisor_graph.get_graph().draw_mermaid_png()
#
# display(Image(graph_image))
#
# with open("supervisor_graph.png", "wb") as file:
#     file.write(graph_image)