#!/usr/bin/env bash
set -euo pipefail

cd /repo
git config --global --add safe.directory /repo

BRANCH="${GIT_BRANCH:-master}"
INTERVAL="${CHECK_INTERVAL:-60}"
# Last revision whose images were built and started successfully. Kept inside
# .git so it survives updater restarts and is never tracked by git.
DEPLOYED_FILE=".git/ddcbot-deployed-rev"

echo "[updater] watching branch '${BRANCH}' every ${INTERVAL}s"

deploy() {
    docker compose build ddcbot \
        && docker compose up -d ddcbot \
        && docker compose build dashboard \
        && docker compose up -d dashboard
}

while true; do
    git fetch --quiet origin "${BRANCH}" || echo "[updater] git fetch failed, retrying in ${INTERVAL}s"

    LOCAL_REV="$(git rev-parse HEAD || echo local)"
    REMOTE_REV="$(git rev-parse "origin/${BRANCH}" 2>/dev/null || echo unknown)"

    if [ "${LOCAL_REV}" != "${REMOTE_REV}" ] && [ "${REMOTE_REV}" != "unknown" ]; then
        echo "[updater] new version detected (${LOCAL_REV:0:7} -> ${REMOTE_REV:0:7}), updating..."
        if git merge --ff-only "origin/${BRANCH}"; then
            LOCAL_REV="${REMOTE_REV}"
        else
            echo "[updater] git merge --ff-only failed, retrying in ${INTERVAL}s"
        fi
    fi

    # Rebuild whenever the checked-out code is not the deployed one, so that a
    # failed build is retried instead of leaving new code on an old image.
    DEPLOYED_REV="$(cat "${DEPLOYED_FILE}" 2>/dev/null || echo none)"
    if [ "${LOCAL_REV}" != "${DEPLOYED_REV}" ]; then
        if deploy; then
            echo "${LOCAL_REV}" > "${DEPLOYED_FILE}"
            echo "[updater] bot and dashboard restarted on ${LOCAL_REV:0:7}"
        else
            echo "[updater] build/restart failed on ${LOCAL_REV:0:7}, retrying in ${INTERVAL}s"
        fi
    fi

    sleep "${INTERVAL}"
done
