# Deploying Atlas to EC2

Atlas runs on the same instance as the Rigsby server, behind nginx at
`https://server.atlas.rahulbaradol.in`. Rigsby Android's ride recording uploads rides there, and Rigsby
reaches it locally at `http://127.0.0.1:8000`.

The commands below assume the `ubuntu` user and Atlas installed from PyPI. If yours differ, change
`User`, `Group` and the paths in `atlas.service`.

## 1. DNS and memory

- Add an A record for `server.atlas` under `rahulbaradol.in`, pointing at the instance's Elastic IP.
  Check it with `dig +short server.atlas.rahulbaradol.in`.
- Ports 80 and 443 are already open for Rigsby.
- Atlas holds the Bengaluru road network in memory (about 1.1 GB). On an instance with 2 GB or less,
  add swap so Atlas, Rigsby and Claude Code fit:

  ```bash
  sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
  sudo mkswap /swapfile && sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
  ```

## 2. Install

Atlas is on PyPI as `rigsby-atlas` (the command is `atlas`):

```bash
uv tool install rigsby-atlas          # puts /home/ubuntu/.local/bin/atlas on your PATH
mkdir -p ~/.local/share/atlas/networks
```

Atlas keeps its data in `ATLAS_HOME`; the service sets it to `~/.local/share/atlas`, which is also the
default for a pip install. (Running from a source checkout instead, it uses the checkout's `data/`.)

## 3. Data from the laptop

The road network is about 300 MB and is built from OpenStreetMap; copy it rather than building it
on the instance. Run this **on the laptop**, from the folder that holds Atlas's data (a checkout's
`data/`, or `~/.local/share/atlas`):

```bash
KEY=~/Downloads/Assistants.pem
HOST=ubuntu@server.atlas.rahulbaradol.in     # or the Elastic IP
scp -i $KEY networks/bengaluru_drive.graphml networks/bengaluru_drive.network.pkl $HOST:~/.local/share/atlas/networks/
# Optional: your ride history and API token, so existing rides and the token carry over.
scp -i $KEY atlas.db api_token.txt $HOST:~/.local/share/atlas/
```

Without `api_token.txt`, Atlas creates a new token on first start (`ATLAS_HOME=~/.local/share/atlas
atlas token` prints it).

## 4. Service

```bash
curl -fsSLo /tmp/atlas.service https://raw.githubusercontent.com/rigsby-copilot/rigsby-atlas/main/deploy/atlas.service
sudo cp /tmp/atlas.service /etc/systemd/system/atlas.service
sudo systemctl daemon-reload && sudo systemctl enable --now atlas
curl http://127.0.0.1:8000/health      # {"ok":true,"service":"atlas","edges":394576}
```

Starting takes a few seconds while the road network loads. To update Atlas later:
`uv tool upgrade rigsby-atlas && sudo systemctl restart atlas`.

### Moving from a checkout

An instance that ran Atlas from a clone (`~/atlas`, data in `~/atlas/data`) moves like this; nothing is
lost:

```bash
sudo systemctl stop atlas
uv tool install rigsby-atlas
mkdir -p ~/.local/share/atlas && cp -a ~/atlas/data/. ~/.local/share/atlas/
# then step 4 (the new service file), and once Atlas answers: rm -rf ~/atlas
```

## 5. HTTPS

```bash
curl -fsSLo /tmp/nginx-atlas.conf https://raw.githubusercontent.com/rigsby-copilot/rigsby-atlas/main/deploy/nginx-atlas.conf
sudo certbot certonly --nginx -d server.atlas.rahulbaradol.in
sudo cp /tmp/nginx-atlas.conf /etc/nginx/conf.d/atlas.conf
sudo nginx -t && sudo systemctl reload nginx
curl https://server.atlas.rahulbaradol.in/health
```

## 6. Clients

The token: `ATLAS_HOME=~/.local/share/atlas atlas token` on the instance.

- **Ride recording on the phone:** in [Rigsby Android](https://github.com/rigsby-copilot/rigsby-android),
  **Atlas: record rides**, with the server URL `https://server.atlas.rahulbaradol.in` and the token.
- **Map in a browser:** `https://server.atlas.rahulbaradol.in/`, then enter the token once (it sets a
  30-day session cookie for this host; the page never stores the token).
- **Rigsby:** on a laptop, `rigsby atlas setup https://server.atlas.rahulbaradol.in`, then paste the
  token. Each laptop keeps the token itself and lends it to the Rigsby server only for a run.

## Logs and backups

`journalctl -u atlas -f` for the server. Back up `~/.local/share/atlas/atlas.db` (your rides) and
`~/.local/share/atlas/api_token.txt`: they're the only parts that can't be rebuilt. The road network can
always be copied again or rebuilt with `atlas download-network`.
