#!/usr/bin/env bash
# Usage: HF_TOKEN=hf_xxx ./deploy/huggingface/push.sh <hf-user>/<space-name>
set -euo pipefail
space="${1:?usage: HF_TOKEN=... $0 <hf-user>/<space-name>}"
: "${HF_TOKEN:?set HF_TOKEN to a Hugging Face token with write access}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git clone -q "https://user:${HF_TOKEN}@huggingface.co/spaces/${space}" "$work/space"
cd "$work/space"
find . -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
cp "$root/deploy/huggingface/README.md" README.md
cp "$root/deploy/huggingface/Dockerfile" Dockerfile
mkdir -p deploy/huggingface samples
cp "$root/deploy/huggingface/start.sh" deploy/huggingface/
rsync -a --exclude node_modules --exclude .next --exclude test-results --exclude __pycache__ \
  --exclude .pytest_cache --exclude storage "$root/backend" "$root/frontend" .
cp -r "$root/samples/files" samples/files
git lfs install --local >/dev/null 2>&1 || true
git lfs track "*.pdf" "*.png" "*.jpg" "*.xlsx" >/dev/null 2>&1 || true
git add -A
git -c user.name=deploy -c user.email=deploy@localhost commit -qm "Deploy CareGuide Document Intelligence demo" || true
git push -q origin HEAD:main
echo "Pushed. Watch the build at https://huggingface.co/spaces/${space}"
