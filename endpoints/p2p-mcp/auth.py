"""Who is calling, and tokens to act as them.

1. `validate()` checks the caller's Entra access token: signed by our tenant, issued FOR this tools API
   (audience), not expired, and carrying the delegated scope access_as_user. A token for any other app, an
   app-only token (no user) or a token from another tenant is refused.
2. `Obo` swaps that user token for two on-behalf-of tokens: one for Azure SQL and one for Microsoft Graph
   (SharePoint). The tools app proves itself with its managed identity through a federated credential, so
   there is NO client secret anywhere in Azure.

The access decision itself is never made here: SQL row-level security and SharePoint permissions decide what the
user can see, because every query and document read carries the user's own token.
"""
import logging
import os
import threading
import time

log = logging.getLogger("p2p-mcp")
SCOPE = "access_as_user"
SQL_SCOPE = "https://database.windows.net/.default"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"


class AuthError(Exception):
    """The caller's token is missing or not acceptable. The message is safe to return (no token content)."""


def _bearer(header):
    if not header or not header.lower().startswith("bearer "):
        raise AuthError("missing bearer token")
    return header.split(" ", 1)[1].strip()


def validate(header, tenant_id, client_id, app_id_uri, key_for=None):
    """Return the verified claims of the caller's token, or raise AuthError.
    `key_for(token)` returns the signing key (injectable for tests); by default the tenant's published keys."""
    import jwt
    token = _bearer(header)
    key = (key_for or _tenant_keys(tenant_id))(token)
    try:
        claims = jwt.decode(
            token, key, algorithms=["RS256"],
            audience=[client_id, app_id_uri],
            options={"require": ["exp", "iat", "aud", "iss", "tid"], "verify_iat": False},
            leeway=60,
        )
    except jwt.PyJWTError as e:
        raise AuthError(f"invalid token ({type(e).__name__})")
    issuers = (f"https://login.microsoftonline.com/{tenant_id}/v2.0", f"https://sts.windows.net/{tenant_id}/")
    if claims.get("iss") not in issuers or claims.get("tid") != tenant_id:
        raise AuthError("token from another tenant")
    if SCOPE not in str(claims.get("scp", "")).split():
        raise AuthError("token has no access_as_user scope (app-only tokens are not accepted)")
    if not claims.get("oid"):
        raise AuthError("token has no user")
    return claims


_jwks = {}


def _tenant_keys(tenant_id):
    from jwt import PyJWKClient
    if tenant_id not in _jwks:
        _jwks[tenant_id] = PyJWKClient(f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
                                       cache_keys=True, lifespan=3600)
    client = _jwks[tenant_id]
    return lambda token: client.get_signing_key_from_jwt(token).key


class Obo:
    """On-behalf-of exchange with a managed identity in place of a client secret.
    Settings: TENANT_ID, TOOLS_APP_CLIENT_ID (the tools app registration), MI_CLIENT_ID (the user-assigned
    managed identity trusted by the app's federated credential)."""

    def __init__(self, env=os.environ):
        self.tenant = env["TENANT_ID"]
        self.client_id = env["TOOLS_APP_CLIENT_ID"]
        self.mi_client_id = env["MI_CLIENT_ID"]
        self._app = None
        self._lock = threading.Lock()
        self._assertion = (None, 0.0)

    def _client_assertion(self):
        # A token for api://AzureADTokenExchange from the managed identity is the "secret" for the app.
        tok, exp = self._assertion
        if tok and exp - time.time() > 300:
            return tok
        from azure.identity import ManagedIdentityCredential
        t = ManagedIdentityCredential(client_id=self.mi_client_id).get_token("api://AzureADTokenExchange/.default")
        self._assertion = (t.token, float(t.expires_on))
        return t.token

    def _msal(self):
        with self._lock:
            if self._app is None:
                import msal
                self._app = msal.ConfidentialClientApplication(
                    self.client_id, authority=f"https://login.microsoftonline.com/{self.tenant}",
                    client_credential={"client_assertion": self._client_assertion})
            return self._app

    def token_for(self, user_token, scope):
        r = self._msal().acquire_token_on_behalf_of(user_token, [scope])
        if "access_token" not in r:
            # error codes only (e.g. invalid_grant / AADSTS65001 consent missing); never the token or user
            msg = f"on-behalf-of failed for {scope.split('/')[2]}: {r.get('error')} {r.get('error_codes', '')}"
            log.warning(msg)
            raise AuthError(msg)
        return r["access_token"]
