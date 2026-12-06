"""Routes, parameters, and the request and response schemas OpenAPI declares."""

from __future__ import annotations


def _shape(schema):
    if not isinstance(schema, dict):
        return None
    if "$ref" in schema:
        return {"$ref": schema["$ref"]}
    out = {}
    if "type" in schema:
        out["type"] = schema["type"]
    if "format" in schema:
        out["format"] = schema["format"]
    if "enum" in schema:
        out["enum"] = list(schema["enum"])
    if schema.get("type") == "array" and "items" in schema:
        out["items"] = _shape(schema["items"])
    if "properties" in schema:
        out["properties"] = {
            name: _shape(value) for name, value in sorted(schema["properties"].items())
        }
    if "required" in schema:
        out["required"] = sorted(schema["required"])
    for key in ("anyOf", "allOf", "oneOf"):
        if key in schema:
            out[key] = [_shape(item) for item in schema[key]]
    if "additionalProperties" in schema and isinstance(schema["additionalProperties"], dict):
        out["additionalProperties"] = _shape(schema["additionalProperties"])
    return out


def _parameters(operation: dict) -> list[dict]:
    rows = []
    for param in operation.get("parameters") or []:
        rows.append(
            {
                "name": param.get("name"),
                "in": param.get("in"),
                "required": bool(param.get("required")),
                "schema": _shape(param.get("schema") or {}),
            }
        )
    return rows


def _body(operation: dict):
    body = operation.get("requestBody")
    if not body:
        return None
    content = {}
    for media, spec in sorted((body.get("content") or {}).items()):
        content[media] = _shape((spec or {}).get("schema") or {})
    return {"required": bool(body.get("required")), "content": content}


def _responses(operation: dict) -> dict:
    out = {}
    for code, response in sorted((operation.get("responses") or {}).items()):
        content = {}
        for media, spec in sorted(((response or {}).get("content") or {}).items()):
            content[media] = _shape((spec or {}).get("schema") or {})
        out[str(code)] = {"content": content}
    return out


def api_surface(openapi: dict) -> dict:
    paths = {}
    for path, item in sorted((openapi.get("paths") or {}).items()):
        methods = {}
        for method, operation in sorted(item.items()):
            if method not in {"get", "post", "put", "delete", "patch", "head", "options"}:
                continue
            if not isinstance(operation, dict):
                continue
            methods[method] = {
                "parameters": _parameters(operation),
                "requestBody": _body(operation),
                "responses": _responses(operation),
            }
        if methods:
            paths[path] = methods
    schemas = {}
    for name, schema in sorted(((openapi.get("components") or {}).get("schemas") or {}).items()):
        schemas[name] = _shape(schema)
    return {"paths": paths, "schemas": schemas}
