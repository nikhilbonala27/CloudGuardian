"""Agent tool transports: actual MCP stdio (default) or direct Python for tests."""
import asyncio
import json
import os
import sys
from contextlib import asynccontextmanager
from .investigation import InvestigationTools, TOOL_NAMES

class DirectGateway:
    def __init__(self, source):
        self.tools = InvestigationTools(source)
    async def call(self, name, args):
        return await asyncio.to_thread(self.tools.dispatch, name, args)

class MCPGateway:
    def __init__(self, session):
        self.session = session
    async def call(self, name, args):
        result = await self.session.call_tool(name, args)
        if result.isError:
            error = " ".join(getattr(item, "text", "") for item in result.content)
            raise ValueError(error[:600] or "MCP tool returned an error.")
        data = getattr(result, "structuredContent", None)
        if data is None:
            texts = [item.text for item in result.content if getattr(item, "type", None) == "text"]
            if len(texts) != 1:
                raise ValueError("Unexpected MCP tool response.")
            data = json.loads(texts[0])
        if isinstance(data, dict) and set(data) == {"result"} and isinstance(data["result"], dict):
            data = data["result"]
        if not isinstance(data, dict):
            raise ValueError("Expected a structured MCP tool response.")
        return data

@asynccontextmanager
async def open_gateway(source, transport):
    if transport == "direct":
        yield DirectGateway(source)
        return
    if transport != "mcp":
        raise ValueError("Unknown tool transport.")
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError as exc:
        raise RuntimeError('Install the agent dependencies: python -m pip install -e ".[all]"') from exc
    # A fresh subprocess per investigation isolates evidence and validation state.
    env = {**os.environ, "CG_MCP_SOURCE": source}
    params = StdioServerParameters(command=sys.executable, args=["-m", "cloudguardian.mcp_server"], env=env)
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            advertised = {tool.name for tool in (await session.list_tools()).tools}
            if not set(TOOL_NAMES).issubset(advertised):
                raise RuntimeError("MCP server is missing required CloudGuardian tools.")
            yield MCPGateway(session)
