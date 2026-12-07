#!/bin/sh
# Cold physical copy of the entire PostgreSQL cluster. See README.bootstrap.md.
set -eu
if [ "$#" -ne 3 ]; then
    echo 'usage: volume-copy.sh backup|restore VOLUME ARCHIVE' >&2
    exit 2
fi
action=$1
volume=$2
archive=$3
image=${POSTGRES_COPY_IMAGE:-pgvector/pgvector@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd}
case "$action" in backup|restore) ;; *) echo 'invalid action' >&2; exit 2;; esac
valid_archive() {
    # Scan the complete stream before touching a restore target. A marker at
    # the start alone must not make a truncated archive appear restorable.
    tar -tf "$1" >/dev/null && tar -tf "$1" | grep -qx './PG_VERSION'
}
docker volume inspect "$volume" >/dev/null
# A stopped database is required for a consistent physical copy. Reject every
# running container using the volume, not just the expected Compose service.
if [ -n "$(docker ps --quiet --filter "volume=$volume")" ]; then
    echo 'volume is in use by a running container' >&2
    exit 1
fi
if [ "$action" = backup ]; then
    [ ! -e "$archive" ] || { echo 'archive already exists' >&2; exit 1; }
    umask 077
    temporary=$(mktemp "${archive}.tmp.XXXXXXXX")
    trap 'rm -f "$temporary"' EXIT HUP INT TERM
    docker run --pull never --rm --network none --mount "type=volume,src=$volume,dst=/data,readonly" \
        --entrypoint tar "$image" --numeric-owner -C /data -cf - . > "$temporary"
    # A cluster marker catches accidental copies of an empty or wrong volume.
    valid_archive "$temporary" || { echo 'not a PostgreSQL cluster' >&2; exit 1; }
    # Never overwrite an existing archive, including in a concurrent backup.
    ln "$temporary" "$archive"
    rm -f "$temporary"
    trap - EXIT HUP INT TERM
else
    [ -f "$archive" ] || { echo 'archive not found' >&2; exit 1; }
    valid_archive "$archive" || { echo 'not a PostgreSQL cluster archive' >&2; exit 1; }
    docker run --pull never --rm --network none --mount "type=volume,src=$volume,dst=/data" \
        --entrypoint sh "$image" -c 'test -z "$(ls -A /data)"' || {
            echo 'restore requires an empty volume' >&2; exit 1;
        }
    docker run --pull never --rm -i --network none --mount "type=volume,src=$volume,dst=/data" \
        --entrypoint tar "$image" --numeric-owner -C /data -xf - < "$archive"
fi
