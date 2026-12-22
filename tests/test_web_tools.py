"""
test_web_tools.py - Unit Tests for AGX Web Search and Fetch URL Tools.
"""

import unittest
from unittest.mock import patch, MagicMock
from agx.tools import tool_search_web, tool_fetch_url, execute_tool, SUBAGENT_SCHEMAS, TOOL_SCHEMAS
from agx.subagent import run_subagent
from agx.router import LLMRouter

MOCK_DDG_HTML = """
<html><body>
<div class="result__body">
  <h2 class="result__title">
    <a class="result__a" href="https://duckduckgo.com/l/?uddg=https%3A%2F%2Ffastapi.tiangolo.com%2F">FastAPI Official Docs</a>
  </h2>
  <a class="result__snippet" href="#">FastAPI framework, high performance, easy to learn.</a>
</div>
<div class="result__body">
  <h2 class="result__title">
    <a class="result__a" href="https://github.com/tiangolo/fastapi">GitHub - tiangolo/fastapi</a>
  </h2>
  <a class="result__snippet" href="#">Source code repository for FastAPI.</a>
</div>
</body></html>
"""

MOCK_PAGE_HTML = """
<!DOCTYPE html>
<html>
<head><style>body { font-size: 14px; }</style></head>
<body>
  <nav><a href="/">Home</a></nav>
  <header><h1>Header Title</h1></header>
  <h2>WebSockets in FastAPI</h2>
  <p>Here is how to declare a <code>WebSocket</code> endpoint in FastAPI.</p>
  <pre><code>from fastapi import FastAPI, WebSocket
app = FastAPI()
</code></pre>
  <footer>Copyright 2026</footer>
  <script>console.log("ads");</script>
</body>
</html>
"""

class TestWebTools(unittest.TestCase):
    @patch("urllib.request.urlopen")
    def test_search_web_parsing(self, mock_urlopen):
        mock_resp = MagicMock()
        mock_resp.read.return_value = MOCK_DDG_HTML.encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_urlopen.return_value = mock_resp

        res = tool_search_web("fastapi framework", max_results=2)
        self.assertIn("### Web Search Results for: 'fastapi framework'", res)
        self.assertIn("[FastAPI Official Docs](https://fastapi.tiangolo.com/)", res)
        self.assertIn("FastAPI framework, high performance", res)
        self.assertIn("[GitHub - tiangolo/fastapi](https://github.com/tiangolo/fastapi)", res)

    @patch("urllib.request.build_opener")
    def test_fetch_url_sanitization(self, mock_build_opener):
        mock_resp = MagicMock()
        mock_resp.read.return_value = MOCK_PAGE_HTML.encode("utf-8")
        mock_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        mock_resp.__enter__.return_value = mock_resp
        mock_opener = MagicMock()
        mock_opener.open.return_value = mock_resp
        mock_build_opener.return_value = mock_opener

        res = tool_fetch_url("https://fastapi.tiangolo.com/websockets")
        # Ensure boilerplate stripped
        self.assertNotIn("console.log", res)
        self.assertNotIn("font-size", res)
        self.assertNotIn("<script>", res)
        self.assertNotIn("<footer>", res)
        # Ensure content preserved
        self.assertIn("WebSockets in FastAPI", res)
        self.assertIn("from fastapi import FastAPI, WebSocket", res)

    def test_invalid_url_scheme(self):
        res = tool_fetch_url("ftp://example.com")
        self.assertIn("Error: Invalid URL scheme", res)

    def test_ssrf_protection(self):
        blocked_urls = [
            "http://127.0.0.1:8080/admin",
            "http://localhost/secret",
            "http://169.254.169.254/latest/meta-data/",
            "http://192.168.1.1/router"
        ]
        for url in blocked_urls:
            res = tool_fetch_url(url)
            self.assertIn("blocked", res.lower())

    def test_schemas_contain_web_tools(self):
        tool_names = [t["function"]["name"] for t in TOOL_SCHEMAS]
        self.assertIn("search_web", tool_names)
        self.assertIn("fetch_url", tool_names)

        sub_names = [t["function"]["name"] for t in SUBAGENT_SCHEMAS]
        self.assertIn("search_web", sub_names)
        self.assertIn("fetch_url", sub_names)

    @patch("agx.tools.tool_search_web", return_value="Mock search result")
    def test_execute_tool_dispatch(self, mock_search):
        res = execute_tool("search_web", {"query": "test query"})
        self.assertEqual(res, "Mock search result")
        mock_search.assert_called_once_with(query="test query", max_results=5)

    @patch.object(LLMRouter, "stream_completion")
    @patch("agx.subagent.tool_search_web", return_value="DuckDuckGo result for fastapi")
    def test_subagent_can_use_search_web(self, mock_tool, mock_stream):
        mock_router = MagicMock()
        mock_router.stream_completion.side_effect = [
            (
                None,
                "Searching docs",
                [{"id": "call_1", "name": "search_web", "arguments": {"query": "fastapi docs"}}],
                "qwen/qwen3.8-27b"
            ),
            (
                "FastAPI supports async websockets natively.",
                "",
                [],
                "qwen/qwen3.8-27b"
            )
        ]

        report = run_subagent(
            task="Find fastapi websocket documentation",
            role="Doc Researcher",
            router=mock_router
        )
        mock_tool.assert_called_once_with(query="fastapi docs", max_results=5)
        self.assertIn("Sub-Agent Report [Doc Researcher", report)
        self.assertIn("FastAPI supports async websockets natively.", report)

if __name__ == "__main__":
    unittest.main()
