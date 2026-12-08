# TMFOP009 Model-as-a-Service Operators

Automates access to AI Models following responsible AI governance patterns. Ensures that components can use AI services as part of their implementation whilst at the same time allowing the AI use to be observed, managed (including cost management) and enables the automatic enforcement of responsible AI guardrails.

## Implementations

| Implementation | Source | Helm chart | API |
|---|---|---|---|
| LiteLLM | [litellm/](litellm/README.md) | [model-gateway-service](../../../charts/model-gateway-service/README.md) | `oda.tmforum.org/v1alpha1`, `ModelGatewayService` |

The CRD is maintained in [charts/oda-crds](../../../charts/oda-crds/templates/oda-modelgatewayservice-crd.yaml).
The LiteLLM implementation configures model providers, JWT authentication,
guardrails and observability. MCP server configuration is outside its scope.
