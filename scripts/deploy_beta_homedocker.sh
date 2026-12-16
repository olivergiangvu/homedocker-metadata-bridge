#!/usr/bin/env bash
# RC.5 deployment history remains in the immutable RC commits.
# Stable branch must not accidentally restore the old v0.4.6 baseline.
echo "The RC.5 beta helper is retired. Use scripts/deploy_stable_homedocker.sh with the exact v0.5.0 release commit SHA for stable deployment or rollback." >&2
exit 2
