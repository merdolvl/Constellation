#!/usr/bin/env python3
"""
Copies StellarOS's own packages into Constellation:

    python3 tools/import_stellaros.py <StellarOS checkout> [--update] [--source-url https://github.com/<owner>/<repo>]

StellarOS's packages/<id>/ folders are built in its own repository (make -C kernel builds the programs). This takes
what Constellation needs of each one that StellarOS's tools/build/mkrepo.sh would put into the App Center:
package.conf, app.vapp, icon.png, the program (exec= in app.vapp), res/ and root/. A recipe outside the folder
(sources=../../tools/linux/runtime.lock) is copied into the folder and sources= changed to its name. With
--source-url (a public StellarOS repository) a program built for StellarOS gets source=, its folder there; a source=
set in Constellation's copy stays. The packages in SKIP are left out.

Without --update a folder that is in Constellation already is left alone; with it, its files are copied over (files
that are no longer in StellarOS are not deleted: do that by hand, git shows them).
"""
import argparse, os, shutil, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# StellarOS packages that are not published here, and why
SKIP = {
    "netsurf_browser": "NetSurf is GPL-2.0: it can be published only together with its source code (StellarOS's "
                       "NetSurf port), and that is not public yet",
}


def conf(lines, key):
    for line in lines:
        if line.startswith(key + "="):
            return line[len(key) + 1:]
    return ""


def read_lines(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        return f.read().split("\n")


def copy_tree(src, dst):
    for cur, dirs, files in os.walk(src):
        rel = os.path.relpath(cur, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in files:
            shutil.copy2(os.path.join(cur, f), os.path.join(dst, rel, f), follow_symlinks=False)


def main():
    ap = argparse.ArgumentParser(description="Copy StellarOS's own packages into Constellation.")
    ap.add_argument("stellaros", help="the StellarOS checkout (the folder with packages/ and tools/)")
    ap.add_argument("--update", action="store_true", help="copy over packages that are in Constellation already")
    ap.add_argument("--source-url", default="",
                    help="the public StellarOS repository's address: programs built for StellarOS get source=")
    a = ap.parse_args()
    src_root = os.path.join(os.path.abspath(a.stellaros), "packages")
    if not os.path.isdir(src_root):
        print("error: %s has no packages/ folder" % a.stellaros, file=sys.stderr)
        return 1
    done = 0
    for pid in sorted(os.listdir(src_root)):
        s = os.path.join(src_root, pid)
        if not os.path.isdir(s):
            continue
        if pid in SKIP:
            print("skip %s: %s" % (pid, SKIP[pid]))
            continue
        vapp, pconf = read_lines(os.path.join(s, "app.vapp")), read_lines(os.path.join(s, "package.conf"))
        linux = conf(vapp, "linux")
        if not pconf and not linux:
            continue
        if conf(vapp, "unfinished"):
            print("skip %s: unfinished (%s)" % (pid, conf(vapp, "unfinished")))
            continue
        exe = "app.vapp" if linux else conf(vapp, "exec")
        if vapp and not os.path.isfile(os.path.join(s, exe)):
            print("skip %s: %s is not built (make -C kernel in StellarOS first)" % (pid, exe))
            continue
        d = os.path.join(ROOT, "packages", pid)
        if os.path.exists(d) and not a.update:
            print("keep %s: it is in Constellation already (--update copies over it)" % pid)
            continue
        kept_source = conf(read_lines(os.path.join(d, "package.conf")), "source")    # a source= set here stays
        os.makedirs(d, exist_ok=True)
        for f in ("app.vapp", "icon.png", exe):
            if f and os.path.isfile(os.path.join(s, f)):
                shutil.copy2(os.path.join(s, f), os.path.join(d, f))
        for sub in ("res", "root"):
            if os.path.isdir(os.path.join(s, sub)):
                copy_tree(os.path.join(s, sub), os.path.join(d, sub))
        if pconf:
            out = []
            for line in pconf:
                if line.startswith("sources="):
                    rec = os.path.normpath(os.path.join(s, line[8:]))
                    shutil.copy2(rec, os.path.join(d, os.path.basename(rec)))
                    line = "sources=" + os.path.basename(rec)
                out.append(line)
            source = kept_source or (("%s/tree/main/packages/%s" % (a.source_url.rstrip("/"), pid))
                                     if a.source_url else "")
            if vapp and not linux and not conf(pconf, "source") and source:
                while out and out[-1] == "":
                    out.pop()
                out += ["# where the program's source code is (Constellation shows it on the package's page)",
                        "source=" + source, ""]
            with open(os.path.join(d, "package.conf"), "w", encoding="utf-8") as f:
                f.write("\n".join(out))
        print("took %s" % pid)
        done += 1
    print("%d package(s) copied" % done)
    return 0


if __name__ == "__main__":
    sys.exit(main())
