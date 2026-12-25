"""Cost breaker: when the traffic alarm fires, set the chat function's concurrency to 0.

AWS then refuses every call before our code runs, and refused calls are not billed. The daily cap in the chat code
protects against model cost; this protects against the cost of the requests themselves. It stays off until someone
turns it back on (infra/aws/README.md), and an infrastructure apply does not undo it.
"""
import json
import logging
import os

log = logging.getLogger()
log.setLevel(logging.INFO)


def should_trip(event):
    for r in event.get("Records", []):
        try:
            if json.loads(r["Sns"]["Message"]).get("NewStateValue") == "ALARM":
                return True
        except (KeyError, ValueError, AttributeError):
            continue
    return False


def lambda_handler(event, _context, client=None):
    if not should_trip(event):
        return {"tripped": False}
    if client is None:
        import boto3
        client = boto3.client("lambda")
    client.put_function_concurrency(FunctionName=os.environ["CHAT_FUNCTION"], ReservedConcurrentExecutions=0)
    log.warning("breaker tripped: chat function stopped")
    return {"tripped": True}
