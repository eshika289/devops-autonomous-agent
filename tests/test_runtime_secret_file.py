import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from evals.run import _load_workflow

_load_workflow()

from agent_runtime.main import load_gateway_token


class RuntimeSecretFileTests(unittest.TestCase):
	def test_gateway_token_is_loaded_without_becoming_an_environment_variable(self):
		with tempfile.TemporaryDirectory() as directory:
			token_file = Path(directory) / "gateway-token"
			token_file.write_text("test-token\n", encoding="utf-8")
			with patch.dict(
				os.environ,
				{"MCP_GATEWAY_TOKEN_FILE": str(token_file)},
				clear=True,
			):
				self.assertEqual(load_gateway_token(), "test-token")
				self.assertNotIn("MCP_GATEWAY_TOKEN", os.environ)

	def test_empty_gateway_token_file_fails(self):
		with tempfile.TemporaryDirectory() as directory:
			token_file = Path(directory) / "gateway-token"
			token_file.write_text(" \n", encoding="utf-8")
			with patch.dict(
				os.environ,
				{"MCP_GATEWAY_TOKEN_FILE": str(token_file)},
				clear=True,
			):
				with self.assertRaisesRegex(SystemExit, "is empty"):
					load_gateway_token()


if __name__ == "__main__":
	unittest.main()
