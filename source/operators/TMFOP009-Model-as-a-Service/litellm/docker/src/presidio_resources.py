#presidio_resources.py


import kubernetes.client as k8s
from kubernetes.client.rest import ApiException
import kopf
import time
import requests

from constants import (
    PRESIDIO_ANALYZER_NAME,
    PRESIDIO_ANONYMIZER_NAME,
    PRESIDIO_ANALYZER_IMAGE,
    PRESIDIO_ANALYZER_IMAGE_PULL_POLICY,
    PRESIDIO_ANONYMIZER_IMAGE,
    PRESIDIO_ANONYMIZER_IMAGE_PULL_POLICY,
    PRESIDIO_ANALYZER_RESOURCES,
    PRESIDIO_ANONYMIZER_RESOURCES,
)



def to_res(obj):
    if not obj:
        return None
    return k8s.V1ResourceRequirements(
        limits=obj.get("limits"),
        requests=obj.get("requests"),
    )

def ensure_presidio(namespace: str, guardrails_config: dict) -> bool:

    from guardrails import should_deploy_presidio
    
    if not should_deploy_presidio(guardrails_config):
        # PII detection not requested, clean up if exists
        cleanup_presidio(namespace)
        return False
    
    core = k8s.CoreV1Api()
    apps = k8s.AppsV1Api()
    
    #Deploy both Presidio analyzer and anonymizer
    deploy_presidio_analyzer(namespace, apps, core)
    deploy_presidio_anonymizer(namespace, apps, core)
    
    print(f" Presidio services deployed in namespace {namespace}")
    return True

def deploy_presidio_analyzer(namespace: str, apps: k8s.AppsV1Api, core: k8s.CoreV1Api):
    container = k8s.V1Container(
        name="presidio-analyzer",
        image=PRESIDIO_ANALYZER_IMAGE,
        image_pull_policy=PRESIDIO_ANALYZER_IMAGE_PULL_POLICY,
        ports=[k8s.V1ContainerPort(container_port=5001)],
        env=[
            k8s.V1EnvVar(name="PORT", value="5001"),
        ],
        resources=to_res(PRESIDIO_ANALYZER_RESOURCES),
        readiness_probe=k8s.V1Probe(
            http_get=k8s.V1HTTPGetAction(path="/health", port=5001),
            initial_delay_seconds=10,
            period_seconds=5
        )
    )
    
    #Deployment
    deployment = k8s.V1Deployment(
        metadata=k8s.V1ObjectMeta(
            name=PRESIDIO_ANALYZER_NAME,
            labels={"app": PRESIDIO_ANALYZER_NAME, "component": "guardrails"}
        ),
        spec=k8s.V1DeploymentSpec(
            replicas=1,
            selector=k8s.V1LabelSelector(
                match_labels={"app": PRESIDIO_ANALYZER_NAME}
            ),
            template=k8s.V1PodTemplateSpec(
                metadata=k8s.V1ObjectMeta(
                    labels={"app": PRESIDIO_ANALYZER_NAME}
                ),
                spec=k8s.V1PodSpec(containers=[container])
            )
        )
    )
    
    kopf.adopt(deployment)
    
    # Create/update deployment
    try:
        apps.create_namespaced_deployment(namespace, deployment)
        print(f"Created Presidio Analyzer deployment")
    except ApiException as e:
        if e.status == 409:
            apps.patch_namespaced_deployment(
                PRESIDIO_ANALYZER_NAME, namespace, deployment
            )
            print(f"Updated Presidio Analyzer deployment")
        else:
            raise
    
    #Service
    service = k8s.V1Service(
        metadata=k8s.V1ObjectMeta(
            name=PRESIDIO_ANALYZER_NAME,
            labels={"app": PRESIDIO_ANALYZER_NAME, "component": "guardrails"}
        ),
        spec=k8s.V1ServiceSpec(
            selector={"app": PRESIDIO_ANALYZER_NAME},
            ports=[k8s.V1ServicePort(port=5001, target_port=5001)],
            type="ClusterIP"
        )
    )
    
    kopf.adopt(service)
    
    try:
        core.create_namespaced_service(namespace, service)
        print(f"Created Presidio Analyzer service")
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_service(
                PRESIDIO_ANALYZER_NAME, namespace, service
            )
        else:
            raise

def deploy_presidio_anonymizer(namespace: str, apps: k8s.AppsV1Api, core: k8s.CoreV1Api):

    container = k8s.V1Container(
        name="presidio-anonymizer",
        image=PRESIDIO_ANONYMIZER_IMAGE,
        image_pull_policy=PRESIDIO_ANONYMIZER_IMAGE_PULL_POLICY,
        ports=[k8s.V1ContainerPort(container_port=5002)],
        env=[
            k8s.V1EnvVar(name="PORT", value="5002"),
        ],
        resources=to_res(PRESIDIO_ANONYMIZER_RESOURCES),
        liveness_probe=k8s.V1Probe(
            http_get=k8s.V1HTTPGetAction(path="/health", port=5002),
            initial_delay_seconds=30,
            period_seconds=10
        ),
        readiness_probe=k8s.V1Probe(
            http_get=k8s.V1HTTPGetAction(path="/health", port=5002),
            initial_delay_seconds=10,
            period_seconds=5
        )
    )
    
    #Deployment
    deployment = k8s.V1Deployment(
        metadata=k8s.V1ObjectMeta(
            name=PRESIDIO_ANONYMIZER_NAME,
            labels={"app": PRESIDIO_ANONYMIZER_NAME, "component": "guardrails"}
        ),
        spec=k8s.V1DeploymentSpec(
            replicas=1,
            selector=k8s.V1LabelSelector(
                match_labels={"app": PRESIDIO_ANONYMIZER_NAME}
            ),
            template=k8s.V1PodTemplateSpec(
                metadata=k8s.V1ObjectMeta(
                    labels={"app": PRESIDIO_ANONYMIZER_NAME}
                ),
                spec=k8s.V1PodSpec(containers=[container])
            )
        )
    )
    
    kopf.adopt(deployment)
    
    # Create/update deployment
    try:
        apps.create_namespaced_deployment(namespace, deployment)
        print(f"Created Presidio Anonymizer deployment")
    except ApiException as e:
        if e.status == 409:
            apps.patch_namespaced_deployment(
                PRESIDIO_ANONYMIZER_NAME, namespace, deployment
            )
            print(f"Updated Presidio Anonymizer deployment")
        else:
            raise
    
    #Service
    service = k8s.V1Service(
        metadata=k8s.V1ObjectMeta(
            name=PRESIDIO_ANONYMIZER_NAME,
            labels={"app": PRESIDIO_ANONYMIZER_NAME, "component": "guardrails"}
        ),
        spec=k8s.V1ServiceSpec(
            selector={"app": PRESIDIO_ANONYMIZER_NAME},
            ports=[k8s.V1ServicePort(port=5002, target_port=5002)],
            type="ClusterIP"
        )
    )
    
    kopf.adopt(service)
    
    try:
        core.create_namespaced_service(namespace, service)
        print(f"Created Presidio Anonymizer service")
    except ApiException as e:
        if e.status == 409:
            core.patch_namespaced_service(
                PRESIDIO_ANONYMIZER_NAME, namespace, service
            )
        else:
            raise

def cleanup_presidio(namespace: str):
    apps = k8s.AppsV1Api()
    core = k8s.CoreV1Api()
    
    for name in [PRESIDIO_ANALYZER_NAME, PRESIDIO_ANONYMIZER_NAME]:
        # Delete deployment
        try:
            apps.delete_namespaced_deployment(name, namespace)
            print(f"Removed {name} deployment")
        except ApiException as e:
            if e.status != 404:
                print(f"Error deleting {name} deployment: {e}")
        
        # Delete service
        try:
            core.delete_namespaced_service(name, namespace)
            print(f"Removed {name} service")
        except ApiException as e:
            if e.status != 404:
                print(f"Error deleting {name} service: {e}")

def wait_for_presidio(namespace: str, timeout: int = 60) -> bool:
    
    analyzer_url = f"http://{PRESIDIO_ANALYZER_NAME}.{namespace}.svc.cluster.local:5001/health"
    anonymizer_url = f"http://{PRESIDIO_ANONYMIZER_NAME}.{namespace}.svc.cluster.local:5002/health"
    
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            # Check both services status
            analyzer_ready = requests.get(analyzer_url, timeout=2).status_code == 200
            anonymizer_ready = requests.get(anonymizer_url, timeout=2).status_code == 200
            
            if analyzer_ready and anonymizer_ready:
                print("Presidio services are ready and  up")
                return True
        except:
            pass
        
        time.sleep(2)
    
    print("Timeout waiting for Presidio services")
    return False
