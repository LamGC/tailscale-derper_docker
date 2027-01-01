# Tailscale DERP in one container

English | [中文](README.zh.md)

Each container runs one `derper`. Client verification is enabled by default. A bundled `tailscaled` from the same release signs in as a separate device using userspace networking. The default Docker bridge works without host Tailscale, a TUN device, `NET_ADMIN` or privileged mode.

**Upgrading** — Older images defaulted to public relaying. Set `DERP_ENABLE_VERIFY_CLIENTS=false` explicitly to keep a public node. Existing host socket mounts are still supported. Locate and preserve your state volumes and certificates before replacing the container.

## Images and versions

[GitHub Container Registry](https://github.com/LamGC/tailscale-derper_docker/pkgs/container/tailscale-derper) hosts Linux AMD64 and ARM64 images. Docker selects the architecture automatically. Use `latest` for stable releases or `vX.Y.Z` to pin one. To try the upstream development branch, use `main` or pin a daily snapshot with `main-YYYYMMDD`. The commit links point to the Tailscale source used for each build.

<!-- ghcr-tags:start -->

| Image | Tailscale commit |
|---|---|
| `ghcr.io/lamgc/tailscale-derper:latest` | [`d2641f8fb862`](https://github.com/tailscale/tailscale/commit/d2641f8fb86254fe12d145ff57e6846603ef0257) |
| `ghcr.io/lamgc/tailscale-derper:v1.106.7` | [`d2641f8fb862`](https://github.com/tailscale/tailscale/commit/d2641f8fb86254fe12d145ff57e6846603ef0257) |
| `ghcr.io/lamgc/tailscale-derper:main` | [`b3c6c8175794`](https://github.com/tailscale/tailscale/commit/b3c6c81757947c70eb17104a2c5403dfbf3580a5) |
| `ghcr.io/lamgc/tailscale-derper:main-20270101` | [`b3c6c8175794`](https://github.com/tailscale/tailscale/commit/b3c6c81757947c70eb17104a2c5403dfbf3580a5) |

<!-- ghcr-tags:end -->

You can pull this package anonymously. For a private fork, [sign in to GHCR](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry) with `docker login ghcr.io -u YOUR_GITHUB_USERNAME`. At the password prompt, paste a personal access token (classic) with `read:packages` from an account that can read the package. The Tailscale device signs in separately.

## Quick start

Point a domain at the server. Make TCP 80 and 443 and UDP 3478 reachable on its public IP and available on the host. Use Docker Engine 25 or later. Choose one of the following deployment methods.

### Run the image directly

Replace `derp.example.org`. For unattended login, export `TS_AUTHKEY` and add `-e TS_AUTHKEY` before the image name in `docker run`. Otherwise, use the login link in the logs.

```bash
docker pull ghcr.io/lamgc/tailscale-derper:latest
docker run -d --name derp-one --restart unless-stopped \
  -e DERP_DOMAIN=derp.example.org -e TS_HOSTNAME=derp-one \
  -p 443:443 -p 80:80 -p 3478:3478/udp \
  -v one-derper:/var/lib/derper -v one-ts:/var/lib/tailscale \
  -v one-certs:/certs ghcr.io/lamgc/tailscale-derper:latest
docker logs -f derp-one
```

### Use Docker Compose

From the repository root, run these commands with a recent Compose that supports `!override` and `!reset`.

```bash
cp .env.example .env
# Edit .env and replace at least DERP_DOMAIN and TS_HOSTNAME
docker compose -p derp-one -f compose.yaml -f compose.ghcr.yaml up -d --pull always
docker compose -p derp-one logs -f derper
```

Set `DERP_IMAGE_TAG` in `.env` to a tag from the table, such as `latest`. To upgrade, repeat the same `up` command with the original project name and volumes. Later examples with `--build` compile from source. To use GHCR, add `-f compose.ghcr.yaml` before `up` and replace `--build` with `--pull always`.

### Sign in and verify

1. For first login, leave `TS_AUTHKEY` empty and follow the private login link in the logs to select a tailnet. For automatic login, set `TS_AUTHKEY` in `.env` before startup. Approve the device in the admin console if required.
2. The relay starts after login and a successful local identity lookup. Health may show `unhealthy` while waiting. Ctrl+C stops following the logs and leaves the server running.
3. Check the account with `docker exec derp-one tailscale status` or `docker compose -p derp-one exec derper tailscale status` for Compose. Test HTTPS with `curl -fsS https://derp.example.org/derp/probe`. The first TLS request triggers Let's Encrypt issuance. A successful probe normally has an empty body.
4. Add the node to your [tailnet DERP map](https://tailscale.com/kb/1232/derp-servers). Signing in does not publish the relay to clients. Your policy must make the intended clients visible to the verifying node.

Merge this example into your tailnet policy, replacing the hostname and choosing an unused region ID. Keep existing regions. Check reachability from a client with `tailscale netcheck`.

```json
{
  "derpMap": {
    "Regions": {
      "901": {
        "RegionID": 901,
        "RegionCode": "own1",
        "RegionName": "Private DERP 1",
        "Nodes": [
          {"Name": "901a", "RegionID": 901, "HostName": "derp.example.org", "DERPPort": 443, "STUNPort": 3478}
        ]
      }
    }
  }
}
```

### Import an offline archive

If you have a `docker save` archive, choose the file for your CPU and load it with a command such as `docker load -i tailscale-derper-amd64.tar.gz`. Skip `docker pull` and use the loaded name (for example `tailscale-derper:local`) in the run command. Tailscale login and public certificate issuance still require network access.

## Manual certificates and multiple instances

Use separate project names, settings and certificates. This example `a.env` publishes host TCP 8443 and UDP 3479 while the container listens on 443 and 3478. Manual mode disables HTTP.

```dotenv
DERP_DOMAIN=a.example.org
TS_HOSTNAME=derp-a
CERT_DIR=/srv/derp-a/certs
PUBLISH_HTTPS=8443
PUBLISH_STUN=3479
```

Put the full PEM chain in `a.example.org.crt` and the private key in `a.example.org.key` in that directory. Use a different domain, device name, directory and ports in `b.env`, for example 9443 and 3480. Published ports can include a host address such as `192.0.2.10:443`.

```bash
docker compose --env-file a.env -p derp-a -f compose.yaml -f compose.manual.yaml up -d --build
docker compose --env-file b.env -p derp-b -f compose.yaml -f compose.manual.yaml up -d --build
docker compose --env-file a.env -p derp-a -f compose.yaml -f compose.manual.yaml logs -f derper
```

- Keep the same `--env-file`, `-p` and `-f` arguments for each project's lifecycle. Never share writable volumes across instances. Run `restart derper` after replacing manual certificates.
- Avoid matching IP, port and protocol combinations with host processes or other containers. Use the actual public ports in the DERP map. Keep standard public ports available for ACME.
- [Upstream deployment guidance](https://github.com/tailscale/tailscale/blob/main/cmd/derper/README.md) recommends separate public IPs. Port mapping avoids local listener conflicts but does not guarantee client selection behavior for multiple nodes sharing an IP. Use separate regions for unmeshed nodes and avoid HTTP reverse proxies.

## Unattended login

Create an auth key for a non-ephemeral device in the target tailnet. With `docker run`, use `-e TS_AUTHKEY` to pass an exported environment variable. Users with Docker inspection access can see environment variables, so prefer a read-only file containing just the key.

With Compose, leave `TS_AUTHKEY` empty and set `TS_AUTHKEY_FILE` to a host file. This command mounts it at `/run/secrets/authkey` inside the container.

```bash
TS_AUTHKEY_FILE=/srv/derp-one/authkey docker compose -p derp-one -f compose.yaml -f compose.authkey.yaml up -d --build
```

With `docker run`, set `TS_AUTHKEY_FILE` to the in-container path. Choose distinct names, ports and volumes for each instance.

```bash
docker build -t tailscale-derper:local .
docker run -d --name derp-one --restart unless-stopped \
  -p 443:443 -p 80:80 -p 3478:3478/udp \
  -e DERP_DOMAIN=derp.example.org -e TS_HOSTNAME=derp-one \
  -e TS_AUTHKEY_FILE=/run/secrets/authkey \
  --mount type=bind,src=/srv/derp-one/authkey,dst=/run/secrets/authkey,readonly \
  -v one-derper:/var/lib/derper -v one-ts:/var/lib/tailscale \
  -v one-certs:/certs tailscale-derper:local
```

Choose only one key source. Invalid keys or unreadable files fail first login. The container reuses a saved session, so after enrollment you can recreate it with the original volumes and remove the key setting and mount. Keep keys and state files out of source control. Use a fresh Tailscale volume to switch accounts.

## Use an external tailscaled socket

External mode uses an existing login on the host or in another container. The entrypoint queries that daemon without starting, signing in or stopping it. Match its source revision to `derper`. Remove `TS_HOSTNAME`, `TS_LOGIN_SERVER` and auth key settings first.

```bash
TS_SOCKET_DIR=/var/run/tailscale docker compose -p derp-one -f compose.yaml -f compose.external.yaml up -d --build
```

For manual certificates also add `-f compose.manual.yaml` and set `CERT_DIR`. With `docker run`, use `-e DERP_VERIFY_MODE=external -e DERP_TAILSCALED_SOCKET=/run/external/tailscaled.sock -v /var/run/tailscale:/run/external:ro`.

The image's default `auto` mode detects the legacy `-v /var/run/tailscale/tailscaled.sock:/var/run/tailscale/tailscaled.sock:ro` mount. Prefer a directory mount so the daemon can replace its socket. A read-only bind still permits LocalAPI calls. Expose it only to trusted containers. Loss of the session never enables public relaying.

## Configuration and state

| Image variable | Default | Purpose |
|---|---|---|
| `DERP_DOMAIN` | Required | Certificate hostname |
| `DERP_ENABLE_VERIFY_CLIENTS` | `true` | Verify DERP clients. STUN remains publicly probeable. The old singular `DERP_ENABLE_VERIFY_CLIENT` is accepted. Conflicting values fail startup |
| `DERP_VERIFY_MODE` | `auto` | Detect external mounts or run internally. Base Compose selects `internal`, the external overlay selects `external` |
| `DERP_TAILSCALED_SOCKET` | `/var/run/tailscale/tailscaled.sock` | Set an absolute in-container path to an external socket |
| `TS_HOSTNAME` | First domain label | Bundled device name |
| `TS_LOGIN_SERVER` | Tailscale | Optional control server URL |
| `TS_AUTHKEY_FILE` / `TS_AUTHKEY` | Empty | Choose one for enrollment or leave both empty for interactive login |
| `DERP_ENABLE_ACME` | `true` | Automatic issuance and renewal. Set `false` for manual certificates |
| `DERP_HTTPS_PORT` | `443` | Internal HTTPS port, configurable in manual mode |
| `DERP_HTTP_PORT` | `80` | Internal ACME HTTP port |
| `DERP_STUN_PORT` | `3478` | Internal UDP port |

Compose uses `PUBLISH_HTTP`, `PUBLISH_HTTPS` and `PUBLISH_STUN` for host mappings. Optional image arguments include `-home=blank`, `-accept-connection-limit=...`, `-accept-connection-burst=...` and `-tcp-keepalive-time=...`.

Back up `/var/lib/derper` (relay private key), `/var/lib/tailscale` (login state) and `/certs` (ACME cache or manual certificates). Running `docker compose down -v` deletes project volumes. If either bundled service exits, the container exits so Docker can restart it. Health checks verify the local HTTPS listener and, when enabled, an identity lookup. Test public TLS and STUN reachability separately.

## Upgrades and troubleshooting

Record your current version and back up your volumes before updating. For the Compose quick start, use these commands.

```bash
docker compose -p derp-one exec derper derper -version
docker compose -p derp-one ps
docker compose -p derp-one logs --tail 50 derper
```

To switch versions, change `DERP_IMAGE_TAG` in `.env` and repeat `up -d --pull always` with the original project name and files. To roll back, select a previously tested fixed tag. For an exact build, record the digest and run `ghcr.io/lamgc/tailscale-derper@sha256:…`. Remove login links and identity details before sharing logs.

| Symptom | What to check |
|---|---|
| Image pull returns `denied` or `403` | Check package access and sign in for private images. Repository and package visibility are separate settings |
| Port already allocated | Check listeners on the host and in other containers. Bind a different host address or use manual certificates with alternate ports |
| Container stays `unhealthy` | Check the logs for pending login or device approval. In external mode, run `tailscale whoami` on the host or container that owns the socket |
| HTTPS probe succeeds but clients cannot relay | Check the DERP map hostname and public ports, peer visibility for the verifying node and the external `tailscaled` version. The probe only checks HTTPS reachability |

## Build and test

Run `docker build -t tailscale-derper:local .` to compile all three programs using the Tailscale version pinned at the top of the [Dockerfile](Dockerfile). Pass `--build-arg TAILSCALE_VERSION=vX.Y.Z` to select a compatible release.

Run `python3 tests/integration.py` with local Linux Docker, Python 3 and OpenSSL. Tests use disposable control servers and self-signed certificates without a real account.

## Automatic publication with GitHub Actions

The [workflow](.github/workflows/docker.yml) publishes to `ghcr.io/lamgc/tailscale-derper` with the built-in `GITHUB_TOKEN`. Pull requests and pushes to `dev` only build and test. After first publication, check the package visibility in GitHub. For anonymous pulls, review [GitHub’s package visibility settings](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility) before making the package public. This change is permanent.

| Schedule (UTC) | Upstream source | Publication |
|---|---|---|
| Daily at 03:17 | Latest stable Tailscale release | Publish `latest` and `vX.Y.Z` for a new release, restoring a missing version tag if necessary |
| Friday at 03:17 and on new stable releases | Tailscale's `main` branch | Compare the head commit with the published `main` image. Only a changed commit produces `main` and `main-YYYYMMDD` |

A release triggers an extra check of upstream `main`. The development image always uses that branch's actual commit. Each channel pins its own source version and passes integration tests before publishing AMD64 and ARM64 images. Existing version and date tags stay fixed. Multiple updates on the same UTC day retain the first daily snapshot.

A push to this repository's `main` refreshes `latest` from the current stable release unless only the two README files changed. Manual runs on `main` default to both release channels. To retry the development image without refreshing stable, select `channel: main` in **Run workflow**. An upstream lookup failure in either channel does not discard the other channel’s build plan. The regular schedule is unchanged; the next weekday run is not necessarily a retry of a failed development check. The workflow compares upstream versions and commits against annotations on GHCR image indexes.

After verifying tag digests and both platforms, the workflow writes the published tags and source links between the `ghcr-tags` markers in both READMEs. It commits changes to `main` only when the table changes. Scheduled checks also retry missed documentation updates. The docs job needs permission to push to `main`. Run the offline scheduling and documentation tests with `python3 -m unittest discover -s tests -v`.
