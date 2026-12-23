import asyncio
import unittest
from unittest import mock

from mcp.server.mcpserver.exceptions import ToolError

from sekidoki_memory import server
from sekidoki_memory.core import ConflictError


class ServerTests(unittest.TestCase):
    def test_memory_errors_reach_the_client_with_their_message(self):
        failing = mock.Mock()
        failing.get.side_effect = ConflictError("Memory revision changed")
        with mock.patch.object(server, "store", return_value=failing), \
                self.assertRaisesRegex(ToolError, "Memory revision changed"):
            asyncio.run(server.mcp.call_tool("memory_get", {"id": "1"}))

    def test_the_wrapper_keeps_every_tool_signature(self):
        tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
        self.assertEqual(len(tools), 11)
        self.assertEqual(tools["memory_update"].input_schema["required"], ["id", "expected_revision"])


if __name__ == "__main__":
    unittest.main()
