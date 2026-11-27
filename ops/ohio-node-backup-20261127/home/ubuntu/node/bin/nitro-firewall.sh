#!/bin/bash
# RPC 8547/8548 and Feed relay 9642 only from loopback and live engine host (172.31.17.139). Idempotent.
iptables -N NITRO_RPC 2>/dev/null || iptables -F NITRO_RPC
iptables -A NITRO_RPC -i lo -j ACCEPT
iptables -A NITRO_RPC -s 172.31.17.139/32 -j ACCEPT
iptables -A NITRO_RPC -j DROP
iptables -C INPUT -p tcp -m multiport --dports 8547,8548,9642 -j NITRO_RPC 2>/dev/null || iptables -I INPUT 1 -p tcp -m multiport --dports 8547,8548,9642 -j NITRO_RPC
