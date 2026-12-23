#!/usr/bin/env python3
"""
Constellation - the package repository and app website of StellarOS.

    python3 tools/build.py [--out _site] [--repo https://github.com/<owner>/<repo>]

Checks every package in packages/ and builds the website into --out:

    index.html, packages/<name>/   the apps, searchable, and a page for each package
    submit/, about/                how to add a package, how StellarOS uses Constellation
    native/index.db                the package list star (the package manager) and the App Center read
    native/<name>-<version>.vpk    the packages, native/<name>.png their icons
    api/packages.json              the same list for other programs

A package is a folder packages/<id>/ in the format of StellarOS's own packages (CONTRIBUTING.md): <id> is the app's
id (its folder in /usr/share/applications), the package's name is name= in package.conf or package= in app.vapp.
The .vpk files and the index.db records are byte for byte what StellarOS's tools/build/mkrepo.sh makes of the same
folder, so star installs them in the same way.

Only the Python standard library is needed. Any error stops the build (exit status 1): a pull request that adds or
changes a package runs this too.
"""
import argparse, hashlib, html, json, os, re, shutil, subprocess, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# What StellarOS knows. Keep it the same as in StellarOS:
#   categories:   kCategoryNames in apps/stellar_appcenter_app/src/AppCenter.cpp
#   permissions:  PermTitle in the same file (stellar-run reads the same names)
#   source hosts: SOURCE_HOSTS in usr/programs/star/star.c (star refuses every other server for a recipe)
#   limits:       the record fields of pkg_t and MAXPKG in star.c
CATEGORIES = ["Games", "Internet", "Multimedia", "Music", "Office", "System", "Utilities", "Graphics", "Development",
              "Education"]
PERMISSIONS = {"network": "Internet and local network", "microphone": "Microphone",
               "downloads": "Your Downloads folder", "files": "All your personal files"}
SOURCE_HOSTS = ["archive.archlinux.org", "dl.google.com", "repository.spotify.com"]
MAX_PACKAGES = 1024
MAX_VPK = 95 * 1024 * 1024        # GitHub Pages serves files up to 100 MB
MAX_ICON = 512 * 1024
# places in the system a package must not write to (root/): the package manager's own files, the accounts, the system's
# settings, the boot files; under the new names and the names before December 2026 (vivapp, vivid-users, ...)
PROTECTED = ("etc/star.conf", "var/lib/star/", "usr/bin/star.elf", "etc/stellar-users", "etc/stellaros.conf",
             "etc/vivapp.conf", "var/lib/vivapp/", "usr/bin/vivapp.elf", "etc/vivid-users", "etc/vividos.conf",
             "etc/passwd", "etc/shadow", "etc/group", "etc/sudoers", "boot/")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,47}$")
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+._-]{0,46}$")
VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,30}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


# ---- reading the package folders --------------------------------------------------------------------------------
class Problems:
    def __init__(self):
        self.errors, self.notes = [], []

    def error(self, where, msg):
        self.errors.append("%s: %s" % (where, msg))

    def note(self, where, msg):
        self.notes.append("%s: %s" % (where, msg))


def read_text(path, probs, where):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        probs.error(where, "cannot read %s (%s)" % (os.path.basename(path), e.strerror))
        return ""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        probs.error(where, "%s is not UTF-8 text" % os.path.basename(path))
        return ""
    if "\r" in text:
        probs.error(where, "%s has Windows line endings (CR LF): save it with LF only" % os.path.basename(path))
    return text


def lines_of(text):
    return text.split("\n") if text else []


def conf(lines, key):
    """The first `key=value` line, as `sed -n "s/^key=//p" | head -n 1` (mkrepo.sh) reads it."""
    p = key + "="
    for line in lines:
        if line.startswith(p):
            return line[len(p):]
    return ""


def has_key(lines, key):
    return any(line.startswith(key + "=") for line in lines)


def is_exec(path):
    return bool(os.stat(path).st_mode & 0o111)


def tree(base):
    """Folders and files below base (relative paths, bytewise sorted, as `find ... | LC_ALL=C sort`). Links are left out,
    as find -type d / -type f leaves them out."""
    dirs, files, links = [], [], []
    for cur, dnames, fnames in os.walk(base):
        for d in list(dnames):
            p = os.path.join(cur, d)
            if os.path.islink(p):
                dnames.remove(d)
                links.append(os.path.relpath(p, base))
            else:
                dirs.append(os.path.relpath(p, base).replace(os.sep, "/"))
        for f in fnames:
            p = os.path.join(cur, f)
            if os.path.islink(p):
                links.append(os.path.relpath(p, base))
            elif os.path.isfile(p):
                files.append(os.path.relpath(p, base).replace(os.sep, "/"))
    return sorted(dirs), sorted(files), sorted(links)


class Package:
    pass


def recipe_from_vapp(pid, lines):
    """The recipe star follows for a Linux app (mkrepo.sh): download= lines as they are, take=/file=/link= as words."""
    out = ["# from packages/%s/app.vapp" % pid]
    for line in lines:
        if line.startswith("download="):
            out.append(line[9:])
        elif line.startswith("take="):
            out.append("take " + line[5:])
        elif line.startswith("file="):
            out.append("file " + line[5:])
        elif line.startswith("link="):
            out.append("link " + line[5:])
    return ("\n".join(out) + "\n").encode()


def check_recipe(where, text, probs):
    """The lines star knows (recipe_parse in star.c) and the servers it may fetch them from."""
    names, hosts = set(), set()
    ntake = 0
    for raw in text.split("\n"):
        w = raw.split()
        if not w or w[0].startswith("#"):
            continue
        k = w[0]
        if k == "pkg" and len(w) == 5:
            if not HEX64_RE.match(w[4]):
                probs.error(where, "recipe: the SHA-256 of %s is not 64 hex digits" % w[1])
            names.add(w[1]); hosts.add("archive.archlinux.org")
        elif k == "deb" and len(w) == 5:
            host = urllib.parse.urlsplit(w[2]).hostname or ""
            if not w[2].startswith("https://"):
                probs.error(where, "recipe: %s must be read over https://" % w[2])
            names.add(w[1]); hosts.add(host)
        elif k == "url" and len(w) == 4:
            host = urllib.parse.urlsplit(w[2]).hostname or ""
            if not w[2].startswith(("https://", "http://")):
                probs.error(where, "recipe: %s is not a web address" % w[2])
            if not HEX64_RE.match(w[3]):
                probs.error(where, "recipe: the SHA-256 of %s is not 64 hex digits" % w[1])
            leaf = w[2].split("?")[0].rsplit("/", 1)[-1]
            if not leaf.endswith((".deb", ".tar.zst", ".tar.xz", ".tar.gz")):
                probs.error(where, "recipe: star reads .deb, .tar.zst, .tar.xz and .tar.gz files, not %s" % leaf)
            names.add(w[1]); hosts.add(host)
        elif k in ("take", "file") and len(w) == 3:
            if w[1] not in names:
                probs.error(where, "recipe: '%s %s' takes from %s, which no download line above fetches" % (k, w[2], w[1]))
            if k == "take":
                ntake += 1
        elif k == "link" and len(w) == 3:
            if w[1].startswith("/") or ".." in w[1].split("/"):
                probs.error(where, "recipe: link %s must be a path below / without .." % w[1])
        elif k == "version":
            pass
        else:
            probs.error(where, "recipe: star does not know the line '%s'" % raw.strip())
    for h in sorted(hosts):
        if h not in SOURCE_HOSTS:
            probs.error(where, "recipe: star fetches only from %s, not from %s" % (", ".join(SOURCE_HOSTS), h))
    if len(names) > 160:
        probs.error(where, "recipe: more than 160 downloads")
    if ntake > 1024:
        probs.error(where, "recipe: more than 1024 take lines")
    return sorted(hosts)


def read_package(pkgdir, pid, probs):
    """None when the folder is not a package or is left out (as mkrepo.sh decides)."""
    d = os.path.join(pkgdir, pid)
    where = "packages/" + pid
    vapp_path, conf_path = os.path.join(d, "app.vapp"), os.path.join(d, "package.conf")
    vapp = lines_of(read_text(vapp_path, probs, where)) if os.path.isfile(vapp_path) else []
    pconf = lines_of(read_text(conf_path, probs, where)) if os.path.isfile(conf_path) else []
    linux = conf(vapp, "linux") if vapp else ""
    if vapp and has_key(vapp, "unfinished"):
        probs.note(where, "left out - unfinished: " + conf(vapp, "unfinished"))
        return None
    p = Package()
    p.id, p.dir, p.where = pid, d, where
    p.vapp, p.pconf, p.linux = vapp, pconf, bool(linux)
    if os.path.isfile(conf_path):
        meta = pconf
        p.meta_name = "package.conf"
        p.name, p.ver = conf(meta, "name"), conf(meta, "version")
        src = conf(meta, "sources")
        p.title, p.desc, p.deps = conf(meta, "title"), conf(meta, "desc"), conf(meta, "depends")
        p.recipe = None
        if src:
            sp = os.path.normpath(os.path.join(d, src))
            if os.path.dirname(sp) != os.path.normpath(d) and not sp.startswith(os.path.normpath(d) + os.sep):
                probs.error(where, "sources=%s must be a file in the package's folder" % src)
                return None
            elif not os.path.isfile(sp):
                probs.error(where, "sources=%s is missing" % src)
                return None
            else:
                with open(sp, "rb") as f:
                    p.recipe = f.read()
                p.recipe_file = os.path.relpath(sp, d)
    elif linux:
        meta = vapp
        p.meta_name = "app.vapp"
        p.name, p.ver = conf(meta, "package"), conf(meta, "version")
        p.title, p.desc, p.deps = conf(meta, "name"), conf(meta, "summary"), conf(meta, "depends")
        if not p.desc:
            p.desc = conf(meta, "description")
        if not has_key(meta, "depends"):
            p.deps = "linux-runtime"                      # a Linux app needs the Linux runtime
        if not p.name or not p.ver:
            probs.error(where, "app.vapp needs package= and version=")
            return None
        p.recipe = recipe_from_vapp(pid, vapp)
        p.recipe_file = None
        if not any(l.startswith("take ") for l in p.recipe.decode().split("\n")):
            probs.error(where, "app.vapp has no take= line")
    else:
        if os.listdir(d):
            probs.note(where, "left out - neither package.conf nor a Linux app's app.vapp (with linux=)")
        return None
    p.meta = meta
    p.category = conf(meta, "category")
    p.app = bool(vapp)
    p.exec = conf(vapp, "exec") if p.app else ""
    if linux:
        p.exec = "app.vapp"                               # nothing to run in the folder: stellar-run reads the manifest
    if p.app and not os.path.isfile(os.path.join(d, p.exec)) and conf(pconf, "build") == "ports":
        probs.note(where, "left out - its program is built elsewhere and is not in the folder")
        return None
    if p.app and not os.path.isfile(os.path.join(d, p.exec)):
        probs.error(where, "%s is missing (the program app.vapp's exec= names)" % (p.exec or "exec="))
        return None
    if not p.app and p.recipe is None:
        probs.error(where, "neither app.vapp nor sources=")
        return None
    p.icon_file = os.path.join(d, "icon.png") if os.path.isfile(os.path.join(d, "icon.png")) else None
    p.permissions = conf(vapp, "permissions") if linux else None
    p.source = conf(meta, "source") or conf(pconf, "source")
    p.kind = "linux" if linux else ("app" if p.app else "system")
    return p


# ---- the archive (.vpk) and the index record, as mkrepo.sh makes them ---------------------------------------------
def entry(buf, path, dest):
    with open(path, "rb") as f:
        data = f.read()
    buf += b"%s %d %s\n" % (b"X" if is_exec(path) else b"F", len(data), dest.encode())
    buf += data + b"\n"


def build_vpk(p):
    b = bytearray(b"VPK1\n")
    info = ("name=%s\nversion=%s\n" % (p.name, p.ver)).encode()
    b += b"F %d .PKGINFO\n" % len(info) + info + b"\n"
    if p.recipe is not None:
        b += b"F %d .SOURCES\n" % len(p.recipe) + p.recipe + b"\n"
        b += b"D usr/share/star/sources\n"
        b += b"F %d usr/share/star/sources/%s\n" % (len(p.recipe), p.name.encode()) + p.recipe + b"\n"
    if p.app:
        b += b"D usr/share/applications/%s\n" % p.id.encode()
        done_vapp = False
        for f in ("app.vapp", "icon.png", p.exec):
            fp = os.path.join(p.dir, f)
            if not os.path.isfile(fp):
                continue
            if f == "app.vapp":
                if done_vapp:
                    continue
                done_vapp = True
            entry(b, fp, "usr/share/applications/%s/%s" % (p.id, f))
    res = os.path.join(p.dir, "res")
    if os.path.isdir(res):
        dirs, files, _ = tree(res)
        for dd in ["res"] + ["res/" + x for x in dirs]:
            b += b"D usr/share/applications/%s/%s\n" % (p.id.encode(), dd.encode())
        for f in files:
            entry(b, os.path.join(res, f), "usr/share/applications/%s/res/%s" % (p.id, f))
    root = os.path.join(p.dir, "root")
    if os.path.isdir(root):
        dirs, files, _ = tree(root)
        for dd in dirs:
            b += b"D %s\n" % dd.encode()
        for f in files:
            entry(b, os.path.join(root, f), f)
    b += b"E\n"
    return bytes(b)


def index_record(p):
    r = ["name=" + p.name, "version=" + p.ver, "title=" + p.title, "desc=" + p.desc, "category=" + p.category,
         "depends=" + p.deps, "file=" + p.file, "sha256=" + p.sha256, "size=%d" % p.size, "kind=native",
         "arch=x86_64"]
    if p.app:
        r.append("appid=" + p.id)
    if p.linux:
        r.append("permissions=" + p.permissions)
    r.append("icon=%s.png" % p.name)
    if p.icon_file:
        r.append("iconsha256=" + p.icon_sha256)   # star keeps the icons it downloaded and fetches one again when it changed
    return "\n".join(r) + "\n\n"


# ---- the rules a package must follow -----------------------------------------------------------------------------
def single_line(where, key, value, probs, limit):
    if "\n" in value or "\r" in value:
        probs.error(where, "%s must be one line" % key)
    if len(value) > limit:
        probs.error(where, "%s is longer than %d characters" % (key, limit))


def check_package(p, probs):
    w = p.where
    if not ID_RE.match(p.id):
        probs.error(w, "the folder's name is the app's id: lower-case letters, digits and _, at most 48")
    if not NAME_RE.match(p.name or ""):
        probs.error(w, "the package name '%s' may have lower-case letters, digits and + . _ - (at most 47)" % p.name)
    if not VERSION_RE.match(p.ver or ""):
        probs.error(w, "the version '%s' may have letters, digits and . _ + - (at most 31)" % p.ver)
    if not p.title:
        probs.error(w, "%s needs %s" % (p.meta_name, "title=" if p.meta_name == "package.conf" else "name="))
    if not p.desc:
        probs.error(w, "%s needs %s" % (p.meta_name, "desc=" if p.meta_name == "package.conf" else "summary="))
    single_line(w, "the title", p.title, probs, 60)
    single_line(w, "the description", p.desc, probs, 400)
    if p.category not in CATEGORIES:
        probs.error(w, "category=%s: use one of %s" % (p.category, ", ".join(CATEGORIES)))
    if len(p.deps) > 191:
        probs.error(w, "depends= is longer than 191 characters")
    if len("%s-%s.vpk" % (p.name, p.ver)) > 95:
        probs.error(w, "name and version together are too long")
    if p.linux:
        for perm in p.permissions.split():
            if perm not in PERMISSIONS:
                probs.error(w, "permissions: StellarOS does not know '%s' (%s)" % (perm, ", ".join(PERMISSIONS)))
    if p.app and p.exec and ("/" in p.exec or p.exec.startswith(".")):
        probs.error(w, "exec=%s must be a file in the package's folder" % p.exec)
    if p.source and not p.source.startswith("https://"):
        probs.error(w, "source= must be an https:// address")
    p.hosts = check_recipe(w, p.recipe.decode("utf-8", "replace"), probs) if p.recipe is not None else []
    if p.icon_file:
        with open(p.icon_file, "rb") as f:
            head = f.read(8)
        if head != b"\x89PNG\r\n\x1a\n":
            probs.error(w, "icon.png is not a PNG picture")
        if os.path.getsize(p.icon_file) > MAX_ICON:
            probs.error(w, "icon.png is larger than %d KB" % (MAX_ICON // 1024))
    elif p.app:
        probs.error(w, "an app needs icon.png (128 x 128 pixels or more)")
    for sub in ("res", "root"):
        base = os.path.join(p.dir, sub)
        if not os.path.isdir(base):
            continue
        dirs, files, links = tree(base)
        for l in links:
            probs.error(w, "%s/%s is a symbolic link: packages hold files and folders only" % (sub, l))
        for f in dirs + files:
            full = f if sub == "root" else "usr/share/applications/%s/res/%s" % (p.id, f)
            if len(full) >= 200:
                probs.error(w, "the path %s is too long (star takes up to 199 characters)" % full)
            if sub == "root" and any(full == x.rstrip("/") or full.startswith(x if x.endswith("/") else x + "/")
                                     or full == x for x in PROTECTED):
                probs.error(w, "root/%s: a package must not write there" % f)
    for f in ("app.vapp", "package.conf"):
        fp = os.path.join(p.dir, f)
        if os.path.isfile(fp) and is_exec(fp):
            probs.note(w, "%s is marked as a program (chmod -x %s)" % (f, f))


def check_all(pkgs, probs):
    by_name = {}
    for p in pkgs:
        if p.name in by_name:
            probs.error(p.where, "the package name %s is taken by %s already" % (p.name, by_name[p.name].where))
        by_name[p.name] = p
    for p in pkgs:
        for dep in p.deps.split():
            if dep not in by_name:
                probs.error(p.where, "it depends on %s, which is not in Constellation" % dep)
    # dependency loops (star stops after 16 levels)
    state = {}

    def visit(n, depth):
        if state.get(n) == 1:
            return False
        if state.get(n) == 2 or n not in by_name:
            return True
        if depth > 16:
            return False
        state[n] = 1
        ok = all(visit(d, depth + 1) for d in by_name[n].deps.split())
        state[n] = 2
        return ok
    for p in pkgs:
        state.clear()
        if not visit(p.name, 0):
            probs.error(p.where, "its dependencies go round in a loop (or deeper than 16)")
    if len(pkgs) > MAX_PACKAGES:
        probs.error("packages", "more than %d packages: star reads only that many" % MAX_PACKAGES)
    return by_name


# ---- the website --------------------------------------------------------------------------------------------------
E = html.escape


def human_size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "bytes" else ("%.1f %s" % (n, unit)).replace(".0 ", " ")
        n /= 1024.0


KIND_LABEL = {"app": "StellarOS app", "linux": "Linux app", "system": "System package"}

LOGO = ('<svg class="logo" viewBox="0 0 32 32" aria-hidden="true"><path d="M5 22 L12 9 L19 15 L27 6 M19 15 L24 25" '
        'fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" opacity=".55"/>'
        '<circle cx="5" cy="22" r="2.2"/><circle cx="12" cy="9" r="2.6"/><circle cx="19" cy="15" r="2"/>'
        '<circle cx="27" cy="6" r="2.4"/><circle cx="24" cy="25" r="1.8"/></svg>')


# The StellarOS family on the start page: (name, its name before December 2026, what it is - trusted HTML)
FAMILY = [
    ("StellarOS", "VividOS", "stellaros",
     "The operating system: its own kernel, drivers, file systems and network. It runs Linux programs too."),
    ("StellarDesk", "VividDesk", "stellardesk",
     "The desktop: windows, panel, start menu and lock screen, and the toolkit StellarOS's own apps are made with."),
    ("Nebula", "VivLand", "nebula",
     "The graphics layer, and the Wayland bridge that shows Linux programs such as Chrome, Discord and Spotify."),
    ("Blackhole", "Vivid Subsystem for Windows", "blackhole",
     "Windows programs on StellarOS. Planned, not built yet."),
    ("star", "vivapp", "star",
     "The package manager in the terminal: <code>sudo star -S <em>name</em></code> installs a package from here."),
    ("Constellation", "", "constellation",
     "This website: the package repository that <code>star</code> and the App Center read, with a page for every "
     "package."),
]

# a few stars and the lines between them, behind the start page's title
SKY = ('<svg class="sky" viewBox="0 0 420 300" aria-hidden="true" focusable="false">'
       '<g class="sky-lines" fill="none" stroke-linecap="round">'
       '<path d="M40 230 L120 150 L205 178 L290 80 L380 52 M205 178 L262 262 L352 214 L290 80"/></g>'
       '<g class="sky-stars">'
       '<circle cx="40" cy="230" r="4"/><circle cx="120" cy="150" r="6"/><circle cx="205" cy="178" r="4.5"/>'
       '<circle cx="290" cy="80" r="7"/><circle cx="380" cy="52" r="4.5"/><circle cx="262" cy="262" r="3.5"/>'
       '<circle cx="352" cy="214" r="5"/></g>'
       '<g class="sky-dust"><circle cx="70" cy="60" r="1.4"/><circle cx="160" cy="40" r="1"/>'
       '<circle cx="330" cy="140" r="1.2"/><circle cx="400" cy="280" r="1"/><circle cx="20" cy="120" r="1"/>'
       '<circle cx="230" cy="20" r="1.3"/><circle cx="150" cy="270" r="1.1"/></g></svg>')


def page(title, body, depth, ctx, description="", active="", up=None):
    up = "../" * depth if up is None else up
    home = up or "./"
    nav = [("", "Apps", "apps"), ("#family", "StellarOS", "family"), ("submit/", "Add a package", "submit"),
           ("about/", "How it works", "about")]
    links = "".join('<a href="%s%s"%s>%s</a>' % (up, href, ' aria-current="page"' if key == active else "", E(text))
                    for href, text, key in nav)
    links += '<a href="%s">GitHub</a>' % E(ctx["repo"])
    full_title = "Constellation - apps for StellarOS" if not title else "%s - Constellation" % title
    names = " ".join('<a href="%s#family">%s</a>' % (up, E(n)) for n, _, _, _ in FAMILY)
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<meta name="description" content="%s">
<meta name="theme-color" content="#070b18">
<link rel="icon" href="%sfavicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="%sstyle.css">
</head>
<body>
<a class="skip" href="#main">Skip to the content</a>
<header class="top">
  <div class="wrap top-in">
    <a class="brand" href="%s">%s<span>Constellation</span></a>
    <nav aria-label="Main">%s</nav>
  </div>
</header>
<main id="main" class="wrap">
%s
</main>
<footer class="foot">
  <div class="wrap foot-in">
    <div class="foot-about">
      <a class="brand" href="%s">%s<span>Constellation</span></a>
      <p>The package repository and app website of StellarOS. Anyone can add a package with a pull request on
      GitHub: it is checked straight away and reviewed before it goes live.</p>
    </div>
    <nav class="foot-links" aria-label="More">
      <a href="%s">Apps</a><a href="%ssubmit/">Add a package</a><a href="%sabout/">How it works</a>
      <a href="%s">GitHub</a><a href="%s/issues">Report a problem</a>
    </nav>
  </div>
  <div class="wrap foot-base">
    <p class="foot-names">%s</p>
    <p class="muted">%d packages &middot; built from commit <code>%s</code></p>
  </div>
</footer>
<script src="%sconstellation.js"></script>
</body>
</html>
""" % (E(full_title), E(description or "Constellation: apps and packages for StellarOS."), up, up, home, LOGO, links,
       body, home, LOGO, home, up, up, E(ctx["repo"]), E(ctx["repo"]), names, ctx["count"], E(ctx["commit"]), up)


def family_html():
    tiles = []
    for name, before, key, what in FAMILY:
        was = ('<p class="was">formerly <span>%s</span></p>' % E(before)) if before else '<p class="was was-new">new</p>'
        tiles.append('<li class="fam fam-%s"><span class="orb" aria-hidden="true"></span><h3>%s</h3>%s<p>%s</p></li>'
                     % (key, E(name), was, what))
    return """
<section class="family" id="family" aria-labelledby="family-h">
  <div class="sec-head">
    <h2 id="family-h">The StellarOS family</h2>
    <p class="muted">VividOS is now StellarOS, and its parts got new names too. The old ones stay beside them here.</p>
  </div>
  <ul class="fam-grid">
%s
  </ul>
</section>""" % "\n".join(tiles)


def icon_html(p, up, cls="icon"):
    if p.icon_file:
        return '<img class="%s" src="%snative/%s.png" alt="" width="64" height="64" loading="lazy">' % (cls, up, E(p.name))
    return '<span class="%s icon-letter" aria-hidden="true">%s</span>' % (cls, E((p.title or p.name)[:1].upper()))


def card(p, up):
    search = " ".join([p.name, p.title, p.desc, p.category, KIND_LABEL[p.kind]]).lower()
    return """<a class="card" href="%spackages/%s/" data-category="%s" data-search="%s">
  %s
  <span class="card-body">
    <span class="card-title">%s</span>
    <span class="card-meta">%s &middot; %s</span>
    <span class="card-desc">%s</span>
    <span class="badges"><span class="badge">%s</span><span class="badge badge-kind">%s</span></span>
  </span>
</a>""" % (up, E(urllib.parse.quote(p.name)), E(p.category), E(search), icon_html(p, up), E(p.title), E(p.name),
           E(p.ver), E(p.desc), E(p.category), E(KIND_LABEL[p.kind]))


def index_page(pkgs, ctx):
    cats = sorted({p.category for p in pkgs})
    chips = '<button type="button" class="chip" data-category="" aria-pressed="true">All</button>' + "".join(
        '<button type="button" class="chip" data-category="%s" aria-pressed="false">%s <span class="n">%d</span></button>'
        % (E(c), E(c), sum(1 for p in pkgs if p.category == c)) for c in cats)
    cards = "\n".join(card(p, "") for p in sorted(pkgs, key=lambda p: (p.title.lower(), p.name)))
    napps = sum(1 for p in pkgs if p.app)
    body = """
<section class="hero">
  <div class="hero-text">
    <p class="eyebrow">The app store of StellarOS</p>
    <h1>Constellation</h1>
    <p class="lead">Apps and packages for StellarOS. Each one installs with one click in the <strong>App
    Center</strong>, or with <code>sudo star -S <em>name</em></code> in the terminal. StellarOS fetches this list by
    itself: there is nothing to download from this page.</p>
    <p class="actions"><a class="btn" href="#apps">Browse the apps</a><a class="btn btn-ghost" href="submit/">Add a
    package</a></p>
    <ul class="stats" aria-label="In numbers">
      <li><b>%d</b> packages</li><li><b>%d</b> apps</li><li><b>%d</b> categories</li>
    </ul>
  </div>
  %s
</section>
%s
<section class="apps" id="apps" aria-labelledby="apps-h">
  <div class="sec-head">
    <h2 id="apps-h">Apps and packages</h2>
    <p class="muted">Press <kbd>/</kbd> to search.</p>
  </div>
  <div class="finder">
    <label class="sr" for="q">Search the packages</label>
    <input id="q" type="search" placeholder="Search %d packages - name, what it does ..." autocomplete="off" spellcheck="false">
    <div class="chips" role="group" aria-label="Category">%s</div>
    <p id="count" class="muted" aria-live="polite">%d packages</p>
  </div>
  <div class="grid" id="grid">
%s
  </div>
  <p id="empty" class="empty" hidden>No package matches. <a href="submit/">Add it to Constellation</a>?</p>
</section>
<section class="steps" aria-labelledby="steps-h">
  <h2 id="steps-h">Install an app in StellarOS</h2>
  <ol class="step-list">
    <li><b>Open the App Center</b><span>It is in the start menu.</span></li>
    <li><b>Press Refresh</b><span>StellarOS fetches the newest list from Constellation.</span></li>
    <li><b>Press Install</b><span><code>star</code> downloads the package, checks its SHA-256 and installs it.</span></li>
  </ol>
  <p class="muted">In the terminal: <code>sudo star -Sy</code> refreshes the list, <code>sudo star -S <em>name</em></code>
  installs, <code>sudo star -Syu</code> updates everything.</p>
</section>
""" % (len(pkgs), napps, len(cats), SKY, family_html(), len(pkgs), chips, len(pkgs), cards)
    return page("", body, 0, ctx, active="apps")


def manifest_block(p):
    out = []
    for f in ("package.conf", "app.vapp"):
        fp = os.path.join(p.dir, f)
        if os.path.isfile(fp):
            with open(fp, encoding="utf-8") as fh:
                out.append('<details><summary>%s</summary><pre><code>%s</code></pre></details>' % (f, E(fh.read())))
    if p.recipe is not None:
        name = p.recipe_file or "recipe (from app.vapp)"
        out.append('<details><summary>%s - what star downloads when it installs the package</summary><pre><code>%s'
                   '</code></pre></details>' % (E(name), E(p.recipe.decode("utf-8", "replace"))))
    return "\n".join(out)


def package_page(p, by_name, rdeps, ctx):
    up = "../../"
    q = urllib.parse.quote
    dep_links = ", ".join('<a href="%spackages/%s/">%s</a>' % (up, E(q(d)), E(d)) for d in p.deps.split()) or "nothing"
    req = ", ".join('<a href="%spackages/%s/">%s</a>' % (up, E(q(r)), E(r)) for r in rdeps) or "nothing"
    rows = [("Package", "<code>%s</code>" % E(p.name)), ("Version", E(p.ver)), ("Category", E(p.category)),
            ("Kind", E(KIND_LABEL[p.kind])), ("Needs", dep_links), ("Needed by", req)]
    if p.linux:
        perms = [PERMISSIONS.get(x, x) for x in p.permissions.split()]
        rows.append(("Asks for", E(", ".join(perms)) if perms else "nothing"))
    if p.hosts:
        rows.append(("Downloads from", E(", ".join(p.hosts)) + ' <span class="muted">(when it is installed, each file '
                     'checked with SHA-256)</span>'))
    rows.append(("Package file", '<a href="%snative/%s">%s</a> <span class="muted">(%s)</span>'
                 % (up, E(q(p.file)), E(p.file), E(human_size(p.size)))))
    rows.append(("SHA-256", '<code class="hash">%s</code>' % E(p.sha256)))
    if p.source:
        rows.append(("Source code", '<a href="%s">%s</a>' % (E(p.source), E(p.source))))
    elif p.kind == "app":
        rows.append(("Source code", '<span class="muted">not public</span>'))
    rows.append(("Package files", '<a href="%s/tree/%s/packages/%s">packages/%s on GitHub</a>'
                 % (E(ctx["repo"]), E(ctx["branch"]), E(q(p.id)), E(p.id))))
    if ctx["owners"]:
        owner = maintainer(ctx["owners"], "packages/%s/" % p.id)
        if owner:
            rows.append(("Maintainer", E(owner)))
    dl = "\n".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in rows)
    issue = "%s/issues/new?title=%s" % (ctx["repo"], q("%s: " % p.name))
    vapp_desc = conf(p.vapp, "description") if p.vapp else ""
    body = """
<nav class="crumbs" aria-label="Breadcrumb"><a href="%s">Apps</a> <span aria-hidden="true">/</span> %s</nav>
<article class="pkg">
  <header class="pkg-head">
    %s
    <div>
      <h1>%s <span class="ver">%s</span></h1>
      <p class="lead">%s</p>
      %s
    </div>
  </header>
  <section class="install" aria-label="Install">
    <h2>Install it</h2>
    <p>In StellarOS, open the <strong>App Center</strong>, find <strong>%s</strong> and press <strong>Install</strong>.
    Or in the terminal:</p>
    <div class="cmd"><code id="cmd">sudo star -S %s</code><button type="button" class="copy" data-copy="cmd">Copy</button></div>
  </section>
  <section aria-label="Details">
    <h2>Details</h2>
    <dl class="facts">
%s
    </dl>
  </section>
  <section aria-label="Manifest">
    <h2>What is in the package</h2>
    %s
  </section>
  <p class="report"><a href="%s">Report a problem with this package</a></p>
</article>
""" % (up, E(p.title), icon_html(p, up, "icon icon-big"), E(p.title), E(p.ver), E(p.desc),
       ('<p class="muted">%s</p>' % E(vapp_desc)) if vapp_desc and vapp_desc != p.desc else "",
       E(p.title), E(p.name), dl, manifest_block(p), E(issue))
    return page(p.title, body, 2, ctx, description=p.desc)


def read_owners():
    path = os.path.join(ROOT, ".github", "CODEOWNERS")
    rules = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                w = line.split()
                if w and not w[0].startswith("#") and len(w) > 1:
                    rules.append((w[0], " ".join(x.lstrip("@") for x in w[1:])))
    return rules


def maintainer(rules, path):
    """The last matching CODEOWNERS line (as GitHub reads it; only the forms this repository uses: * and /folder/)."""
    found = ""
    for pat, owners in rules:
        if pat == "*" or ("/" + path).startswith(pat if pat.startswith("/") else "/" + pat):
            found = owners
    return found


def markdown_lite(text):
    """Enough Markdown for CONTRIBUTING.md: headings, paragraphs, lists, tables, code blocks, `code`, [links](...),
    **bold**."""
    def inline(s):
        parts = re.split(r"(`[^`]+`)", s)
        out = []
        for part in parts:
            if part.startswith("`") and part.endswith("`") and len(part) > 1:
                out.append("<code>%s</code>" % E(part[1:-1]))
                continue
            t = E(part, quote=False)
            t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
            t = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lambda m: '<a href="%s">%s</a>' % (m.group(2).replace('"', "%22"),
                                                                                         m.group(1)), t)
            out.append(t)
        return "".join(out)
    out, para, lst, i = [], [], None, 0
    lines = text.split("\n")

    def flush():
        nonlocal para, lst
        if para:
            out.append("<p>%s</p>" % inline(" ".join(para)))
            para = []
        if lst:
            out.append("<%s>%s</%s>" % (lst[0], "".join("<li>%s</li>" % inline(x) for x in lst[1]), lst[0]))
            lst = None
    while i < len(lines):
        line = lines[i]
        if line.startswith("```"):
            flush()
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            out.append("<pre><code>%s</code></pre>" % E("\n".join(lines[i + 1:j])))
            i = j + 1
            continue
        m = re.match(r"^(#{1,4}) (.*)", line)
        if m:
            flush()
            lvl = min(len(m.group(1)) + 1, 4)
            slug = re.sub(r"[^a-z0-9]+", "-", m.group(2).lower()).strip("-")
            out.append('<h%d id="%s">%s</h%d>' % (lvl, slug, inline(m.group(2)), lvl))
        elif line.startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.match(r"^:?-+:?$", c) for c in cells):
                    rows.append(cells)
                i += 1
            head = "".join("<th>%s</th>" % inline(c) for c in rows[0])
            body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % inline(c) for c in r) for r in rows[1:])
            out.append('<div class="table"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, body))
            continue
        elif re.match(r"^\s*([-*]|\d+\.) ", line):
            kind = "ol" if re.match(r"^\s*\d+\.", line) else "ul"
            item = re.sub(r"^\s*([-*]|\d+\.) ", "", line)
            if para:
                out.append("<p>%s</p>" % inline(" ".join(para)))
                para = []
            if lst and lst[0] == kind:
                lst[1].append(item)
            else:
                flush()
                lst = (kind, [item])
        elif line.startswith("  ") and lst and line.strip():
            lst[1][-1] += " " + line.strip()
        elif not line.strip():
            flush()
        else:
            if lst:
                flush()
            para.append(line.strip())
        i += 1
    flush()
    return "\n".join(out)


def doc_page(md_file, title, key, ctx, depth=1):
    with open(os.path.join(ROOT, md_file), encoding="utf-8") as f:
        text = f.read()
    text = re.sub(r"^# .*\n", "", text, count=1)
    body = '<article class="doc"><h1>%s</h1>\n%s\n</article>' % (E(title), markdown_lite(text))
    # links between the documents point at the website's pages
    body = body.replace('href="CONTRIBUTING.md', 'href="../submit/').replace('href="docs/HOW-IT-WORKS.md',
                                                                             'href="../about/')
    return page(title, body, depth, ctx, active=key)


def git(*args):
    try:
        return subprocess.run(["git", "-C", ROOT] + list(args), capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode, **({} if isinstance(data, bytes) else {"encoding": "utf-8"})) as f:
        f.write(data)


# ---- main ---------------------------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Check the packages and build the Constellation website.")
    ap.add_argument("--out", default=os.path.join(ROOT, "_site"), help="where the website goes (default: _site)")
    ap.add_argument("--repo", default=os.environ.get("CONSTELLATION_REPO", "https://github.com/merdolvl/Constellation"),
                    help="the GitHub repository's address (for the links to the package files and issues)")
    ap.add_argument("--base", default="", help="the site's path on its server (default: /<repository name>/, "
                    "as GitHub Pages serves a project)")
    ap.add_argument("--packages", default=os.path.join(ROOT, "packages"), help=argparse.SUPPRESS)
    a = ap.parse_args()

    probs = Problems()
    pkgs = []
    for pid in sorted(os.listdir(a.packages)):
        if os.path.isdir(os.path.join(a.packages, pid)) and not pid.startswith("."):
            p = read_package(a.packages, pid, probs)
            if p:
                check_package(p, probs)
                pkgs.append(p)
    by_name = check_all(pkgs, probs)
    for n in probs.notes:
        print("note: " + n)
    if probs.errors:
        for e in probs.errors:
            print("error: " + e, file=sys.stderr)
        print("%d error(s) - nothing was built" % len(probs.errors), file=sys.stderr)
        return 1

    out = os.path.abspath(a.out)
    if os.path.exists(out):
        if not os.path.isfile(os.path.join(out, ".constellation-site")):
            print("error: %s exists and is not a website this tool built - choose another --out" % out, file=sys.stderr)
            return 1
        shutil.rmtree(out)
    os.makedirs(os.path.join(out, "native"))
    write(os.path.join(out, ".constellation-site"), "built by tools/build.py; the whole folder is replaced\n")

    index = ["# Constellation - the StellarOS package repository - generated by tools/build.py", ""]
    index_text = "\n".join(index) + "\n"
    for p in pkgs:
        data = build_vpk(p)
        if len(data) > MAX_VPK:
            print("error: %s: the package is %s - larger than GitHub Pages serves" % (p.where, human_size(len(data))),
                  file=sys.stderr)
            return 1
        p.file = "%s-%s.vpk" % (p.name, p.ver)
        p.sha256, p.size = hashlib.sha256(data).hexdigest(), len(data)
        write(os.path.join(out, "native", p.file), data)
        if p.icon_file:
            with open(p.icon_file, "rb") as f:
                icon = f.read()
            p.icon_sha256 = hashlib.sha256(icon).hexdigest()
            write(os.path.join(out, "native", p.name + ".png"), icon)
        index_text += index_record(p)
    write(os.path.join(out, "native", "index.db"), index_text)

    rdeps = {p.name: sorted(q.name for q in pkgs if p.name in q.deps.split()) for p in pkgs}
    commit = git("rev-parse", "--short", "HEAD") or "(not committed)"
    ctx = {"repo": a.repo.rstrip("/"), "count": len(pkgs), "commit": commit, "owners": read_owners(),
           "base": a.base or "/%s/" % a.repo.rstrip("/").rsplit("/", 1)[-1],
           "branch": git("rev-parse", "--abbrev-ref", "HEAD") or "main"}
    if ctx["branch"] == "HEAD":
        ctx["branch"] = "main"
    write(os.path.join(out, "index.html"), index_page(pkgs, ctx))
    for p in pkgs:
        write(os.path.join(out, "packages", p.name, "index.html"), package_page(p, by_name, rdeps[p.name], ctx))
    write(os.path.join(out, "submit", "index.html"), doc_page("CONTRIBUTING.md", "Add a package", "submit", ctx))
    write(os.path.join(out, "about", "index.html"), doc_page("docs/HOW-IT-WORKS.md", "How it works", "about", ctx))
    # GitHub Pages shows 404.html at any address that is not there: its links start at the site's own folder
    write(os.path.join(out, "404.html"), page("Not found", '<section class="hero"><h1>Not found</h1><p class="lead">'
                                              'This page is not here. <a href="%s">All packages</a></p></section>'
                                              % E(ctx["base"]), 0, ctx, up=ctx["base"]))
    for f in os.listdir(os.path.join(ROOT, "site")):
        shutil.copy(os.path.join(ROOT, "site", f), os.path.join(out, f))
    api = []
    for p in pkgs:
        api.append({"name": p.name, "version": p.ver, "title": p.title, "description": p.desc, "category": p.category,
                    "kind": p.kind, "depends": p.deps.split(), "required_by": rdeps[p.name], "appid": p.id if p.app else None,
                    "permissions": p.permissions.split() if p.linux else [], "downloads_from": p.hosts,
                    "file": "native/" + p.file, "size": p.size, "sha256": p.sha256,
                    "icon": ("native/%s.png" % p.name) if p.icon_file else None, "page": "packages/%s/" % p.name,
                    "source": p.source or None})
    write(os.path.join(out, "api", "packages.json"), json.dumps({"packages": api}, indent=1, ensure_ascii=False) + "\n")
    print("built %d packages into %s" % (len(pkgs), out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
