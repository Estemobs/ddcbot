#!/usr/bin/env bash
set -euo pipefail

cd /repo
git config --global --add safe.directory /repo

BRANCH="${GIT_BRANCH:-master}"
INTERVAL="${CHECK_INTERVAL:-60}"
# Last revision whose images were built and started successfully. Kept inside
# .git so it survives updater restarts and is never tracked by git.
DEPLOYED_FILE=".git/ddcbot-deployed-rev"

echo "[updater] surveillance de la branche '${BRANCH}' toutes les ${INTERVAL}s"

deploy() {
    docker compose build ddcbot \
        && docker compose up -d ddcbot \
        && docker compose build dashboard \
        && docker compose up -d dashboard
}

while true; do
    git fetch --quiet origin "${BRANCH}" || echo "[updater] échec du git fetch, nouvelle tentative dans ${INTERVAL}s"

    LOCAL_REV="$(git rev-parse HEAD || echo local)"
    REMOTE_REV="$(git rev-parse "origin/${BRANCH}" 2>/dev/null || echo unknown)"

    if [ "${LOCAL_REV}" != "${REMOTE_REV}" ] && [ "${REMOTE_REV}" != "unknown" ]; then
        echo "[updater] nouvelle version détectée (${LOCAL_REV:0:7} -> ${REMOTE_REV:0:7}), mise à jour..."
        if git merge --ff-only "origin/${BRANCH}"; then
            LOCAL_REV="${REMOTE_REV}"
        else
            echo "[updater] échec du git merge --ff-only, nouvelle tentative dans ${INTERVAL}s"
        fi
    fi

    # Rebuild whenever the checked-out code is not the deployed one, so that a
    # failed build is retried instead of leaving new code on an old image.
    DEPLOYED_REV="$(cat "${DEPLOYED_FILE}" 2>/dev/null || echo none)"
    if [ "${LOCAL_REV}" != "${DEPLOYED_REV}" ]; then
        if deploy; then
            echo "${LOCAL_REV}" > "${DEPLOYED_FILE}"
            echo "[updater] bot et dashboard redémarrés sur ${LOCAL_REV:0:7}"
        else
            echo "[updater] échec du build/redémarrage sur ${LOCAL_REV:0:7}, nouvelle tentative dans ${INTERVAL}s"
        fi
    fi

    sleep "${INTERVAL}"
done
