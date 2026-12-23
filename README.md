<p align="center">
  <img src="docs/assets/caddybuddy-logo-light.svg#gh-light-mode-only" width="400" alt="CaddyBuddy logo">
  <img src="docs/assets/caddybuddy-logo-dark.svg#gh-dark-mode-only" width="400" alt="CaddyBuddy logo">
</p>

<h2 align="center">A lightweight GUI for Caddy Web Server with Certificate Management</h2>

<p align="center">
  <a href="https://github.com/Gill-Bates/caddybuddy/releases"><img src="https://img.shields.io/github/v/release/Gill-Bates/caddybuddy?logo=github&logoColor=white" alt="GitHub Release"></a>
  <a href="https://hub.docker.com/r/giiibates/caddybuddy"><img src="https://img.shields.io/docker/pulls/giiibates/caddybuddy?logo=docker&logoColor=white" alt="Docker Pulls"></a>
  <a href="https://hub.docker.com/r/giiibates/caddybuddy"><img src="https://img.shields.io/badge/Platform-linux%2Famd64%20%7C%20linux%2Farm64-lightgrey?logo=linux&logoColor=white" alt="Supported Platforms"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MPL%202.0-green.svg" alt="License"></a>
</p>

<p align="center">
  <a href="https://gill-bates.github.io/caddybuddy/getting-started/quick-start/"><img src="https://img.shields.io/badge/Quick%20Start-168B75?style=for-the-badge&logo=docker&logoColor=white" alt="Quick Start"></a>
  <a href="https://gill-bates.github.io/caddybuddy/"><img src="https://img.shields.io/badge/Documentation-34495E?style=for-the-badge&logo=readthedocs&logoColor=white" alt="Documentation"></a>
  <a href="https://gill-bates.github.io/caddybuddy/changelog/"><img src="https://img.shields.io/badge/Changelog-34495E?style=for-the-badge&logo=keepachangelog&logoColor=white" alt="Changelog"></a>
</p>

## Screenshots

<p align="center">
  <img src=".github/img/screen_2.jpeg" alt="CaddyBuddy dashboard" width="800"><br>
  <em>Dashboard — Caddy status, sites, and certificates at a glance.</em>
</p>

<details>
  <summary align="center"><b>More screenshots</b></summary>
  <br>
  <p align="center">
    <img src=".github/img/screen_1.jpeg" alt="CaddyBuddy sign-in screen" width="800"><br>
    <em>Sign in — password, passkey, and optional two-factor authentication.</em>
  </p>
  <p align="center">
    <img src=".github/img/screen_3.jpeg" alt="CaddyBuddy SSL Labs rank history" width="800"><br>
    <em>SSL Labs — grade history per scanned domain.</em>
  </p>
</details>

---

## ✨ Features

| Category | Highlights |
|---|---|
| **Onboarding** | Guided first run that verifies the Caddy Admin API and makes CaddyBuddy the configuration manager |
| **Sites** | Create, validate, enable, disable, and deploy site blocks with one or more domains; per-site maintenance mode with an editable maintenance page |
| **Caddyfile** | Editor for the managed configuration with syntax validation and deployment through the Admin API |
| **Certificates** | Certificate state and remaining validity per domain, with renewal actions |
| **SSL Labs** | Assessments on demand or on a weekly or monthly schedule, with grade history |
| **Security** | CSRF protection, invisible anti-bot checks, bounded rate limiting, passkeys (WebAuthn), optional TOTP or email-PIN authentication, and constrained private Caddy Admin API targets |

---

## 🚀 Getting Started

```bash
export SECRET_KEY="$(head -c 32 /dev/urandom | base64)"
docker compose -f docker/docker-compose.yaml up -d
```

The Compose file mounts `/etc/caddy/Caddyfile` and Caddy's certificate storage `/var/lib/caddy/.local/share/caddy`; both must exist on the host before the start, see the [Quick Start](https://gill-bates.github.io/caddybuddy/getting-started/quick-start/).

Generate the secret once and store it safely. Reuse it with the existing data directory: unless a separate password pepper is configured, it also protects passwords, second-factor material and stored SMTP credentials. Changing it can lock existing users out.

Open `http://127.0.0.1:8000`, create the initial administrator account, and complete the onboarding wizard. After onboarding, CaddyBuddy owns the active Caddy configuration; do not edit the managed Caddyfile with another tool at the same time.

For installation, configuration, and operation, see the **[Documentation](https://gill-bates.github.io/caddybuddy/)**. Images are published on [Docker Hub](https://hub.docker.com/r/giiibates/caddybuddy).

---

## License

CaddyBuddy is released under the [Mozilla Public License 2.0](LICENSE). The Docker image also contains
proprietary `gillbates-*` libraries as compiled modules: personal, non-commercial use as part of the
image is allowed, any commercial use needs prior written permission from the copyright holder.

<p align="center">
  <a href="https://www.buymeacoffee.com/tnsteinerx">
    <img src="https://img.buymeacoffee.com/button-api/?text=Buy%20me%20a%20beer&emoji=%F0%9F%8D%BA&slug=tnsteinerx&button_colour=FFDD00&font_colour=000000&font_family=Cookie&outline_colour=000000&coffee_colour=ffffff" alt="Buy Me A Coffee">
  </a>
</p>
