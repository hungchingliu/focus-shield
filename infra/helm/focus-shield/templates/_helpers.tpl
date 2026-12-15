{{- define "focus-shield.labels" -}}
app.kubernetes.io/part-of: focus-shield
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version | replace "+" "_" }}
{{- end -}}

{{- define "focus-shield.componentLabels" -}}
app.kubernetes.io/name: focus-shield-{{ .component }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/component: {{ .component }}
{{ include "focus-shield.labels" .root }}
{{- end -}}

{{- define "focus-shield.selectorLabels" -}}
app.kubernetes.io/name: focus-shield-{{ .component }}
app.kubernetes.io/instance: {{ .root.Release.Name }}
{{- end -}}
