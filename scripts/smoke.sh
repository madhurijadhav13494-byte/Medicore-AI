#!/usr/bin/env bash
set -euo pipefail

resolve_url() {
    local var_name="$1"
    local service="$2"
    local port="$3"
    local val="${!var_name:-}"
    if [ -n "$val" ]; then
        echo "$val"
        return 0
    fi
    local mapped
    mapped="$(docker compose port "$service" "$port" 2>/dev/null | head -n 1 || true)"
    if [ -n "$mapped" ]; then
        echo "http://${mapped/0.0.0.0/127.0.0.1}"
        return 0
    fi
    echo ""
}

NGINX_URL="$(resolve_url AIDLC_URL_NGINX nginx 80)"
BACKEND_URL="$(resolve_url AIDLC_URL_BACKEND backend 8000)"
FRONTEND_URL="$(resolve_url AIDLC_URL_FRONTEND frontend 3000)"

if [ -z "$NGINX_URL" ]; then
    echo "ERROR: Could not resolve NGINX URL (AIDLC_URL_NGINX or docker compose port nginx 80)" >&2
    exit 1
fi

echo "Checking Nginx health at ${NGINX_URL}/nginx-health"
curl -fsS "${NGINX_URL}/nginx-health" | grep -q '"status":"ok"'

echo "Checking Backend via Nginx reverse proxy at ${NGINX_URL}/api/health"
HEALTH_HEADERS="$(curl -fsSI "${NGINX_URL}/api/health" | tr -d '\r')"
echo "$HEALTH_HEADERS" | grep -qi "x-request-id:"
echo "$HEALTH_HEADERS" | grep -qi "x-process-time-ms:"
curl -fsS "${NGINX_URL}/api/health" | grep -q '"status":"ok"'

echo "Checking Backend config info via Nginx at ${NGINX_URL}/api/v1/info"
INFO_PAYLOAD="$(curl -fsS "${NGINX_URL}/api/v1/info")"
echo "$INFO_PAYLOAD" | grep -q '"name":"MediCore AI"'
echo "$INFO_PAYLOAD" | grep -q '"environment"'

echo "Checking Backend database (pgvector), migrations & cache status via Nginx at ${NGINX_URL}/api/v1/status"
STATUS_PAYLOAD="$(curl -fsS "${NGINX_URL}/api/v1/status")"
echo "$STATUS_PAYLOAD" | grep -q '"status":"ok"'
echo "$STATUS_PAYLOAD" | grep -q '"pgvector_enabled":true'
echo "$STATUS_PAYLOAD" | grep -q '"current_revision":"0001_initial_foundation"'
echo "$STATUS_PAYLOAD" | grep -Eq '"cache":\{[^}]*"status":"ok"'
echo "$STATUS_PAYLOAD" | grep -q '"namespaces":\["session","cache","queue"\]'
echo "$STATUS_PAYLOAD" | grep -Eq '"storage":\{[^}]*"status":"ok"'
echo "$STATUS_PAYLOAD" | grep -q '"encryption":"AES256"'
echo "$STATUS_PAYLOAD" | grep -Eq '"worker":\{[^}]*"status":"ok"'
echo "$STATUS_PAYLOAD" | grep -q '"backend":"arq"'
echo "$STATUS_PAYLOAD" | grep -q '"logging":"json"'
echo "$STATUS_PAYLOAD" | grep -q '"tenancy":"rls+prefix"'
echo "$STATUS_PAYLOAD" | grep -q '"rbac_roles":8'
echo "$STATUS_PAYLOAD" | grep -q '"audit":"append-only"'
echo "$STATUS_PAYLOAD" | grep -q '"hospitals"'
echo "$STATUS_PAYLOAD" | grep -q '"users"'
echo "$STATUS_PAYLOAD" | grep -q '"user_sessions"'
echo "$STATUS_PAYLOAD" | grep -q '"audit_logs"'

echo "Checking Swagger/OpenAPI docs via Nginx at ${NGINX_URL}/api/openapi.json"
curl -fsS "${NGINX_URL}/api/openapi.json" | grep -q '"MediCore AI API"'
curl -fsS "${NGINX_URL}/api/docs" | grep -q "Swagger UI"

echo "Checking Frontend via Nginx reverse proxy at ${NGINX_URL}/"
curl -fsS "${NGINX_URL}/" | grep -q "MediCore AI"
curl -fsS "${NGINX_URL}/login" | grep -q "Authentication"

echo "Checking Auth, Tenant Isolation, and RBAC via Nginx at ${NGINX_URL}/api/v1"
SA_LOGIN="$(curl -fsS -X POST "${NGINX_URL}/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email":"superadmin@medicore.local","password":"SuperAdmin!123"}')"
SA_TOKEN="$(printf '%s' "$SA_LOGIN" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")"
curl -fsS "${NGINX_URL}/api/v1/tenants" -H "Authorization: Bearer ${SA_TOKEN}" | grep -q "medicore-demo"
SA_PHI_CODE="$(curl -s -o /dev/null -w "%{http_code}" "${NGINX_URL}/api/v1/patients" -H "Authorization: Bearer ${SA_TOKEN}")"
test "$SA_PHI_CODE" = "403"

DOC_LOGIN="$(curl -fsS -X POST "${NGINX_URL}/api/v1/auth/login" \
  -H "Content-Type: application/json" \
  -d '{"email":"doctor@medicore.local","password":"DoctorPass!123"}')"
DOC_TOKEN="$(printf '%s' "$DOC_LOGIN" | python3 -c "import sys,json; print(json.load(sys.stdin)['access_token'])")"
curl -fsS "${NGINX_URL}/api/v1/users/me" -H "Authorization: Bearer ${DOC_TOKEN}" | grep -q '"role":"doctor"'
curl -fsS "${NGINX_URL}/api/v1/patients" -H "Authorization: Bearer ${DOC_TOKEN}" | grep -q '\['

if [ -n "$BACKEND_URL" ]; then
    echo "Checking Backend direct health at ${BACKEND_URL}/health"
    curl -fsS "${BACKEND_URL}/health" | grep -q '"status":"ok"'
fi

if [ -n "$FRONTEND_URL" ]; then
    echo "Checking Frontend direct health at ${FRONTEND_URL}/health"
    curl -fsS "${FRONTEND_URL}/health" | grep -q '"status":"ok"'
fi

# Verify HTTPS/TLS listener on nginx
NGINX_HTTPS_ADDR="$(docker compose port nginx 443 2>/dev/null | head -n 1 || true)"
if [ -n "$NGINX_HTTPS_ADDR" ]; then
    NGINX_HTTPS_URL="https://${NGINX_HTTPS_ADDR/0.0.0.0/127.0.0.1}"
    echo "Checking Nginx TLS endpoint at ${NGINX_HTTPS_URL}/nginx-health"
    curl -fsSk "${NGINX_HTTPS_URL}/nginx-health" | grep -q '"tls":true'
fi

echo "All MediCore AI smoke checks passed!"
