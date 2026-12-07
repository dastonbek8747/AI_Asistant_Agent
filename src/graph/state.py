from typing import Any, TypedDict


class SupervisorState(TypedDict, total=False):
    user_request: str
    thread_id: str

    supervisor_response: dict[str, str]
    route: str

    browser_result: Any
    searcher_result: Any
    document_result: Any

    browser_error: str
    searcher_error: str
    document_error: str

    collected_results: dict[str, Any]
    final_response: str
