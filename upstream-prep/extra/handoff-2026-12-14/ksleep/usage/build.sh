#!/bin/bash
# Build as the desktop user. Install only into this experiment directory.
set -eu; cd /var/lib/k1214/usage
d=$(mktemp -d /tmp/komodo-usage-src.XXXXXXXX); chown phoneuser "$d"
trap 'rm -f "$d/feed"; rmdir "$d"' EXIT
runuser -u phoneuser -- g++ -std=c++17 -O2 -fPIC -Wall -Wextra -Werror feed.cpp -o "$d/feed" $(pkg-config --cflags --libs Qt6OpenGL)
install -m755 "$d/feed" ./feed.new
mv -f feed.new feed
