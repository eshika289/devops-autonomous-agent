---
name: GitHub
description: Use when inspecting GitHub repositories, branches, commits, pull requests, issues, and other GitHub resources. Requires the workspace GitHub MCP server.
---

When you need information or perform actions on GitHub resources, follow these guidelines:

- Use the workspace `github` MCP server and its tools for all GitHub access. Do not use `curl`, shell commands, direct HTTP requests, or another GitHub integration as a fallback.
- Use the workspace `github` MCP server to make any file changes, such as creating or updating files, branches, pull requests, or issues. Do not use `curl`, shell commands, direct HTTP requests, or another GitHub integration as a fallback.
- Never directly commit to any branch. Always create a new branch for any changes, and submit a pull request for review and merging.
