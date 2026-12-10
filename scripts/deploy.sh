#!/bin/sh
# Starts staging or production on exactly the image given, then checks
# that it answers.
#
#   scripts/deploy.sh staging REGISTRY/labtracker@sha256:...
#   scripts/deploy.sh --back-on-failure prod REGISTRY/labtracker@sha256:...
#
# The image is named by its digest, never by a tag. A tag can be moved to
# other code. A digest names one image, so what production runs is what
# staging ran and what the pipeline scanned.
#
# The deploy has worked when the stack is healthy, the app runs on the
# image asked for, and scripts/smoke_test.py passes against it. With
# --back-on-failure, a deploy that has not worked is replaced by the image
# that was running before. The script still exits 1, so whoever started it
# knows the new image never went live.
#
# It needs Docker with Compose, and a "docker login" first if the registry
# asks for one. The pipeline runs it, and sets HEALTH_PATH to the health
# page it was told about. So can a person, and /health is used.
set -eu

back=no
if [ "${1:-}" = "--back-on-failure" ]; then
    back=yes
    shift
fi
if [ $# -ne 2 ]; then
    echo "usage: deploy.sh [--back-on-failure] staging|prod IMAGE@sha256:DIGEST" >&2
    exit 2
fi
environment=$1
image=$2

cd "$(dirname "$0")/.."
file="compose.$environment.yaml"
if [ ! -f "$file" ]; then
    echo "There is no $file, so no environment called $environment." >&2
    exit 2
fi
case "$image" in
    *@sha256:*) ;;
    *)
        echo "Name the image by its digest (name@sha256:...), not by a tag." >&2
        exit 2
        ;;
esac

compose() {
    docker compose -f "$file" "$@"
}

# The image the app's container was started from, or nothing if there is
# no such container.
running() {
    id=$(LABTRACKER_IMAGE=unused compose ps --all --quiet app 2> /dev/null | head -n 1)
    if [ -n "$id" ]; then
        docker inspect --format '{{.Config.Image}}' "$id"
    fi
}

# Starts the stack on one image and checks it. The smoke test runs in a
# container of its own on the stack's network, and asks the app over that
# network as a browser would.
start() {
    export LABTRACKER_IMAGE="$1"
    case "$1" in
        *@sha256:*) docker pull --quiet "$1" > /dev/null || return 1 ;;
    esac
    compose up --detach --no-build --wait || return 1
    if [ "$(running)" != "$1" ]; then
        echo "The app is not running on the image asked for." >&2
        return 1
    fi
    compose run --rm --no-deps -T app python - http://app:8080 "${HEALTH_PATH:-/health}" \
        < scripts/smoke_test.py
}

previous=$(running)

echo "Deploying to $environment: $image"
if start "$image"; then
    echo "$environment now runs $image"
    exit 0
fi

echo "The deploy to $environment did not work." >&2
compose logs --tail 40 app >&2 || true
if [ "$back" = no ]; then
    echo "$environment is left as it is, to be looked at." >&2
elif [ -z "$previous" ]; then
    echo "Nothing was running before, so there is nothing to go back to." >&2
elif [ "$previous" = "$image" ]; then
    echo "This image was already the one running, so there is nothing to go back to." >&2
else
    echo "Going back to $previous" >&2
    if start "$previous"; then
        echo "$environment is back on $previous" >&2
    else
        echo "Going back did not work either. $environment needs a person." >&2
    fi
fi
exit 1
