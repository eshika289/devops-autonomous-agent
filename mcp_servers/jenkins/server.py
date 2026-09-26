import os
from urllib.parse import quote

import requests
from mcp.server.fastmcp import Context, FastMCP


JENKINS_URL = os.environ.get("JENKINS_URL", "http://localhost:8080").rstrip("/")
JENKINS_USER = os.environ.get("JENKINS_USER")
JENKINS_TOKEN = os.environ.get("JENKINS_TOKEN")
POLICY_ISSUER_URL = os.environ.get(
	"POLICY_ISSUER_URL", "http://localhost:8001/v1/policy"
)
CONSOLE_TEXT_LIMIT = 20000

mcp = FastMCP(
	"jenkins",
	host="0.0.0.0",
	port=8000,
	streamable_http_path="/mcp",
)
session = requests.Session()
if JENKINS_USER and JENKINS_TOKEN:
	session.auth = (JENKINS_USER, JENKINS_TOKEN)


def _job_path(folder_or_job_path):
	segments = [segment for segment in folder_or_job_path.strip("/").split("/") if segment]
	return "".join(f"/job/{quote(segment, safe='')}" for segment in segments)


def _get_json(path, params=None):
	response = session.get(
		f"{JENKINS_URL}{path}", params=params, timeout=(5, 30)
	)
	response.raise_for_status()
	return response.json()


def _authorize(ctx, tool_name, scoped_path=None):
	request = ctx.request_context.request
	if request is None:
		raise PermissionError("MCP HTTP request context is unavailable")

	authorization = request.headers.get("authorization", "")
	if not authorization.startswith("Bearer ") or not authorization[7:].strip():
		raise PermissionError("A valid bearer token is required")

	try:
		response = requests.get(
			POLICY_ISSUER_URL,
			headers={"Authorization": authorization},
			timeout=(3, 10),
		)
	except requests.RequestException as error:
		raise PermissionError("Token policy service is unavailable") from error
	if response.status_code == 401:
		raise PermissionError("Bearer token is invalid, expired, or revoked")
	response.raise_for_status()
	policy = response.json()

	if tool_name not in policy.get("tools", []):
		raise PermissionError(f"Policy does not allow tool {tool_name}")

	if scoped_path is not None:
		if not isinstance(scoped_path, str) or not scoped_path:
			raise PermissionError("A folder or job path within policy scope is required")
		segments = scoped_path.split("/")
		allowed_folders = policy.get("folders", [])
		if (
			any(not segment or segment in {".", ".."} or "\\" in segment for segment in segments)
			or segments[0] not in allowed_folders
		):
			raise PermissionError("Path must begin with a folder allowed by policy")
	return policy


@mcp.tool(name="getCurrentUser")
def get_current_user(ctx: Context) -> dict:
	"""Return the Jenkins identity authenticated by this MCP server's credentials."""
	_authorize(ctx, "getCurrentUser")
	return _get_json("/whoAmI/api/json")


@mcp.tool(name="getJobsInFolder")
def get_jobs_in_folder(folder_path: str, ctx: Context) -> list[dict]:
	"""List jobs directly inside an assigned Jenkins folder or its subfolder."""
	_authorize(ctx, "getJobsInFolder", folder_path)
	path = _job_path(folder_path)
	data = _get_json(f"{path}/api/json", {"tree": "jobs[name,_class,url,color]"})
	return data.get("jobs", [])


@mcp.tool(name="getFolders")
def get_folders(folder_path: str, ctx: Context) -> list[dict]:
	"""List folders directly inside an assigned Jenkins folder or its subfolder."""
	_authorize(ctx, "getFolders", folder_path)
	path = _job_path(folder_path)
	data = _get_json(f"{path}/api/json", {"tree": "jobs[name,_class,url,color]"})
	return [job for job in data.get("jobs", []) if "Folder" in job.get("_class", "")]


@mcp.tool(name="getLastBuildMetadata")
def get_last_build_metadata(job_path: str, ctx: Context) -> dict:
	"""Get metadata for the latest build of a job, addressed by folder/name path."""
	_authorize(ctx, "getLastBuildMetadata", job_path)
	path = _job_path(job_path)
	return _get_json(
		f"{path}/lastBuild/api/json",
		{"tree": "number,url,result,building,timestamp,duration,displayName"},
	)


@mcp.tool(name="getConsoleText")
def get_console_text(
	job_path: str, ctx: Context, build_number: int | None = None
) -> str:
	"""Get recent console output for a job's latest build or a specified build."""
	_authorize(ctx, "getConsoleText", job_path)
	if build_number is not None and build_number < 1:
		raise ValueError("build_number must be positive")
	path = _job_path(job_path)
	build = "lastBuild" if build_number is None else str(build_number)
	response = session.get(
		f"{JENKINS_URL}{path}/{build}/consoleText", timeout=(5, 60)
	)
	response.raise_for_status()
	text = response.text
	if len(text) > CONSOLE_TEXT_LIMIT:
		text = f"[Showing the last {CONSOLE_TEXT_LIMIT} characters]\n{text[-CONSOLE_TEXT_LIMIT:]}"
	return text


@mcp.tool(name="getJobConfig")
def get_job_config(job_path: str, ctx: Context) -> str:
	"""Get the XML configuration for a Jenkins job, addressed by folder/name path."""
	_authorize(ctx, "getJobConfig", job_path)
	path = _job_path(job_path)
	response = session.get(f"{JENKINS_URL}{path}/config.xml", timeout=(5, 30))
	response.raise_for_status()
	return response.text


if __name__ == "__main__":
	mcp.run(transport="streamable-http")
