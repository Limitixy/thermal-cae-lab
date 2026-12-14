# Publishing guide (Windows)

> **Status: both repositories are live.** Local Git is wired to SSH deploy keys, so a routine update is one `push`.
> Never put a token in a file. This machine uses repository-scoped deploy keys, not PATs.

## Repositories

| Repo | URL | Visibility | Purpose |
|---|---|---|---|
| Public showcase | <https://github.com/Limitixy/thermal-cae-lab> | Public | What a reviewer sees: methods, figures, runnable demos, AutoSim source; portable build on Releases |
| Private archive | <https://github.com/Limitixy/vino-archive> | Private | Raw sources, parameters, analyses, job-search material |

## Routine update (30 seconds)

```powershell
$env:GIT_SSH = 'D:\ZWN\git\usr\bin\ssh.exe'
$git = 'D:\ZWN\git\cmd\git.exe'

# public
& $git -C 'D:\ZWN\其他\github_upload' add -A
& $git -C 'D:\ZWN\其他\github_upload' commit -m "docs: what changed"
& $git -C 'D:\ZWN\其他\github_upload' push

# private
& $git -C 'D:\ZWN\其他\github_private' add -A
& $git -C 'D:\ZWN\其他\github_private' commit -m "update: what changed"
& $git -C 'D:\ZWN\其他\github_private' push
```

`remote` points at `ssh://git@gh-public/...` and `ssh://git@gh-private/...`, matching the two `Host` blocks in `~/.ssh/config` (port 443: this network resets git traffic to `github.com:22` and HTTPS).

## Why not HTTPS

Measured here: `api.github.com` over HTTPS is fine, but `git push` to `github.com:443` is reset (`Recv failure: Connection was reset`), and the OpenSSL backend times out. SSH over 443 with repo deploy keys works. On a new machine, copy the two `Host` blocks and the two key files.

## Web fallback (one or two files)

1. Repo page → **Add file → Upload files**.
2. Drag, then commit.
3. 100 files per upload max; do not push files over 25 MB this way.

## Pre-publish checklist

- [ ] Root README tables and images render on GitHub.
- [ ] Release `v1.1.0` asset `AutoSim-1.1.0-portable.zip` downloads (11.2 MB, sha256 `a6b53a9ce317e1fb…`).
- [ ] `python 01_thermal_topology/topopt/simP_heat.py` runs from a clean clone.
- [ ] CI badge is green on `main`.
- [ ] No personal data: no phone, no real name, no email, no school, no employer.
- [ ] Private repo returns 404 in a logged-out browser.
- [ ] Open the public repo on a phone once; check tables do not overflow.

## Red lines

- No CAD originals, no meshes, no customer names, no internal thresholds, no raw `decisions.jsonl`.
- No tokens in README, issues, or commit messages.
- A private repo is not a vault: truly confidential material stays local or in company Git.
- This repo is a methods portfolio — no resume, no contact details, no personal history.
