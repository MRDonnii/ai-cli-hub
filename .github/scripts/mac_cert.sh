#!/bin/bash
# Puts our self-signed certificate in a temporary keychain and prints its fingerprint as the step output
# "identity". No output means: sign ad hoc. Never fails the build.
set -uo pipefail

if [ -z "${MAC_CERT_P12:-}" ] || [ -z "${MAC_CERT_PASSWORD:-}" ]; then
  echo "::warning::MAC_CERT_P12 is not set. The app is signed ad hoc, and macOS asks for the microphone again after every update."
  exit 0
fi

keychain="$RUNNER_TEMP/aihub.keychain-db"
p12="$RUNNER_TEMP/aihub.p12"
pem="$RUNNER_TEMP/aihub.pem"
probe="$RUNNER_TEMP/aihub-probe"
trap 'rm -f "$p12" "$pem" "$probe"' EXIT

give_up() {
  echo "::warning::$1 The app is signed ad hoc, and macOS asks for the microphone again after this update."
  exit 0
}

load() {
  local pw
  pw="$(openssl rand -hex 24)"
  echo "::add-mask::$pw"
  printf '%s' "$MAC_CERT_P12" | base64 -D > "$p12" &&
    security create-keychain -p "$pw" "$keychain" &&
    security set-keychain-settings -lut 21600 "$keychain" &&
    security unlock-keychain -p "$pw" "$keychain" &&
    security import "$p12" -f pkcs12 -k "$keychain" -P "$MAC_CERT_PASSWORD" -T /usr/bin/codesign >/dev/null &&
    # Lets codesign use the key without a dialog that nobody could answer
    security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$pw" "$keychain" >/dev/null &&
    # codesign only looks in keychains on the search list
    security list-keychains -d user | tr -d '" ' | tr '\n' '\0' | xargs -0 security list-keychains -d user -s "$keychain"
}

# Signs a small program and checks that its identity follows the certificate.
works() {
  cp /usr/bin/true "$probe" &&
    codesign --force --sign "$identity" "$probe" &&
    codesign --verify --strict "$probe" &&
    codesign -d -r- "$probe" 2>/dev/null | grep -qi "$identity"
}

load || give_up "The certificate could not be loaded."

# Not "find-identity -v": that hides certificates macOS does not trust, and ours is one of them.
security find-identity -p codesigning "$keychain"
identity="$(security find-certificate -a -Z "$keychain" | awk '/^SHA-1 hash:/ { print $3; exit }')"
[ -n "$identity" ] || give_up "The certificate was not found in the keychain."

if ! works; then
  # Not needed on the macOS versions we know, but some setups only sign with a trusted certificate.
  echo "Signing did not work at once. Trying again with the certificate marked as trusted on this machine."
  security find-certificate -p "$keychain" > "$pem"
  sudo -n security authorizationdb write com.apple.trust-settings.admin allow
  # perl, because macOS has no timeout command, and a hidden dialog must not hold the build
  perl -e 'alarm 30; exec @ARGV' sudo -n security add-trusted-cert -d -r trustRoot -p codeSign -k /Library/Keychains/System.keychain "$pem"
  works || give_up "The certificate cannot be used for signing on this machine."
fi

echo "identity=$identity" >> "$GITHUB_OUTPUT"
echo "Signing with our own certificate $identity"
