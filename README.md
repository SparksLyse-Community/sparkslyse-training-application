# SparksLyse Training
# VERSION ALPHA

App de bureau pour entraîner un modèle SparksLyse à plusieurs. Tu l'installes, tu cliques sur « Rejoindre l'entraînement », et ta carte graphique travaille avec celles des autres contributeurs grâce à [hivemind](https://github.com/learning-at-home/hivemind). Si ton PC se coupe, les autres continuent et l'état du modèle reste sauvegardé.

Linux et Windows. Sous Windows, l'app installe et pilote une petite distribution WSL 2, car hivemind ne tourne que sous Linux.

## Comment ça marche

```
PC du contributeur                          marvideo.fr
  App Tauri (Rust + interface web)            Gardien (Docker)
    │ JSON par ligne sur stdin/stdout           · pair fixe d'entrée
    ▼                                           · relais pour les PC derrière une box
  Worker Python  ◄──────── DHT ──────────►      · checkpoints toutes les 5 époques
  hivemind.Optimizer                            · /status.json
  checkpoint local toutes les 10 époques               │
                                                       ▼
                                               Hugging Face Hub, toutes les heures
```

- **Modèle** : Llama de 341 M de paramètres, gabarit de SparksLyse-336M, tokenizer de `SparksLyse-Community/SparksLyse-336M-Instruct`. Entraînement depuis zéro.
- **Données** : Wikipédia français et anglais en streaming, rien à télécharger à l'avance.
- **Époque collective** : 4 096 séquences de 512 tokens, soit 2 M de tokens. Chaque PC y ajoute ce qu'il peut puis les pairs moyennent leurs gradients.

### Si une machine se déconnecte

| Ce qui arrive | Ce qui se passe |
|---|---|
| Un contributeur part | Les autres continuent. On perd au plus ses gradients pas encore moyennés. |
| Il revient | L'app relance le worker (attente de 5 s à 5 min), qui télécharge l'état du réseau avant de reprendre. |
| Tout le monde part | Le gardien garde le dernier état. Le premier contributeur de retour repart de là. |
| Le gardien redémarre | Il relit son dernier checkpoint sur disque, sinon celui du Hub. |

## Dépôt

| Dossier | Contenu |
|---|---|
| `run.toml` | Réglages partagés du run : identifiant, pairs d'entrée, modèle, optimiseur, sauvegardes |
| `worker/` | Paquet Python `sparkslyse_worker` : entraînement, gardien, tests |
| `gardien/` | Image Docker et `compose.yaml` pour le serveur |
| `app/` | App Tauri 2 : `src-tauri/` en Rust, `src/` en TypeScript |
| `wsl/` | Rootfs Ubuntu de la distribution WSL `SparksLyse` |
| `spike/` | Essai technique de la phase 0, à garder pour mémoire |
| `.github/workflows/` | Tests du worker, builds de release |

## Développer

Il te faut [uv](https://docs.astral.sh/uv/), Node 22, Rust stable et, sous Linux, `webkit2gtk-4.1`.

### Worker

```sh
cd worker
uv venv --python 3.11 .venv
uv pip install --python .venv --torch-backend auto -e . pytest
.venv/bin/pytest                 # tests unitaires
.venv/bin/pytest -m swarm -s     # essaim local : gardien + 4 workers, kill -9, reprises (2 min)
```

Un run de test sur CPU, sans toucher au vrai run :

```sh
.venv/bin/sparkslyse-gardien --config tests/debug.toml --preset debug --data-dir /tmp/g --port 31400 --no-hub
.venv/bin/sparkslyse-worker  --config tests/debug.toml --preset debug --initial-peers <multiaddr affichée par le gardien>
```

`tests/debug.toml` utilise son propre identifiant de run. Si tu lances `--preset debug` avec `run.toml`, l'identifiant prend le suffixe `-debug` : un worker de test ne peut pas rejoindre le vrai run.

PyTorch doit rester en dessous de 2.16 : la 2.16 a retiré `torch.jit.script`, dont hivemind 1.1.12 a besoin.

### App

```sh
cd app
npm install
mkdir -p src-tauri/binaries && cp "$(command -v uv)" src-tauri/binaries/uv-x86_64-unknown-linux-gnu
npm run dev          # interface seule dans le navigateur, avec un faux essaim
npx tauri dev        # l'app complète
npx tauri build      # AppImage, .deb, .rpm (ou l'installateur NSIS sous Windows)
```

L'aperçu navigateur accepte des paramètres pour voir chaque état : `?install=missing`, `?install=outdated`, `?status=paused|syncing|waiting|stopped`, `?peers=0`, `?theme=light`, `?page=saves`.

### Rootfs WSL

```sh
wsl/build-rootfs.sh            # podman ou docker, écrit wsl/dist/sparkslyse-rootfs.tar.gz (≈ 80 Mo)
```

## Mettre le run en ligne

1. **Gardien sur marvideo.fr** : ouvrir le port 31337 en TCP et UDP, puis

   ```sh
   cp gardien/.env.example gardien/.env      # y mettre un HF_TOKEN avec droit d'écriture
   docker compose -f gardien/compose.yaml up -d --build
   docker compose -f gardien/compose.yaml logs gardien | grep /p2p/
   ```

2. **`run.toml`** : copier la multiaddr `/dns4/marvideo.fr/tcp/31337/p2p/…` dans `initial_peers`, l'adresse publique de `/status.json` (port 8080, derrière le reverse proxy) dans `status_url`, et l'URL du rootfs publié dans `rootfs_url`.
3. **Release** : pousser une étiquette `v0.1.0`. La CI construit l'app Linux et Windows, le rootfs et l'image du gardien, puis prépare une release en brouillon.

Le gardien garde la même identité réseau tant que le volume `gardien-data` existe (`gardien.key`). Si tu le supprimes, la multiaddr change et il faut republier l'app.

## Limites connues

- hivemind ne filtre pas les gradients malveillants. Réserve le run aux membres de la communauté. Un contrôle d'accès par jeton est prévu pour une v2.
- Les clés de la DHT ne sont pas signées : un pair peut publier des métriques au nom d'un autre, ou une fausse entrée de gardien. Le worker et le gardien bornent tout ce qu'ils lisent et prennent la médiane des époques, donc un pair isolé ne bloque plus rien, mais il peut fausser l'affichage. Les sous-clés signées de hivemind (`RSASignatureValidator`) régleraient ça.
- Avec `hub_squash = true` (par défaut), le dépôt Hub ne garde que le dernier envoi, soit environ 5,5 Go. Sans compactage, il grossirait d'environ 130 Go par jour.
- Sous Windows, WSL 2 en NAT n'accepte pas de connexion entrante : le worker passe par le relais du gardien (`client_mode`). Il contribue autant, mais ne sert pas d'état aux nouveaux venus.
- GPU NVIDIA conseillé, 6 Go de VRAM au moins. Sur CPU le worker tourne, mais il n'apporte presque rien au 336M.
