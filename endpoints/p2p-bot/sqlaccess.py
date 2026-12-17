"""SQL access AS THE SIGNED-IN USER. The connection carries the user's own Entra token, so SQL itself
applies the row-level security policy (USER_NAME()). Nothing here filters rows or trusts a role."""
import os

from helpers import sql_token_struct

SQL_SCOPE = "https://database.windows.net/.default"
SQL_COPT_SS_ACCESS_TOKEN = 1256


def connect_as_user(token):
    import mssql_python  # imported late so unit tests and the whoami path don't need the native driver
    conn_str = (f"Server=tcp:{os.environ['SQL_SERVER']},1433;Database={os.environ['SQL_DATABASE']};"
                "Encrypt=yes;TrustServerCertificate=no;")
    return mssql_python.connect(conn_str, attrs_before={SQL_COPT_SS_ACCESS_TOKEN: sql_token_struct(token)}, timeout=30)


def who_am_i(token):
    """Skeleton check for slice 2: which database user does SQL think we are, and how many POs may we see."""
    conn = connect_as_user(token)
    try:
        cur = conn.cursor()
        cur.execute("SELECT USER_NAME()")
        user = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM p2p.PurchaseOrder")
        pos = cur.fetchone()[0]
        return user, pos
    finally:
        conn.close()


class UserDb:
    """Lazy per-question connection as the user: opened only when the model first asks for data, closed after.
    The first connect after the serverless database auto-pauses can fail while it wakes, so it retries twice."""

    def __init__(self, token, connect=None):
        self.token, self.conn = token, None
        self._connect = connect or connect_as_user

    def cursor(self):
        if self.conn is None:
            import time
            for wait in (10, 20, None):  # a paused serverless database can take ~30-60 s to resume
                try:
                    self.conn = self._connect(self.token)
                    break
                except Exception:
                    if wait is None:
                        raise
                    time.sleep(wait)
        return self.conn.cursor()

    def close(self):
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None
