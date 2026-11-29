# Deploying Atlas to EC2

Atlas runs on the same instance as the Rigsby server, behind nginx at
`https://server.atlas.rahulbaradol.in`. The Atlas phone app uploads rides there, and Rigsby
reaches it locally at `http://127.0.0.1:8000`.

The commands below assume the `ubuntu` user and the repo at `/home/ubuntu/atlas`. If yours differ,
change `User`, `Group` and the paths in `atlas.service`.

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

## 2. Code

```bash
cd ~ && git clone https://github.com/rigsby-copilot/rigsby-atlas.git atlas && cd atlas
uv sync --frozen
```

## 3. Data from the laptop

The road network is about 300 MB and is built from OpenStreetMap; copy it rather than building it
on the instance. Run this **on the laptop**, from the Atlas repo:

```bash
KEY=~/Downloads/Assistants.pem
HOST=ubuntu@server.atlas.rahulbaradol.in     # or the Elastic IP
ssh -i $KEY $HOST 'mkdir -p ~/atlas/data/networks'
scp -i $KEY data/networks/bengaluru_drive.graphml data/networks/bengaluru_drive.network.pkl $HOST:~/atlas/data/networks/
# Optional: your ride history and API token, so existing rides and the token carry over.
scp -i $KEY data/atlas.db data/api_token.txt $HOST:~/atlas/data/
```

Without `api_token.txt`, Atlas creates a new token on first start (`uv run atlas token` prints it).

## 4. Service

```bash
cd ~/atlas
sudo cp deploy/atlas.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now atlas
curl http://127.0.0.1:8000/health      # {"ok":true,"service":"atlas","edges":394576}
```

Starting takes a few seconds while the road network loads.

## 5. HTTPS

```bash
sudo certbot certonly --nginx -d server.atlas.rahulbaradol.in
sudo cp deploy/nginx-atlas.conf /etc/nginx/conf.d/atlas.conf
sudo nginx -t && sudo systemctl reload nginx
curl https://server.atlas.rahulbaradol.in/health
```

## 6. Clients

- **Atlas app on the phone:** server URL `https://server.atlas.rahulbaradol.in` and the token from
  `uv run atlas token`.
- **Map in a browser:** `https://server.atlas.rahulbaradol.in/`, then enter the token once (it sets a
  30-day session cookie for this host; the page never stores the token).
- **Rigsby** (on the same instance, from `~/rigsby/laptop`):
  `uv run rigsby-server atlas setup --url http://127.0.0.1:8000`, then paste the token.

## Logs and backups

`journalctl -u atlas -f` for the server. Back up `data/atlas.db` (your rides) and
`data/api_token.txt`; the road network can always be copied again or rebuilt with
`uv run atlas download-network`.
