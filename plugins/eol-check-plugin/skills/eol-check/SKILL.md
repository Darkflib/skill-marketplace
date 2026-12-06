---
name: eol-check
description: Check whether software, runtimes, operating systems, databases, cloud services or hardware devices are end-of-life, security-only, or nearing EOL, using the endoflife.date API. Use when the user asks "is X EOL?", "when does X lose support?", wants an EOL/support-lifecycle audit of a repo, Dockerfile base images, runtime pins (.nvmrc, .python-version, .tool-versions, go.mod), Kubernetes/OS/DB versions, or a fleet of devices (iPhone, Pixel, laptops, firewalls). Not for bumping lockfile dependencies or GitHub Actions versions (use current-github-action-versions for those).
---

# EOL check (endoflife.date)

Look up the support state of a product version against <https://endoflife.date/api/v1/products/>,
and report it with dates and a source link. This is about **platform lifecycle** (is Node 18 /
Ubuntu 20.04 / PostgreSQL 12 / iPhone XS still supported?), not "is there a newer package
version" — leave lockfiles, Renovate/Dependabot and Actions pins to their own tooling.

Verified on 2026-12-06 against API schema 1.2.1 (490 products).

## Helper script

`scripts/eol.py` (stdlib Python 3, no deps), in this skill's base directory. Run it as
`python3 <skill-dir>/scripts/eol.py ...`. The examples below shorten that to `eol.py`.

```bash
eol.py search postgres                       # find the product slug
eol.py check python 3.9.18 3.12              # specific versions
eol.py check nodejs                          # every release cycle of a product
eol.py check -f versions.txt                 # batch: "product version" per line, # comments
eol.py check ubuntu 20.04 --warn-days 365    # widen the "EOL soon" window (default 180)
eol.py check kubernetes 1.29 --json          # machine-readable
```

Product arguments accept the slug, an alias or the label (`node` → `nodejs`, `k8s` →
`kubernetes`). Versions are matched to a release cycle by exact name/codename/label first,
then the longest dotted prefix (`3.9.18` → `3.9`, `v18.19.0` → `18`, `22.04.3` → `22.04`).
Unknown products print suggestions; unmatched versions print the available cycles.

Statuses, worst first (exit code in brackets, highest wins):

| status | meaning |
| --- | --- |
| `eol` [2] | `isEol` true: no more support, including security fixes |
| `security-only` [1] | `isEoas` true: active support ended, security fixes only |
| `eol-soon` [1] | `eolFrom` within `--warn-days` |
| `discontinued` [1] | device/hardware no longer sold, still supported |
| `lts` / `supported` [0] | maintained |
| `unknown` [3] | product or version could not be resolved |

`behind latest patch` in the note means the given version is not the cycle's newest patch —
worth mentioning, but it's a patching issue, not a lifecycle one.

## Workflow

1. **Collect what to check.** If the user named products and versions, use them. For a repo
   audit, gather pins from the obvious places and note the file for each:
   - Runtimes: `.nvmrc`, `.node-version`, `.python-version`, `.tool-versions`, `.ruby-version`,
     `go.mod` (`go` directive), `engines` in `package.json`, `requires-python` in `pyproject.toml`,
     `<TargetFramework>` in `.csproj`, `java.version`/toolchain in Maven/Gradle.
   - Images: `FROM` in Dockerfiles, `image:` in compose files and Kubernetes manifests/Helm
     values, `Image=` in Podman quadlet `.container` units (`git grep -hE '^\s*Image\s*='`).
     Read the tag, ignoring any `@sha256:` digest: `python:3.10-slim` → python 3.10,
     `node:18-alpine` → nodejs 18, `postgres:18-trixie` → postgresql 18 **and** debian 13,
     `debian:bullseye` → debian 11. Your own images (tagged by git sha) have no lifecycle here,
     so skip them. Their base images are in their own repos' Dockerfiles.
   - Floating major tags (`redis:7`) resolve to the newest matching cycle (7.4), and the note
     says so. Say that to the user too: the tag only stays supported if the image gets re-pulled.
   - Infra: Kubernetes versions in Terraform/Helm/EKS/GKE configs, DB engine versions
     (`engine_version` for RDS, `postgres:13` images), Terraform `required_version`.
   - CI matrices (runtime versions under `strategy.matrix`) — but not the `uses:` action pins.
   For devices, take model names as given (`iphone xs`, `pixel 6`); search the product first
   since device cycles use model names, not numbers.
2. **Resolve slugs** with `search` when unsure. Cloud-managed variants are separate products
   (`amazon-eks`, `azure-kubernetes-service`, `amazon-rds-postgresql`, `google-kubernetes-engine`)
   and often have different dates from upstream — pick the one the user actually runs.
3. **Run `check`**, batching via `-f -` with a heredoc when there are several items.
4. **Report** a short table: item, where it came from, cycle, status, key date, recommended
   target (the newest supported cycle, or the newest LTS where the product has LTS). Lead with
   anything `eol` or `security-only`. Link `https://endoflife.date/<slug>` for each product.
   Use the product's own wording where it differs — `labels` in `--json` output gives the
   product's names for phases (e.g. Python calls the post-`eoas` phase "Security Support").

## Caveats

- If a version doesn't map cleanly (distro-patched builds, vendor forks like RHEL's
  backported Python, Amazon Linux-bundled runtimes), say so instead of forcing a match: the
  vendor's lifecycle may differ from upstream. Check whether a vendor product exists (`search`).
- Plenty of tools aren't tracked (e.g. SigNoz, Umami, Gatus, restic, 1Password Connect,
  Apprise). If `search` finds nothing, list them as "not on endoflife.date" in the report
  rather than dropping them silently.
- `eolFrom` can be null (no announced date) — that is "no date yet", not "supported forever".
- endoflife.date is community-maintained; for compliance-grade answers, cite the
  `releasePolicy` link from the product (`curl -s https://endoflife.date/api/v1/products/<slug>`
  → `result.links.releasePolicy`).
- Raw API if the script doesn't cover something: `/products`, `/products/<slug>`,
  `/products/<slug>/releases/<cycle>`, `/products/<slug>/releases/latest`,
  `/categories/<cat>`, `/tags/<tag>`, `/identifiers/purl` (purl → product mapping).
