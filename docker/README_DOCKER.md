![CaddyBuddy logo](https://raw.githubusercontent.com/Gill-Bates/caddybuddy/main/app/static/img/caddybuddy_1c.svg)

# CaddyBuddy in Docker

Web interface for managing a single Caddy installation, built for `linux/amd64` and `linux/arm64`. Create and deploy sites, edit and validate the Caddyfile, watch certificates and run scheduled SSL Labs assessments. Sign-in supports passwords, passkeys, TOTP and email codes configured in Settings.

> **Security:** Publish the port on `127.0.0.1` and keep the Caddy Admin API on a private network. A port without a host address is reachable from the whole network.

## Get started

Follow the [Quick Start](https://gill-bates.github.io/caddybuddy/getting-started/quick-start/): it generates `SECRET_KEY` (CaddyBuddy refuses to start without it), mounts your Caddyfile, the certificate storage and `/app/data` and starts the container. The Caddyfile and the certificate directory must exist before the first start.

The web interface is then available at `http://127.0.0.1:8000`. Create the admin account in the browser on the first visit.

## Tags

| Tag | Use it for |
| --- | --- |
| `latest` | Following the newest CaddyBuddy release |
| `<version>`, for example `1.6.2` | The newest release only: older version tags are removed after each stable release |

## Links

- [Documentation: configuration, reverse proxies, security and troubleshooting](https://gill-bates.github.io/caddybuddy/)
- [Docker Compose file](https://github.com/Gill-Bates/caddybuddy/blob/main/docker/docker-compose.yaml)
- [Releases](https://github.com/Gill-Bates/caddybuddy/releases)
- [Source repository](https://github.com/Gill-Bates/caddybuddy)

## License

CaddyBuddy is released under the [Mozilla Public License 2.0](https://github.com/Gill-Bates/caddybuddy/blob/main/LICENSE).

The image also contains proprietary `gillbates-*` libraries as compiled modules. Their Gill-Bates Proprietary Non-Commercial Software License permits personal, non-commercial use as part of this image; commercial use needs prior written permission. Each package's license ships in its `*.dist-info/licenses` directory.

[![Buy Me A Beer](https://img.buymeacoffee.com/button-api/?text=Buy%20me%20a%20beer&emoji=%F0%9F%8D%BA&slug=tnsteinerx&button_colour=FFDD00&font_colour=000000&font_family=Cookie&outline_colour=000000&coffee_colour=ffffff)](https://www.buymeacoffee.com/tnsteinerx)
