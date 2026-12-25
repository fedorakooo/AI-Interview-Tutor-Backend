#!/usr/bin/env bash
# Builds the versioned images of the open edition and checks them. It publishes nothing.
#
# Usage: scripts/release/build_images.sh <version> [service...]
# The images get the name $IMAGE_REGISTRY/<service>:<version>, by default ai-interview-tutor/<service>:<version>.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

declare -A directories=(
  [platform-core]=apps/platform-core
  [interview-service]=apps/interview-runtime
  [analyze-service]=workers/cv-analysis
  [ai-processing-service]=workers/ai-processing
  [notification-service]=workers/notification
)

version="${1:-}"
if ! [[ "$version" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]] || [[ "$version" == latest ]]; then
  echo "Usage: $0 <version> [service...]. The version is the tag of the images, for example 1.0.0" >&2
  exit 2
fi
shift
services=("$@")
((${#services[@]})) || services=("${!directories[@]}")

# The label names a commit, so the images must hold exactly this commit.
if [[ -n "$(git status --porcelain)" ]]; then
  echo "The working tree has changes that are not committed. Commit or remove them first." >&2
  exit 1
fi
revision="$(git rev-parse HEAD)"
registry="${IMAGE_REGISTRY:-ai-interview-tutor}"

python="$(command -v python3 || command -v python)"
images=()
for service in "${services[@]}"; do
  directory="${directories[$service]:?unknown service $service}"
  image="$registry/$service:$version"
  docker build --file "$directory/Dockerfile" --tag "$image" \
    --label "org.opencontainers.image.version=$version" \
    --label "org.opencontainers.image.revision=$revision" \
    --label "org.opencontainers.image.source=https://github.com/fedorakooo/AI-Interview-Tutor-Backend" \
    .
  images+=("$service=$image")
done
"$python" scripts/release/check_open_edition.py "${images[@]}"
printf 'Built %s\n' "${images[@]#*=}"
