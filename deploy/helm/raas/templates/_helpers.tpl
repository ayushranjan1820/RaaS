{{/* Release-scoped base name. */}}
{{- define "raas.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else if contains .Chart.Name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name .Chart.Name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}

{{- define "raas.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
app.kubernetes.io/name: {{ .Chart.Name }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: raas
{{- end -}}

{{/* Selector labels for one component. Call with (dict "root" $ "component" "api"). */}}
{{- define "raas.selectorLabels" -}}
app.kubernetes.io/name: {{ .root.Chart.Name }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{- end -}}

{{/*
Image reference for a key in .Values.images. Digests win over tags; with global.requireDigests
(prod) a missing digest fails the render. Call with (dict "root" $ "key" "backend").
*/}}
{{- define "raas.image" -}}
{{- $img := required (printf "images.%s is not defined" .key) (index .root.Values.images .key) -}}
{{- $registry := required "global.image.registry is required (e.g. raasacr.azurecr.io)" .root.Values.global.image.registry -}}
{{- if $img.digest -}}
{{- printf "%s/%s@%s" $registry $img.repository $img.digest -}}
{{- else if .root.Values.global.requireDigests -}}
{{- fail (printf "images.%s.digest is required when global.requireDigests is true" .key) -}}
{{- else -}}
{{- printf "%s/%s:%s" $registry $img.repository (required "global.image.tag is required when an image has no digest" .root.Values.global.image.tag) -}}
{{- end -}}
{{- end -}}

{{/* Procrastinate queue depth for the KEDA postgresql trigger. Call with the queue list. */}}
{{- define "raas.queueDepthQuery" -}}
SELECT COUNT(*) FROM procrastinate_jobs WHERE status IN ('todo', 'doing')
{{- if . }} AND queue_name IN ({{ range $i, $q := . }}{{ if $i }}, {{ end }}'{{ $q }}'{{ end }}){{ end -}}
{{- end -}}

{{/*
Key Vault SecretProviderClass that also syncs the objects into a Kubernetes Secret of the same
name (the sync happens when a pod mounts the CSI volume).
Call with (dict "root" $ "name" "..." "clientId" "..." "objects" (list (dict "objectName" "..." "env" "...")) "hook" false)
and optionally "vaultName" (defaults to azure.keyVaultName).
*/}}
{{- define "raas.secretProviderClass" -}}
apiVersion: secrets-store.csi.x-k8s.io/v1
kind: SecretProviderClass
metadata:
  name: {{ .name }}
  labels:
    {{- include "raas.labels" .root | nindent 4 }}
  {{- if .hook }}
  annotations:
    helm.sh/hook: pre-install,pre-upgrade
    helm.sh/hook-weight: "-10"
    helm.sh/hook-delete-policy: before-hook-creation
  {{- end }}
spec:
  provider: azure
  parameters:
    usePodIdentity: "false"
    clientID: {{ required "the workload identity client id is required (azure.*IdentityClientId)" .clientId | quote }}
    keyvaultName: {{ required "azure.keyVaultName is required" (.vaultName | default .root.Values.azure.keyVaultName) | quote }}
    tenantId: {{ required "azure.tenantId is required" .root.Values.azure.tenantId | quote }}
    objects: |
      array:
{{- range .objects }}
        - |
          objectName: {{ .objectName }}
          objectType: secret
{{- end }}
  secretObjects:
    - secretName: {{ .name }}
      type: Opaque
      data:
{{- range .objects }}
        - objectName: {{ .objectName }}
          key: {{ .env }}
{{- end }}
{{- end -}}

{{/* DNS egress shared by every NetworkPolicy. */}}
{{- define "raas.dnsEgress" -}}
- to:
    - namespaceSelector:
        matchLabels:
          kubernetes.io/metadata.name: kube-system
      podSelector:
        matchLabels:
          k8s-app: kube-dns
  ports:
    - { port: 53, protocol: UDP }
    - { port: 53, protocol: TCP }
{{- end -}}
