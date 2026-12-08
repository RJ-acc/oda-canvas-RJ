#db_resources.py
import base64
import kubernetes.client as k8s
from kubernetes.client.rest import ApiException
import kopf

from constants import (
    POSTGRES_STORAGE_GI,
    POSTGRES_STORAGE_CLASS,
    POSTGRES_USER_DEFAULT,
    POSTGRES_PASS_DEFAULT,
    POSTGRES_DB_DEFAULT,
    POSTGRES_IMAGE,
    POSTGRES_IMAGE_PULL_POLICY,
)

#build/patch a PVC
def ensure_pvc(core: k8s.CoreV1Api, namespace: str, pvc_name: str) -> None:
    pvc_spec = k8s.V1PersistentVolumeClaimSpec(
        access_modes=["ReadWriteOnce"],
        resources=k8s.V1ResourceRequirements(
            requests={"storage": POSTGRES_STORAGE_GI},
        ),
    )
    if POSTGRES_STORAGE_CLASS:               # conditional set when non-blank
        pvc_spec.storage_class_name = POSTGRES_STORAGE_CLASS

    pvc_body = k8s.V1PersistentVolumeClaim(
        metadata=k8s.V1ObjectMeta(name=pvc_name),
        spec=pvc_spec,
    )
    kopf.adopt(pvc_body)

    try:
        core.create_namespaced_persistent_volume_claim(namespace, pvc_body)
        print(f"Created PVC {pvc_name}")
    except ApiException as e:
        if e.status == 409:
            print(f"PVC {pvc_name} already exists, patching")
            core.patch_namespaced_persistent_volume_claim(
                pvc_name, namespace, pvc_body
            )
        else:
            raise

#Main entry point (called from k8s_client.py)
def create_postgres(namespace: str, cr_name: str) -> None:
    # Resource names are derived from the CR name so each CR gets its own Postgres instance.
    postgres_deploy_name  = f"{cr_name}-postgres"
    postgres_service_name = f"{cr_name}-postgres"
    postgres_secret_name  = f"{cr_name}-postgres-secret"
    postgres_pvc_name     = f"{cr_name}-postgres-pvc"

    core = k8s.CoreV1Api()
    apps = k8s.AppsV1Api()

    #PVC
    ensure_pvc(core, namespace, postgres_pvc_name)

    #Secret with credentials
    secret_data = {
        "username": base64.b64encode(POSTGRES_USER_DEFAULT.encode()).decode(),
        "password": base64.b64encode(POSTGRES_PASS_DEFAULT.encode()).decode(),
        "database": base64.b64encode(POSTGRES_DB_DEFAULT.encode()).decode(),
    }

    sec_body = k8s.V1Secret(
        metadata=k8s.V1ObjectMeta(name=postgres_secret_name),
        type="Opaque",
        data=secret_data,
    )
    kopf.adopt(sec_body)

    try:
        core.create_namespaced_secret(namespace, sec_body)
        print(f"Created Secret {postgres_secret_name}")
    except ApiException as e:
        if e.status == 409:
            print(f"Secret {postgres_secret_name} exists, patching")
            core.patch_namespaced_secret(postgres_secret_name, namespace, sec_body)
        else:
            raise

    #Deployment
    container = k8s.V1Container(
        name="postgres",
        image=POSTGRES_IMAGE,
        image_pull_policy=POSTGRES_IMAGE_PULL_POLICY,
        ports=[k8s.V1ContainerPort(container_port=5432)],
        env=[
            k8s.V1EnvVar(
                name="POSTGRES_USER",
                value_from=k8s.V1EnvVarSource(
                    secret_key_ref=k8s.V1SecretKeySelector(
                        name=postgres_secret_name, key="username"
                    )
                ),
            ),
            k8s.V1EnvVar(
                name="POSTGRES_PASSWORD",
                value_from=k8s.V1EnvVarSource(
                    secret_key_ref=k8s.V1SecretKeySelector(
                        name=postgres_secret_name, key="password"
                    )
                ),
            ),
            k8s.V1EnvVar(
                name="POSTGRES_DB",
                value_from=k8s.V1EnvVarSource(
                    secret_key_ref=k8s.V1SecretKeySelector(
                        name=postgres_secret_name, key="database"
                    )
                ),
            ),
            k8s.V1EnvVar(name="PGDATA", value="/var/lib/postgresql/data/pgdata"),
        ],
        volume_mounts=[
            k8s.V1VolumeMount(
                name="postgres-storage", mount_path="/var/lib/postgresql/data"
            )
        ],
        resources=k8s.V1ResourceRequirements(
            requests={"memory": "256Mi", "cpu": "250m"},
            limits={"memory": "512Mi", "cpu": "500m"},
        ),
    )

    pod_spec = k8s.V1PodSpec(
        containers=[container],
        volumes=[
            k8s.V1Volume(
                name="postgres-storage",
                persistent_volume_claim=k8s.V1PersistentVolumeClaimVolumeSource(
                    claim_name=postgres_pvc_name
                ),
            )
        ],
    )

    template = k8s.V1PodTemplateSpec(
        metadata=k8s.V1ObjectMeta(labels={"app": postgres_deploy_name}), spec=pod_spec
    )

    deployment_spec = k8s.V1DeploymentSpec(
        replicas=1,
        selector=k8s.V1LabelSelector(match_labels={"app": postgres_deploy_name}),
        template=template,
    )

    deploy_body = k8s.V1Deployment(
        metadata=k8s.V1ObjectMeta(name=postgres_deploy_name), spec=deployment_spec
    )
    kopf.adopt(deploy_body)

    try:
        apps.create_namespaced_deployment(namespace, deploy_body)
        print(f"Created Deployment {postgres_deploy_name}")
    except ApiException as e:
        if e.status == 409:
            print(f"Deployment {postgres_deploy_name} exists, patching")
            apps.patch_namespaced_deployment(postgres_deploy_name, namespace, deploy_body)
        else:
            raise

    #Service
    svc_body = k8s.V1Service(
        metadata=k8s.V1ObjectMeta(name=postgres_service_name),
        spec=k8s.V1ServiceSpec(
            selector={"app": postgres_deploy_name},
            ports=[k8s.V1ServicePort(port=5432, target_port=5432, protocol="TCP")],
            type="ClusterIP",
        ),
    )
    kopf.adopt(svc_body)

    try:
        core.create_namespaced_service(namespace, svc_body)
        print(f"Created Service {postgres_service_name}")
    except ApiException as e:
        if e.status == 409:
            print(f"Service {postgres_service_name} exists, patching")
            core.patch_namespaced_service(postgres_service_name, namespace, svc_body)
        else:
            raise

    print(f"PostgreSQL '{postgres_deploy_name}' created in namespace '{namespace}'")
