# RF983 RADIO — public website deployment audit

Run this check against the **deployed website document root** after copying the
website build and configuring its public endpoints. It is a launch prerequisite
in addition to (not a replacement for) the local host readiness and public
stream release gates.

## Run

~~~sh
sudo -u rf983 python3 /opt/rf983/Broadcast-Engine/ops/website_deployment_audit.py \
  --site-root /var/www/rf983 --json
~~~

Replace /var/www/rf983 with the actual document root used by the RF983 Nginx
site. The command is read-only and returns exit status 0 for GO, 1 for NO_GO,
and 2 when the audit cannot run.

## What it checks

- Required deployed files: index.html, config.js and styles.css.
- Local HTML script, stylesheet, icon, manifest, image, audio and video
  references resolve to regular files beneath the document root.
- CSS url(...) and @import references are followed recursively, so nested
  stylesheets cannot hide missing files, path traversal or third-party hosted
  assets. Inline data: resources are permitted.
- Responsive image srcset references are inspected alongside ordinary src
  and poster attributes, including local image candidates.
- streamUrl and apiBaseUrl are configured as HTTPS endpoints on standard
  port 443, without embedded credentials, query strings, fragments,
  private/non-global IP addresses or obvious placeholder hostnames.
- streamUrl uses the exact public `/stream` reverse-proxy route; API paths
  must not be embedded in apiBaseUrl, which remains origin-only.
- DNS hostnames use valid fully-qualified label syntax; malformed names,
  single-label hosts and underscore-containing labels fail closed.
- apiBaseUrl is origin-only because the public website appends its own
  /api/live, /api/public/schedule and /api/public/news routes.
- Browser-delivered configuration contains no credential-like property names
  such as password, token, secret, API key or authorization.

The JSON report is redacted: it does not echo configured URLs, hostnames,
credentials or local filesystem paths.

## Required configuration

Configure config.js only after the actual RF983-controlled public listener
and public API routes are deployed. Use the HTTPS public listener URL for
streamUrl and the HTTPS API origin for apiBaseUrl. Never put the Icecast
source password, operator token, private API credentials or other secrets in
config.js; browser-delivered files are public.

## Release snapshot integrity

The deployment audit now requires `rf983-release-manifest.json` in the document
root. Create it after copying the website files and applying the host-specific
public endpoint configuration. Supply the full source commit SHA from the
controlled RF983-Radio checkout used for that deployment:

~~~sh
SOURCE_REVISION=$(git -C /opt/rf983/RF983-Radio rev-parse HEAD)
python3 /opt/rf983/Broadcast-Engine/ops/website_release_manifest.py \
  --site-root /var/www/rf983 --write --source-revision "$SOURCE_REVISION"
python3 /opt/rf983/Broadcast-Engine/ops/website_release_manifest.py \
  --site-root /var/www/rf983 --verify --expected-source-revision "$SOURCE_REVISION"
~~~

The manifest records every regular file below the document root (except the
manifest itself), its byte count and SHA-256 digest. Verification rejects
missing, changed, extra, symlinked or unsafe files, malformed/duplicate JSON
fields, non-integer schema versions, invalid or future-dated timestamps, and a
source SHA that differs from the approved release when `--expected-source-revision`
is supplied. Recreate the manifest only
for an intentional deployment update, then rerun the static deployment audit.
The source revision is operator-supplied metadata: the manifest detects drift
from the recorded snapshot, but is not a digital signature and does not prove
the original copy came from that Git commit. Keep the deployment directory
write-protected from the web-server account.

## Limits

This static audit does not resolve DNS, contact either endpoint, prove domain
ownership, validate a live TLS handshake/certificate, decode audio, verify
CORS/API responses, test listener capacity, or certify uptime. A GO is only a
static deployment result. Follow it with the actual host acceptance, public
stream soak, concurrent listener smoke test, media/rights audit and independent
FFmpeg public audio decode required by
[Production release gate](PRODUCTION-RELEASE-GATE.md).

The audit does not install or require a hosted service. It uses Python's
standard library and runs locally on RF983-controlled infrastructure.
