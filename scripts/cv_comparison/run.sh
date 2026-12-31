#!/usr/bin/env bash
set -euo pipefail

provider="${1:?usage: run.sh openai|openrouter|google [--live] [--model NAME]}"
shift
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
results="cv-comparison-results"
mkdir -p "$results"

analyse() {
  local implementation="$1" packages="$2"
  shift 2
  MSYS_NO_PATHCONV=1 docker run --rm \
    --volume "$(pwd -W 2> /dev/null || pwd):/repo:ro" \
    --volume "$(pwd -W 2> /dev/null || pwd)/$results:/results" \
    --env OPENAI_API_KEY --env OPENROUTER_API_KEY --env GOOGLE_API_KEY \
    --env PYTHONDONTWRITEBYTECODE=1 --env PIP_ROOT_USER_ACTION=ignore --env PIP_DISABLE_PIP_VERSION_CHECK=1 \
    python:3.12-slim bash -ec "
      cp -r /repo/libs /tmp/libs
      cd /tmp/libs
      pip install --quiet $packages ./contracts
      cd /repo
      python scripts/cv_comparison/compare.py run $implementation /results/$implementation-$provider.json \
        --provider $provider $*
      if [ $implementation = current ]; then
        python scripts/cv_comparison/compare.py report /results/legacy-$provider.json /results/current-$provider.json
      fi"
}

analyse legacy "langchain==0.3.27 langchain-core==0.3.74 langchain-openai==0.3.32 langchain-google-genai==2.1.9 \
  openai==1.109.1 pydantic==2.11.7" "$@"
analyse current "./ai_providers" "$@"
