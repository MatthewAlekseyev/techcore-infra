#!/bin/sh
# TechCore: machine resolver fix (dnsmasq port=0 => lo.dnsmasq is dead poison).
set -e
resolvconf -d lo.dnsmasq 2>/dev/null || true
resolvconf -a enp0s3 < /etc/net/ifaces/enp0s3/resolv.conf
resolvconf -u
