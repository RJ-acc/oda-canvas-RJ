{{/* Names include the chart to avoid collisions with other Canvas operators. */}}
{{- define "model-gateway-service.fullname" -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "model-gateway-service.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | quote }}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{/* Apply the Canvas registry prefix to operator and managed workload images. */}}
{{- define "model-gateway-service.imageRepository" -}}
{{- $registry := .root.Values.global.image.registry | default "" | trimSuffix "/" -}}
{{- if $registry -}}
{{- printf "%s/%s" $registry .repository -}}
{{- else -}}
{{- .repository -}}
{{- end -}}
{{- end -}}

{{- define "model-gateway-service.operatorImage" -}}
{{- $repository := include "model-gateway-service.imageRepository" (dict "root" . "repository" .Values.aiGatewayOperator.image.repository) -}}
{{- printf "%s:%s" $repository .Values.aiGatewayOperator.image.tag -}}
{{- end -}}
