"""Exercise actual stdio MCP negotiation without accessing personal data or a model."""
import asyncio
from pathlib import Path
import sys
from mcp import Client, StdioServerParameters


async def check():
    root = Path(__file__).resolve().parents[1]
    params = StdioServerParameters(command=sys.executable,
        args=[str(root / 'scripts' / 'run_mcp.py')], cwd=str(root.parent))
    async with Client(params) as client:
        tools = await client.list_tools()
        assert len(tools.tools) == 8
        resource = await client.read_resource('time-agent://capabilities')
        assert resource.contents
        invalid = await client.call_tool('read_material_chunks',
            {'material_version_id': 'invalid', 'limit': 100})
        assert invalid.is_error
        print('MCP stdio handshake, resource and argument validation: OK')
        print('Tools: ' + ', '.join(tool.name for tool in tools.tools))


if __name__ == '__main__':
    asyncio.run(check())
