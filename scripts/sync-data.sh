#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Lauri Lavanti. See NOTICE for the attribution term.
# Copy one municipality's decision history from a kuntapaatokset checkout into data/<muni>/.
#
#   scripts/sync-data.sh <kuntapaatokset checkout> <municipality slug>
#
# Copies what the bot reads: bodies.json, the rosters that party attribution uses, and
# meetings/. Leaves out candidates-*.json, persons.json and every other derived file. Then
# `python -m bot trim` cuts the copy down to the fields the bot reads and drops the bodies in
# data/<muni>/EXCLUDE (bot/trim.py).
# Meetings the bot crawled itself are overwritten by the dataset's version of the same id.
# Records the kuntapaatokset commit in data/<muni>/SOURCE and in KUNTAPAATOKSET_REF, which CI
# checks out: the parser that wrote the data has to match the one the bot runs (a parser
# change means reparse there, then sync). The commit must be pushed, or CI cannot fetch it.
set -euo pipefail
kp=${1:?kuntapaatokset checkout}
muni=${2:?municipality slug}
case "$muni" in
  ""|*/*|.*) echo "bad municipality slug: $muni" >&2; exit 1 ;;
esac
src="$kp/data/$muni"
root="$(cd "$(dirname "$0")/.." && pwd)"
dst="$root/data/$muni"
[ -f "$src/bodies.json" ] || { echo "no $src/bodies.json" >&2; exit 1; }
rev=$(git -C "$kp" rev-parse HEAD)
if [ -z "$(git -C "$kp" branch -r --contains "$rev" 2>/dev/null)" ]; then
  echo "kuntapaatokset $rev is on no remote branch: push it first" >&2
  exit 1
fi
mkdir -p "$dst/meetings"
cp "$src/bodies.json" "$dst/"
shopt -s nullglob
rosters=("$src"/roster-*.json)
shopt -u nullglob
if [ ${#rosters[@]} -gt 0 ]; then
  cp "${rosters[@]}" "$dst/"
fi
cp -r "$src/meetings/." "$dst/meetings/"
kp_abs="$(cd "$kp" && pwd)"
# From $root: `-m bot` looks in the working directory first.
(cd "$root" && PYTHONPATH="$kp_abs${PYTHONPATH:+:$PYTHONPATH}" python3 -m bot trim "$dst")
printf 'kuntapaatokset %s\nsynced %s\n' "${rev:0:7}" "$(date -u +%F)" > "$dst/SOURCE"
echo "$rev" > "$root/KUNTAPAATOKSET_REF"
echo "$dst: $(find "$dst/meetings" -name '*.json' | wc -l) meetings, KUNTAPAATOKSET_REF ${rev:0:7}"
