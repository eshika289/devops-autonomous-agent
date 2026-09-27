---
name: continuous-integration
description: Use when inspecting Jenkins jobs, folders, builds, console output, or job configuration. Requires the workspace Jenkins MCP server.
---

When you need information about Jenkins resources:

- Use the workspace `jenkins` MCP server and its tools for all Jenkins access. Do not use `curl`, shell commands, direct HTTP requests, or another Jenkins integration as a fallback.
- Use tools list to identify what tools are available. If a there is no tool for the task you need, stop and report that the Jenkins MCP server does not support it. Do not attempt to bypass the MCP server with direct Jenkins access.
- If the `jenkins` MCP server or its required tool is unavailable, stop and ask the user to enable/restart the workspace MCP server. Do not bypass it with direct Jenkins access.
- Jenkins access is read-only. Never attempt to modify or delete Jenkins resources, change job configuration, or trigger builds.
- All the jobs relevant to this repostitory are located in the `APP-01` folder. Perform all Jenkins access within the `APP-01` folder. Do not attempt to access jobs outside of this folder.