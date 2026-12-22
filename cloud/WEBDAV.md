# RF983 CLOUD WebDAV integration

The RF983 Cloud application can use Nextcloud's WebDAV endpoint as its file authority.
This adapter does not create a second storage engine and does not store credentials.

## Runtime configuration

Set these variables in the process environment or a protected secret manager:

- `RF983_CLOUD_URL`: canonical Nextcloud base URL (HTTPS required except localhost).
- `RF983_CLOUD_USER`: individual Nextcloud account.
- `RF983_CLOUD_APP_PASSWORD`: per-user Nextcloud app password, not the account password.

Never put credentials in a URL, source file, command-line argument, browser bundle or log.
Use a dedicated least-privilege account and revoke its app password when access is no longer needed.

## Python usage

```python
from cloud.webdav import NextcloudWebDAV

cloud = NextcloudWebDAV.from_environment()
items = cloud.list_directory()
cloud.create_directory("RF983 Documents")
cloud.upload("RF983 Documents/hello.txt", b"RF983 CLOUD")
downloaded = cloud.download("RF983 Documents/hello.txt")
cloud.move("RF983 Documents/hello.txt", "RF983 Documents/welcome.txt")
cloud.delete("RF983 Documents/welcome.txt")
```

The adapter validates relative paths, percent-encodes path segments, refuses remote plaintext HTTP,
limits directory-listing XML to 2 MiB and defaults downloads to a 64 MiB cap. Callers should
stream large media/files using a future streaming adapter rather than raising the cap blindly.

## Important boundaries

- This is a server-side integration; never ship app passwords to the browser.
- Use one user-scoped app password per integration identity. Do not use the Nextcloud admin account.
- WebDAV permissions are enforced by Nextcloud; the adapter does not bypass them.
- Deletion is permanent according to the configured Nextcloud trash-bin policy. Confirm user intent
  in the application before calling `delete`.
- This code has mocked unit tests only. Live Nextcloud authentication, upload/download, sharing,
  quota enforcement and concurrent access still require deployment testing.

## Additional defensive limits

- Raw path segments are validated before URL encoding; dot segments, empty segments,
  repeated separators and control characters are rejected rather than normalised.
- Directory XML must be UTF-8 and may not contain XML markup declarations. This
  intentionally rejects DTDs, entities, comments and CDATA because the DAV response
  schema does not require them.
- Uploads are capped at 64 MiB; downloads remain capped at 64 MiB by default.
- Request timeouts must be positive finite values and upload content-type headers
  cannot contain CR/LF characters.
