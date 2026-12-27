# DoorGlance Gateway 1.2.0

Self-hosted gateway for a compatible [DoorGlance Android client](https://github.com/Vattun/DoorGlance) and UniFi Protect. This is the dedicated server repository. The server is the same Python relay for both native Proxmox LXC and Docker; it forwards doorbell ring events, live video and talkback through authenticated HTTPS/WSS.

**Early server release:** the public DoorGlance Android 1.0.9 APK is Wi-Fi-only. Its local setup QR is not a gateway QR. External access and gateway QR scanning will be enabled in a compatible Android release later. You can install and preflight the server now without opening it to the internet. This release does not change or replace any Android APK.

## Supported Proxmox versions

**Proxmox VE 9.1 or later is required. Proxmox VE 9.0, 8.x and older releases are not supported.** Use an up-to-date supported Proxmox installation. Proxmox VE 9.1 introduced native OCI image imports, so Docker images can be used as LXC application-container templates without installing Docker on the Proxmox host or enabling nesting.

## Choose your deployment

| Method | When to use |
|---|---|
| Proxmox VE 9.1+ — OCI application container (preferred) | Pull the public image directly; private first-run setup, automatic startup and pairing QR. No Docker Engine or nesting. |
| Proxmox VE 9.1+ — Debian system LXC | Alternative for supported Proxmox versions; installs the same gateway with systemd. |
| Docker Compose | Existing Linux Docker host or dedicated VM; public images for `linux/amd64` and `linux/arm64`. |

The gateway requires an enabled UniFi Protect RTSPS stream, a Protect integration API key, network connectivity to the controller and camera, and independently verified Protect certificate fingerprint. A gateway DNS name or IPv4 address is entered at setup; do not hardcode your home network into the package.

Use a separate DMZ address with restricted access to Protect and the chosen camera. Keep WAN forwarding **disabled** until the external-access Android client is ready, the local preflight succeeds, and you deliberately choose to expose the gateway. Do not expose Protect itself via the internet.

## Preferred — Proxmox OCI application container (9.1+ only)

Proxmox VE 9.1 or newer can pull the public gateway image from GitHub Container Registry. Proxmox application-container support is a technology preview; the gateway's OCI startup behavior is covered by automated tests, but a real Proxmox installation and physical doorbell must be verified locally before WAN exposure.

### 1. Import the image

Select **Server View**, expand the Proxmox node, and select the `local` storage (not `local-lvm`). Select **CT Templates → Pull from OCI Registry**. The storage must have the **Container template** content type (`vztmpl`) enabled; check **Datacenter → Storage → local → Edit** if the tab is missing.

| Field | Value |
|---|---|
| Reference | `ghcr.io/vattun/doorglance-gateway` |
| Tag | `1.2.0` |
| Authentication | None (public image) |

### 2. Create and start the container

Select **Create CT**, choose a new unique CT ID and the downloaded OCI template. Use these initial settings:

| Setting | Recommended |
|---|---|
| Container | Unprivileged; nesting disabled |
| CPU | 2 cores |
| RAM | 1 GiB |
| Root disk | 4 GiB |
| Data mount point | `/var/lib/doorglance` on a writable Proxmox-managed volume, 1 GiB, backup enabled |
| Network | Static DMZ IPv4, matching prefix, VLAN/bridge and gateway |
| Start at boot | Enabled |

Check the **Disks/Resources** view for the mount point declared by the OCI image. If it is not created automatically, add it during CT creation (do not create a duplicate). Keep it when updating or replacing the container; it stores the private configuration, TLS keys and app token. No per-installation credentials are embedded in the image. Use restricted firewall access and keep WAN forwarding off.

### 3. First-time setup

Start the CT. An unconfigured image remains running, with **no HTTPS or setup listener**. Its startup log only tells you to use a private shell. From the Proxmox node's **Shell** or an SSH session to the host, enter the new container (replace `CTID` with its unique numeric ID):

```bash
pct enter CTID
doorglance setup
```

If the Proxmox CT Console already opens an interactive container shell you can use `doorglance setup` there instead. The command initializes the mounted directory's permissions, runs as UID/GID 10001, and asks for Protect connection details. It discovers the doorbell and stream, creates the gateway TLS certificate and token, writes configuration atomically, and offers to show a private QR. It never prompts for credentials or prints the QR in unattended startup logs.

For OCI, set the phone-facing HTTPS port to **8443** unless a separate reverse proxy/firewall translation uses a different external port. Unlike Docker Compose, there is no implicit 443-to-8443 host port mapping.

The waiting gateway starts automatically after setup succeeds. The existing public Android release does not accept gateway pairing yet. Run the preflight and display the QR as needed:

```bash
doorglance check
doorglance pair
```

If the preflight reports that the events connection is not ready, wait a few seconds and retry. Exit the administration shell with `exit`. Restarting the CT reuses the saved configuration without prompting again. To display the QR later, run `pct exec CTID -- doorglance pair` from your private Proxmox shell. To back up the container, include its data volume and treat the backup as private.

For PNG export, enter the CT and run `doorglance pair --png /var/lib/doorglance/pairing.png`. From the host, use `umask 077` before copying the private file with `pct pull CTID /var/lib/doorglance/pairing.png /root/doorglance-pairing.png`, restrict the host file to mode 0600, and remove temporary copies when finished. Do not expose the setup or QR on a public web page.

Do not run setup with `--replace` against a running gateway. The OCI entrypoint holds a data-volume lock while serving; use a fresh CT and verified private backup for migration until a dedicated OCI reconfiguration workflow is available. If retaining the data volume across an upgrade, stop the old CT first; never allow two gateways to share a live data volume. Test the new CT on a different IP before replacing a working gateway.

You can remove an unused downloaded template archive from **CT Templates** without removing existing containers created from it; keep an older image if you need to create a rollback/test CT.

## Alternative — Proxmox Debian system LXC (9.1+ only)
1. In Proxmox, download the official Debian 13 standard LXC template.
2. Create a fresh **unprivileged** LXC with a unique ID, a static DMZ IPv4 address, appropriate VLAN and gateway, and automatic start at boot. Suggested initial resources: 1–2 vCPU, 1 GiB RAM, 8 GiB disk. Do not enable privileged mode or nesting merely for DoorGlance.
3. Start it. In its console, as root, clone the server repository (or extract its source archive into `/root/`; use `pct push` if needed). **Do not run the installer on the Proxmox host!**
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

## Option B — Docker Compose
Clone this repository or extract its GitHub source archive and enter the repository directory on a Linux host with Docker Engine and Compose v2. Use a dedicated VM or Docker host with a DMZ-facing address. Do not install Docker on the Proxmox host itself!

Create a private local `.env` file. Enter the actual host's DMZ IPv4 address. The published host port defaults to 443; change it if that port is in use. The internal container port stays 8443.

```bash
read -rp 'Docker host DMZ IPv4 address: ' bind_ip
umask 077
printf 'DOORGLANCE_BIND_IP=%s\nDOORGLANCE_HOST_PORT=443\n' "$bind_ip" > .env
```

### B1 — Use GitHub Container Registry (recommended)

The public multi-architecture image is `ghcr.io/vattun/doorglance-gateway:1.2.0`. Use the versioned tag for reproducible deployments.

```bash
docker compose pull gateway
```

### B2 — Build from source (AMD64 or ARM64)

```bash
printf 'DOORGLANCE_IMAGE=doorglance-gateway:1.2.0\n' >> .env
docker compose -f compose.yaml -f compose.build.yaml build --pull gateway
```

### Complete the Docker setup (all methods)
```bash
docker compose run --rm --no-deps gateway setup
docker compose up -d --no-build --pull never
docker compose exec gateway check
docker compose exec gateway pair
```

The named data volume stores the configuration and TLS key; it survives container restarts and image changes. If started before configuration, the image waits without listening on the network; use the interactive setup command above. The Compose service runs as UID/GID 10001, uses a read-only root filesystem, drops Linux capabilities, and restarts unless stopped. Never run `docker compose down -v` unless you intend to delete the gateway configuration and credentials.

## Interactive setup
Setup will prompt for:

- Protect controller IPv4 address (reachable **from the gateway**).
- Phone-facing gateway DNS/IPv4 address and HTTPS port (enter the address and port you want the future phone client to use, not the internal Docker port).
- The independently verified Protect certificate SHA-256. The server displays observed fingerprints for comparison; verify them through a trusted channel before entering one. This gateway currently expects the same verified certificate on Protect ports 443 and 7441; if they differ, setup stops safely rather than disabling verification.
- Protect API key (hidden input).
- Camera selection, if more than one supported doorbell is available; exactly one recognized doorbell is automatically selected using its Protect name.
- Verify the doorbell camera's IPv4 address and talkback UDP port. The IP is prefilled when available; the usual UDP port is 7004, but check your device/API response.

It automatically discovers a supported RTSPS stream, chooses a preferred quality (medium, then low, then high), generates a private random app token and per-installation gateway TLS certificate and starts the service automatically (Proxmox OCI or system LXC) or allows you to start the service (Docker). No home IP, token, controller certificate, fingerprint, camera ID or stream token is embedded. The system CA bundle in Debian contains only public trust roots.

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
| Local admin / future Android client | Gateway | TCP configured HTTPS listener (8443 for native OCI; 443 by default on system LXC or Docker host) |
| Gateway | DNS/NTP/package registries | As needed, restricted by your policy |

Allow established/related return traffic in your firewall, not arbitrary new DMZ-to-Internal traffic. Keep WAN forwarding off for now. When external access is ready, expose only the gateway's HTTPS listener, never raw RTSPS, Protect API, SSH or camera UDP from WAN. An HTTPS service on the public internet is still an attack surface; keep dependencies updated and restrict sources where possible.

## Service administration

Proxmox OCI (private CT shell):

```bash
doorglance version
doorglance check
doorglance pair
```

System LXC:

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
3. The workflow tests AMD64 and ARM64 and publishes the versioned runtime image and `:latest` using GitHub's built-in `GITHUB_TOKEN` with package-write permission. After success it creates a `gateway-v<version>` tag on that commit, never replacing an existing different tag. Tags alone do not trigger publication. Never overwrite an existing version solely to migrate the repository. Future releases must increment VERSION, image labels and compose tags together. No personal access token or camera credentials are used.
4. In GitHub Packages, verify the publishing result and set the container package visibility to **Public** if intended. Verify it lists both `linux/amd64` and `linux/arm64`. After that, users can pull it without GitHub login.
5. Create a separate release with the source ZIP and installation instructions. The fresh multi-architecture registry image is the preferred distribution. Do not upload any paired snapshot, TLS keys, tokens, DNS settings, pairing exports or personal camera details.

DoorGlance is an independent project and is not affiliated with Ubiquiti.
