#observability.py

from __future__ import annotations

import kubernetes.client as k8s
from kubernetes.client.rest import ApiException
import kopf
import logging
from typing import Dict, Any, Tuple, List

from auth import decode_secret

SecretRef = Dict[str, str]
Integration = Dict[str, Any]

# Helpers

def load_secret_values(namespace: str, refs: List[SecretRef]) -> Dict[str, str]:
    data: Dict[str, str] = {}
    for ref in refs:
        try:
            val = decode_secret(namespace, ref)
        except Exception as exc:  # noqa: BLE001
            kopf.warning(exc, "Unable to read Secret %s/%s", ref.get("name"), ref.get("key"))
            continue
        if val:
            data[ref["key"]] = val
    return data


#Builder templates  

#LANGFUSE 
LANGFUSE_ENV = {
    "public": "LANGFUSE_PUBLIC_KEY",
    "secret": "LANGFUSE_SECRET_KEY",
    "host":   "LANGFUSE_HOST",
}
LANGFUSE_CFG = {
    "public": "langfuse_public_key",
    "secret": "langfuse_secret_key",
    "host":   "langfuse_host",
}

def langfuse_block(integ: Integration, ns: str) -> Tuple[Dict[str, Any], Dict[str, str]]:
    cfg: Dict[str, Any] = {}
    sec: Dict[str, str] = {}

    host_val = integ.get("host")
    if host_val:
        cfg[LANGFUSE_CFG["host"]] = host_val
    else:
        cfg[LANGFUSE_CFG["host"]] = f"{{{{env.{LANGFUSE_ENV['host']}}}}}"

    refs = integ.get("auth", {}).get("secretRefs", [])
    creds = load_secret_values(ns, refs)

    for field, env_key in LANGFUSE_ENV.items():
        if field != "host":
            cfg[LANGFUSE_CFG[field]] = f"{{{{env.{env_key}}}}}"
        if env_key in creds:
            sec[env_key] = creds[env_key]

    if LANGFUSE_ENV["host"] in creds:
        sec[LANGFUSE_ENV["host"]] = creds[LANGFUSE_ENV["host"]]

    cfg["langfuse_log_input_output"] = True
    cfg["langfuse_log_metadata"] = True
    

    return cfg, sec

#LANGSMITH 
LANGSMITH_ENV = {
    "api_key":  "LANGCHAIN_API_KEY",
    "project":  "LANGCHAIN_PROJECT",
    "endpoint": "LANGCHAIN_ENDPOINT",
}
LANGSMITH_CFG = {
    "api_key":  "langsmith_api_key",
    "project":  "langsmith_project",
    "endpoint": "langsmith_endpoint",
}

def langsmith_block(integ: Integration, ns: str) -> Tuple[Dict[str, Any], Dict[str, str]]:
    cfg: Dict[str, Any] = {}
    sec: Dict[str, str] = {}

    ep_val = integ.get("host") or integ.get("endpoint")
    if ep_val:
        cfg[LANGSMITH_CFG["endpoint"]] = ep_val
    else:
        cfg[LANGSMITH_CFG["endpoint"]] = f"{{{{env.{LANGSMITH_ENV['endpoint']}}}}}"

    refs = integ.get("auth", {}).get("secretRefs", [])
    creds = load_secret_values(ns, refs)

    for field, env_key in LANGSMITH_ENV.items():
        if field != "endpoint":
            cfg[LANGSMITH_CFG[field]] = f"{{{{env.{env_key}}}}}"
        if env_key in creds:
            sec[env_key] = creds[env_key]

    if LANGSMITH_ENV["endpoint"] in creds:
        sec[LANGSMITH_ENV["endpoint"]] = creds[LANGSMITH_ENV["endpoint"]]

    return cfg, sec

#Registry 
BACKENDS: Dict[str, callable] = {
    "langfuse": langfuse_block,
    "langsmith": langsmith_block,
}


def build_observability_settings(spec: dict, namespace: str) -> Tuple[Dict[str, Any], Dict[str, str]]:
    obsv = spec.get("observability", {})
    if not obsv.get("enabled", False):
        return {}, {}

    #prometheus handled separately as side car so no inbuilt integration used for prometheus from litellm
    raw_integrations: List[Integration] = obsv.get("integrations", [])
    integrations = [i for i in raw_integrations if i.get("name", "").strip().lower() != "prometheus"]
    if not integrations:
        return {}, {}

    success_cb: List[str] = []
    litellm_settings: Dict[str, Any] = {
        "set_verbose": obsv.get("setVerbose", True),
    }
    secret_data: Dict[str, str] = {}

    for integ in integrations:
        name = integ.get("name", "").lower()
        if not name:
            continue
        success_cb.append(name)

        builder = BACKENDS.get(name)
        if builder is None:
            logging.warning(f"Observability back-end '{name}' not supported")
            continue
        cfg, sec = builder(integ, namespace)
        litellm_settings.update(cfg)
        secret_data.update(sec)

    if success_cb:
        litellm_settings["success_callback"] = success_cb
        litellm_settings["failure_callback"] = success_cb

    return litellm_settings, secret_data


def patch_secret_data(namespace: str, secret_data: Dict[str, str], secret_name: str):
    if not secret_data:
        return
    core = k8s.CoreV1Api()
    body = k8s.V1Secret(
        metadata=k8s.V1ObjectMeta(name=secret_name),
        type="Opaque",
        string_data=secret_data,
    )
    kopf.adopt(body)
    try:
        core.create_namespaced_secret(namespace, body)
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_secret(secret_name, namespace, body)
        else:
            raise
