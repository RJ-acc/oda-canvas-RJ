# Model Gateway Service

Helm chart for the TMFOP009 LiteLLM operator. It watches
`modelgatewayservices.oda.tmforum.org/v1alpha1` and reconciles the gateway proxy,
Postgres, authentication, guardrails and observability resources.

The operator source is in
[source/operators/TMFOP009-Model-as-a-Service/litellm](../../source/operators/TMFOP009-Model-as-a-Service/litellm/README.md).
The CRD is maintained centrally in
[oda-crds](../oda-crds/templates/oda-modelgatewayservice-crd.yaml).
This chart does not install a second copy of the CRD or create provider Secrets.

## Image version

The default operator image remains the previously published
`ravijangra92/canvas-ai-gateway:ModelGatewayService-1.6`. That image predates the
removal of MCP configuration. Build the relocated source with a distinct tag
and override `aiGatewayOperator.image.repository` and `.tag` to deploy this
source revision. See the [build instructions](../../source/operators/TMFOP009-Model-as-a-Service/litellm/README.md#build).

`aiGateway.image` configures the separate LiteLLM proxy image. Its existing
`1.0withmcp` tag is retained; it is not the operator image.

## Install separately

Run these commands from the repository root after building and publishing your
operator image. Set `OPERATOR_IMAGE` to its complete `repository:tag` reference.

Create a private values file outside the repository, for example
`/tmp/model-gateway-private-values.yaml`, containing your database settings:

```yaml
constants:
  postgres:
    password: REPLACE_WITH_YOUR_DATABASE_PASSWORD
    storageClass: standard-rwo # Choose a storage class available in your cluster.
```

If your Canvas installation already manages the CRD, update it through that
Canvas release. For a standalone installation, apply the central CRD first:

```bash
kubectl apply -f charts/oda-crds/templates/oda-modelgatewayservice-crd.yaml
helm upgrade --install modelgateway charts/model-gateway-service \
  --namespace canvas --create-namespace \
  --values /tmp/model-gateway-private-values.yaml \
  --set-string aiGatewayOperator.image.repository="${OPERATOR_IMAGE%:*}" \
  --set-string aiGatewayOperator.image.tag="${OPERATOR_IMAGE##*:}"
```

Create the provider Secret and apply a ModelGatewayService using the
[example instructions](../../source/operators/TMFOP009-Model-as-a-Service/litellm/README.md#example).

## Install through the Canvas umbrella

`charts/canvas-oda` includes this chart with `model-gateway-service.enabled: false`.
Set it to `true` in your Canvas values file to enable the operator. All of this
chart's settings are nested under `model-gateway-service` when using the umbrella:

```yaml
model-gateway-service:
  enabled: true
  aiGatewayOperator:
    image:
      repository: your-registry/model-gateway-service
      tag: "0.1.0"
  constants:
    postgres:
      password: REPLACE_WITH_YOUR_DATABASE_PASSWORD
```

Keep `oda-crds.enabled: true` unless CRDs are managed separately. Updating the
umbrella installs the central ModelGatewayService CRD alongside the other ODA CRDs.

## Configuration

| Values | Purpose |
|---|---|
| `aiGatewayOperator.image` | Operator image repository, tag and pull policy |
| `aiGatewayOperator.replicaCount` | Operator replica count; defaults to one |
| `aiGateway.image` | LiteLLM proxy image deployed by the operator |
| `constants.postgres` | Database storage, user, password and database name |
| `shimProxy`, `metricsExporter`, `presidio` | Managed sidecar and guardrail images/resources |
| `global.image.registry` | Optional image registry prefix |
| `global.imagePullSecrets` | Pull Secrets for the operator Pod |

Resources created by the operator use the custom resource's namespace. Chart
resources use the Helm release namespace. Resource names include the chart name
to avoid RBAC collisions with the API gateway charts. Deployment discovery labels
identify this operator as `TMFOP009` in Canvas Portal.

The `v1alpha1` schema and source omit `mcpServers` and `pre_mcp_call`.

## Validate

```bash
helm lint charts/model-gateway-service
helm lint charts/oda-crds --values charts/canvas-oda/values.yaml
helm template modelgateway charts/model-gateway-service --namespace canvas
```
