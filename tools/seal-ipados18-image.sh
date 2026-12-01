#!/bin/bash
# Encrypt a verified image before the public fork's CI uploads it.
set -euo pipefail
src=$1
out=$2
recipient=$3
[[ $recipient =~ ^age1[023456789acdefghjklmnpqrstuvwxyz]{58}$ ]] || {
    echo 'expected an age X25519 recipient' >&2
    exit 2
}
[[ ! -e $out && ! -L $out ]] || { echo 'encrypted output already exists' >&2; exit 2; }

work=$(mktemp -d)
trap 'rm -f "$work/age.tar.gz" "$work/age/age"; rmdir "$work/age" "$work" 2>/dev/null || true' EXIT
curl --fail --silent --show-error --location --retry 3 --output "$work/age.tar.gz" \
    https://github.com/FiloSottile/age/releases/download/v1.3.2/age-v1.3.2-darwin-amd64.tar.gz
printf '%s  %s\n' 1d1e4bc66e1427edad7739ae7616157de0e79db8b6d2a1497d7d9925fb06a539 "$work/age.tar.gz" | shasum -a 256 --check
tar -xzf "$work/age.tar.gz" -C "$work" age/age

shasum -a 256 "$src"
gzip -1 -c "$src" | "$work/age/age" --encrypt --recipient "$recipient" --output "$out"
