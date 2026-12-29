#!/bin/sh
# The tests in a container with the settings of the service's: docker/test.sh [arguments of pytest]
set -eu
cd "$(dirname "$0")/.."
# the service's file asks for these, and the tests run between a depot and a dock of their own
export DEPOT=unused DOCK=unused DOCK_TOKEN=unused
trap 'docker compose -f compose.test.yaml down --volumes' EXIT
docker compose -f compose.test.yaml build tests
docker compose -f compose.test.yaml run --rm tests "$@"
