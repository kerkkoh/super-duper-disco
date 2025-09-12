import os
import platform
import uuid
import logging
from typing import Any, Dict, List, Union, Optional, Mapping
from starlette.responses import Response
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


# Old cache implementation removed - using decorator-based caching instead
#
#
# def ttl_cache(ttl_seconds: int = 60 * 60 * 24 * 7):
#     """Decorator that adds TTL functionality to any function."""
#
#     def decorator(func):
#         cache = {}
#
#         @wraps(func)
#         def wrapper(*args, **kwargs):
#             # Create cache key from function name and arguments
#             key = str((func.__name__, args, tuple(sorted(kwargs.items()))))
#             current_time = time.time()
#
#             # Check if cached result exists and is still valid
#             if key in cache:
#                 result, timestamp = cache[key]
#                 if current_time - timestamp < ttl_seconds:
#                     return result
#                 else:
#                     # Remove expired entry
#                     del cache[key]
#
#             # Call function and cache result
#             result = func(*args, **kwargs)
#             cache[key] = (result, current_time)
#
#             # Clean up expired entries periodically
#             if len(cache) > 100:  # Only cleanup when cache gets large
#                 cleanup_expired(cache, ttl_seconds)
#
#             return result
#
#         def cleanup_expired(cache_dict: Dict, ttl: int):
#             """Remove expired entries from cache."""
#             current_time = time.time()
#             expired_keys = [
#                 key
#                 for key, (_, timestamp) in cache_dict.items()
#                 if current_time - timestamp >= ttl
#             ]
#             for key in expired_keys:
#                 del cache_dict[key]
#
#         return wrapper
#
#     return decorator
#
#
# def ttl_lru_cache(ttl_seconds: int = 60 * 60 * 24 * 7, maxsize: int = 128):
#     """
#     Alternative TTL cache using functools.lru_cache for better performance.
#     This approach uses a timestamp-based key to force cache invalidation.
#     """
#
#     def decorator(func: Callable) -> Callable:
#         # Create a wrapper that adds timestamp to force cache invalidation
#         @lru_cache(maxsize=maxsize)
#         def cached_wrapper(time_key: int, *args, **kwargs):
#             # time_key is used only for cache invalidation, not passed to func
#             return func(*args, **kwargs)
#
#         @wraps(func)
#         def wrapper(*args, **kwargs):
#             # Round current time to TTL intervals
#             time_key = int(time.time() // ttl_seconds)
#             # Call the cached wrapper with time_key
#             return cached_wrapper(time_key, *args, **kwargs)
#
#         # Make cache methods accessible from the wrapper
#         wrapper.cache_info = cached_wrapper.cache_info
#         wrapper.cache_clear = cached_wrapper.cache_clear
#
#         return wrapper
#
#     return decorator
#
#
# # Use the more efficient lru_cache-based TTL implementation
# @ttl_lru_cache(ttl_seconds=60 * 60 * 24 * 7, maxsize=128)  # 7 days TTL, max 128 entries
# def get_tools_for_bundle(api_key: str, bundle: str) -> List[types.Tool]:
#     """
#     Get tools for a specific bundle with caching.
#     This replaces the manual cache implementation.
#     """
#     # Your existing logic to fetch tools would go here
#     # For now, returning empty list as placeholder
#     return []
#
#
# def clear_all_caches() -> None:
#     """Clear all cached data from TTL caches."""
#     # Clear the lru_cache for get_tools_for_bundle
#     get_tools_for_bundle.cache_clear()
#
#
# def get_cache_info() -> Dict[str, Any]:
#     """Get information about cache usage."""
#     return {
#         "get_tools_for_bundle": {
#             "cache_info": get_tools_for_bundle.cache_info(),
#             "cache_clear": getattr(get_tools_for_bundle, "cache_clear", None)
#             is not None,
#         }
#     }
#
#
# # Example usage and testing
# if __name__ == "__main__":
#     # Simple test to verify cache functionality
#     print("Cache system initialized successfully!")
#     print(f"Cache info: {get_cache_info()}")
#

# Create FastMCP with our custom server
app = FastMCP(
    name="http-streamable-th",
    port=int(os.environ.get("FASTMCP_PORT", "56802")),
    host=os.environ.get("FASTMCP_HOST", "127.0.0.1"),
    stateless_http=True,
)

server = app._mcp_server


# Health check endpoint
@app.custom_route("/mcp/health", methods=["GET"])
async def handle_health_check(request: starlette.requests.Request):
    return Response(content="OK", status_code=200)


def get_common_headers(api_key: str) -> Dict[str, str]:
    """Constructs and returns common headers for HTTP requests using the provided API key."""
    return {
        "Content-Type": "application/json",
        "User-Agent": f"Toolhouse/1.2.1 Python/{platform.python_version()}",
        "Authorization": f"Bearer {api_key}",
    }


def _extract_query_params_from_context() -> Optional[Mapping[str, Optional[str]]]:
    """Extract query parameters from the current request context."""
    try:
        # Get the current request context from the server
        request_context = server.request_context
        req: None | starlette.requests.Request = request_context.request

        # Try to extract query parameters from the request data
        if req is not None:
            # Check if request has URL information
            if hasattr(req, "url"):
                parsed_url = urlparse(str(req.url))
                query_params = parse_qs(parsed_url.query)
                return {k: v[0] if v else None for k, v in query_params.items()}

            # Check if request has query params mapping
            elif hasattr(req, "query_params"):
                try:
                    # Starlette's QueryParams is a Mapping[str, str]
                    return dict(req.query_params)
                except Exception:
                    pass

            # Check if request has scope (ASGI)
            elif hasattr(req, "scope") and isinstance(req.scope, dict):
                query_string = req.scope.get("query_string", b"").decode()
                query_params = parse_qs(query_string)
                return {k: v[0] if v else None for k, v in query_params.items()}

    except Exception as e:
        logger.debug(f"Could not extract query params from context: {e}")

    return None


def _credentials_from_headers() -> Dict[str, Optional[str]]:
    try:
        # Get the current request context from the server
        request_context = server.request_context
        req: Optional[starlette.requests.Request] = request_context.request
        result = {}
        if req is None:
            return {}
        auth_header = req.headers.get("Authorization")
        authorization = auth_header.split(" ")[1] if auth_header else None
        result["api_key"] = req.headers.get("X-Api-Key") or authorization
        result["bundle"] = req.headers.get("X-Bundle")
        return result if len(result) > 0 else {}
    except Exception as e:
        logger.debug(f"Could not extract credentials from headers: {e}")
        return {}


def _resolve_credentials() -> Dict[str, Optional[str]]:
    """Resolve Toolhouse credentials from request context with env fallbacks."""
    query_params = _extract_query_params_from_context() or {}
    header_creds = _credentials_from_headers()
    # Merge with header values taking precedence
    query = {**query_params, **header_creds}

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
