FROM debian:bookworm-slim AS guest
RUN apt-get update && apt-get install -y --no-install-recommends python3 util-linux mount && rm -rf /var/lib/apt/lists/* && mkdir -p /work && touch /etc/agent-guest
COPY guest.py /opt/guest.py
COPY image/init /agent-init
RUN chmod 755 /agent-init
FROM debian:bookworm-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends e2fsprogs
COPY --from=guest / /rootfs/
RUN mkfs.ext4 -q -F -O ^orphan_file -d /rootfs /rootfs.ext4 512M
FROM scratch
COPY --from=build /rootfs.ext4 /
