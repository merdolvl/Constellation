# How it works

Constellation is a website made of plain files on GitHub Pages: free, always on, and served over HTTPS. There is no
program running on a server. GitHub builds the files from this repository whenever something is merged.

## What is on the website

| Address | What it is |
|---|---|
| `/` and `/packages/<name>/` | The packages, searchable, and a page for each one. |
| `/native/index.db` | The package list that `star` and the App Center read. |
| `/native/<name>-<version>.vpk` | The packages. |
| `/native/<name>.png` | Their icons, which the App Center shows before an app is installed. |
| `/api/packages.json` | The same list as JSON, for other programs. |

## StellarOS's side

`star`, the package manager, reads its servers from `/etc/vivapp.conf`:

```ini
AllowedHost = merdolvl.github.io
Server      = https://merdolvl.github.io/Constellation/native
Fallback    = file:///usr/share/vivapp/repo
```

- `sudo star -Sy` downloads the package list from `Server`, together with the icons that are new or changed. The App Center's "Refresh" button runs the same command, and so does every installation from the App Center.
- When Constellation cannot be reached, because the computer is offline or the site is not there, `star` takes the list of the packages that came with StellarOS (`Fallback`) and says so. Everything on that list installs without a network.
- `star` installs each package from the server its list came from.

Updates work the same way. A package whose version in the list is newer than the installed one shows up in the App
Center under Updates, and `sudo star -Syu` updates everything.

## What is checked

- `star` contacts one server only: `AllowedHost`. The kernel refuses every other host too.
- The connection is HTTPS, and the server's certificate is checked against the root certificates StellarOS has.
- Every package is checked against the SHA-256 in the list before it is unpacked. A package that differs is refused and deleted.
- Every icon is checked against its SHA-256 too.
- The files a recipe downloads, such as Spotify's or Arch Linux's, come only from the servers in `SourceHosts`. Each one is checked with its own SHA-256.
- A package can only write below `/`. Paths with `..`, and links that lead out of the system, are refused.

## The package list

`index.db` is text. Each package is a group of `key=value` lines, and the groups are separated by an empty line:

| Key | Meaning |
|---|---|
| `name`, `version` | The package. |
| `title`, `desc`, `category` | What the App Center shows. |
| `depends` | Other packages it needs. |
| `file`, `size`, `sha256` | The package file, its size in bytes and its SHA-256. |
| `kind`, `arch` | `native` and `x86_64`. |
| `appid` | The app's folder in `/usr/share/applications`, if the package is an app. |
| `permissions` | What a Linux app asks for. |
| `icon`, `iconsha256` | The icon's file next to the list, and its SHA-256. |

## The package file (.vpk)

The file starts with the line `VPK1`. Then come its entries:

- `D <path>` is a folder.
- `F <size> <path>` is a file, followed by its bytes and a line break.
- `X <size> <path>` is the same for a file that can be run.
- `L <size> <path>` is a symbolic link, followed by its target.

`E` ends the archive. The first entry is `.PKGINFO`, with the name and version. A recipe comes next, as `.SOURCES`:
the downloads `star` makes when it installs the package. A copy of the recipe stays in `/usr/share/vivapp/sources/`, so
that you can see where the files came from.

## How the website is built

`.github/workflows/pages.yml` runs `python3 tools/build.py` on every push to `main` and publishes `_site/` on GitHub
Pages. `.github/workflows/check.yml` runs the same build for every pull request, without publishing it. A package with
a mistake therefore cannot be merged unnoticed.

StellarOS's own packages are made in StellarOS's repository. `python3 tools/import_stellaros.py <StellarOS checkout>
--update` copies new versions of them here.
