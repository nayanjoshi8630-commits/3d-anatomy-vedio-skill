#!/usr/bin/env bash
set -euo pipefail

SKILL_NAME="generating-anatomy-3d-videos"
CANONICAL_DIR=".agents/skills/${SKILL_NAME}"
CLAUDE_DIR=".claude/skills"
CLAUDE_LINK="${CLAUDE_DIR}/${SKILL_NAME}"

# 1. Create canonical flat 1-level directory structure
mkdir -p "${CANONICAL_DIR}/scripts" \
         "${CANONICAL_DIR}/references" \
         "${CANONICAL_DIR}/assets" \
         "${CLAUDE_DIR}"

# 2. Create or verify relative symlink for Claude Code
EXPECTED_TARGET="../../${CANONICAL_DIR}"

if [ -L "${CLAUDE_LINK}" ]; then
    CURRENT_TARGET="$(readlink "${CLAUDE_LINK}")"
    if [ "${CURRENT_TARGET}" != "${EXPECTED_TARGET}" ]; then
        echo "ERROR: Symlink drift detected (${CURRENT_TARGET} != ${EXPECTED_TARGET})" >&2
        exit 1
    fi
elif [ -e "${CLAUDE_LINK}" ]; then
    echo "ERROR: ${CLAUDE_LINK} exists and is not a symlink. Remove or migrate it first." >&2
    exit 1
else
    ln -s "${EXPECTED_TARGET}" "${CLAUDE_LINK}"
fi

echo "OK: Canonical skill at ${CANONICAL_DIR} linked to ${CLAUDE_LINK}"
