#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

# Run from the deployed Compose project directory. The repository must have origin configured.
version="${1:?Usage: bash update-callmind.sh v3.9.10}"
[[ "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Invalid release tag" >&2; exit 1; }
base="${CALLMIND_COMPOSE_FILE:-docker-compose.yml}"
[[ -f "$base" && -f .env ]] || { echo "Run in the project directory with .env and Compose file" >&2; exit 1; }
command -v python3 >/dev/null
docker compose version >/dev/null
git fetch origin "refs/tags/$version:refs/tags/$version"
release_dir=".callmind-releases/$version"
mkdir -p "$release_dir"
git show "$version:release-manifest.json" > "$release_dir/manifest.json"
git show "$version:deploy/compose.knowledge.yml" > "$release_dir/knowledge.yml"
python3 - "$release_dir" "$version" <<'PY'
import json, pathlib, re, sys
d = pathlib.Path(sys.argv[1])
m = json.loads((d / 'manifest.json').read_text())
if m['callmind_version'] != sys.argv[2]:
    raise SystemExit('Manifest version mismatch')
for key in ('callmind_image', 'anythingllm_image'):
    if not re.fullmatch(r'[a-zA-Z0-9./:_@-]+', m[key]):
        raise SystemExit('Invalid image reference')
(d / 'images.env').write_text('CALLMIND_IMAGE=' + m['callmind_image'] + '\nANYTHINGLLM_IMAGE=' + m['anythingllm_image'] + '\n')
PY
compose=(docker compose --env-file .env --env-file "$release_dir/images.env" -f "$base" -f "$release_dir/knowledge.yml" --profile knowledge)
# Shell environment overrides Compose env files. Use the manifest values explicitly.
set -a
source "$release_dir/images.env"
set +a
"${compose[@]}" config --quiet

backup="backups/callmind-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$backup"
cp .env "$backup/project.env"
cp "$base" "$backup/compose.yml"
if [[ -f .callmind-current.env ]]; then cp .callmind-current.env "$backup/previous-images.env"; fi
echo "Backing up PostgreSQL to $backup"
"${compose[@]}" exec -T postgres sh -c 'PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$backup/postgres.dump"
[[ -s "$backup/postgres.dump" ]] || { echo "Empty database backup" >&2; exit 1; }
existing=$("${compose[@]}" ps -aq anythingllm)
if [[ -n "$existing" ]]; then
  echo "Backing up AnythingLLM storage"
  docker exec "$existing" tar -czf - -C /app/server/storage . > "$backup/anythingllm.tar.gz"
  [[ -s "$backup/anythingllm.tar.gz" ]] || { echo "Empty AnythingLLM backup" >&2; exit 1; }
fi
echo "Pulling pinned images"
"${compose[@]}" pull anythingllm call-analytics call-worker
echo "Starting AnythingLLM and Callmind"
"${compose[@]}" up -d --wait anythingllm
"${compose[@]}" up -d --wait call-analytics call-worker
"${compose[@]}" exec -T call-analytics python -c 'from app.modules.knowledge_base import provider; provider.request(provider.workspace()) if provider.configured() else print("AnythingLLM workspace not configured; connection check skipped")'
cp "$release_dir/images.env" .callmind-current.env
echo "Updated to $version. Backup: $backup"
echo "Use: docker compose --env-file .env --env-file .callmind-current.env -f $base -f $release_dir/knowledge.yml --profile knowledge ps"
echo "If migration or startup fails, inspect logs and restore from backup before downgrading."
