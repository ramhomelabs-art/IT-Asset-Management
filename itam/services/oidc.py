"""Microsoft Entra ID / OAuth 2.0 + OIDC Authentication & Role Mapping Service."""
import base64
import datetime
import hashlib
import json
import secrets
import urllib.parse
import urllib.request
import uuid

import jwt

from config import get_config


class OIDCConfigError(RuntimeError):
    pass


class EntraOIDCService:
    """Handles PKCE auth request generation, JWT JWKS verification, MFA checks, and Entra-to-User mapping."""

    def __init__(self, cfg=None):
        self.cfg = cfg or get_config()

    def is_configured(self):
        return bool(self.cfg.ENTRA_TENANT_ID and self.cfg.ENTRA_CLIENT_ID and self.cfg.ENTRA_CLIENT_SECRET)

    @property
    def authority_base(self):
        return f"https://login.microsoftonline.com/{self.cfg.ENTRA_TENANT_ID}/v2.0"

    @property
    def auth_endpoint(self):
        return f"https://login.microsoftonline.com/{self.cfg.ENTRA_TENANT_ID}/oauth2/v2.0/authorize"

    @property
    def token_endpoint(self):
        return f"https://login.microsoftonline.com/{self.cfg.ENTRA_TENANT_ID}/oauth2/v2.0/token"

    @property
    def jwks_uri(self):
        return f"https://login.microsoftonline.com/{self.cfg.ENTRA_TENANT_ID}/discovery/v2.0/keys"

    def build_authorize_request(self, redirect_uri, max_age=None):
        if not self.is_configured():
            raise OIDCConfigError("Microsoft Entra ID OIDC credentials are not configured")
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        code_verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

        params = {
            "client_id": self.cfg.ENTRA_CLIENT_ID,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "response_mode": "query",
            "scope": "openid profile email",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        if max_age is not None:
            params["max_age"] = str(int(max_age))
        url = f"{self.auth_endpoint}?{urllib.parse.urlencode(params)}"
        return {
            "authorize_url": url,
            "state": state,
            "nonce": nonce,
            "code_verifier": code_verifier,
        }

    def exchange_and_verify_code(self, code, redirect_uri, code_verifier, expected_nonce):
        if not self.is_configured():
            raise OIDCConfigError("Microsoft Entra ID OIDC credentials are not configured")
        body = urllib.parse.urlencode(
            {
                "client_id": self.cfg.ENTRA_CLIENT_ID,
                "client_secret": self.cfg.ENTRA_CLIENT_SECRET,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            self.token_endpoint,
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            tok_data = json.loads(resp.read().decode("utf-8"))
        id_token = tok_data.get("id_token")
        if not id_token:
            raise OIDCConfigError("Entra token response missing id_token")

        jwk_client = jwt.PyJWKClient(self.jwks_uri)
        signing_key = jwk_client.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=self.cfg.ENTRA_CLIENT_ID,
            issuer=self.authority_base,
        )
        if claims.get("nonce") != expected_nonce:
            raise OIDCConfigError("OIDC nonce validation failed")
        return claims

    @staticmethod
    def sync_user_from_claims(db, claims):
        """Map verified Entra ID claims to local users + role mappings (never trusting frontend inputs)."""
        oid = (claims.get("oid") or claims.get("sub") or "").strip()
        email = (claims.get("email") or claims.get("preferred_username") or "").strip().lower()
        name = (claims.get("name") or email or oid).strip()
        emp_id = (claims.get("employeeId") or claims.get("employee_id") or "").strip()
        dept = (claims.get("department") or "Corporate").strip()
        groups = claims.get("groups") or []
        amr = [str(x).lower() for x in (claims.get("amr") or [])]
        mfa_ok = "mfa" in amr or "ngcmfa" in amr
        now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        row = None
        if oid:
            row = db.execute("SELECT * FROM users WHERE entra_oid = ? AND deleted_at IS NULL", (oid,)).fetchone()
        if not row and email:
            row = db.execute("SELECT * FROM users WHERE lower(trim(email)) = ? AND deleted_at IS NULL", (email,)).fetchone()

        if not row:
            uname = (email.split("@")[0] if "@" in email else oid[:20]).lower()
            if db.execute("SELECT 1 FROM users WHERE lower(username) = ?", (uname,)).fetchone():
                uname = f"{uname}_{uuid.uuid4().hex[:4]}"
            user_uuid = str(uuid.uuid4())
            cur = db.execute(
                """
                INSERT INTO users (
                    user_uuid, username, login_id, email, full_name, employee_id,
                    department, password_hash, role, entra_oid, auth_provider,
                    is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, '!', 'Employee', ?, 'entra', 1, ?, ?)
                """,
                (user_uuid, uname, email, email, name, emp_id or f"SSO-{uuid.uuid4().hex[:6].upper()}", dept, oid, now_utc, now_utc),
            )
            user_id = cur.lastrowid
        else:
            user_id = row["id"]
            db.execute(
                """
                UPDATE users SET
                    entra_oid = COALESCE(NULLIF(?, ''), entra_oid),
                    email = COALESCE(NULLIF(?, ''), email),
                    full_name = ?,
                    employee_id = COALESCE(NULLIF(?, ''), employee_id),
                    department = COALESCE(NULLIF(?, ''), department),
                    auth_provider = 'entra',
                    updated_at = ?
                WHERE id = ?
                """,
                (oid, email, name, emp_id, dept, now_utc, user_id),
            )

        # Map Entra group IDs to enterprise roles; default new SSO users strictly to EMPLOYEE
        if groups:
            placeholders = ",".join("?" for _ in groups)
            mapped_roles = db.execute(
                f"SELECT DISTINCT role_id FROM entra_group_mappings WHERE entra_group_id IN ({placeholders})",
                list(groups),
            ).fetchall()
            if mapped_roles:
                db.execute("DELETE FROM user_roles WHERE user_id = ?", (user_id,))
                for mr in mapped_roles:
                    db.execute(
                        "INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, 'entra_sync', ?)",
                        (user_id, mr["role_id"], now_utc),
                    )
        has_role = db.execute("SELECT 1 FROM user_roles WHERE user_id = ?", (user_id,)).fetchone()
        if not has_role:
            emp_role = db.execute("SELECT id FROM roles WHERE role_key = 'EMPLOYEE'").fetchone()
            if emp_role:
                db.execute(
                    "INSERT OR IGNORE INTO user_roles (user_id, role_id, granted_by, granted_at) VALUES (?, ?, 'entra_default', ?)",
                    (user_id, emp_role["id"], now_utc),
                )

        user_row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(user_row), mfa_ok
