#auth.py
import os, jwt, requests
from typing import Dict, Any

#constants 
JWKS_URL = os.getenv(
    "KC_JWKS_URL",
    "http://canvas-keycloak.canvas.svc.cluster.local:8083/auth/realms/odari/protocol/openid-connect/certs",
)
MASTER_KEY_ENV = "MASTER_KEY"      
MASTER_KEY_HDR = "x-litellm-api-key"            

#auth function
async def keycloak_jwt_auth(request, api_key=None, **_):
    #Internal  kube probes without auth requirement 
    if request.url.path in {
        "/health", "/live", "/liveness", "/ready", "/readiness"
    }:
        return {"user_id": "healthcheck"}

    #Master-key authentication
    mk_in_header = request.headers.get(MASTER_KEY_HDR)
    if mk_in_header:
        expected = os.getenv(MASTER_KEY_ENV, "")
        if not expected:
            raise Exception("Master-key authentication disabled")
        if mk_in_header != expected:
            raise Exception("Invalid LiteLLM master key")

        #Return standard auth response 
        return {
            "user_id": "master_key_user",
            "username": "master_key_user",
            "roles": ["master_key"],
            "allowed_models": ["*"],
            "auth_type": "master_key",  
            "client_id": "master-key"
        }

    #Standard Bearer-JWT flow
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise Exception("Missing or invalid Authorization header")
    token = auth_header.split(" ", 1)[1]

    #download JWKS & pick correct key
    jwks = requests.get(JWKS_URL, timeout=10).json()
    kid  = jwt.get_unverified_header(token)["kid"]
    pub  = next(
        (jwt.algorithms.RSAAlgorithm.from_jwk(k) for k in jwks["keys"] if k["kid"] == kid),
        None,
    )
    if pub is None:
        raise Exception("Unable to find matching JWK")

    #verifying token
    payload: Dict[str, Any] = jwt.decode(
        token,
        pub,
        algorithms=["RS256"],
        audience=os.environ["KEYCLOAK_CLIENT_ID"],
        options={"verify_exp": True},
    )

    roles   = payload.get("realm_access", {}).get("roles", [])
    allowed = ["gemini-1.5-flash"]
    if "llm_admin" in roles:
        allowed += ["gpt-4o"]

    client_id = payload.get("azp") or payload.get("clientId") or payload.get("client_id", "unknown")
    username = payload.get("preferred_username") or payload.get("email", "unknown")

    #Return standard auth response 
    return {
        "user_id": payload["sub"],
        "username": username,
        "roles": roles,
        "allowed_models": allowed,
        "auth_type": "keycloak_jwt", 
        "client_id": client_id,
        "jwt_sub": payload.get("sub", ""),
        "jwt_iss": payload.get("iss", ""),
        "jwt_aud": payload.get("aud", "")
    }
