#!/bin/sh
# Creates .env from .env.example with new random secrets. Never overwrites an existing .env.
set -eu
cd "$(dirname "$0")/.."

if [ -e .env ]; then
  echo ".env already exists, so nothing was changed."
  exit 0
fi

random_hex() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
key=$(head -c 32 /dev/urandom | base64 | tr -d '\n')

umask 077
sed -e "s|^PWEB_DB_PASSWORD=.*|PWEB_DB_PASSWORD=$(random_hex)|" \
    -e "s|^PWEB_JWT_SECRET=.*|PWEB_JWT_SECRET=$(random_hex)|" \
    -e "s|^PWEB_ENCRYPTION_KEY=.*|PWEB_ENCRYPTION_KEY=$key|" \
    .env.example > .env
echo "Created .env with new secrets. Keep a backup of PWEB_ENCRYPTION_KEY."
