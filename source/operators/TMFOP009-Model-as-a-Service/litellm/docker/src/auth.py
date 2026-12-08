#auth.py
import base64
import kubernetes.client as k8s

class SecretKeyNotFound(Exception):
    pass

def decode_secret(namespace: str, ref: dict) -> str:
    api = k8s.CoreV1Api()
    try:
        secret = api.read_namespaced_secret(ref["name"], namespace)
    except Exception as e:
        raise SecretKeyNotFound(f"Secret '{ref['name']}' not found in namespace '{namespace}': {e}")
    encoded = secret.data.get(ref["key"]) if secret.data else None
    if not encoded:
        raise SecretKeyNotFound(
            f"Key '{ref['key']}' not found in secret '{ref['name']}' — "
            f"available keys: {list(secret.data.keys()) if secret.data else []}"
        )
    return base64.b64decode(encoded).decode("utf-8")


def jwt_config(spec: dict) -> dict:
    jwt = spec.get("jwtAuth", {})
    if not jwt.get("enabled", False):
        return {}

    return {
        "custom_auth": "auth.keycloak_jwt_auth",
        "jwt_audience": f"{{{{env.{jwt.get('audienceEnvVar', 'KEYCLOAK_CLIENT_ID')}}}}}",
        "jwt_algorithms": jwt.get("algorithms", ["RS256"]),
        "jwt_public_key_url": jwt.get("publicKeyUrl", ""),
    }

