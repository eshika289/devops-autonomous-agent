import os
from urllib.parse import quote

import requests
from mcp.server.fastmcp import FastMCP

JIRA_CLOUD_ID = os.environ.get("JIRA_CLOUD_ID")
JIRA_BASE_URL = f"https://api.atlassian.com/ex/jira/{JIRA_CLOUD_ID}"
JIRA_USEREMAIL = os.environ.get("JIRA_USEREMAIL")
JIRA_TOKEN = os.environ.get("JIRA_API_TOKEN")
JIRA_PROJECT_KEY = os.environ.get("JIRA_PROJECT_KEY")

if not JIRA_TOKEN:
    raise SystemExit("JIRA_API_TOKEN is not set")

session = requests.Session()
session.auth = (JIRA_USEREMAIL, JIRA_TOKEN)
session.headers.update({"Accept": "application/json"})
mcp = FastMCP("jira", host="0.0.0.0", port=8000, streamable_http_path="/mcp")


def jira_request(method, path, **kwargs):
    response = session.request(
        method,
        f"{JIRA_BASE_URL}/rest/api/3{path}",
        timeout=(5, 30),
        **kwargs,
    )
    response.raise_for_status()
    if response.content:
        return response.json()
    return None


def adf_to_text(node):
    if isinstance(node, str):
        return node
    if isinstance(node, list):
        return "".join(adf_to_text(child) for child in node)
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return node.get("text", "")
    if node.get("type") == "hardBreak":
        return "\n"

    text = "".join(adf_to_text(child) for child in node.get("content", []))
    if node.get("type") in {"paragraph", "heading"}:
        return text + "\n"
    if node.get("type") == "listItem":
        return "- " + text
    return text


def _issue_key(issue_key):
    issue_key = issue_key.strip()
    if not issue_key or "/" in issue_key:
        raise ValueError("issue_key must be a Jira issue key, such as DS-1")
    return quote(issue_key, safe="-")


@mcp.tool(name="getOpenStories")
def get_open_stories() -> list[dict]:
    """Get all To Do stories in the configured Jira project."""
    fields = ["summary", "description", "status", "comment"]

    stories = []
    next_page_token = None
    while True:
        params = {
            "jql": f'project = "{JIRA_PROJECT_KEY}" AND issuetype = Story AND status = "To Do" ORDER BY created DESC',
            "fields": ",".join(fields),
            "maxResults": 100,
        }
        if next_page_token:
            params["nextPageToken"] = next_page_token

        result = jira_request("GET", "/search/jql", params=params)
        for issue in result.get("issues", []):
            issue_fields = issue.get("fields", {})
            comments = issue_fields.get("comment", {}).get("comments", [])
            stories.append({
                "key": issue.get("key"),
                "summary": issue_fields.get("summary"),
                "description": adf_to_text(issue_fields.get("description") or {}).strip(),
                "status": issue_fields.get("status", {}).get("name"),
                "comments": [
                    {
                        "author": comment.get("author", {}).get("displayName"),
                        "body": adf_to_text(comment.get("body") or {}).strip(),
                        "created": comment.get("created"),
                    }
                    for comment in comments
                ],
            })

        next_page_token = result.get("nextPageToken")
        if not next_page_token:
            return stories


@mcp.tool(name="getIssue")
def get_issue(issue_key: str) -> dict:
    """Get one Jira issue's key, labels, summary, description, status, and comments."""
    issue = jira_request(
        "GET",
        f"/issue/{_issue_key(issue_key)}",
        params={"fields": "summary,description,status,comment,labels"},
    )
    fields = issue.get("fields", {})
    comment_data = fields.get("comment")
    comments = (
        comment_data.get("comments", [])
        if isinstance(comment_data, dict)
        else []
    )
    status_data = fields.get("status")
    return {
        "key": issue.get("key"),
        "labels": fields.get("labels", []),
        "summary": fields.get("summary"),
        "description": adf_to_text(fields.get("description") or {}).strip(),
        "status": status_data.get("name") if isinstance(status_data, dict) else None,
        "comments": [
            {
                "author": comment.get("author", {}).get("displayName"),
                "body": adf_to_text(comment.get("body") or {}).strip(),
                "created": comment.get("created"),
            }
            for comment in comments
        ],
    }


@mcp.tool(name="addComment")
def add_comment(issue_key: str, comment: str) -> dict:
    """Add a comment to a Jira issue."""
    comment = comment.strip()
    if not comment:
        raise ValueError("comment must not be empty")

    result = jira_request(
        "POST",
        f"/issue/{_issue_key(issue_key)}/comment",
        json={
            "body": {
                "type": "doc",
                "version": 1,
                "content": [{
                    "type": "paragraph",
                    "content": [{"type": "text", "text": comment}],
                }],
            }
        },
    )
    return {
        "issue_key": issue_key,
        "comment_id": result.get("id"),
        "created": result.get("created"),
    }


def _move_story_to_status(issue_key, target_status):
    encoded_key = _issue_key(issue_key)
    issue = jira_request("GET", f"/issue/{encoded_key}", params={"fields": "status"})
    current_status = issue.get("fields", {}).get("status", {}).get("name")
    if current_status and current_status.casefold() == target_status.casefold():
        return {"issue_key": issue_key, "status": current_status, "changed": False}

    transitions = jira_request("GET", f"/issue/{encoded_key}/transitions")
    transition = next(
        (
            item for item in transitions.get("transitions", [])
            if item.get("to", {}).get("name", "").casefold() == target_status.casefold()
        ),
        None,
    )
    if transition is None:
        raise ValueError(f"No transition to {target_status} is available for {issue_key}")

    jira_request(
        "POST",
        f"/issue/{encoded_key}/transitions",
        json={"transition": {"id": transition["id"]}},
    )
    return {"issue_key": issue_key, "status": target_status, "changed": True}


@mcp.tool(name="moveStoryToInProgress")
def move_story_to_in_progress(issue_key: str) -> dict:
    """Assign a Jira story to the authenticated user and move it to In Progress."""
    encoded_key = _issue_key(issue_key)
    current_user = jira_request("GET", "/myself")
    account_id = current_user.get("accountId")
    if not account_id:
        raise ValueError("Jira did not return an account ID for the authenticated user")

    jira_request(
        "PUT",
        f"/issue/{encoded_key}/assignee",
        json={"accountId": account_id},
    )
    result = _move_story_to_status(issue_key, "In Progress")
    return {
        **result,
        "assignee_account_id": account_id,
        "assignee_display_name": current_user.get("displayName"),
    }


@mcp.tool(name="moveStoryToInReview")
def move_story_to_in_review(issue_key: str) -> dict:
    """Move a Jira story to In Review."""
    return _move_story_to_status(issue_key, "In Review")


if __name__ == "__main__":
    mcp.run(transport="streamable-http")