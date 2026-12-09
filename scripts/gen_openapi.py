#!/usr/bin/env python3
"""
OpenAPI Specification Generator for the Hermes REST API.

Standalone script: scans the route registrations in gateway/platforms/api_server.py with ``ast``
and writes an OpenAPI 3.0 spec to docs/api/openapi.yaml. Nothing imports it at runtime and it
runs nothing at import time.
"""

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
API_SERVER_PATH = REPO_ROOT / "gateway" / "platforms" / "api_server.py"
OUTPUT_PATH = REPO_ROOT / "docs" / "api" / "openapi.yaml"
HTTP_METHODS = ("add_get", "add_post", "add_put", "add_patch", "add_delete")

OPENAPI_TEMPLATE = {
    "openapi": "3.0.3",
    "info": {
        "title": "Hermes Agent REST API",
        "description": "OpenAI-compatible API for the Hermes agent. Supports chat completions, responses, runs, models, and health checks.",
        "version": "0.13.0",
        "contact": {"name": "Hermes Agent", "url": "https://github.com/NousResearch/hermes-agent"},
    },
    "servers": [{"url": "http://localhost:8642", "description": "Local development"}],
    "paths": {},
    "components": {
        "schemas": {
            "Error": {
                "type": "object",
                "properties": {
                    "error": {
                        "type": "object",
                        "properties": {
                            "message": {"type": "string"},
                            "type": {"type": "string"},
                            "param": {"type": "string", "nullable": True},
                            "code": {"type": "string", "nullable": True},
                        },
                    }
                },
            },
            "Model": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "object": {"type": "string"},
                    "created": {"type": "integer"},
                    "owned_by": {"type": "string"},
                },
            },
        }
    },
}

ROUTE_DOCS = {
    "_handle_health": {
        "summary": "Health check",
        "description": "Basic health check endpoint. Returns OK if the server is running.",
        "responses": {"200": {"description": "Server is healthy"}},
    },
    "_handle_health_detailed": {
        "summary": "Detailed health check",
        "description": "Returns detailed health information including gateway state and active agents.",
        "responses": {"200": {"description": "Detailed health information"}},
    },
    "_handle_models": {
        "summary": "List models",
        "description": "Returns a list of available models compatible with the OpenAI API.",
        "responses": {
            "200": {
                "description": "List of models",
                "content": {"application/json": {"schema": {"type": "object", "properties": {"data": {"type": "array", "items": {"$ref": "#/components/schemas/Model"}}}}}},
            }
        },
    },
    "_handle_chat_completions": {
        "summary": "Create chat completion",
        "description": "Creates a chat completion compatible with OpenAI's /v1/chat/completions endpoint.",
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "model": {"type": "string", "description": "Model to use"},
                            "messages": {"type": "array", "description": "Conversation messages"},
                            "stream": {"type": "boolean", "default": False},
                            "temperature": {"type": "number"},
                            "max_tokens": {"type": "integer"},
                        },
                        "required": ["model", "messages"],
                    }
                }
            },
        },
        "responses": {"200": {"description": "Chat completion response"}},
    },
    "_handle_responses": {
        "summary": "Create response",
        "description": "Creates a response compatible with OpenAI's /v1/responses endpoint.",
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {
                        "type": "object",
                        "properties": {
                            "model": {"type": "string"},
                            "input": {"description": "Input to the response"},
                            "instructions": {"type": "string"},
                            "stream": {"type": "boolean", "default": False},
                        },
                    }
                }
            },
        },
        "responses": {"200": {"description": "Response object"}},
    },
    "_handle_list_jobs": {
        "summary": "List jobs",
        "description": "Lists all cron jobs.",
        "responses": {"200": {"description": "List of jobs"}},
    },
}

FALLBACK_ROUTES = [
    {"method": "GET", "path": "/health", "handler": "_handle_health"},
    {"method": "GET", "path": "/health/detailed", "handler": "_handle_health_detailed"},
    {"method": "GET", "path": "/v1/models", "handler": "_handle_models"},
    {"method": "POST", "path": "/v1/chat/completions", "handler": "_handle_chat_completions"},
    {"method": "POST", "path": "/v1/responses", "handler": "_handle_responses"},
    {"method": "GET", "path": "/api/jobs", "handler": "_handle_list_jobs"},
]


def _handler_name(node: ast.AST) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _extract_routes() -> list:
    """Extract ``add_get``/``add_post``/... registrations from api_server.py using AST."""
    try:
        source = API_SERVER_PATH.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
    except (OSError, SyntaxError) as e:
        print(f"Warning: cannot read {API_SERVER_PATH}: {e}. Using default routes.", file=sys.stderr)
        return []

    routes = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in HTTP_METHODS:
            continue
        path = next((a.value for a in node.args
                     if isinstance(a, ast.Constant) and isinstance(a.value, str)), "")
        handler = next((_handler_name(a) for a in node.args if _handler_name(a)), "")
        if path and handler:
            routes.append({"method": node.func.attr.replace("add_", "").upper(), "path": path, "handler": handler})
    return routes


def _build_path_item(route: dict) -> dict:
    """Build an OpenAPI operation item from a route."""
    handler_name = route["handler"]
    doc = ROUTE_DOCS.get(handler_name, {})
    item = {
        "summary": doc.get("summary", handler_name.replace("_handle_", "").replace("_", " ").title()),
        "description": doc.get("description", ""),
        "tags": [handler_name.split("_")[2] if handler_name.count("_") >= 2 else "general"],
        "responses": doc.get("responses", {"200": {"description": "Success"}}),
    }
    if doc.get("requestBody"):
        item["requestBody"] = doc["requestBody"]
    return {route["method"].lower(): item}


def generate() -> dict:
    """Generate the complete OpenAPI spec."""
    spec: dict = dict(OPENAPI_TEMPLATE)
    paths: dict[str, dict] = {}
    spec["paths"] = paths
    for route in _extract_routes() or FALLBACK_ROUTES:
        paths.setdefault(route["path"], {}).update(_build_path_item(route))
    return spec


def main() -> None:
    import yaml

    spec = generate()
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_PATH, "w", encoding="utf-8") as f:
        yaml.dump(spec, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
    print(f"Generated OpenAPI spec at {OUTPUT_PATH} ({len(spec['paths'])} routes documented)")


if __name__ == "__main__":
    main()
