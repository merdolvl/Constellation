# Adding a package to Constellation

Constellation is the package repository of StellarOS. Anyone with a GitHub account can add a package, as in the AUR of
Arch Linux. A package is a folder in `packages/`. You add or change one with a pull request:

- a check builds it straight away and tells you what is wrong;
- a maintainer reviews it;
- once it is merged, the website and the package list are rebuilt.

StellarOS sees the package the next time it refreshes its list. That happens when you press "Refresh" in the App Center,
when you install something, or with `sudo star -Sy`.

## Steps

1. Fork this repository on GitHub and clone your fork.
2. Make a folder `packages/<id>/`. The id uses lower-case letters, digits and `_`, for example `hello_app`. It becomes the app's folder in StellarOS, `/usr/share/applications/<id>/`, so it cannot change later.
3. Put the package's files in it (below).
4. Run `python3 tools/build.py`. It needs Python 3.8 or newer and nothing else. It checks every package and builds the website into `_site/`. Open `_site/index.html` in a browser to see your package's page.
5. Try it in StellarOS (below).
6. Commit, push and open a pull request. The template asks what you tested.

## Three kinds of package

### A Linux app

Two files: `app.vapp` and `icon.png`. The manifest says everything:

- where the vendor's files come from;
- how the app starts;
- what it may do.

The vendor's files are never in the package. When the app is installed, `star` fetches them from the vendor's official
servers and checks each one with SHA-256. Spotify, Discord, Chromium and Google Chrome work this way: look at
[packages/spotify_client/app.vapp](https://github.com/merdolvl/Constellation/blob/main/packages/spotify_client/app.vapp)
for one that works. The shape of the file:

```ini
# the package
package=hello
version=1.0-1
depends=linux-runtime
summary=What it is, in one line - and how much it downloads (about 20 MB)

# the app
name=Hello
description=One line under the name
category=Utilities
icon=/usr/share/icons/hicolor/128x128/apps/hello.png
linux=/usr/bin/hello
permissions=network downloads
data=.config/hello

# the vendor's files
download=pkg hello 2.12.2-1 x86_64 <its sha256>
take=hello usr/bin/hello
take=hello usr/share/icons/hicolor/128x128/apps/hello.png
```

### A program built for StellarOS

Five things:

- `package.conf`;
- `app.vapp`;
- `icon.png`;
- the program itself (`exec=` in `app.vapp`);
- data files in `res/`, if it has any.

Constellation cannot build StellarOS programs yet. The folder holds the program built with StellarOS's tools, and
`source=` in `package.conf` points at the source code it was built from: a program from the community is not merged
without it. The Calculator, Mines and Notes come this way; they are StellarOS's own apps, whose source code is not
public yet.

A program that uses code under the GPL (or another licence that asks for it) can only be published together with its
source code, so `source=` must lead to all of it.

### A system package

`package.conf` with a recipe (`sources=`, a file in the folder), and files below `root/` if it brings its own. For
example, `linux_runtime` takes Arch Linux's packages for the libraries Linux programs need.

## package.conf

| Key | Meaning |
|---|---|
| `name` | The package's name, as `star -S` and the App Center use it: lower-case letters, digits and `+ . _ -`. Required. |
| `version` | Its version, for example `1.2.0` or `2.4-1`. Every change of what gets installed needs a new version. Required. |
| `title` | The name the App Center shows. Required. |
| `desc` | One line about it. Say how much it downloads when it is installed. Required. |
| `category` | `Games`, `Internet`, `Multimedia`, `Music`, `Office`, `System`, `Utilities`, `Graphics`, `Development` or `Education`. Required. |
| `depends` | Other packages it needs, separated by spaces. They must be in Constellation. |
| `sources` | A recipe in the folder: what `star` downloads when it installs the package. |
| `source` | Where the source code is (`https://...`). Needed for a program built for StellarOS. |

## app.vapp

The manifest of the app, the same file StellarOS's own apps have. These are the keys most packages need.

| Key | Meaning |
|---|---|
| `package`, `version`, `summary`, `depends` | A Linux app only: the package's name, version, text and dependencies. Without a `depends=` line it is `linux-runtime`. |
| `name`, `description` | The name in the start menu and the line under it. `name.de=` and `description.de=` are the same in German. |
| `category` | As in `package.conf`. |
| `icon` | Where the icon is once the app is installed. |
| `exec` | A program built for StellarOS: its file in the folder. |
| `linux` | A Linux app: the program and its first arguments. This line makes the manifest a Linux app. |
| `permissions` | What a Linux app asks for: `network`, `microphone`, `downloads`, `files`. The user can switch each one off. |
| `data` | A Linux app's own folders in the home folder (at most 8). |
| `opens`, `urls` | The file types (`opens=pdf`) and links (`urls=http https`) it opens. |
| `unfinished` | The app does not work yet. The package stays off the website and out of the App Center. |

## The recipe: the vendor's files

| Line | Meaning |
|---|---|
| `download=pkg <name> <version> <arch> <sha256>` | An Arch Linux package from archive.archlinux.org, pinned to that version and its SHA-256. |
| `download=deb <name> <base> <index> <package>` | A package from a vendor's Debian repository. `star` reads the index over HTTPS; the index names the file and its SHA-256. |
| `download=url <name> <url> <sha256>` | A vendor's own download, pinned to its SHA-256: a `.deb`, `.tar.zst`, `.tar.xz` or `.tar.gz`. |
| `take=<name> <path>` | A file, link or folder of that download, installed at the same path. |
| `link=<path> <target>` | A symbolic link of its own. |

In a `sources=` file of a system package the lines are the same without `download=`, and with spaces instead of `=`:
`pkg ...`, `take <name> <path>`.

For now `star` downloads only from archive.archlinux.org, dl.google.com and repository.spotify.com: `SourceHosts` in
StellarOS's `/etc/vivapp.conf`, which the kernel enforces too. A package that needs another server needs that server
added to StellarOS first: open an issue.

## Trying it in StellarOS

Serve the site you built and point a StellarOS virtual machine at it. QEMU's address for your computer is `10.0.2.2`.

```sh
python3 tools/build.py
python3 -m http.server --directory _site --bind 127.0.0.1 8000
```

In StellarOS, change these two lines in `/etc/vivapp.conf` (`sudo nano /etc/vivapp.conf`), then install your package:

```ini
AllowedHost = 10.0.2.2
Server      = http://10.0.2.2:8000/native
```

```sh
sudo star -Sy hello
```

Put the two lines back afterwards: `AllowedHost = merdolvl.github.io` and
`Server = https://merdolvl.github.io/Constellation/native`.

## Rules

1. It must work. No placeholders or pretend apps. Say in the pull request what you tried in StellarOS.
2. The vendor's files are never in the package. A recipe takes them from the vendor's official servers, pinned with SHA-256 or read from the vendor's own index over HTTPS.
3. A program built for StellarOS comes with `source=`. Its source code must be public, under a licence that allows passing the program on.
4. Name the package after what it is. Do not pretend to be someone else's official package. A package may carry a company's name when it installs that company's own files: Google Chrome takes Google's package.
5. Every change to what gets installed needs a new `version=`. Otherwise computers that have the package do not see the update.
6. Files below `root/` can go anywhere in the system, so they get a closer review. A few places are refused: the package manager's own files, the accounts and the boot files.
7. A package file is at most 95 MB. GitHub Pages serves files up to 100 MB.

## What the check tests

`tools/build.py` refuses a package, with a message saying why, when:

- a required key is missing, or a name, version or category is not one StellarOS accepts;
- a dependency is not in Constellation, or the dependencies go round in a loop;
- the program `exec=` names is missing, or `icon.png` is not a PNG picture;
- a recipe line is one `star` does not know, a SHA-256 is not 64 hex digits, or a server is not one `star` may use;
- a path is too long for `star`, a file is a symbolic link, or `root/` writes to a refused place;
- two packages have the same name.

It builds each package byte for byte as StellarOS's own `tools/build/mkrepo.sh` does.

## Maintainers, problems and removals

- `.github/CODEOWNERS` names who looks after each package. GitHub asks them to review every change to it, and the package's page shows them. Add a line for your package if you will look after it.
- Each package's page has a link to report a problem. It opens an issue here.
- To take a package out, send a pull request that deletes its folder. Computers that have it keep it until it is removed there with `sudo star -R <name>`.

See [How it works](docs/HOW-IT-WORKS.md) for how StellarOS fetches and checks the packages.
