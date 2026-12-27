# DoorGlance Gateway 1.1.0

Self-hosted gateway for a compatible [DoorGlance Android client](https://github.com/Vattun/DoorGlance) and UniFi Protect. This is the dedicated server repository. The server is the same Python relay for both native Proxmox LXC and Docker; it forwards doorbell ring events, live video and talkback through authenticated HTTPS/WSS.

**Early server release:** the public DoorGlance Android 1.0.9 APK is Wi-Fi-only. Its local setup QR is not a gateway QR. External access and gateway QR scanning will be enabled in a compatible Android release later. You can install and preflight the server now without opening it to the internet. This release does not change or replace any Android APK.

## Choose your deployment

| Method | When to use |
|---|---|
| Proxmox LXC (recommended for Proxmox) | Dedicated unprivileged Debian 13 container; no nested Docker needed. Works on supported Debian Intel/AMD and ARM architectures. |
| Docker Compose | Existing Linux Docker host or dedicated VM; image for `linux/amd64` and planned registry build for `linux/arm64`. |

The gateway requires an enabled UniFi Protect RTSPS stream, a Protect integration API key, network connectivity to the controller and camera, and independently verified Protect certificate fingerprint. A gateway DNS name or IPv4 address is entered at setup; do not hardcode your home network into the package.

Use a separate DMZ address with restricted access to Protect and the chosen camera. Keep WAN forwarding **disabled** until the external-access Android client is ready, the local preflight succeeds, and you deliberately choose to expose the gateway. Do not expose Protect itself via the internet.

## Option A — Proxmox LXC (native)

1. In Proxmox, download the official Debian 13 standard LXC template.
2. Create a fresh **unprivileged** LXC with a unique ID, a static DMZ IPv4 address, appropriate VLAN and gateway, and automatic start at boot. Suggested initial resources: 1–2 vCPU, 1 GiB RAM, 8 GiB disk. Do not enable privileged mode or nesting merely for DoorGlance.
3. Start it. In its console, as root, clone the server repository (or extract its source archive into `/root/`; use `pct push` if needed). **Do not run the installer on the Proxmox host or over an existing working UniDi gateway.**
4. Inside the LXC:

```bash
apt-get update && apt-get install -y git
cd /root
git clone https://github.com/Vattun/DoorGlance-server.git doorglance-release
cd doorglance-release
bash install-lxc.sh
doorglance setup
doorglance check
doorglance pair
```

The installer installs the Debian dependencies and a hardened systemd service. Setup starts the service and enables it at boot. Port 443 is the default native listener. Configuration is stored under `/etc/doorglance`; it is never bundled with the installer.

If you have the older UniDi gateway installed, leave it running and use a **new** LXC for this build. The fresh installer refuses an existing UniDi or DoorGlance configuration/service. It does not modify Proxmox networking or migrate your old setup. Keep a private backup before any migration.

If you want a reusable Proxmox template, run only `install-lxc.sh` in a fresh container, then shut it down and make a backup/template **before** running `doorglance setup`. Do not distribute any configured LXC snapshot: it includes private keys and tokens.

## Option B — Docker Compose

Clone this repository or extract its GitHub source archive and enter the repository directory on a Linux host with Docker Engine and Compose v2. (The earlier combined server ZIP has a `server/` subdirectory.) Use a dedicated VM or Docker host with a DMZ-facing address. Do not install Docker on the Proxmox host itself merely for this service.

Create a private local `.env` file (ignored by Git). Enter the actual host's DMZ IPv4 address. The published host port defaults to 443; change it if that port is in use. The internal container port stays 8443.

```bash
read -rp 'Docker host DMZ IPv4 address: ' bind_ip
umask 077
printf 'DOORGLANCE_BIND_IP=%s\nDOORGLANCE_HOST_PORT=443\n' "$bind_ip" > .env
```

### B1 — Use the provided offline AMD64 image

The optional Docker-save-format archive is an **AMD64-only** offline trial image. It reuses the previous Debian 13 base and package layer with the new runtime files. It is not a fresh apt security-update build. Prefer B2 or B3 for an internet-facing deployment. Import it from its actual location:

```bash
docker load -i /path/to/DoorGlance-Gateway-1.1.0-linux-amd64.tar.gz
printf 'DOORGLANCE_IMAGE=doorglance-gateway:1.1.0\n' >> .env
```

### B2 — Build from source (AMD64 or ARM64)

Use the Dockerfile to download current Debian packages and build the runtime image for your host architecture. This does not require the offline archive.

```bash
printf 'DOORGLANCE_IMAGE=doorglance-gateway:1.1.0\n' >> .env
docker compose -f compose.yaml -f compose.build.yaml build --pull gateway
```

### B3 — Use GitHub Container Registry

The 1.1.0 registry image was built and published successfully for AMD64 and ARM64 from the original DoorGlance repository before this server-only repository was separated. The package name remains `ghcr.io/vattun/doorglance-gateway:1.1.0`. Public package visibility is managed by the repository owner; a private package requires authorization to pull. Do not append the local image override from B1/B2 when using the registry.

```bash
docker compose pull gateway
```

### Complete the Docker setup (all methods)

```bash
docker compose run --rm --no-deps gateway setup
docker compose up -d --no-build --pull never
docker compose exec gateway check
docker compose exec gateway pair
```

The named data volume stores the configuration and TLS key; it survives container restarts and image changes. The Compose service runs as UID/GID 10001, uses a read-only root filesystem, drops Linux capabilities, and restarts unless stopped. Never run `docker compose down -v` unless you intend to delete the gateway configuration and credentials.

## Interactive setup

Setup will prompt for:

- Protect controller IPv4 address (reachable **from the gateway**).
- Phone-facing gateway DNS/IPv4 address and HTTPS port (enter the address and port you want the future phone client to use, not the internal Docker port).
- The independently verified Protect certificate SHA-256. The server displays observed fingerprints for comparison; verify them through a trusted channel before entering one. This gateway currently expects the same verified certificate on Protect ports 443 and 7441; if they differ, setup stops safely rather than disabling verification.
- Protect API key (hidden input).
- Camera selection, if more than one supported doorbell is available; exactly one recognized doorbell is automatically selected using its Protect name.
- Verify the doorbell camera's IPv4 address and talkback UDP port. The IP is prefilled when available; the usual UDP port is 7004, but check your device/API response.

It automatically discovers a supported RTSPS stream, chooses a preferred quality (medium, then low, then high), generates a private random app token and per-installation gateway TLS certificate and starts the service (native) or tells you to start it (Docker). No home IP, token, controller certificate, fingerprint, camera ID or stream token is embedded. The system CA bundle in Debian contains only public trust roots.

`check` verifies unauthenticated requests are rejected, the authenticated status and selected camera, Protect event connectivity, and a real H.264/MPEG-TS sample. If events have not connected yet, retry after a few seconds. A real doorbell ring and talkback test must be done separately with the eventual compatible Android release.

## Pairing — console QR, PNG or JSON

**These are private pairing credentials.** The server creates them at runtime. Never publish or capture them in public GitHub issues, screenshots or online QR decoders. The JSON wire format `unidi-gateway-v1` is deliberately unchanged from the previous server for compatibility. It contains only the gateway URL, app token and gateway certificate fingerprint, not your Protect key or stream URL. A compatible future phone app will retrieve the camera name and ID from the gateway.

Native LXC:

```bash
doorglance pair                           # show terminal QR
# Optional, new private files (mode 0600):
doorglance pair --png /root/doorglance-pairing.png
doorglance pair --json /root/doorglance-pairing.json
```

Docker:

```bash
docker compose exec gateway pair
# Private file exports (do not print JSON to the console):
umask 077
docker compose exec -T gateway pair --png-stdout > doorglance-pairing.png
docker compose exec -T gateway pair --json-stdout > doorglance-pairing.json
```

For older PowerShell versions, avoid binary output redirection; use `docker compose exec gateway pair --png /var/lib/doorglance/doorglance-pairing.png` and `docker compose cp gateway:/var/lib/doorglance/doorglance-pairing.png ./doorglance-pairing.png`. Protect file ACLs and delete temporary exports after pairing.

The current public Android app cannot consume the external gateway setup; keep setup files private until a compatible release is available.

## Network reference (for local preflight)

| Source | Destination | Protocol / port |
|---|---|---|
| Gateway | Protect console | TCP 443 (API/event WebSocket) |
| Gateway | Protect console | TCP 7441 (encrypted RTSPS) |
| Gateway | Verified doorbell or Protect talkback peer | UDP configured talkback port, commonly 7004 |
| Local admin / future Android client | Gateway | TCP configured HTTPS listener (default 443 on host) |
| Gateway | DNS/NTP/package registries | As needed, restricted by your policy |

Allow established/related return traffic in your firewall, not arbitrary new DMZ-to-Internal traffic. Keep WAN forwarding off for now. When external access is ready, expose only the gateway's HTTPS listener, never raw RTSPS, Protect API, SSH or camera UDP from WAN. An HTTPS service on the public internet is still an attack surface; keep dependencies updated and restrict sources where possible.

## Service administration

Native:

```bash
doorglance version
systemctl status doorglance-gateway
journalctl -u doorglance-gateway -n 50
```

Docker:

```bash
docker compose exec gateway version
docker compose ps
docker compose logs --tail=50 gateway
```

To reconfigure, stop the service first, then use `doorglance setup --replace` (native) or `docker compose run --rm --no-deps gateway setup --replace` (Docker). The same token and certificate are reused if the hostname is unchanged and the key/cert files exist. A changed hostname creates a new certificate; use the new pairing afterwards. The default certificate expires in 365 days; plan rotation before expiry. A leaked token requires rotation and re-pairing. Back up the private data directory or volume securely; never include it in any release asset. Use a fresh deployment for upgrades from the old UniDi server; there is no automatic migration in this release.

## GitHub distribution / publishing (repository owner)

1. Keep the gateway code and `.github/workflows/publish-gateway.yml` in this repository, `Vattun/DoorGlance-server`. The Android app is maintained separately at [Vattun/DoorGlance](https://github.com/Vattun/DoorGlance). Make sure hidden files (`.dockerignore` and `.gitignore`) are included.
2. A push to `main` that changes `VERSION` starts a release automatically. From the Actions tab you can also manually run **DoorGlance Gateway** for tests only (default) or enable the publish checkbox from `main`. Android changes in the other repository do not publish a gateway image.
3. The workflow tests AMD64 and ARM64 and publishes the versioned runtime image and `:latest` using GitHub's built-in `GITHUB_TOKEN` with package-write permission. After success it creates a `gateway-v<version>` tag on that commit, never replacing an existing different tag. Tags alone do not trigger publication. The 1.1.0 image is already published; do not overwrite it just to migrate the repository. Future releases must increment VERSION, image labels and compose tags together. No personal access token or camera credentials are used.
4. In GitHub Packages, verify the publishing result and set the container package visibility to **Public** if intended. Verify it lists both `linux/amd64` and `linux/arm64`. After that, users can pull it without GitHub login.
5. Create a separate **Gateway v1.1.0** release with the source ZIP and installation instructions. The optional offline AMD64 image is for local evaluation; the fresh registry image is the preferred public Docker distribution. Do not upload any paired snapshot, TLS keys, tokens, DNS settings, pairing exports or personal camera details.

## Validation and limits

- 7 setup/pairing/QR unit tests, including private export permissions, automatic doorbell selection and real terminal/PNG QR generation.
- Loopback integration: real TLS HTTP/WSS, authenticated status, selected ring filtering, mismatched upstream TLS rejection, simulated camera encrypted RTSP to real FFmpeg MPEG-TS, and WSS microphone bytes to a fixed UDP peer.
- Tests passed on the build host and inside the extracted new AMD64 image filesystem (chroot, not a running Docker container).
- The offline image was assembled from the earlier AMD64 base archive with fresh application files and empty gateway storage, not built by Docker Engine. Container startup with real configuration, named-volume permissions and native Proxmox systemd installation must still be verified on actual Docker/Proxmox hosts. The original GitHub Actions run successfully built and tested both architectures and published the 1.1.0 images. No deployed service was changed in this build; the GitHub Actions workflow verifies both architectures before publishing.
- The relay still serves one configured doorbell, up to two concurrent event connections, one video session, and one talkback session. Production doorbells, physical ring delivery, audio and actual Android external access have not been retested for this server version.

DoorGlance is an independent project and is not affiliated with Ubiquiti.
