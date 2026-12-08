# k8s_client.py

import re
import os
import json
import yaml
import kubernetes.client as k8s
from kubernetes.client.rest import ApiException
import kopf
from datetime import datetime, timezone
import hashlib
from pathlib import Path

from observability import (
    build_observability_settings,
    patch_secret_data,
)

from constants import (
    POSTGRES_USER_DEFAULT,
    POSTGRES_PASS_DEFAULT,
    POSTGRES_DB_DEFAULT,
    AI_GATEWAY_IMAGE,
    AI_GATEWAY_IMAGE_PULL_POLICY,
    METRICS_EXPORTER_IMAGE,
    METRICS_EXPORTER_IMAGE_PULL_POLICY,
    AI_GATEWAY_RESOURCES,
    METRICS_EXPORTER_RESOURCES,
    SHIM_PROXY_IMAGE,
    SHIM_PROXY_IMAGE_PULL_POLICY,
    SHIM_PROXY_PORT,
    SHIM_PROXY_CONFIG_MAP_NAME,
)

from auth import decode_secret, jwt_config, SecretKeyNotFound
from models import PROVIDERS, get_env_key_for_provider, supports_temperature
from guardrails import build_guardrails_block, should_deploy_presidio
from presidio_resources import ensure_presidio
from db_resources import create_postgres


#Helpers to load packaged code 

def read_builtin_auth_py() -> str:
    here = Path(__file__).resolve().parent
    auth_path = here / "configmap_packages" / "auth.py"
    try:
        return auth_path.read_text(encoding="utf-8")
    except Exception:
        return "print('auth.py not found; please mount a valid ConfigMap.'); import time; time.sleep(3600)"


def read_exporter_source() -> str:
    here = Path(__file__).resolve().parent
    prometheus_path = here / "configmap_packages" / "prometheus_exporter.py"
    try:
        return prometheus_path.read_text(encoding="utf-8")
    except Exception:
        return "print('prometheus_exporter.py not found; please mount a valid ConfigMap.'); import time; time.sleep(3600)"


def read_builtin_callback_py() -> str:
    here = Path(__file__).resolve().parent
    cb_path = here / "configmap_packages" / "callbacks.py"
    try:
        return cb_path.read_text(encoding="utf-8")
    except Exception:
        return "print('callbacks.py not found; please mount a valid ConfigMap.'); import time; time.sleep(3600)"


#Shim proxy loader & ConfigMap

def read_shim_proxy_py() -> str:
    #Read the shim proxy source code
    here = Path(__file__).resolve().parent
    shim_path = here / "configmap_packages" / "shim_proxy.py"
    try:
        return shim_path.read_text(encoding="utf-8")
    except Exception:
        #Fallback minimal proxy with a /health endpoint
        return """
import os, json
from aiohttp import web, ClientSession

async def health(_request):
    return web.Response(text='ok', status=200)

async def handle(request):
    async with ClientSession() as session:
        url = f"http://localhost:4000{request.path_qs}"
        body = await request.read()

        #For POST to /chat/completions, add default model if missing
        if request.method == "POST" and "/chat/completions" in request.path:
            try:
                data = json.loads(body or b"{}")
                if "model" not in data or not data.get("model"):
                    data["model"] = os.getenv("DEFAULT_MODEL", "gpt-3.5-turbo")
                body = json.dumps(data).encode()
            except Exception:
                pass

        async with session.request(
            method=request.method,
            url=url,
            headers=dict(request.headers),
            data=body
        ) as resp:
            return web.Response(
                body=await resp.read(),
                status=resp.status,
                headers=dict(resp.headers)
            )

app = web.Application()
app.router.add_get('/health', health)
app.router.add_route('*', '/{path:.*}', handle)
web.run_app(app, port=int(os.getenv("SHIM_PORT", "8080")), host=os.getenv("SHIM_HOST", "0.0.0.0"))
"""


def ensure_metrics_exporter_cm(core: k8s.CoreV1Api, namespace: str) -> None:
    cm = k8s.V1ConfigMap(
        metadata=k8s.V1ObjectMeta(name="ai-gateway-metrics-exporter"),
        data={"prometheus_exporter.py": read_exporter_source()},
    )
    kopf.adopt(cm)
    try:
        core.create_namespaced_config_map(namespace, cm)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_config_map("ai-gateway-metrics-exporter", namespace, cm)
        else:
            raise


def ensure_shim_configmap(core: k8s.CoreV1Api, namespace: str) -> None:
    #Create or update the shim proxy ConfigMap
    cm = k8s.V1ConfigMap(
        metadata=k8s.V1ObjectMeta(name="ai-gateway-shim-proxy"),
        data={"shim_proxy.py": read_shim_proxy_py()},
    )
    kopf.adopt(cm)
    try:
        core.create_namespaced_config_map(namespace, cm)
        print("Created shim proxy ConfigMap")
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_config_map("ai-gateway-shim-proxy", namespace, cm)
            print("Updated shim proxy ConfigMap")
        else:
            raise


#Misc helpers

def env_key_for(model_name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]", "_", model_name.upper())
    return f"{safe}_KEY"


def checksum(data: str) -> str:
    #Return a short SHA-256 of the ConfigMap content
    return hashlib.sha256(data.encode()).hexdigest()[:10]


def rollout_restart(apps: k8s.AppsV1Api, namespace: str, cm_yaml: str, proxy_name: str) -> None:
    new_hash = checksum(cm_yaml)
    dep = apps.read_namespaced_deployment(name=proxy_name, namespace=namespace)
    anns = dep.spec.template.metadata.annotations or {}
    if anns.get("ai-gateway/config-hash") == new_hash:
        return  # nothing changed so skip patch

    patch_body = {
        "spec": {
            "template": {
                "metadata": {
                    "annotations": {
                        "ai-gateway/config-hash": new_hash,
                        "ai-gateway/restarted-at": datetime.now(timezone.utc).isoformat(),
                    }
                }
            }
        }
    }
    apps.patch_namespaced_deployment(proxy_name, namespace, patch_body)


#In no shim required old setup

def deploy_litellm_proxy_original(spec: dict, namespace: str, cr_name: str) -> None:
    proxy_name = f"{cr_name}-proxy"
    config_name = f"{cr_name}-config"
    secret_name = f"{cr_name}-secrets"
    postgres_service_name = f"{cr_name}-postgres"
    #Ensure Postgres is up
    create_postgres(namespace, cr_name)

    #Guardrails + Presidio
    guardrails_spec = spec.get("guardrails", {}) or {}
    guardrails_list, model_params = build_guardrails_block(guardrails_spec)
    needs_presidio = any(
        g.get("litellm_params", {}).get("guardrail") == "presidio"
        for g in (guardrails_list or [])
    )
    presidio_deployed = False
    if should_deploy_presidio(guardrails_spec) or needs_presidio:
        presidio_deployed = ensure_presidio(namespace, guardrails_spec)

    #Observability/Prometheus
    obs = spec.get("observability", {}) or {}
    integrations = obs.get("integrations", []) or []
    want_prom = any((integ.get("name", "").strip().lower() == "prometheus") for integ in integrations)

    core = k8s.CoreV1Api()
    apps = k8s.AppsV1Api()
    if want_prom:
        ensure_metrics_exporter_cm(core, namespace)

    #Build/patch Secret with per-model API keys
    all_models = sorted(spec["dependentAIModels"], key=lambda m: m["priority"])
    models = []
    secret_data: dict[str, str] = {}
    provider_keys_added = set()
    for m in all_models:
        m_auth = m.get("auth")
        if m_auth and m_auth["method"] in ("apiKey", "token"):
            try:
                token = decode_secret(namespace, m_auth["secretRefs"][0])
            except SecretKeyNotFound as e:
                print(f"[WARN] Skipping model '{m['name']}': {e}")
                continue
            provider = m["provider"].lower()
            env_key = get_env_key_for_provider(provider, m["name"])
            if env_key not in provider_keys_added:
                secret_data[env_key] = token
                provider_keys_added.add(env_key)
        models.append(m)

    sec_body = k8s.V1Secret(
        metadata=k8s.V1ObjectMeta(name=secret_name),
        type="Opaque",
        string_data=secret_data,
    )
    kopf.adopt(sec_body)
    try:
        core.create_namespaced_secret(namespace, sec_body)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_secret(secret_name, namespace, sec_body)
        else:
            raise

    #Build ConfigMap (config.yaml & auth.py & callbacks.py)
    model_list = []
    for m in models:
        provider = m["provider"].lower()
        builder = PROVIDERS.get(provider)
        if builder is None:
            print(f"[WARN] Skipping model '{m['name']}': provider '{provider}' not supported")
            continue
        env_key = get_env_key_for_provider(provider, m["name"])
        if env_key not in secret_data:
            print(f"[WARN] Skipping model '{m['name']}': no secret key found for env var '{env_key}'")
            continue
        model_list.append(builder(m, env_key))

    if not model_list:
        raise kopf.TemporaryError(
            "No valid models could be configured — all models were skipped due to missing secret keys. "
            "Check that ai-provider-keys secret contains the required keys.",
            delay=120
        )

    jwt_block = jwt_config(spec)
    callbacks = ["callbacks.proxy_handler_instance"]

    litellm_settings, obsv_secrets = build_observability_settings(spec, namespace)
    secret_data.update(obsv_secrets)
    patch_secret_data(namespace, obsv_secrets, secret_name)

    general_settings = {**jwt_block}
    general_settings["pass_through_metadata"] = True
    general_settings["log_request_metadata"] = True

    if "langfuse" in (litellm_settings.get("success_callback") or []):
        callbacks.append("langfuse")

    for block in model_list:
        if "max_tokens" in model_params:
            block["litellm_params"].setdefault("max_tokens", model_params["max_tokens"])
        if "temperature" in model_params and supports_temperature(block["model_name"]):
            block["litellm_params"].setdefault("temperature", model_params["temperature"])

    litellm_cfg = {
        "model_list": model_list,
        "callbacks": callbacks,
        "general_settings": general_settings,
        "litellm_settings": litellm_settings,
        "router_settings": {"enable_pre_call_checks": True},
    }
    if guardrails_list:
        litellm_cfg["guardrails"] = guardrails_list

    cfg_yaml = yaml.safe_dump(json.loads(json.dumps(litellm_cfg)), default_flow_style=False, sort_keys=False)

    cm_data = {"config.yaml": cfg_yaml}
    if jwt_block.get("custom_auth") == "auth.keycloak_jwt_auth":
        cm_data["auth.py"] = read_builtin_auth_py()
    cm_data["callbacks.py"] = read_builtin_callback_py()

    cm_body = k8s.V1ConfigMap(metadata=k8s.V1ObjectMeta(name=config_name), data=cm_data)
    kopf.adopt(cm_body)
    try:
        core.create_namespaced_config_map(namespace, cm_body)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_config_map(config_name, namespace, cm_body)
        else:
            raise

    #rolling restart if config changed
    try:
        rollout_restart(apps, namespace, cfg_yaml, proxy_name)
    except ApiException as e:
        if e.status != 404:
            raise

    #Env for LiteLLM
    env = [
        k8s.V1EnvVar(name="PYTHONPATH", value="/etc/litellm"),
        k8s.V1EnvVar(name="METRICS_PORT", value="9102"),
        k8s.V1EnvVar(name="ENVIRONMENT", value=spec.get("environment", "production")),
        k8s.V1EnvVar(name="POD_NAMESPACE", value=namespace),
    ]
    if jwt_block:
        env.append(
            k8s.V1EnvVar(
                name="KEYCLOAK_CLIENT_ID",
                value=spec.get("jwtAuth", {}).get("audience", "account"),
            )
        )
    for k in secret_data.keys():
        env.append(
            k8s.V1EnvVar(
                name=k,
                value_from=k8s.V1EnvVarSource(
                    secret_key_ref=k8s.V1SecretKeySelector(name=secret_name, key=k)
                ),
            )
        )

    db_url = (
        f"postgresql://{POSTGRES_USER_DEFAULT}:{POSTGRES_PASS_DEFAULT}"
        f"@{postgres_service_name}.{namespace}.svc.cluster.local:5432/{POSTGRES_DB_DEFAULT}"
    )
    env.append(k8s.V1EnvVar(name="DATABASE_URL", value=db_url))

    if needs_presidio or presidio_deployed:
        env.append(k8s.V1EnvVar(name="PRESIDIO_ANALYZER_API_BASE",
                                value=f"http://presidio-analyzer.{namespace}.svc.cluster.local:5001"))
        env.append(k8s.V1EnvVar(name="PRESIDIO_ANONYMIZER_API_BASE",
                                value=f"http://presidio-anonymizer.{namespace}.svc.cluster.local:5002"))
        print("Configured AI-gateway to use Presidio services via *_API_BASE")

    res_cfg = AI_GATEWAY_RESOURCES
    containers = [
        k8s.V1Container(
            name="litellm",
            image=AI_GATEWAY_IMAGE,
            image_pull_policy=AI_GATEWAY_IMAGE_PULL_POLICY,
            command=["/bin/sh", "-c"],
            args=["exec litellm --config=/etc/litellm/config.yaml --port=4000"],
            ports=[
                k8s.V1ContainerPort(container_port=4000),
                k8s.V1ContainerPort(container_port=9102),
            ],
            volume_mounts=[k8s.V1VolumeMount(name="cfg", mount_path="/etc/litellm")],
            env=env,
            resources=(
                k8s.V1ResourceRequirements(
                    limits=res_cfg.get("limits"),
                    requests=res_cfg.get("requests"),
                )
                if res_cfg else None
            ),
        )
    ]

    volumes = [
        k8s.V1Volume(
            name="cfg",
            config_map=k8s.V1ConfigMapVolumeSource(name=config_name),
        )
    ]

    if want_prom:
        m_res = METRICS_EXPORTER_RESOURCES
        containers.append(
            k8s.V1Container(
                name="metrics-sidecar",
                image=METRICS_EXPORTER_IMAGE,
                image_pull_policy=METRICS_EXPORTER_IMAGE_PULL_POLICY,
                command=["/bin/sh", "-c"],
                args=["pip install --no-cache-dir prometheus_client psycopg2-binary "
                      "&& python /opt/configmap_packages/prometheus_exporter.py"],
                env=[
                    k8s.V1EnvVar(name="DATABASE_URL", value=db_url),
                    k8s.V1EnvVar(name="SIDECAR_METRICS_PORT", value="9103"),
                ],
                ports=[k8s.V1ContainerPort(name="metrics", container_port=9103)],
                volume_mounts=[k8s.V1VolumeMount(name="metrics-exporter-code",
                                                 mount_path="/opt/configmap_packages")],
                resources=k8s.V1ResourceRequirements(
                    limits=m_res.get("limits"),
                    requests=m_res.get("requests"),
                ),
            )
        )
        volumes.append(
            k8s.V1Volume(
                name="metrics-exporter-code",
                config_map=k8s.V1ConfigMapVolumeSource(name="ai-gateway-metrics-exporter"),
            )
        )

    pod_tpl = k8s.V1PodTemplateSpec(
        metadata=k8s.V1ObjectMeta(labels={"app": proxy_name}),
        spec=k8s.V1PodSpec(containers=containers, volumes=volumes),
    )

    dep_body = k8s.V1Deployment(
        metadata=k8s.V1ObjectMeta(name=proxy_name),
        spec=k8s.V1DeploymentSpec(
            replicas=1,
            selector=k8s.V1LabelSelector(match_labels={"app": proxy_name}),
            template=pod_tpl,
        ),
    )
    kopf.adopt(dep_body)
    try:
        apps.create_namespaced_deployment(namespace, dep_body)
    except ApiException as e:
        if e.status == 409:
            apps.patch_namespaced_deployment(proxy_name, namespace, dep_body)
        else:
            raise

    ports = [k8s.V1ServicePort(name="http", port=80, target_port=4000)]
    if want_prom:
        ports.append(k8s.V1ServicePort(name="metrics", port=9103, target_port=9103))

    svc_body = k8s.V1Service(
        metadata=k8s.V1ObjectMeta(name=proxy_name),
        spec=k8s.V1ServiceSpec(
            selector={"app": proxy_name},
            type="LoadBalancer",
            ports=ports,
        ),
    )
    kopf.adopt(svc_body)
    try:
        core.create_namespaced_service(namespace, svc_body)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_service(proxy_name, namespace, svc_body)
        else:
            raise


#deployed with shim sidecar

def deploy_litellm_proxy_with_shim(spec: dict, namespace: str, cr_name: str) -> None:
    #Enhanced deployment function with shim sidecar routing traffic to LiteLLM
    proxy_name = f"{cr_name}-proxy"
    config_name = f"{cr_name}-config"
    secret_name = f"{cr_name}-secrets"
    postgres_service_name = f"{cr_name}-postgres"
    # Ensure Postgres is up
    create_postgres(namespace, cr_name)

    #Guardrails + Presidio
    guardrails_spec = spec.get("guardrails", {}) or {}
    guardrails_list, model_params = build_guardrails_block(guardrails_spec)
    needs_presidio = any(
        g.get("litellm_params", {}).get("guardrail") == "presidio"
        for g in (guardrails_list or [])
    )
    presidio_deployed = False
    if should_deploy_presidio(guardrails_spec) or needs_presidio:
        presidio_deployed = ensure_presidio(namespace, guardrails_spec)

    #Observability/Prometheus
    obs = spec.get("observability", {}) or {}
    integrations = obs.get("integrations", []) or []
    want_prom = any((integ.get("name", "").strip().lower() == "prometheus") for integ in integrations)

    core = k8s.CoreV1Api()
    apps = k8s.AppsV1Api()

    #Ensure shim code CM
    ensure_shim_configmap(core, namespace)

    if want_prom:
        ensure_metrics_exporter_cm(core, namespace)

    #Build/patch Secret with per-model API keys
    all_models = sorted(spec["dependentAIModels"], key=lambda m: m["priority"])
    models = []
    secret_data: dict[str, str] = {}
    provider_keys_added = set()
    for m in all_models:
        m_auth = m.get("auth")
        if m_auth and m_auth["method"] in ("apiKey", "token"):
            try:
                token = decode_secret(namespace, m_auth["secretRefs"][0])
            except SecretKeyNotFound as e:
                print(f"[WARN] Skipping model '{m['name']}': {e}")
                continue
            provider = m["provider"].lower()
            env_key = get_env_key_for_provider(provider, m["name"])
            if env_key not in provider_keys_added:
                secret_data[env_key] = token
                provider_keys_added.add(env_key)
        models.append(m)

    sec_body = k8s.V1Secret(
        metadata=k8s.V1ObjectMeta(name=secret_name),
        type="Opaque",
        string_data=secret_data,
    )
    kopf.adopt(sec_body)
    try:
        core.create_namespaced_secret(namespace, sec_body)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_secret(secret_name, namespace, sec_body)
        else:
            raise

    #Build ConfigMap (config.yaml & auth.py & callbacks.py)
    model_list = []
    for m in models:
        provider = m["provider"].lower()
        builder = PROVIDERS.get(provider)
        if builder is None:
            print(f"[WARN] Skipping model '{m['name']}': provider '{provider}' not supported")
            continue
        env_key = get_env_key_for_provider(provider, m["name"])
        if env_key not in secret_data:
            print(f"[WARN] Skipping model '{m['name']}': no secret key found for env var '{env_key}'")
            continue
        model_list.append(builder(m, env_key))

    if not model_list:
        raise kopf.TemporaryError(
            "No valid models could be configured — all models were skipped due to missing secret keys. "
            "Check that ai-provider-keys secret contains the required keys.",
            delay=120
        )

    jwt_block = jwt_config(spec)
    callbacks = ["callbacks.proxy_handler_instance"]

    litellm_settings, obsv_secrets = build_observability_settings(spec, namespace)
    secret_data.update(obsv_secrets)
    patch_secret_data(namespace, obsv_secrets, secret_name)

    general_settings = {**jwt_block}
    general_settings["pass_through_metadata"] = True
    general_settings["log_request_metadata"] = True

    if "langfuse" in (litellm_settings.get("success_callback") or []):
        callbacks.append("langfuse")

    for block in model_list:
        if "max_tokens" in model_params:
            block["litellm_params"].setdefault("max_tokens", model_params["max_tokens"])
        if "temperature" in model_params and supports_temperature(block["model_name"]):
            block["litellm_params"].setdefault("temperature", model_params["temperature"])

    litellm_cfg = {
        "model_list": model_list,
        "callbacks": callbacks,
        "general_settings": general_settings,
        "litellm_settings": litellm_settings,
        "router_settings": {"enable_pre_call_checks": True},
    }
    if guardrails_list:
        litellm_cfg["guardrails"] = guardrails_list

    cfg_yaml = yaml.safe_dump(json.loads(json.dumps(litellm_cfg)), default_flow_style=False, sort_keys=False)

    cm_data = {"config.yaml": cfg_yaml}
    if jwt_block.get("custom_auth") == "auth.keycloak_jwt_auth":
        cm_data["auth.py"] = read_builtin_auth_py()
    cm_data["callbacks.py"] = read_builtin_callback_py()

    cm_body = k8s.V1ConfigMap(metadata=k8s.V1ObjectMeta(name=config_name), data=cm_data)
    kopf.adopt(cm_body)
    try:
        core.create_namespaced_config_map(namespace, cm_body)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_config_map(config_name, namespace, cm_body)
        else:
            raise

    #rolling restart if config changed
    try:
        rollout_restart(apps, namespace, cfg_yaml, proxy_name)
    except ApiException as e:
        if e.status != 404:
            raise

    #Containers & Volumes

    #Common env for LiteLLM
    env = [
        k8s.V1EnvVar(name="PYTHONPATH", value="/etc/litellm"),
        k8s.V1EnvVar(name="METRICS_PORT", value="9102"),
        k8s.V1EnvVar(name="ENVIRONMENT", value=spec.get("environment", "production")),
        k8s.V1EnvVar(name="POD_NAMESPACE", value=namespace),
    ]
    if jwt_block:
        env.append(
            k8s.V1EnvVar(
                name="KEYCLOAK_CLIENT_ID",
                value=spec.get("jwtAuth", {}).get("audience", "account"),
            )
        )
    for k in secret_data.keys():
        env.append(
            k8s.V1EnvVar(
                name=k,
                value_from=k8s.V1EnvVarSource(
                    secret_key_ref=k8s.V1SecretKeySelector(name=secret_name, key=k)
                ),
            )
        )

    db_url = (
        f"postgresql://{POSTGRES_USER_DEFAULT}:{POSTGRES_PASS_DEFAULT}"
        f"@{postgres_service_name}.{namespace}.svc.cluster.local:5432/{POSTGRES_DB_DEFAULT}"
    )
    env.append(k8s.V1EnvVar(name="DATABASE_URL", value=db_url))

    if needs_presidio or presidio_deployed:
        env.append(k8s.V1EnvVar(name="PRESIDIO_ANALYZER_API_BASE",
                                value=f"http://presidio-analyzer.{namespace}.svc.cluster.local:5001"))
        env.append(k8s.V1EnvVar(name="PRESIDIO_ANONYMIZER_API_BASE",
                                value=f"http://presidio-anonymizer.{namespace}.svc.cluster.local:5002"))
        print("Configured AI-gateway to use Presidio services via *_API_BASE")

    #Default model for shim
    default_model = models[0]["name"] if models else ""

    res_cfg = AI_GATEWAY_RESOURCES
    containers = [
        #Shim Proxy Sidecar
        k8s.V1Container(
            name="shim-proxy",
            image=SHIM_PROXY_IMAGE,
            image_pull_policy=SHIM_PROXY_IMAGE_PULL_POLICY,
            command=["/bin/sh", "-c"],
            args=[
                "pip install --no-cache-dir aiohttp pyjwt pyyaml && "
                "python /opt/shim/shim_proxy.py"
            ],
            ports=[k8s.V1ContainerPort(name="http", container_port=SHIM_PROXY_PORT)],
            env=[
                k8s.V1EnvVar(name="SHIM_PORT", value=str(SHIM_PROXY_PORT)),
                k8s.V1EnvVar(name="SHIM_HOST", value="0.0.0.0"),
                k8s.V1EnvVar(name="DEFAULT_MODEL", value=default_model or ""),
                k8s.V1EnvVar(name="PYTHONUNBUFFERED", value="1"),
            ],
            volume_mounts=[
                k8s.V1VolumeMount(name="shim-code", mount_path="/opt/shim"),
                k8s.V1VolumeMount(name="cfg", mount_path="/etc/litellm", read_only=True),
            ],
            resources=k8s.V1ResourceRequirements(
                requests={"memory": "128Mi", "cpu": "100m"},
                limits={"memory": "256Mi", "cpu": "250m"},
            ),
            readiness_probe=k8s.V1Probe(
                http_get=k8s.V1HTTPGetAction(path="/health", port=SHIM_PROXY_PORT),
                initial_delay_seconds=10,
                period_seconds=5
            ),
            liveness_probe=k8s.V1Probe(
                http_get=k8s.V1HTTPGetAction(path="/health", port=SHIM_PROXY_PORT),
                initial_delay_seconds=30,
                period_seconds=10
            ),
        ),
        #LiteLLM
        k8s.V1Container(
            name="litellm",
            image=AI_GATEWAY_IMAGE,
            image_pull_policy=AI_GATEWAY_IMAGE_PULL_POLICY,
            command=["/bin/sh", "-c"],
            args=["exec litellm --config=/etc/litellm/config.yaml --port=4000"],
            ports=[
                k8s.V1ContainerPort(container_port=4000),  # internal
                k8s.V1ContainerPort(container_port=9102),  # metrics
            ],
            volume_mounts=[k8s.V1VolumeMount(name="cfg", mount_path="/etc/litellm")],
            env=env,
            resources=(
                k8s.V1ResourceRequirements(
                    limits=res_cfg.get("limits"),
                    requests=res_cfg.get("requests"),
                )
                if res_cfg else None
            ),
        ),
    ]

    volumes = [
        k8s.V1Volume(name="cfg", config_map=k8s.V1ConfigMapVolumeSource(name=config_name)),
        k8s.V1Volume(name="shim-code", config_map=k8s.V1ConfigMapVolumeSource(name=SHIM_PROXY_CONFIG_MAP_NAME)),
    ]

    if want_prom:
        m_res = METRICS_EXPORTER_RESOURCES
        containers.append(
            k8s.V1Container(
                name="metrics-sidecar",
                image=METRICS_EXPORTER_IMAGE,
                image_pull_policy=METRICS_EXPORTER_IMAGE_PULL_POLICY,
                command=["/bin/sh", "-c"],
                args=["pip install --no-cache-dir prometheus_client psycopg2-binary "
                      "&& python /opt/configmap_packages/prometheus_exporter.py"],
                env=[
                    k8s.V1EnvVar(name="DATABASE_URL", value=db_url),
                    k8s.V1EnvVar(name="SIDECAR_METRICS_PORT", value="9103"),
                ],
                ports=[k8s.V1ContainerPort(name="metrics", container_port=9103)],
                volume_mounts=[k8s.V1VolumeMount(name="metrics-exporter-code",
                                                 mount_path="/opt/configmap_packages")],
                resources=k8s.V1ResourceRequirements(
                    limits=m_res.get("limits"),
                    requests=m_res.get("requests"),
                ),
            )
        )
        volumes.append(
            k8s.V1Volume(
                name="metrics-exporter-code",
                config_map=k8s.V1ConfigMapVolumeSource(name="ai-gateway-metrics-exporter"),
            )
        )

    pod_tpl = k8s.V1PodTemplateSpec(
        metadata=k8s.V1ObjectMeta(
            labels={"app": proxy_name},
            annotations={
                "ai-gateway/shim-enabled": "true",
                "ai-gateway/default-model": default_model or "none",
            }
        ),
        spec=k8s.V1PodSpec(containers=containers, volumes=volumes),
    )

    dep_body = k8s.V1Deployment(
        metadata=k8s.V1ObjectMeta(name=proxy_name),
        spec=k8s.V1DeploymentSpec(
            replicas=1,
            selector=k8s.V1LabelSelector(match_labels={"app": proxy_name}),
            template=pod_tpl,
        ),
    )
    kopf.adopt(dep_body)
    try:
        apps.create_namespaced_deployment(namespace, dep_body)
    except ApiException as e:
        if e.status == 409:
            apps.patch_namespaced_deployment(proxy_name, namespace, dep_body)
        else:
            raise

    #Service points to shim proxy rather than LiteLLM directly
    ports = [k8s.V1ServicePort(name="http", port=80, target_port=SHIM_PROXY_PORT)]
    if want_prom:
        ports.append(k8s.V1ServicePort(name="metrics", port=9103, target_port=9103))

    svc_body = k8s.V1Service(
        metadata=k8s.V1ObjectMeta(
            name=proxy_name,
            annotations={"ai-gateway/proxy-mode": "shim-sidecar"}
        ),
        spec=k8s.V1ServiceSpec(
            selector={"app": proxy_name},
            type="LoadBalancer",
            ports=ports,
        ),
    )
    kopf.adopt(svc_body)
    try:
        core.create_namespaced_service(namespace, svc_body)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_service(proxy_name, namespace, svc_body)
        else:
            raise

    print(f"ModelGatewayService '{cr_name}' proxy deployed with shim sidecar in namespace '{namespace}'")
    print("Traffic flow: Client -> Service:80 -> Shim:8080 -> LiteLLM:4000")
    print(f"Default model: {default_model}")


#Main entry

def deploy_litellm_proxy(spec: dict, namespace: str, cr_name: str) -> None:
    # The shim sidecar is always enabled with metadata injection.
    # NOTE: The open-source version of LiteLLM does not support native per-request
    # metadata injection (e.g. client_id from JWT) or automatic default-model fallback.
    # The shim proxy sidecar (shim_proxy.py) provides these capabilities by intercepting
    # requests before they reach LiteLLM, making it a hard requirement for correct
    # operation in this deployment. The 'shim' field has therefore been removed from the
    # CRD — there is nothing for users to configure here.
    deploy_litellm_proxy_with_shim(spec, namespace, cr_name)
