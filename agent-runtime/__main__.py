"""Run one ticket inside a disposable agent-runtime container."""

import argparse
import asyncio
import os
import re

from . import main as runtime_main

ISSUE_KEY_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-[0-9]+$")


def main() -> int:
	parser = argparse.ArgumentParser(
		description="Run the autonomous agent against one Jira issue."
	)
	parser.add_argument("issue_key", help="Jira issue key, for example OPS-123")
	args = parser.parse_args()
	if not ISSUE_KEY_PATTERN.fullmatch(args.issue_key):
		parser.error("issue_key must look like OPS-123")

	os.environ.pop("JIRA_TICKET_JSON", None)
	os.environ["JIRA_ISSUE_KEY"] = args.issue_key
	asyncio.run(runtime_main.main())
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
