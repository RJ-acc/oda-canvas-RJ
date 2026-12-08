# main.py 
import kopf
import logging
from k8s_client import deploy_litellm_proxy
import kubernetes.client as k8s
import os


GROUP = "oda.tmforum.org"
VERSION = "v1alpha1"
PLURAL = "modelgatewayservices"

@kopf.on.startup()
def configure(settings: kopf.OperatorSettings, **_):
    settings.posting.level = logging.INFO
    # Suppress kubernetes client DEBUG logs — they dump raw secret/configmap
    # response bodies which would expose secret values in plaintext.
    logging.getLogger("kubernetes.client.rest").setLevel(logging.WARNING)
    logging.getLogger("kubernetes").setLevel(logging.WARNING)

def format_gateway_auth_status(spec):
    #Format gateway authentication status for display
    jwt_auth = spec.get("jwtAuth", {})
    
    if not jwt_auth or not jwt_auth.get("enabled", False):
        return "disabled"
    
    #Extract JWT auth details
    enabled = jwt_auth.get("enabled", False)
    algorithms = jwt_auth.get("algorithms", [])
    audience = jwt_auth.get("audience", "")
    
    if enabled:
        algo_str = ",".join(algorithms) if algorithms else "unknown"
    
    return f"JWT({algo_str})"

@kopf.on.create(GROUP, VERSION, PLURAL)
@kopf.on.update(GROUP, VERSION, PLURAL)
def reconcile(spec, name, namespace, patch, logger, **_):
    logger.info(f"Reconciling {name} in namespace {namespace}")
    
    strategy = spec.get("gateway", {}).get("deploymentStrategy", "shared")
    if strategy != "shared":
        raise kopf.PermanentError("Only 'shared' strategy is currently supported.")

    deploy_litellm_proxy(spec, namespace, name)

    #logger.info(f"dependentAIModels: {spec.get('dependentAIModels', [])}")
    #logger.info(f"guardrails: {spec.get('guardrails', {})}")
    #logger.info(f"observability: {spec.get('observability', {})}")
    #logger.info(f"jwtAuth: {spec.get('jwtAuth', {})}")

    dependent_models = spec.get("dependentAIModels", [])
    if isinstance(dependent_models, list):
        models = []
        for model in dependent_models:
            if isinstance(model, dict):
                model_name = model.get("name") or model.get("modelName") or model.get("model")
                if model_name:
                    models.append(model_name)
            elif isinstance(model, str):
                models.append(model)
        patch.status["modelNames"] = ", ".join(models) if models else "—"
    else:
        patch.status["modelNames"] = "—"
    
    #logger.info(f"Extracted models: {patch.status.get('modelNames', '—')}")

    # Extract guardrail reference
    guardrails_cfg = spec.get("guardrails", {})

    if guardrails_cfg:          
        guardrail_ref = "inline"
    else:
        guardrail_ref = "—"   

    patch.status["guardrailRef"] = guardrail_ref
    #logger.info(f"Extracted guardrail ref: {guardrail_ref}")

    gateway_auth_status = format_gateway_auth_status(spec)
    patch.status["gatewayAuth"] = gateway_auth_status

    patch.status["phase"] = "Ready-Shared"

@kopf.on.delete(GROUP, VERSION, PLURAL)
def cleanup(name, namespace, **_):
    apps = k8s.AppsV1Api()
    core = k8s.CoreV1Api()

    proxy_name            = f"{name}-proxy"
    config_name           = f"{name}-config"
    secret_name           = f"{name}-secrets"
    postgres_deploy_name  = f"{name}-postgres"
    postgres_secret_name  = f"{name}-postgres-secret"
    postgres_pvc_name     = f"{name}-postgres-pvc"

    # Delete gateway deployment and service
    try:
        apps.delete_namespaced_deployment(proxy_name, namespace)
    except k8s.rest.ApiException:
        pass

    for resource_name in (config_name, secret_name, proxy_name):
        for fn in (
            core.delete_namespaced_config_map,
            core.delete_namespaced_secret,
            core.delete_namespaced_service,
        ):
            try:
                fn(resource_name, namespace)
            except k8s.rest.ApiException:
                pass

    # Delete postgres resources
    try:
        apps.delete_namespaced_deployment(postgres_deploy_name, namespace)
    except k8s.rest.ApiException:
        pass

    for fn, resource_name in (
        (core.delete_namespaced_service, postgres_deploy_name),
        (core.delete_namespaced_secret, postgres_secret_name),
        (core.delete_namespaced_persistent_volume_claim, postgres_pvc_name),
    ):
        try:
            fn(resource_name, namespace)
        except k8s.rest.ApiException:
            pass
