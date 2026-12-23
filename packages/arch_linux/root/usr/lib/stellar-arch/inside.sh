# inside.sh - the part of stellar-arch (beside it) that runs in the Arch Linux container: pacman, makepkg and the AUR.
#
#   setup | install <pkg>... | aur <pkg> | remove <pkg>... | upgrade      as root (stellar-arch's administrator container)
#   search <words> | list                                                 as any user
#
# AUR packages: their information comes from the AUR's RPC interface (aur.archlinux.org/rpc/v5), their build scripts
# as snapshots (aur.archlinux.org/cgit/aur.git/snapshot/<base>.tar.gz). What a package needs is installed from Arch's
# repositories when it is there, else built from the AUR first (and so on down); then makepkg builds the package as
# the user stellar-build (makepkg refuses root) and pacman installs it. Source signatures the build script asks for
# (validpgpkeys) are checked with keys from keys.openpgp.org and keyserver.ubuntu.com.
set -u
AUR=https://aur.archlinux.org
MIRROR='https://geo.mirror.pkgbuild.com/$repo/os/$arch'
BUILDER=stellar-build
BHOME=/var/lib/stellar-build
LIST=/var/lib/stellar-arch/installed                 # what stellar-arch installed on request: <repo|aur> <name>

# a container from before the new names (December 2026): its list and the build user get the new names
if [ "$(id -u)" = 0 ]; then
    [ -e /var/lib/vivid-arch ] && [ ! -e "${LIST%/*}" ] && mv /var/lib/vivid-arch "${LIST%/*}"
    if id vivid-build >/dev/null 2>&1 && ! id "$BUILDER" >/dev/null 2>&1; then
        usermod -l "$BUILDER" -d "$BHOME" -m vivid-build && groupmod -n "$BUILDER" vivid-build
    fi
fi

export MAKEFLAGS="-j$(nproc)"                     # makepkg: every core
die() { echo "error: $*" >&2; exit 1; }
say() { echo ":: $*"; }
pac() { pacman --noconfirm --color never "$@"; }
note() { mkdir -p "${LIST%/*}"; touch "$LIST"; grep -vx "[a-z]* $2" "$LIST" > "$LIST.new"; echo "$1 $2" >> "$LIST.new"; mv "$LIST.new" "$LIST"; }
unnote() { [ -f "$LIST" ] || return 0; grep -vx "[a-z]* $1" "$LIST" > "$LIST.new"; mv "$LIST.new" "$LIST"; }

setup() {
    echo "Server = $MIRROR" > /etc/pacman.d/mirrorlist
    grep -q '^\[multilib\]' /etc/pacman.conf || printf '\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n' >> /etc/pacman.conf
    if [ ! -f /etc/pacman.d/gnupg/pubring.gpg ]; then
        say "Making pacman's keyring (the keys Arch Linux's packages are signed with)"
        pacman-key --init >/dev/null && pacman-key --populate archlinux >/dev/null || die "pacman's keyring could not be made"
    fi
    say "Bringing Arch Linux up to date and installing the tools to build AUR packages"
    # base-devel and git: makepkg; jq: reading the AUR's answers; mesa, vulkan-virtio: the GPU of the virtual machine
    # (virgl, Venus) for the programs; the DejaVu fonts, so programs have letters; Xwayland, the X server for the
    # container's X programs (Steam): the Wayland bridge starts it through stellar-arch xwayland
    pac -Syu --needed base-devel git jq mesa vulkan-virtio ttf-dejavu xorg-xwayland || die "pacman could not update Arch Linux"
    id "$BUILDER" >/dev/null 2>&1 || useradd --system --create-home --home-dir "$BHOME" --shell /usr/bin/nologin "$BUILDER" ||
        die "the user $BUILDER could not be made"
    say "Arch Linux is ready"
}

# ---- the AUR -----------------------------------------------------------------------------------------------------------

rpc() { curl -fsS --retry 3 "$AUR/rpc/v5/$1"; }
urlq() { jq -rn --arg s "$1" '$s|@uri'; }

declare -A SEEN=()
ORDER=()            # package bases, in the order they are built
declare -A NAMES=() # base -> the package names wanted of it
REPO_DEPS=()

# An AUR package that provides $1 (its own name, else the most popular one that "provides" it).
aur_provider() {
    local n=$1 j
    j=$(rpc "info?arg%5B%5D=$(urlq "$n")") || return 1
    [ "$(jq .resultcount <<<"$j")" = 1 ] && { echo "$n"; return 0; }
    j=$(rpc "search/$(urlq "$n")?by=provides") || return 1
    jq -r '.results | sort_by(-.Popularity) | .[0].Name // empty' <<<"$j"
}

resolve() {         # $1: an AUR package name; fills ORDER, NAMES, REPO_DEPS (what it needs first)
    local name=$1 j base dep dn p
    [ -n "${SEEN[$name]:-}" ] && return 0
    SEEN[$name]=1
    j=$(rpc "info?arg%5B%5D=$(urlq "$name")") || die "the AUR cannot be reached"
    [ "$(jq .resultcount <<<"$j")" = 1 ] || die "$name is not in the AUR"
    base=$(jq -r '.results[0].PackageBase' <<<"$j")
    while IFS= read -r dep; do
        [ -n "$dep" ] || continue
        dn=${dep%%[<>=]*}
        pacman -T "$dep" >/dev/null 2>&1 && continue                      # installed already
        if pacman -Sp --print-format %n "$dep" >/dev/null 2>&1; then REPO_DEPS+=("$dep"); continue; fi
        p=$(aur_provider "$dn") && [ -n "$p" ] || die "$name needs $dep, which is neither in Arch's repositories nor in the AUR"
        resolve "$p"
    done < <(jq -r '.results[0] | ((.Depends // []) + (.MakeDepends // []) + (.CheckDepends // [])) | .[]' <<<"$j")
    [ -n "${NAMES[$base]:-}" ] || ORDER+=("$base")
    NAMES[$base]="${NAMES[$base]:-} $name"
}

as_builder() { setpriv --reuid="$BUILDER" --regid="$BUILDER" --init-groups --reset-env env HOME="$BHOME" PATH=/usr/bin \
                   MAKEFLAGS="${MAKEFLAGS:-}" LANG=C.UTF-8 "$@"; }

build() {           # $1: a package base; $2: 1 = installed as a dependency
    local base=$1 asdeps=$2 dir=$BHOME/build/$1 keys k files=() f
    say "Building $base (AUR)"
    as_builder mkdir -p "$BHOME/build" || die "cannot make $BHOME/build"
    as_builder bash -c "cd '$BHOME/build' && rm -rf '$base' && curl -fsSL --retry 3 '$AUR/cgit/aur.git/snapshot/$base.tar.gz' | tar xz" ||
        die "the build script of $base could not be fetched"
    keys=$(sed -n 's/^\tvalidpgpkeys = //p' "$dir/.SRCINFO" 2>/dev/null)
    for k in $keys; do
        as_builder gpg --batch --list-keys "$k" >/dev/null 2>&1 && continue
        say "Fetching the key $k (the build script checks its sources' signatures with it)"
        as_builder gpg --batch --keyserver hkps://keys.openpgp.org --recv-keys "$k" >/dev/null 2>&1 ||
            as_builder gpg --batch --keyserver hkps://keyserver.ubuntu.com --recv-keys "$k" >/dev/null 2>&1 ||
            die "the key $k for $base could not be fetched"
    done
    as_builder bash -c "cd '$dir' && makepkg --noconfirm --nocolor -f" || die "makepkg could not build $base"
    while IFS= read -r f; do                       # of the files makepkg made, those of the packages wanted
        [ -f "$f" ] || continue
        case " ${NAMES[$base]} " in *" $(pacman -Qpq "$f" 2>/dev/null) "*) files+=("$f") ;; esac
    done < <(as_builder bash -c "cd '$dir' && makepkg --packagelist")
    [ ${#files[@]} -gt 0 ] || die "makepkg made no package file for ${NAMES[$base]}"
    if [ "$asdeps" = 1 ]; then pac -U --asdeps "${files[@]}"; else pac -U "${files[@]}"; fi || die "pacman could not install $base"
}

aur() {
    local want=$1 b
    say "Reading what $want needs from the AUR"
    resolve "$want"
    if [ ${#REPO_DEPS[@]} -gt 0 ]; then
        say "Installing from Arch's repositories what it needs: ${REPO_DEPS[*]}"
        pac -S --needed --asdeps "${REPO_DEPS[@]}" || die "pacman could not install what $want needs"
    fi
    for b in "${ORDER[@]}"; do
        case " ${NAMES[$b]} " in *" $want "*) build "$b" 0 ;; *) build "$b" 1 ;; esac
    done
    note aur "$want"
    say "$want is installed"
}

# ---- repositories ---------------------------------------------------------------------------------------------------------

install() {
    local p
    # Vulkan for 32-bit programs too, through the virtual machine's GPU, before pacman picks another driver for them
    for p in "$@"; do
        if pacman -Sp --print-format %r "$p" 2>/dev/null | grep -qx multilib; then
            pac -S --needed --asdeps lib32-mesa lib32-vulkan-virtio || die "pacman could not install the 32-bit drivers"
            break
        fi
    done
    pac -S --needed "$@" || die "pacman could not install $*"
    for p in "$@"; do note repo "$p"; done
    say "$* installed"
}

remove() {
    local p
    pac -Rns "$@" || die "pacman could not remove $*"
    for p in "$@"; do unnote "$p"; done
    say "$* removed"
}

upgrade() {
    local n v new
    pac -Syu || die "pacman could not update Arch Linux"
    [ -f "$LIST" ] || return 0
    while read -r src n; do
        [ "$src" = aur ] || continue
        v=$(pacman -Q "$n" 2>/dev/null | cut -d' ' -f2) || continue
        new=$(rpc "info?arg%5B%5D=$(urlq "$n")" | jq -r '.results[0].Version // empty')
        [ -n "$new" ] && [ "$(vercmp "$new" "$v")" -gt 0 ] || continue
        say "$n: $v -> $new"
        SEEN=(); ORDER=(); NAMES=(); REPO_DEPS=()
        aur "$n"
    done < "$LIST"
    say "Everything is up to date"
}

# ---- for the App Center --------------------------------------------------------------------------------------------------

search() {          # repo|aur <tab> name <tab> version <tab> installed <tab> votes <tab> description
    local q="$*"
    [ -n "$q" ] || return 0
    pacman -Ss --color never -- "$@" 2>/dev/null | awk -v OFS='\t' '
        /^[^ ]/ { split($1, rn, "/"); name = rn[2]; ver = $2; inst = ($0 ~ /\[installed/) ? 1 : 0; next }
        /^    / { sub(/^    /, ""); print "repo", name, ver, inst, 0, $0 }' | head -n 60
    rpc "search/$(urlq "$q")?by=name-desc" 2>/dev/null |
        jq -r '.results | sort_by(-.Popularity) | .[:60][] | ["aur", .Name, .Version, "0", (.NumVotes|tostring), (.Description // "" | gsub("[\t\n]"; " "))] | @tsv' |
        while IFS=$'\t' read -r s n v i votes d; do
            pacman -Q "$n" >/dev/null 2>&1 && i=1
            printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$s" "$n" "$v" "$i" "$votes" "$d"
        done
}

list() {
    [ -f "$LIST" ] || return 0
    local src n v
    while read -r src n; do
        v=$(pacman -Q "$n" 2>/dev/null | cut -d' ' -f2) || continue
        printf '%s\t%s\t%s\n' "$src" "$n" "$v"
    done < "$LIST"
}

cmd=${1:-}; shift || true
case "$cmd" in
    setup) setup ;;
    install) [ $# -gt 0 ] || die "which packages?"; install "$@" ;;
    aur) [ $# = 1 ] || die "one AUR package at a time"; aur "$1" ;;
    remove) [ $# -gt 0 ] || die "which packages?"; remove "$@" ;;
    upgrade) upgrade ;;
    search) search "$@" ;;
    list) list ;;
    *) die "inside.sh: unknown command $cmd" ;;
esac
