#!/bin/sh
# Generate the runtime config from container environment at startup.
# No API token is baked into the image; an unset token becomes an empty string.
set -eu

CONFIG_PATH="/usr/share/nginx/html/config.js"
API_BASE="${CONSOLE_API_BASE_URL:-/api}"
API_TOKEN="${CONSOLE_API_TOKEN:-}"

json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' | tr '\n\r' '  '
}

cat > "$CONFIG_PATH" <<EOF
window.__CONSOLE_CONFIG__ = {
  apiBaseUrl: "$(json_escape "$API_BASE")",
  apiToken: "$(json_escape "$API_TOKEN")",
};
EOF
