#!/bin/bash
# TrapCoin seed node - startup script for a Linux VM (Ubuntu 24.04, x86_64)
[ -f /opt/trapcoin/.done ] && exit 0
exec > /var/log/trapcoin-setup.log 2>&1
fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab
mkdir -p /opt/trapcoin && cd /opt/trapcoin
curl -sSL -o tc.tar.gz https://github.com/duccio2001dm-design/trapcoin/raw/main/download/TrapCoin-Linux.tar.gz
tar xzf tc.tar.gz
useradd -r -m -d /var/lib/trapcoin trapcoin || true
mkdir -p /var/lib/trapcoin/data
cat > /var/lib/trapcoin/data/trapcoin.conf <<CONF
server=1
listen=1
port=41337
rpcport=41340
maxconnections=64
dbcache=64
CONF
chown -R trapcoin:trapcoin /var/lib/trapcoin
cat > /etc/systemd/system/trapcoind.service <<UNIT
[Unit]
Description=TrapCoin node
After=network-online.target
[Service]
User=trapcoin
ExecStart=/opt/trapcoin/TrapCoin/bin/trapcoind -datadir=/var/lib/trapcoin/data -disablewallet -minerfastmode=0
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now trapcoind
touch /opt/trapcoin/.done
echo SETUP_DONE
