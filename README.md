# Constellation

The package repository and app website of **StellarOS**: the apps the App Center shows, and the packages `star`
installs. It works like the AUR of Arch Linux. Anyone can add a package with a pull request, a check builds it straight
away, and a maintainer reviews it.

Website: https://merdolvl.github.io/Constellation/

## In StellarOS

There is nothing to set up. The App Center and `star` fetch the list from Constellation:

```sh
sudo star -Sy            # refresh the list (the App Center's "Refresh" button)
star -Ss browser         # search it
sudo star -S notes       # install a package
sudo star -Syu           # update everything
```

When Constellation cannot be reached, StellarOS uses the packages that came with it.

## This repository

| Path | What it is |
|---|---|
| `packages/<id>/` | The packages: one folder each, in StellarOS's package format. |
| `tools/build.py` | Checks every package and builds the website with the packages and the package list into `_site/`. |
| `tools/import_stellaros.py` | Copies StellarOS's own packages here from a StellarOS checkout. |
| `site/` | The website's style sheet, script and icon. |
| `.github/workflows/` | Builds and publishes the website on every push to `main`, and checks every pull request. |
| `CONTRIBUTING.md` | How to add a package. It is the website's "Add a package" page. |
| `docs/HOW-IT-WORKS.md` | How StellarOS fetches and checks the packages. It is the website's "How it works" page. |

To build the website on your own computer you need Python 3.8 or newer:

```sh
python3 tools/build.py
python3 -m http.server --directory _site --bind 127.0.0.1 8000     # then open http://127.0.0.1:8000/
```

## Licences

Each package keeps the licence of what it holds. The Linux apps only name the vendor's own files: those are never in
this repository. A program under the GPL is published here only together with its source code.
