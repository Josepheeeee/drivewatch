"""Optional, explicitly enabled loopback-only OpenAI-compatible model."""

import os
from urllib.parse import urlsplit


def load_chat_model(name: str):
    from langchain_openai import ChatOpenAI
    import httpx

    endpoint = os.getenv("PROCESS_MODEL_URL", "http://127.0.0.1:11434/v1")
    url = urlsplit(endpoint)
    if (
        url.scheme not in ("http", "https")
        or url.hostname not in {"127.0.0.1", "::1", "localhost"}
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError("Only a local model endpoint is supported")
    return ChatOpenAI(
        model=name,
        api_key="local",
        base_url=endpoint,
        max_retries=0,
        temperature=0,
        timeout=18,
        http_async_client=httpx.AsyncClient(
            follow_redirects=False, trust_env=False, timeout=18
        ),
    )
