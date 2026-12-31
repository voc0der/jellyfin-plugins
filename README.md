# Jellyfin Plugins

<p align="center">
  <a href="https://github.com/voc0der/jellyfin-plugins">
    <img src="https://img.shields.io/badge/since-08%2F24%2F2026-2563EB?style=flat-square&logo=github&logoColor=white" alt="Since" />
  </a>
  <a href="https://github.com/voc0der/jellyfin-plugins/blob/main/manifest.json">
    <img src="https://img.shields.io/badge/dynamic/regex?url=https%3A%2F%2Fraw.githubusercontent.com%2Fvoc0der%2Fjellyfin-plugins%2Fmain%2Fmanifest.json&search=%22targetAbi%22%3A%5Cs*%22(%5Cd%2B%5C.%5Cd%2B)&replace=%241%2B&label=jellyfin&color=AA5CC3&style=flat-square&logo=jellyfin" alt="Jellyfin Version" />
  </a>
  <a href="https://github.com/voc0der/jellyfin-plugins/blob/main/CONTRIBUTING.md#test-coverage">
    <img src="https://img.shields.io/badge/coverage-100%25-brightgreen?style=flat-square&logo=gnubash&logoColor=white" alt="Coverage" />
  </a>
  <a href="https://github.com/voc0der/jellyfin-plugins/actions/workflows/codeql.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/voc0der/jellyfin-plugins/codeql.yml?branch=main&label=codeql&style=flat-square&logo=githubactions" alt="CodeQL" />
  </a>
  <a href="https://github.com/voc0der/jellyfin-plugins/issues">
    <img src="https://img.shields.io/github/issues/voc0der/jellyfin-plugins?color=DAA520&style=flat-square&logo=github" alt="Issues" />
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/github/license/voc0der/jellyfin-plugins?label=&color=97CA00&style=flat-square&logo=opensourceinitiative" alt="License" />
  </a>
</p>

This repository combines the release catalogues for voc0der's Jellyfin plugins into
one repository URL:

```text
https://raw.githubusercontent.com/voc0der/jellyfin-plugins/main/manifest.json
```

Add that URL under **Dashboard > Plugins > Repositories** in Jellyfin.

> [!WARNING]
> Do not use this in conjunction with individual plugin manifests.

## Plugins

<!-- BEGIN PLUGIN TABLE -->

| Plugin | What it does | Latest | Jellyfin |
| --- | --- | --- | --- |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-arr-calendar/main/icon.png" alt="" width="20" align="top"> [Arr Calendar](https://github.com/voc0der/jellyfin-plugin-arr-calendar) | Sonarr and Radarr calendars, together, inside Jellyfin | [1.0.0.10](https://github.com/voc0der/jellyfin-plugin-arr-calendar/releases/tag/1.0.0.10) | 12+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-imdb-ratings/main/icon.png" alt="" width="20" align="top"> [IMDb Ratings](https://github.com/voc0der/jellyfin-plugin-imdb-ratings) | Scheduled task that keeps Jellyfin community ratings in sync with IMDb | [1.0.0.25](https://github.com/voc0der/jellyfin-plugin-imdb-ratings/releases/tag/1.0.0.25) | 12+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-lockdown/main/icon.png" alt="" width="20" align="top"> [Lockdown](https://github.com/voc0der/jellyfin-plugin-lockdown) | Authentication for the endpoints Jellyfin leaves open | [1.0.0.3](https://github.com/voc0der/jellyfin-plugin-lockdown/releases/tag/1.0.0.3) | 12.4+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-restore-userdata-after-move/main/icon.png" alt="" width="20" align="top"> [Restore User Data After Move](https://github.com/voc0der/jellyfin-plugin-restore-userdata-after-move) | Recovers user data Jellyfin stranded when media paths changed | [1.0.0.37](https://github.com/voc0der/jellyfin-plugin-restore-userdata-after-move/releases/tag/1.0.0.37) | 12.4+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-seerr-integration/main/icon.png" alt="" width="20" align="top"> [Seerr Integration](https://github.com/voc0der/jellyfin-plugin-seerr-integration) | Discover and request movies and series from Seerr inside Jellyfin | [1.0.0.8](https://github.com/voc0der/jellyfin-plugin-seerr-integration/releases/tag/1.0.0.8) | 12+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-seerr-proxy/main/icon.png" alt="" width="20" align="top"> [Seerr Proxy](https://github.com/voc0der/jellyfin-plugin-seerr-proxy) | Proxy Seerr API calls through Jellyfin authentication | [1.0.0.18](https://github.com/voc0der/jellyfin-plugin-seerr-proxy/releases/tag/1.0.0.18) | 12.4+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-session-provisioning/main/icon.png" alt="" width="20" align="top"> [Session Provisioning](https://github.com/voc0der/jellyfin-plugin-session-provisioning) | Admin-authorized session provisioning for Jellyfin users | [1.0.0.7](https://github.com/voc0der/jellyfin-plugin-session-provisioning/releases/tag/1.0.0.7) | 12.4+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-sso/main/icon.png" alt="" width="20" align="top"> [SSO Authentication](https://github.com/voc0der/jellyfin-plugin-sso) | Sign in to Jellyfin with OpenID Connect or SAML | [1.0.0.7](https://github.com/voc0der/jellyfin-plugin-sso/releases/tag/1.0.0.7) | 12+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-torrent-throttle/main/icon.png" alt="" width="20" align="top"> [Torrent Throttle](https://github.com/voc0der/jellyfin-plugin-torrent-throttle) | Reserve bandwidth for remote playback by adjusting torrent speed limits. | [1.0.0.7](https://github.com/voc0der/jellyfin-plugin-torrent-throttle/releases/tag/1.0.0.7) | 12+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-transcode-guard/main/icon.png" alt="" width="20" align="top"> [Transcode Guard](https://github.com/voc0der/jellyfin-plugin-transcode-guard) | Smart transcoding monitor that only alerts for format/codec incompatibility | [1.0.1.66](https://github.com/voc0der/jellyfin-plugin-transcode-guard/releases/tag/1.0.1.66) | 12+ |
| <img src="https://raw.githubusercontent.com/voc0der/jellyfin-plugin-ytdl-material/main/icon.png" alt="" width="20" align="top"> [ytdl-material](https://github.com/voc0der/jellyfin-plugin-ytdl-material) | Your ytdl-material library, inside Jellyfin | [1.0.0.10](https://github.com/voc0der/jellyfin-plugin-ytdl-material/releases/tag/1.0.0.10) | 12+ |

<!-- END PLUGIN TABLE -->

Each plugin remains independently built, released, and maintained in its own GitHub
repository.

The shared [icon design prompts and asset map](docs/plugin-icons/README.md) are
preserved here for future artwork updates.
