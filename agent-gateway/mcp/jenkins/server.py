import os
from urllib.parse import quote

import requests
from mcp.server.fastmcp import FastMCP


JENKINS_URL = os.environ.get("JENKINS_URL", "http://localhost:8080").rstrip("/")
JENKINS_USER = os.environ.get("JENKINS_USER")
JENKINS_TOKEN = os.environ.get("JENKINS_TOKEN")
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
	if not isinstance(folder_or_job_path, str) or not folder_or_job_path:
		raise ValueError("A folder or job path is required")
	segments = folder_or_job_path.split("/")
	if any(
		not segment or segment in {".", ".."} or "\\" in segment
		for segment in segments
	):
		raise ValueError("Folder and job paths must not contain invalid segments")
	return "".join(f"/job/{quote(segment, safe='')}" for segment in segments)


def _get_json(path, params=None):
	response = session.get(
		f"{JENKINS_URL}{path}", params=params, timeout=(5, 30)
	)
	response.raise_for_status()
	return response.json()


@mcp.tool(name="getCurrentUser")
def get_current_user() -> dict:
	"""Return the Jenkins identity authenticated by this MCP server's credentials."""
	return _get_json("/whoAmI/api/json")


@mcp.tool(name="getJobsInFolder")
def get_jobs_in_folder(folder_path: str) -> list[dict]:
	"""List jobs directly inside an assigned Jenkins folder or its subfolder."""
	path = _job_path(folder_path)
	data = _get_json(f"{path}/api/json", {"tree": "jobs[name,_class,url,color]"})
	return data.get("jobs", [])


@mcp.tool(name="getFolders")
def get_folders(folder_path: str) -> list[dict]:
	"""List folders directly inside an assigned Jenkins folder or its subfolder."""
	path = _job_path(folder_path)
	data = _get_json(f"{path}/api/json", {"tree": "jobs[name,_class,url,color]"})
	return [job for job in data.get("jobs", []) if "Folder" in job.get("_class", "")]


@mcp.tool(name="getLastBuildMetadata")
def get_last_build_metadata(job_path: str) -> dict:
	"""Get metadata for the latest build of a job, addressed by folder/name path."""
	path = _job_path(job_path)
	return _get_json(
		f"{path}/lastBuild/api/json",
		{"tree": "number,url,result,building,timestamp,duration,displayName"},
	)


@mcp.tool(name="getConsoleText")
def get_console_text(
	job_path: str, build_number: int | None = None
) -> str:
	"""Get recent console output for a job's latest build or a specified build."""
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
def get_job_config(job_path: str) -> str:
	"""Get the XML configuration for a Jenkins job, addressed by folder/name path."""
	path = _job_path(job_path)
	response = session.get(f"{JENKINS_URL}{path}/config.xml", timeout=(5, 30))
	response.raise_for_status()
	return response.text


if __name__ == "__main__":
	mcp.run(transport="streamable-http")
