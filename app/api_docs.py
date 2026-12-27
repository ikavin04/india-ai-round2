"""OpenAPI descriptions only. Payment verification still reads the original bytes."""
from .schemas import PaymentEvent

def document(app):
    generate = app.openapi
    def schema():
        if app.openapi_schema:
            return app.openapi_schema
        doc = generate()
        paths = doc["paths"]
        event = PaymentEvent.model_json_schema(ref_template="#/components/schemas/{model}")
        doc["components"]["schemas"].update(event.pop("$defs", {}))
        payment = paths["/api/payments/webhook"]["post"]
        payment["requestBody"] = {"required": True, "content": {"application/json": {"schema": event}}}
        payment["description"] = "Sign the exact raw bytes following the Unix timestamp and a period using HMAC-SHA256. X-Signature format: t=<seconds>,v1=<hex>. Five-minute tolerance."
        for param in payment["parameters"]:
            if param["name"].lower()=="x-signature":
                param["required"]=True
                param["schema"].pop("default",None)
        track = paths["/api/orders/{oid}/track"]["get"]
        track["responses"]["200"] = {
            "description": "Order snapshot and updates. Resume with Last-Event-ID. Heartbeat every 15 seconds.",
            "content": {"text/event-stream": {"schema": {"type":"string"},
                "example": 'id: 8\ndata: {"event":"location","status":"PICKED_UP","eta_seconds":90}\n\n'}}
        }
        return doc
    app.openapi=schema
