#!/bin/bash
# TrapCoin seed node - startup script for a Linux VM (Ubuntu 24.04, x86_64).
# Runs at every boot: first-time setup once, then always updates to the latest
# release, the block explorer (port 80) and the XMRig stratum pool (port 3333).
# The node itself never mines.
exec >> /var/log/trapcoin-setup.log 2>&1
echo "=== $(date -u) boot update"
REPO=https://github.com/duccio2001dm-design/trapcoin/raw/main
RAW=https://raw.githubusercontent.com/duccio2001dm-design/trapcoin/main

if [ ! -f /opt/trapcoin/.done ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab
  useradd -r -m -d /var/lib/trapcoin trapcoin || true
  mkdir -p /opt/trapcoin /var/lib/trapcoin/data
  touch /opt/trapcoin/.done
fi

# --- binaries
mkdir -p /opt/trapcoin && cd /opt/trapcoin
if curl -fsSL -o tc.tar.gz.new "$REPO/download/TrapCoin-Linux.tar.gz"; then
  systemctl stop trapcoin-stratum trapcoin-explorer trapcoind 2>/dev/null
  rm -rf TrapCoin && tar xzf tc.tar.gz.new && mv tc.tar.gz.new tc.tar.gz
fi
curl -fsSL -o trapcoin-explorer.py "$RAW/deploy/trapcoin-explorer.py" || true
curl -fsSL -o trapcoin-stratum.py "$RAW/deploy/trapcoin-stratum.py" || true

# --- node config
cat > /var/lib/trapcoin/data/trapcoin.conf <<CONF
server=1
listen=1
port=41337
rpcport=41340
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
maxconnections=64
dbcache=64
txindex=1
maxtipage=31536000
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

cat > /etc/systemd/system/trapcoin-explorer.service <<UNIT
[Unit]
Description=TrapCoin block explorer
After=trapcoind.service
[Service]
User=trapcoin
AmbientCapabilities=CAP_NET_BIND_SERVICE
ExecStart=/usr/bin/python3 /opt/trapcoin/trapcoin-explorer.py --port 80 --rpc-cookie /var/lib/trapcoin/data/.cookie --pool-stats /var/lib/trapcoin/pool-stats.json
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
UNIT

cat > /etc/systemd/system/trapcoin-stratum.service <<UNIT
[Unit]
Description=TrapCoin XMRig stratum pool (non-custodial)
After=trapcoind.service
[Service]
User=trapcoin
ExecStart=/usr/bin/python3 /opt/trapcoin/trapcoin-stratum.py --port 3333 --rpc-cookie /var/lib/trapcoin/data/.cookie --stats-file /var/lib/trapcoin/pool-stats.json
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable trapcoind trapcoin-explorer trapcoin-stratum
systemctl restart trapcoind
sleep 20
systemctl restart trapcoin-explorer trapcoin-stratum
echo SETUP_DONE
