#!/bin/bash
# Creates a free-tier (e2-micro) TrapCoin seed node on Google Cloud. Run in Cloud Shell.
ZONE=us-central1-a
gcloud compute firewall-rules create trapcoin-p2p --allow=tcp:41337 --target-tags=trapcoin --description="TrapCoin P2P" --quiet || true
gcloud compute instances create trapcoin-seed --zone=$ZONE --machine-type=e2-micro \
  --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
  --boot-disk-size=30GB --boot-disk-type=pd-standard --tags=trapcoin \
  --metadata=startup-script-url=https://raw.githubusercontent.com/duccio2001dm-design/trapcoin/main/deploy/node-startup.sh \
  --quiet
echo
echo "IP pubblico del nodo TrapCoin:"
gcloud compute instances describe trapcoin-seed --zone=$ZONE --format='get(networkInterfaces[0].accessConfigs[0].natIP)'
