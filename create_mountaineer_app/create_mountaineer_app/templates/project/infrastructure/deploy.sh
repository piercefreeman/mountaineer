{% if use_kamal -%}
#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
if ! command -v kamal-py >/dev/null; then
  echo "Install kamal-py with: uv tool install kamal-py" >&2
  exit 1
fi
if [[ $# -eq 0 ]]; then
  set -- deploy
fi
exec kamal-py -c infrastructure/kamal/app/deploy.yml "$@"
{% endif %}
