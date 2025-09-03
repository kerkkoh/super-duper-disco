import asyncio
from http_streamable_th import http_server


def main():
    """Main entry point for the package."""
    asyncio.run(http_server.main())
