import os

import requests
from flask import Flask, Response, request, stream_with_context


app = Flask(__name__)
MCP_UPSTREAM_URL = os.environ.get(
    "JENKINS_MCP_URL", "http://localhost:8000/mcp"
)
HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}


@app.route(
    "/mcp/jenkins",
    methods=["DELETE", "GET", "HEAD", "OPTIONS", "POST"],
    strict_slashes=False,
)
def proxy_jenkins_mcp():
    upstream_headers = {
        name: value
        for name, value in request.headers.items()
        if name.lower() not in HOP_BY_HOP_HEADERS | {"host", "content-length"}
    }

    try:
        upstream_response = requests.request(
            method=request.method,
            url=MCP_UPSTREAM_URL,
            params=request.args,
            headers=upstream_headers,
            data=request.get_data(),
            stream=True,
            timeout=(5, None),
            allow_redirects=False,
        )
    except requests.RequestException as error:
        return {"error": f"Jenkins MCP service unavailable: {error}"}, 502

    response_headers = {
        name: value
        for name, value in upstream_response.headers.items()
        if name.lower()
        not in HOP_BY_HOP_HEADERS | {"content-length", "content-encoding"}
    }

    def stream_response():
        try:
            yield from upstream_response.iter_content(chunk_size=8192)
        finally:
            upstream_response.close()

    return Response(
        stream_with_context(stream_response()),
        status=upstream_response.status_code,
        headers=response_headers,
    )