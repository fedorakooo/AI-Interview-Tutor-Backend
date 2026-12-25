"""Build a valid request for any operation from the OpenAPI schema, so a test can call a route that it does not know."""

from typing import Any
from uuid import uuid4

Schema = dict[str, Any]
FORMATS = {
    "uuid": lambda: str(uuid4()),
    "email": lambda: "sample@example.com",
    "date-time": lambda: "2027-01-01T00:00:00Z",
    "date": lambda: "2027-01-01",
}
PDF = b"%PDF-1.4\n%%EOF"


class RequestSamples:
    def __init__(self, openapi: Schema) -> None:
        self._components = openapi.get("components", {}).get("schemas", {})

    def parameters(self, operation: Schema, place: str) -> dict[str, str]:
        """Return the required parameters. ``place`` is path, query or header."""
        return {
            item["name"]: str(self.value(item["schema"]))
            for item in operation.get("parameters", [])
            if item["in"] == place and (item.get("required") or place == "path")
        }

    def body(self, operation: Schema) -> dict[str, Any]:
        """Return the arguments of the HTTP client."""
        content = operation.get("requestBody", {}).get("content", {})
        if "application/json" in content:
            return {"json": self.value(content["application/json"]["schema"])}
        if "multipart/form-data" in content:
            return self._form(content["multipart/form-data"]["schema"])
        assert not content, f"unknown content {list(content)}"
        return {}

    def value(self, schema: Schema) -> Any:
        schema = self._resolve(schema)
        if "const" in schema:
            return schema["const"]
        if "enum" in schema:
            return schema["enum"][0]
        for name in ("anyOf", "oneOf"):
            if name in schema:
                return self.value(schema[name][0])
        kind = schema.get("type")
        if kind == "object" or "properties" in schema:
            required = schema.get("required") or list(schema.get("properties", {}))
            return {name: self.value(schema["properties"][name]) for name in required}
        if kind == "array":
            return [self.value(schema["items"]) for _ in range(schema.get("minItems", 0))]
        if kind in ("integer", "number"):
            # The parts of a whole, such as the weights of the topics, add up when the only part takes everything.
            return int(schema.get("maximum", schema.get("minimum", schema.get("exclusiveMinimum", 0) + 1)))
        if kind == "boolean":
            return True
        if schema.get("format") in FORMATS:
            return FORMATS[schema["format"]]()
        return "sample".ljust(schema.get("minLength", 0), "x")[: schema.get("maxLength")]

    def _form(self, schema: Schema) -> dict[str, Any]:
        files, data = {}, {}
        for name, item in self._resolve(schema)["properties"].items():
            if "contentMediaType" in item or item.get("format") == "binary":
                files[name] = ("sample.pdf", PDF, "application/pdf")
            else:
                data[name] = str(self.value(item))
        return {"files": files, "data": data}

    def _resolve(self, schema: Schema) -> Schema:
        while "$ref" in schema or len(schema.get("allOf", [])) == 1:
            schema = self._components[schema["$ref"].rsplit("/", 1)[-1]] if "$ref" in schema else schema["allOf"][0]
        return schema
