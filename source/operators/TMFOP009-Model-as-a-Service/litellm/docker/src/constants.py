# constants.py
import os, json

#Postgres
# Note: postgres resource names (deploy, service, secret, pvc) are derived from
# the CR's metadata.name at runtime — no static names needed here.
POSTGRES_STORAGE_GI    = os.getenv("POSTGRES_STORAGE_GI")
POSTGRES_STORAGE_CLASS = os.getenv("POSTGRES_STORAGE_CLASS")

POSTGRES_USER_DEFAULT  = os.getenv("POSTGRES_USER_DEFAULT")
POSTGRES_PASS_DEFAULT  = os.getenv("POSTGRES_PASS_DEFAULT")
POSTGRES_DB_DEFAULT    = os.getenv("POSTGRES_DB_DEFAULT")

# Presidio service names
PRESIDIO_ANALYZER_NAME   = os.getenv("PRESIDIO_ANALYZER_NAME")
PRESIDIO_ANONYMIZER_NAME = os.getenv("PRESIDIO_ANONYMIZER_NAME")

#Shim proxy configuration
# Note: shim is always enabled — open-source LiteLLM lacks native default-model
# injection and JWT metadata enrichment. No enable/disable flag is needed.
SHIM_PROXY_PORT = int(os.getenv("SHIM_PROXY_PORT", "8080"))
SHIM_PROXY_CONFIG_MAP_NAME = os.getenv("SHIM_PROXY_CONFIG_MAP_NAME", "ai-gateway-shim-proxy")

#All images 
#AI Gateway (proxy)
AI_GATEWAY_IMAGE_REPO         = os.getenv("AI_GATEWAY_IMAGE_REPO")
AI_GATEWAY_IMAGE_TAG          = os.getenv("AI_GATEWAY_IMAGE_TAG")
AI_GATEWAY_IMAGE = f"{AI_GATEWAY_IMAGE_REPO}:{AI_GATEWAY_IMAGE_TAG}"
AI_GATEWAY_IMAGE_PULL_POLICY  = os.getenv("AI_GATEWAY_IMAGE_PULL_POLICY")

#Shim proxy image
SHIM_PROXY_IMAGE_REPO        = os.getenv("SHIM_PROXY_IMAGE_REPO", "python")
SHIM_PROXY_IMAGE_TAG         = os.getenv("SHIM_PROXY_IMAGE_TAG", "3.11-slim")
SHIM_PROXY_IMAGE             = f"{SHIM_PROXY_IMAGE_REPO}:{SHIM_PROXY_IMAGE_TAG}"
SHIM_PROXY_IMAGE_PULL_POLICY = os.getenv("SHIM_PROXY_IMAGE_PULL_POLICY", "IfNotPresent")

#Metrics exporter sidecar
METRICS_EXPORTER_IMAGE_REPO        = os.getenv("METRICS_EXPORTER_IMAGE_REPO")
METRICS_EXPORTER_IMAGE_TAG         = os.getenv("METRICS_EXPORTER_IMAGE_TAG")
METRICS_EXPORTER_IMAGE             = f"{METRICS_EXPORTER_IMAGE_REPO}:{METRICS_EXPORTER_IMAGE_TAG}"
METRICS_EXPORTER_IMAGE_PULL_POLICY = os.getenv("METRICS_EXPORTER_IMAGE_PULL_POLICY")

#Postgres
POSTGRES_IMAGE_REPO        = os.getenv("POSTGRES_IMAGE_REPO")
POSTGRES_IMAGE_TAG         = os.getenv("POSTGRES_IMAGE_TAG")
POSTGRES_IMAGE             = f"{POSTGRES_IMAGE_REPO}:{POSTGRES_IMAGE_TAG}"
POSTGRES_IMAGE_PULL_POLICY = os.getenv("POSTGRES_IMAGE_PULL_POLICY")

#Presidio analyzer
PRESIDIO_ANALYZER_IMAGE_REPO        = os.getenv("PRESIDIO_ANALYZER_IMAGE_REPO")
PRESIDIO_ANALYZER_IMAGE_TAG         = os.getenv("PRESIDIO_ANALYZER_IMAGE_TAG")
PRESIDIO_ANALYZER_IMAGE             = f"{PRESIDIO_ANALYZER_IMAGE_REPO}:{PRESIDIO_ANALYZER_IMAGE_TAG}"
PRESIDIO_ANALYZER_IMAGE_PULL_POLICY = os.getenv("PRESIDIO_ANALYZER_IMAGE_PULL_POLICY")

#Presidio anonymizer
PRESIDIO_ANONYMIZER_IMAGE_REPO        = os.getenv("PRESIDIO_ANONYMIZER_IMAGE_REPO")
PRESIDIO_ANONYMIZER_IMAGE_TAG         = os.getenv("PRESIDIO_ANONYMIZER_IMAGE_TAG")
PRESIDIO_ANONYMIZER_IMAGE             = f"{PRESIDIO_ANONYMIZER_IMAGE_REPO}:{PRESIDIO_ANONYMIZER_IMAGE_TAG}"
PRESIDIO_ANONYMIZER_IMAGE_PULL_POLICY = os.getenv("PRESIDIO_ANONYMIZER_IMAGE_PULL_POLICY")

#for adding resources
def json_env(name: str, default=None):
    v = os.getenv(name)
    if not v or v.strip().lower() in ("", "null", "none"):
        return default
    try:
        return json.loads(v)
    except Exception:
        return default

# 
AI_GATEWAY_RESOURCES         = json_env("AI_GATEWAY_RESOURCES", None)
SHIM_PROXY_RESOURCES         = json_env("SHIM_PROXY_RESOURCES", None)
METRICS_EXPORTER_RESOURCES   = json_env("METRICS_EXPORTER_RESOURCES", None)
PRESIDIO_ANALYZER_RESOURCES   = json_env("PRESIDIO_ANALYZER_RESOURCES", None)
PRESIDIO_ANONYMIZER_RESOURCES = json_env("PRESIDIO_ANONYMIZER_RESOURCES", None)
