{{- define "agentos.validate" -}}
{{- $v := .Values -}}
{{- if $v.sandbox.enabled }}
{{- $s := $v.sandbox }}
{{- if not (and $s.endpoint $s.inventory $s.existingSecret $s.namespace $s.cacheIP (regexMatch "@sha256:[0-9a-f]{64}$" $s.image) (regexMatch "^[a-f0-9]{64}$" $s.certificate)) }}
{{- fail "Sandbox requires two endpoints, a control Secret, a namespace, a pinned image and the cache address and certificate" }}
{{- end }}
{{- end }}
{{- if or (eq $v.db.schema "public") (eq (int $v.api.replicas) 0) }}{{ fail "Invalid schema or API replicas" }}{{ end }}
{{- if and (ne $v.image.pullPolicy "Never") (not (regexMatch "@sha256:[0-9a-f]{64}$" $v.image.ref)) }}{{ fail "Registry image must use an immutable digest" }}{{ end }}
{{- if and .Release.IsInstall $v.bootstrap.enabled (not $v.bootstrap.existingSecret) }}{{ fail "Bootstrap Secret required" }}{{ end }}
{{- if $v.ingress.enabled }}
{{- if not (and $v.ingress.host $v.ingress.tlsSecret $v.ingress.trustedProxyCIDRs) }}{{ fail "Set host, TLS and trusted proxies" }}{{ end }}
{{- range $v.ingress.trustedProxyCIDRs }}
{{- $octet := "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])" }}
{{- $v4 := printf "^(%s[.]){3}%s(/([1-9]|[12][0-9]|3[0-2]))?$" $octet $octet }}
{{- if not (or (regexMatch $v4 .) (regexMatch "^[0-9a-fA-F]*:[0-9a-fA-F:]+:[0-9a-fA-F]*(/([1-9]|[1-9][0-9]|1[01][0-9]|12[0-8]))?$" .)) }}{{ fail "Invalid trusted proxy address" }}{{ end }}
{{- end }}
{{- end }}
{{- if $v.managed.enabled }}
{{- $m := $v.managed }}
{{- if not (and $m.tlsSecret $m.caSecret $m.tokensSecret $m.workers) }}{{ fail "Managed pool requires TLS, tokens and Workers" }}{{ end }}
{{- $ids := dict }}{{ $refs := dict }}
{{- range $m.workers }}
{{- if or (hasKey $ids .id) (hasKey $refs .secret) }}{{ fail "Duplicate worker identity or Secret" }}{{ end }}
{{- $_ := set $ids .id true }}{{ $_ := set $refs .secret true }}
{{- end }}
{{- end }}
{{- end }}

{{- define "agentos.env" }}
{{- $v := .root.Values }}
{{- $m := $v.managed }}
{{- $api := eq .role "api" }}
{{- $worker := eq .role "worker" }}
- {name: AGENTOS_DEPLOYMENT_MODE, value: kubernetes}
- {name: AGENTOS_DB_SCHEMA, value: {{ $v.db.schema | quote }}}
- {name: AGENTOS_DATABASE_NAME, value: {{ $v.db.database | quote }}}
- {name: AGENTOS_MODEL, value: {{ $v.model.name | quote }}}
{{- $secrets := dict "AGENTOS_DB" $v.runtimeSecret "AGENTOS_CREDENTIAL_KEY" $v.runtimeSecret }}
{{- if .bootstrap }}
{{- $_ := set $secrets "AGENTOS_USER" $v.bootstrap.existingSecret }}
{{- $_ := set $secrets "AGENTOS_PASSWORD" $v.bootstrap.existingSecret }}
{{- end }}
{{- if $api }}
- {name: AGENTOS_HOST, value: "0.0.0.0"}
- {name: AGENTOS_HTTPS, value: {{ ternary "1" "0" (or $v.ingress.enabled $m.enabled) | quote }}}
- {name: FORWARDED_ALLOW_IPS, value: {{ ternary (join "," $v.ingress.trustedProxyCIDRs) "127.0.0.1,::1" $v.ingress.enabled | quote }}}
{{- if $v.metricsSecret }}{{ $_ := set $secrets "AGENTOS_METRICS_TOKEN" $v.metricsSecret }}{{ end }}
{{- if $m.enabled }}
- {name: AGENTOS_TLS_CERT_FILE, value: /tls/tls.crt}
- {name: AGENTOS_TLS_KEY_FILE, value: /tls/tls.key}
- {name: AGENTOS_PLUGIN_ADMIN, value: {{ $m.admin | quote }}}
{{- $_ := set $secrets "AGENTOS_WORKER_TOKENS" $m.tokensSecret }}
{{- end }}
{{- end }}
{{- if $worker }}
- {name: AGENTOS_WEB_DNS_MODE, value: {{ default "system" $v.worker.webDnsMode | quote }}}
{{- if $v.model.url }}
- {name: AGENTOS_MODEL_URL, value: {{ $v.model.url | quote }}}
{{- end }}
{{- if $v.model.existingSecret }}{{ $_ := set $secrets "AGENTOS_MODEL_KEY" $v.model.existingSecret }}{{ end }}
{{- if $v.watchdogMode }}
- {name: AGENTOS_WATCHDOG_MODE, value: {{ $v.watchdogMode | quote }}}
{{- end }}
{{- if $m.enabled }}
{{- $name := default (printf "%s-api" .root.Release.Name) $m.apiServiceName }}
- {name: AGENTOS_API_URL, value: {{ printf "https://%s.%s.svc:5184" $name .root.Release.Namespace | quote }}}
- {name: AGENTOS_API_SERVICE, value: {{ $name | quote }}}
- {name: AGENTOS_NAMESPACE, valueFrom: {fieldRef: {fieldPath: metadata.namespace}}}
- {name: AGENTOS_API_CA_FILE, value: /tls/ca.crt}
- {name: AGENTOS_PLUGIN_DIR, value: /plugins}
- {name: AGENTOS_PLUGIN_ADMIN, value: {{ $m.admin | quote }}}
- {name: AGENTOS_WORKER_ID, value: {{ .id | quote }}}
{{- $_ := set $secrets "AGENTOS_WORKER_TOKEN" .secret }}
{{- end }}
{{- end }}
{{- if or $api $worker }}
{{- if $v.sandbox.enabled }}
{{- $s := $v.sandbox }}
- {name: AGENTOS_SANDBOX_ENABLED, value: "1"}
- {name: AGENTOS_SANDBOX_IMAGE, value: {{ $s.image | quote }}}
- {name: AGENTOS_SANDBOX_CACHE_IP, value: {{ $s.cacheIP | quote }}}
- {name: AGENTOS_SANDBOX_CERT_SHA256, value: {{ $s.certificate | quote }}}
{{- if $s.httpsProxy }}
- {name: AGENTOS_SANDBOX_HTTPS_PROXY, value: {{ $s.httpsProxy | quote }}}
{{- end }}
{{- if $worker }}
- {name: AGENTOS_SANDBOX_NAMESPACE, value: {{ $s.namespace | quote }}}
- {name: AGENTOS_SANDBOX_ENDPOINT, value: {{ $s.endpoint | quote }}}
- {name: AGENTOS_SANDBOX_INVENTORY, value: {{ $s.inventory | quote }}}
{{- $_ := set $secrets "AGENTOS_SANDBOX_API_KEY" $s.existingSecret }}
{{- $_ := set $secrets "AGENTOS_SANDBOX_INVENTORY_KEY" $s.existingSecret }}
{{- end }}
{{- end }}
{{- if $v.channelMap }}
- {name: AGENTOS_CHANNEL_MAP, value: /channels/map.yaml}
{{- end }}
{{- if $v.logDir }}
- {name: AGENTOS_OTEL_LOG_DIR, value: {{ $v.logDir | quote }}}
{{- end }}
{{- if $v.hopLimit }}
- {name: AGENTOS_TEAM_MAX_HOPS, value: {{ $v.hopLimit | quote }}}
{{- end }}
{{- end }}
{{- range $key, $name := $secrets }}
- name: {{ $key }}
  valueFrom:
    secretKeyRef: {name: {{ $name | quote }}, key: {{ $key }}}
{{- end }}
{{- end }}

{{- define "agentos.pod" }}
{{- $v := .root.Values }}
{{- $api := eq .role "api" }}
{{- $worker := eq .role "worker" }}
{{- $managed := and $v.managed.enabled (or $api $worker) }}
{{- $tier := ternary $v.worker $v.api $worker }}
automountServiceAccountToken: false
enableServiceLinks: false
terminationGracePeriodSeconds: {{ $tier.graceSeconds }}
securityContext:
  runAsNonRoot: true
  runAsUser: 10001
  runAsGroup: 10001
  fsGroup: 10001
  seccompProfile: {type: RuntimeDefault}
nodeSelector: {{ $tier.nodeSelector | toJson }}
{{- if .hook }}
restartPolicy: Never
{{- end }}
{{- if $v.image.pullSecrets }}
imagePullSecrets:
{{- range $v.image.pullSecrets }}
  - name: {{ . | quote }}
{{- end }}
{{- end }}
containers:
  - name: {{ .role }}
    image: {{ $v.image.ref | quote }}
    imagePullPolicy: {{ $v.image.pullPolicy }}
    args: {{ .args | toJson }}
    securityContext:
      allowPrivilegeEscalation: false
      readOnlyRootFilesystem: true
      capabilities: {drop: ["ALL"]}
    resources: {{ $tier.resources | toJson }}
    env:
      {{- include "agentos.env" . | nindent 6 }}
    {{- if $api }}
    ports: [{name: http, containerPort: 5184}]
    {{- end }}
    {{- if not .hook }}
    {{- range $type := list "startup" "liveness" "readiness" }}
    {{- $kind := ternary "ready" "live" (eq $type "readiness") }}
    {{ $type }}Probe:
      {{- if $api }}
      httpGet: {port: 5184, path: /health/{{ $kind }}, scheme: {{ ternary "HTTPS" "HTTP" $managed }}}
      {{- else }}
      exec: {command: ["python", "-m", "agentos.health", {{ $kind | quote }}]}
      {{- end }}
      periodSeconds: 5
      timeoutSeconds: 2
      failureThreshold: {{ ternary 30 (ternary 1 4 (eq $kind "ready")) (eq $type "startup") }}
    {{- end }}
    {{- end }}
    volumeMounts:
      - {name: tmp, mountPath: /tmp}
      {{- if $managed }}
      - {name: tls, mountPath: /tls, readOnly: true}
      {{- if $worker }}
      - {name: plugins, mountPath: /plugins}
      {{- end }}
      {{- end }}
      {{- if and $v.channelMap (not .hook) }}
      - {name: channel-map, mountPath: /channels, readOnly: true}
      {{- end }}
volumes:
  - {name: tmp, emptyDir: {}}
  {{- if $managed }}
  - name: tls
    secret: {secretName: {{ ternary $v.managed.tlsSecret $v.managed.caSecret $api | quote }}}
  {{- if $worker }}
  - {name: plugins, emptyDir: {}}
  {{- end }}
  {{- end }}
  {{- if and $v.channelMap (not .hook) }}
  - name: channel-map
    configMap: {name: {{ $v.channelMap | quote }}, optional: true}
  {{- end }}
{{- end }}
