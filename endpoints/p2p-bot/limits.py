"""Cost guardrails, checked before every question and recorded after it.

- Kill switch: app setting P2P_ENABLED=false stops all answers at once (no redeploy needed).
- Dead-man switch: the deploy writes LAST_CHECKIN (today). After DEADMAN_DAYS (default 90) without a deploy,
  the agent stops answering, so a forgotten agent can't run up a bill for years.
- Daily cap: model cost per UTC day across all users (DAILY_CAP_USD, default 0.50), plus a per-person question
  cap (USER_DAILY_QUESTIONS, default 40). Counters live in blob storage with ETag checks, so parallel
  questions can't both slip under the cap. Person keys are hashed; no names are stored.
"""
import hashlib
import json
import os
from datetime import date, datetime, timedelta, timezone

CONTAINER = "p2p-usage"


def _today():
    return datetime.now(timezone.utc).date()


def switch_state(env=os.environ, today=None):
    """Returns None if the agent may answer, else a short reason code."""
    today = today or _today()
    if str(env.get("P2P_ENABLED", "true")).lower() not in ("true", "1", "yes"):
        return "disabled"
    try:
        last = date.fromisoformat(env.get("LAST_CHECKIN", ""))
    except ValueError:
        return "no_checkin"  # fail closed: a deploy always sets it
    if today > last + timedelta(days=int(env.get("DEADMAN_DAYS", "90"))):
        return "deadman"
    return None


class BlobCounters:
    """One small JSON blob per UTC day: {"cost": 0.0123, "users": {"<hash>": 3}}."""

    def __init__(self, account_url, credential, container=CONTAINER):
        from azure.storage.blob import BlobServiceClient
        self.c = BlobServiceClient(account_url, credential=credential).get_container_client(container)
        self._ready = False

    def _blob(self, day):
        if not self._ready:
            from azure.core.exceptions import ResourceExistsError
            try:
                self.c.create_container()
            except ResourceExistsError:
                pass
            self._ready = True
        return self.c.get_blob_client(f"{day.isoformat()}.json")

    def read(self, day):
        from azure.core.exceptions import ResourceNotFoundError
        try:
            d = self._blob(day).download_blob()
            return json.loads(d.readall()), d.properties.etag
        except ResourceNotFoundError:
            return {"cost": 0.0, "users": {}}, None

    def update(self, day, fn):
        from azure.core import MatchConditions
        from azure.core.exceptions import ResourceExistsError, ResourceModifiedError
        for _ in range(8):
            data, etag = self.read(day)
            fn(data)
            body = json.dumps(data)
            try:
                if etag is None:
                    self._blob(day).upload_blob(body, overwrite=False)
                else:
                    self._blob(day).upload_blob(body, overwrite=True, etag=etag, match_condition=MatchConditions.IfNotModified)
                return data
            except (ResourceExistsError, ResourceModifiedError):
                continue
        raise RuntimeError("usage counter busy")


def user_key(upn):
    return hashlib.sha256(("p2p:" + (upn or "").lower()).encode()).hexdigest()[:16]


class Limits:
    def __init__(self, store, env=os.environ):
        self.store = store
        self.cap = float(env.get("DAILY_CAP_USD", "0.50"))
        self.per_user = int(env.get("USER_DAILY_QUESTIONS", "40"))
        # Worst-case cost of one question is reserved up front, so the last question of the day can't overshoot much.
        self.reserve = float(env.get("QUESTION_RESERVE_USD", "0.02"))

    def check(self, upn, today=None):
        """None if allowed, else 'daily_cap' or 'user_cap'. Counts the question for the person."""
        day = today or _today()
        k = user_key(upn)
        verdict = {}

        def fn(d):
            verdict.clear()  # fn re-runs if another question updated the counter first
            if d["cost"] + self.reserve > self.cap:
                verdict["v"] = "daily_cap"
            elif d["users"].get(k, 0) >= self.per_user:
                verdict["v"] = "user_cap"
            else:
                d["users"][k] = d["users"].get(k, 0) + 1
        self.store.update(day, fn)
        return verdict.get("v")

    def record(self, cost_usd, today=None):
        day = today or _today()

        def fn(d):
            d["cost"] = round(d["cost"] + float(cost_usd), 6)
        return self.store.update(day, fn)["cost"]


MESSAGES = {
    "disabled": "The P2P assistant is switched off right now. Please try again later.",
    "deadman": "The P2P assistant is paused because it hasn't been maintained recently. Ask the admin to redeploy it.",
    "no_checkin": "The P2P assistant isn't fully set up yet. Ask the admin to redeploy it.",
    "daily_cap": "The P2P assistant has reached today's usage limit. It resets at midnight UTC.",
    "user_cap": "You've reached today's question limit for the P2P assistant. It resets at midnight UTC.",
}
