# Operator API protection

The control API adds a dependency-free protection layer for authenticated operator routes.

## Built-in request limit

RF983_OPERATOR_RATE_LIMIT sets the maximum requests from one peer address per rolling 60-second window. The default is 120; values are clamped to 10–1000. Invalid values fall back to 120. When exceeded, the API returns HTTP 429, a JSON retry_after value and a Retry-After header.

The limiter runs before bearer-token validation, so repeated failed authentication attempts are throttled too. It uses the TCP peer address and deliberately ignores X-Forwarded-For because that header is client-spoofable unless a trusted proxy sanitises it. The in-memory limiter is bounded to 1024 peer entries and is local to one API process.

If a reverse proxy sits in front of the API, the application may see every visitor as the proxy address. Configure rate limits at the trusted proxy or edge as well; do not enable forwarded-address trust without a proxy that overwrites the header. Multiple API workers each have their own in-memory limit, so edge throttling remains important.

## Request body validation

Operator JSON writes must use Content-Type: application/json. Bodies must have a valid Content-Length, be non-empty and not exceed 256,000 bytes, contain complete UTF-8 JSON, and decode to a JSON object. Invalid requests return HTTP 400 before reaching the automation layer.

## Response headers

JSON responses include Cache-Control: no-store, X-Content-Type-Options: nosniff, X-Frame-Options: DENY, Referrer-Policy: no-referrer and a restrictive Permissions-Policy. The Operator Studio retains its existing content security policy and HTML security headers.

## Deployment requirements that remain

These controls do not replace HTTPS, firewalling, a properly configured reverse proxy, secret rotation, operator-token protection, browser-session protections, or a security review. Keep the API bound to localhost unless it is deployed behind a secured TLS-terminating proxy. Never expose the operator token in public website configuration or browser-side source.
