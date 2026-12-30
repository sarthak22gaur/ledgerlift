#!/bin/sh
# Install or update LedgerLift for this user, then open it:
#
#   curl -fsSL https://github.com/sarthak22gaur/ledgerlift/releases/latest/download/install.sh | sh
#
# Your ledger is in a folder of its own, which this script never touches.
# scripts/build_release.py fills in the @...@ values for one release.

set -eu

fail() {
    printf '\nLedgerLift was not installed: %s\n' "$1" >&2
    exit 1
}

download() {
    # Without --retry: with it, the curl of some macOS versions reports success after a 404.
    curl -fsSL -o "$2" "$1" || fail "$1 could not be downloaded. Nothing was changed."
}

checksum() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1
}

# Replacing the files of a running copy would mix two versions.
check_not_running() {
    case "$(uname -s)" in
        Darwin) home="$HOME/Library/Application Support/LedgerLift" ;;
        *) home="${XDG_DATA_HOME:-$HOME/.local/share}/LedgerLift" ;;
    esac
    record="${LEDGERLIFT_HOME:-$home}/running.json"
    [ -f "$record" ] || return 0
    port=$(sed -n 's/.*"port": *\([0-9][0-9]*\).*/\1/p' "$record")
    if curl -fs --max-time 5 "http://127.0.0.1:$port/api/status" >/dev/null 2>&1; then
        fail "it is running. Press Ctrl+C in its Terminal window, then run this again. Nothing was changed."
    fi
}

# Everything is in a function that is called on the last line, so that a script which was
# only downloaded in part does nothing.
main() {
    wheel='@WHEEL@'
    sha256='@SHA256@'
    release="${LEDGERLIFT_RELEASE_URL:-https://github.com/sarthak22gaur/ledgerlift/releases/download/@TAG@}"
    case "$wheel" in @*) fail "this copy of install.sh is not from a release." ;; esac

    check_not_running
    folder=$(mktemp -d)
    trap 'rm -rf "$folder"' EXIT
    trap 'exit 130' INT TERM

    echo "Downloading LedgerLift..."
    download "$release/$wheel" "$folder/$wheel"
    [ "$(checksum "$folder/$wheel")" = "$sha256" ] ||
        fail "the download is incomplete or damaged. Nothing was changed. Try again."

    if command -v uv >/dev/null 2>&1; then
        uv=uv
    elif [ -x "$HOME/.local/bin/uv" ]; then
        uv="$HOME/.local/bin/uv"
    else
        echo "Installing uv, which installs and updates LedgerLift..."
        download https://astral.sh/uv/install.sh "$folder/uv.sh"
        UV_INSTALL_DIR="$HOME/.local/bin" sh "$folder/uv.sh" || fail "uv could not be installed."
        uv="$HOME/.local/bin/uv"
    fi

    "$uv" tool install --force --reinstall --python 3.13 "$folder/$wheel" ||
        fail "see the message above. An earlier version, if you had one, is still installed."
    rm -rf "$folder"

    # So that a new Terminal window finds the ledgerlift command.
    command -v ledgerlift >/dev/null 2>&1 || "$uv" tool update-shell >/dev/null 2>&1 || true

    echo "Starting LedgerLift. Next time, open a new Terminal window and run: ledgerlift"
    exec "$("$uv" tool dir --bin)/ledgerlift"
}

main "$@"
