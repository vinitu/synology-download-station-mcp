# Synology Download Station MCP

A small MCP server for Synology DSM Download Station. It serves Streamable HTTP at `/mcp` and a process health check at `/healthz`.

## Tools

`list_downloads`, `get_download`, `create_download`, `create_torrent`, `create_torrent_url`, `edit_download`, `pause_download`, `resume_download`, and `delete_download` cover listing and managing download tasks. `create_torrent` accepts a `.torrent` file as base64, up to 8 MiB, and uses the DSM 7 multipart API. Every new task takes an explicit share-relative destination. If the default destination is missing, the server reports the error and does not change settings. Deletion operates on one task at a time.

`create_torrent_url` fetches a direct HTTP(S) torrent file and uploads it to DSM. The URL must be on the public internet: private, loopback and cluster addresses are refused, also after a redirect. `create_download` passes a URL to Download Station. On some NAS configurations a URL pointing to a `.torrent` downloads that file without starting the torrent; use `create_torrent` instead. Magnet support depends on the NAS network and tracker.

`create_torrent_from_release(provider, release_id, destination_path)` retrieves a `.torrent` from the configured Torrents MCP over authenticated MCP, then uploads it to DSM without putting file bytes in the model context. It uses exactly the requested provider and does not fall back to magnets. Before calling it, check the destination, capacity, and visible queue for duplicates. A timeout can leave the task's creation outcome unknown: inspect the queue before retrying. It never resumes or deletes tasks.

## Configuration

Set `SYNOLOGY_BASE_URL`, `SYNOLOGY_USERNAME`, `SYNOLOGY_PASSWORD`. Set `SYNOLOGY_CA_FILE` to a trusted PEM certificate when DSM uses a private CA. Set `SYNOLOGY_CERT_SHA256` to the SHA-256 fingerprint of a self-signed DSM certificate to accept exactly that certificate; update it when DSM gets a new one. `SYNOLOGY_INSECURE_TLS=true` accepts a self-signed certificate without verifying its identity. `MCP_BEARER_TOKEN` is required. `MCP_ADDITIONAL_BEARER_TOKEN` is an optional second caller with the same rights, so that each client keeps its own token. `TORRENTS_MCP_URL` is the fixed Torrents MCP endpoint and `TORRENTS_MCP_TOKEN` is its bearer token; both are server configuration, not tool arguments. `SYNOLOGY_TIMEOUT` defaults to 30 seconds; `PORT` defaults to 8000. Store credentials in a secret manager, not git.

```sh
python -m pip install -r requirements.txt
python server.py
python -m unittest discover -s tests -v
```

## Runtime

`mcp_runtime.py` and `tests/test_runtime.py` are shared: the same files are used by facts-mcp, mail-mcp, telegram-mcp, torrents-mcp and both Synology servers. Change every copy together. The module gives each server:

- worker threads for blocking tools, so a slow call never stops other calls or the health checks;
- safety annotations on every tool (`readOnlyHint`, `destructiveHint`, `idempotentHint`), so a client knows when to ask the user;
- bearer authentication that fails closed: the server does not start without a caller token;
- optional read-only callers in `MCP_READONLY_TOKENS_JSON`, an object of `{"caller": "token"}` with tokens of at least 32 characters. Such a caller can run only the tools marked read-only; the server enforces it;
- `/healthz` (process), `/readyz` (ready for calls) and `/metrics` (Prometheus: calls, errors, time per tool and the state of the external system). They need no token and carry no arguments, results or error texts. Limit them with a network policy.

## Limitations

The server is an independent project. DSM APIs and permissions vary by version. The tools do not enforce approvals; clients must control who can call them. The destination must already exist and the DSM account needs access to it.

Creating a task requires a default Download Station destination configured in DSM. The server never changes that setting automatically.

## Releases

After tests pass on `main`, CI publishes a multi-architecture image with both `sha-<commit>` and `v<major>.<minor>.<patch>` tags, then creates the matching GitHub Release. Pull requests from `major/` or `breaking/` branches bump major; `feature/` or `features/` bump minor; other changes bump patch. A rerun reuses the version already attached to the commit. Existing SHA-pinned deployments remain valid.
