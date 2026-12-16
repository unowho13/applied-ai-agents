"""Pure helpers for the P2P bot (unit tested; no Azure or SDK imports)."""
import base64
import json
import struct


def jwt_claims(token):
    """Decode a JWT's claims WITHOUT verifying it. Only for showing the user who they are signed in as:
    the token came from Bot Service's token store, and every data decision is made by SQL/SharePoint
    when the token is exchanged, never from these claims."""
    try:
        body = token.split(".")[1]
        body += "=" * (-len(body) % 4)
        return json.loads(base64.urlsafe_b64decode(body))
    except Exception:
        return {}


def upn_of(token):
    c = jwt_claims(token)
    return c.get("upn") or c.get("preferred_username") or c.get("unique_name") or ""


def sql_token_struct(token):
    """The byte layout the SQL driver expects for an Entra access token (SQL_COPT_SS_ACCESS_TOKEN)."""
    raw = token.encode("utf-16-le")
    return struct.pack("<I", len(raw)) + raw


def command_of(text):
    """First word of a message, lower case, with Teams' bot @mention stripped."""
    t = (text or "").replace("\xa0", " ").strip()
    if t.lower().startswith("<at>"):
        t = t.split("</at>", 1)[-1].strip()
    return (t.split() or [""])[0].lower()
