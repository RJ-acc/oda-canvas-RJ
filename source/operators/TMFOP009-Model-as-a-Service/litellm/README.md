# LiteLLM ModelGatewayService operator

TMFOP009 implementation for model access, JWT authentication, guardrails and
observability. The operator watches `oda.tmforum.org/v1alpha1` ModelGatewayService
resources and deploys a LiteLLM proxy with its supporting resources.

## Repository layout

| Location | Contents |
|---|---|
| `docker/src/` | Python operator and code mounted into proxy/sidecar ConfigMaps |
| `docker/requirements.txt` | Operator dependencies |
| `docker/Dockerfile` | Operator build, with `docker/` as its build context |
| `examples/modelgatewayservice.yaml` | Minimal model gateway example |
| `sequenceDiagrams/reconcile.puml` | Reconciliation sequence |
| [charts/model-gateway-service](../../../../charts/model-gateway-service/README.md) | Operator Helm chart |
| [charts/oda-crds/templates/oda-modelgatewayservice-crd.yaml](../../../../charts/oda-crds/templates/oda-modelgatewayservice-crd.yaml) | CRD schema |

The runtime Python files were imported from the updated `LatestCanvasAIGateway`
copy after MCP support was removed. The existing `v1alpha1` API and runtime
behavior are preserved. `src/mcp_servers.py`, `mcpServers` configuration, saved
cluster exports, real provider credentials and generated logs are not imported.

The repository's operator catalogue already assigns Model-as-a-Service to
`TMFOP009`; this implementation uses that group rather than allocating another ID.
Charts and CRDs follow the existing Canvas packaging layout.

## Build

Run from the repository root. Use a new tag for the source without MCP support:

```bash
export OPERATOR_IMAGE=your-registry/model-gateway-service:0.1.0
docker build --tag "$OPERATOR_IMAGE" \
  source/operators/TMFOP009-Model-as-a-Service/litellm/docker
docker push "$OPERATOR_IMAGE"
```

The build uses the original Python 3.11 base and starts
`kopf run main.py --all-namespaces --verbose`. It is the operator image, not the
separate LiteLLM proxy image. Publishing does not change chart defaults; set the
new repository and tag in your Helm values.

See the [chart instructions](../../../../charts/model-gateway-service/README.md)
for installation and enabling the optional Canvas umbrella dependency.

## Example

The example uses one OpenAI model and references the `ai-provider-keys` Secret.
It has no namespace field so the namespace is selected at apply time. After
installing the CRD and operator, create the Secret in the same namespace:

```bash
kubectl create secret generic ai-provider-keys --namespace canvas \
  --from-literal=openai_api_key="$OPENAI_API_KEY"
kubectl apply --namespace canvas \
  -f source/operators/TMFOP009-Model-as-a-Service/litellm/examples/modelgatewayservice.yaml
kubectl get modelgatewayservices --namespace canvas
```

Set `OPENAI_API_KEY` in your environment before running the command. Change the
model/provider and Secret references to match your intended configuration. The
minimal example disables JWT authentication; use `spec.jwtAuth` for a configured
identity provider.

## Source map

- `main.py`: Kopf lifecycle handlers and custom resource status.
- `k8s_client.py`: model configuration, proxy/sidecar resources and reconciliation.
- `models.py`, `auth.py`: provider configuration and authentication settings.
- `guardrails.py`, `presidio_resources.py`: guardrail configuration and resources.
- `observability.py`: telemetry integration and shared Secret updates.
- `db_resources.py`: Postgres resources.
- `configmap_packages/`: shim, authentication, callback and metrics code mounted
  into managed workloads.
