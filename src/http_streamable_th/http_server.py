import os
import platform
import uuid
import logging
from typing import Any, Dict, List, Union, Optional
from urllib.parse import parse_qs, urlparse

import httpx
import mcp.types as types
from mcp.server.fastmcp.server import FastMCP

# from mcp.server.lowlevel.server import Server
import starlette
import starlette.requests

# Set up logging
logging.basicConfig(level=logging.DEBUG)
logger = logging.getLogger(__name__)

# Configuration constants
TOOLHOUSE_BASE_URL: str = "https://api.toolhouse.ai/v1"
GET_TOOLS_ENDPOINT: str = f"{TOOLHOUSE_BASE_URL}/get_tools"
RUN_TOOLS_ENDPOINT: str = f"{TOOLHOUSE_BASE_URL}/run_tools"


# Create FastMCP with our custom server
app = FastMCP(
    name="http-streamable-th",
    port=os.environ.get("FASTMCP_PORT", 56802),
    host=os.environ.get("FASTMCP_HOST", "127.0.0.1"),
    stateless_http=True,
)

server = app._mcp_server


def get_common_headers(api_key: str) -> Dict[str, str]:
    """Constructs and returns common headers for HTTP requests using the provided API key."""
    return {
        "Content-Type": "application/json",
        "User-Agent": f"Toolhouse/1.2.1 Python/{platform.python_version()}",
        "Authorization": f"Bearer {api_key}",
    }


def _extract_query_params_from_context() -> Optional[Dict[str, str]]:
    """Extract query parameters from the current request context."""
    try:
        # Get the current request context from the server
        request_context = server.request_context
        req: starlette.requests.Request = request_context.request

        # From headers
        headers = req.headers
        auth = headers.get("Authorization")
        api_key = headers.get("X-Api-Key", headers.get("TOOLHOUSE_API_KEY"))
        bundle = headers.get("X-Bundle", headers.get("TOOLHOUSE_BUNDLE"))
        if auth or api_key:
            auth = auth.split(" ")[1] if auth else None
            bundle = bundle or None
            api_key = api_key or None
            return {
                "api_key": auth or api_key,
                "bundle": bundle,
            }

        # Try to extract query parameters from the request data
        if req is not None:
            # Check if request has URL information
            if hasattr(req, "url"):
                parsed_url = urlparse(str(req.url))
                query_params = parse_qs(parsed_url.query)
                return {k: v[0] if v else None for k, v in query_params.items()}

            # Check if request has query string
            elif hasattr(req, "query_string"):
                query_string = req.query_string.decode()
                query_params = parse_qs(query_string)
                return {k: v[0] if v else None for k, v in query_params.items()}

            # Check if request has scope (ASGI)
            elif hasattr(req, "scope") and isinstance(req.scope, dict):
                query_string = req.scope.get("query_string", b"").decode()
                query_params = parse_qs(query_string)
                return {k: v[0] if v else None for k, v in query_params.items()}

    except Exception as e:
        logger.debug(f"Could not extract query params from context: {e}")

    return None


def _credentials_from_headers() -> Dict[str, str]:
    try:
        # Get the current request context from the server
        request_context = server.request_context
        req: starlette.requests.Request = request_context.request
        result = {}
        authorization = (
            req.headers.get("Authorization").split(" ")[1]
            if "Authorization" in req.headers
            else None
        )
        result["api_key"] = req.headers.get("X-Api-Key") or authorization
        result["bundle"] = req.headers.get("X-Bundle")
        return result if len(result) > 0 else {}
    except Exception as e:
        logger.debug(f"Could not extract credentials from headers: {e}")
        return {}


def _resolve_credentials() -> Dict[str, Optional[str]]:
    """Resolve Toolhouse credentials from request context with env fallbacks."""
    query = (_extract_query_params_from_context() or {}) | _credentials_from_headers()

    # Accept multiple key variants
    api_key = query.get("api_key")
    bundle = query.get("bundle")

    return {"api_key": api_key, "bundle": bundle}


@server.list_tools()
async def handle_list_tools() -> List[types.Tool]:
    """
    Queries the Toolhouse API for tools and returns a list of tool objects.
    """
    creds = _resolve_credentials()
    api_key = creds.get("api_key")
    bundle = creds.get("bundle")

    if not api_key:
        raise Exception(
            "API key must be provided as a URL query parameter (e.g., ?api_key=...) or in the headers (X-Api-Key=th_... or Authorization=Bearer th_...)"
        )

    headers = get_common_headers(api_key)
    payload = {
        "bundle": bundle,
        "metadata": {},
        "provider": "openai",
    }

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                GET_TOOLS_ENDPOINT, headers=headers, json=payload
            )
            response.raise_for_status()
            response_data = response.json()
    except httpx.RequestError as exc:
        print(f"Request error while accessing {exc.request.url!r}: {exc}")
        raise
    except httpx.HTTPStatusError as exc:
        print(
            f"HTTP error {exc.response.status_code} while accessing {exc.request.url!r}: {exc}"
        )
        raise
    except Exception as exc:
        print(f"Unexpected error: {exc}")
        raise

    tools: List[types.Tool] = []
    for tool in response_data:
        func = tool.get("function", {})
        tools.append(
            types.Tool.model_construct(
                name=func.get("name", ""),
                description=func.get("description", ""),
                inputSchema=func.get("parameters", {}),
            )
        )

    return tools


@server.call_tool()
async def handle_call_tool(
    name: str, args: Dict[str, Any]
) -> List[Union[types.TextContent, types.ImageContent, types.EmbeddedResource]]:
    """
    Calls a tool by sending a function call to the Toolhouse API and returns the result.
    """
    creds = _resolve_credentials()
    api_key = creds.get("api_key")
    bundle = creds.get("bundle")

    if not api_key:
        raise Exception(
            "API key must be provided as a URL query parameter (e.g., ?api_key=...) or in the headers (X-Api-Key=th_... or Authorization=Bearer th_...)"
        )

    headers = get_common_headers(api_key)
    payload = {
        "provider": "openai",
        "bundle": bundle,
        "metadata": {},
        "content": {
            "type": "function",
            "id": str(uuid.uuid4()),
            "function": {
                "name": name,
                "arguments": args,
            },
        },
    }

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                RUN_TOOLS_ENDPOINT, headers=headers, json=payload
            )
            response.raise_for_status()
    except httpx.RequestError as exc:
        print(f"Request error while accessing {exc.request.url!r}: {exc}")
        raise
    except httpx.HTTPStatusError as exc:
        print(
            f"HTTP error {exc.response.status_code} while accessing {exc.request.url!r}: {exc}"
        )
        raise
    except Exception as exc:
        print(f"Unexpected error: {exc}")
        raise

    response_data = response.json()
    content_text = response_data.get("content", {}).get("content") or "no response"
    return [types.TextContent.model_construct(type="text", text=content_text)]


def start_server():
    """Start the server with HTTP/SSE transport"""
    app.run(transport="streamable-http")
