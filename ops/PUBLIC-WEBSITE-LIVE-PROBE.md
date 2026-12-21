# RF983 public website live probe

Run this check from the RF983 production host after deploying the website and
configuring its real public HTTPS hostname:

```sh
sudo -u rf983 env RF983_PUBLIC_WEBSITE_URL="https://YOUR_REAL_PUBLIC_HOST/" \
  python3 /opt/rf983/Broadcast-Engine/ops/public_website_probe.py
```

Machine-readable output:

```sh
sudo -u rf983 env RF983_PUBLIC_WEBSITE_URL="https://YOUR_REAL_PUBLIC_HOST/" \
  python3 /opt/rf983/Broadcast-Engine/ops/public_website_probe.py --json
```

The probe performs a real HTTPS GET using Python's default certificate
verification. It requires a successful 2xx response, an HTML content type, a
bounded HTML document, and HTTPS-only redirects. It rejects placeholder hosts,
embedded credentials and insecure URLs. The response body is limited to 1 MiB;
the request timeout defaults to 12 seconds and can be set from 1 to 60 seconds.

The JSON report is redacted: it does not include the requested/final URL,
response body, headers, credentials or exception text. A failed request reports
only the exception class. Exit code 0 means the point-in-time probe passed; 1
means NO_GO.

This complements (does not replace) `website_deployment_audit.py`, which
checks the deployed static resource graph and HTTPS endpoint configuration
without contacting the network. The live probe does not execute JavaScript,
validate the website's browser UI, test the stream or API endpoints, prove DNS
ownership, or certify uptime. Run it against the actual public website before
the full operational acceptance rehearsal.

No hosting provider, third-party broadcast service, remote monitoring service
or credentials are configured by this tool. It makes one outbound HTTPS request
to the URL explicitly supplied by the operator.
