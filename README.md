# GeoGround — hidden-ground-truth subnet for geospatial extraction

**One line:** a Bittensor subnet market where miners return building /
road-change outlines from satellite tiles, the validator scores them
against hidden held-out ground truth (IoU/F1), and emissions go only
to miners who beat a free baseline model. Lookup-cheating from public
map data is caught by jittered canary tiles.

Founder: Samuel Ajayi, B.Tech Surveying & Geo-Informatics (FUTMINNA),
Nigeria. Built for the Bittensor Global Hackathon, Track 1 (Build a
Subnet), final deadline 19 Jan 2027.

## Status (honest, 24 Dec 2026)

- Checkpoint submitted; checkpoint demo video recorded (hosted
  separately from this repo).
- Working local prototype: scoring protocol, GeoJSON polygon layer,
  miner/validator neurons, dashboard, tests — all runnable below with
  zero installs.
- **Testnet NetUID: pending faucet claim.** Wallets created locally (public owner coldkey 5CfL4fNMePZwo5qU1UfmE23RMhMMtRvnEStAt4mUyUA7NAxq), live lock cost verified 1.0 test TAO, registration dry-run ok; Taoswap open claim (2 test TAO, browser Turnstile) is the single blocker. No live subnet/emissions yet. The neuron code has real Bittensor SDK wiring (synapse, axon,
  dendrite, metagraph, `set_weights`) behind an explicit `--live`
  flag, but those live branches have not yet run against a chain —
  locally `bittensor` is not installed, so they are exercised against
  duck-typed fakes in tests, not proven on testnet.
- Synthetic round plus real-tile fixture: 4 SpaceNet CC BY-SA public tiles + 2 canaries scored (baseline F1 0.5998, clone share 0, simulated strong share 1.0, lookup cheat zeroed; see REAL-TILES.md). Held-out candidate acquired validator-only, unlabelled — private annotation still owed, no scored held-out claim.
  Real licensed held-out tiles are planned and licence-checked in
  `DATA-PLAN.md`; none are downloaded into this repo, and held-out
  labels will never be published.

## Why this is not a generic extraction demo

Extraction models exist (SpaceNet, Google Open Buildings, SAM). The
new part is the *market*: hidden held-out truth + baseline-beat pay +
canary anti-copy, so emissions buy measured improvement, not copied
polygons. Surveying is the founder's domain: ground-truth quality,
positional accuracy and change detection.

## Mechanism

- Validator commits a SHA-256 hash of hidden truth before answers
  (no moving goalposts); miners receive tile features only — the
  synapse rejects ground-truth keys outright (tested).
- Reward weight = `max(0, miner F1 − baseline F1)²`, zeroed on canary
  copy. Matching the free baseline earns exactly nothing.
- Canary: truth jitter-shifted; public label unshifted. Match public
  + miss hidden = lookup signature.
- Pay-bar plan for real tiles: `max(baseline, Google, OSM)` F1 per
  tile (see `manifest.example.json`), so copying public footprints
  cannot pay even where canaries do not catch it.

Measured local round (24 synthetic tiles, 4 canaries, seed 1000):
baseline-clone F1 0.9535 → emission share 0; strong miner F1 0.9757 /
IoU 0.9526 → share 1.0; lookup-cheat caught by canary → zeroed
despite strong non-canary answers. Strong morphology baseline
(`baseline.py`) F1 0.9764 on the same round. Synthetic numbers prove
the mechanism, not real-world extraction accuracy.

## Run it (no installs, Python 3.10+)

```bash
python3 protocol.py                       # 24-tile scoring round, JSON
python3 -m neurons.miner --netuid 999 --network test      # miner dry run
python3 -m neurons.validator --netuid 999 --network test  # validator dry round
python3 tests/test_protocol.py            # each test file also runs directly
python3 tests/test_geojson.py
python3 tests/test_neurons.py
python3 tests/test_cli_chain.py
python3 -m http.server                    # then open dashboard.html
```

Dry runs are the default and touch no wallet, chain or TAO.

## Live testnet (operator steps, once a NetUID exists)

```bash
pip install -r requirements.txt           # installs bittensor
# Create wallets yourself with btcli — this repo never creates a
# wallet or seed, registers anything, or spends TAO.
python3 -m neurons.miner --live --netuid <NETUID> --network test \
    --wallet.name <NAME> --wallet.hotkey <HOTKEY> --axon.port 8091
python3 -m neurons.validator --live --netuid <NETUID> --network test \
    --wallet.name <NAME> --wallet.hotkey <HOTKEY> --interval 3600
```

`--network test` is the default; mainnet (`finney`) must be chosen
explicitly. The miner refuses to serve if its hotkey is not
registered on the netuid; the validator syncs the metagraph, queries
every registered miner axon except its own, scores, and submits
normalised weights (`--no-set-weights` to score without submitting).

## Layout

| File | What |
|---|---|
| `protocol.py` | Hidden-truth scoring, baseline-beat pay, canary anti-copy |
| `geojson_protocol.py` | GeoJSON validation, rasterisation, polygon scoring (stdlib only) |
| `baseline.py` | Strong free baseline: morphology + component filter |
| `neurons/synapse.py` | `GeoGroundSynapse` — `bt.Synapse` subclass when SDK present, dataclass otherwise |
| `neurons/miner.py` | Miner neuron: axon forward/blacklist/priority + CLI |
| `neurons/validator.py` | Validator: dendrite query, scoring round, `set_weights` + CLI |
| `neurons/chain.py` | Subtensor/wallet/metagraph wiring, shared CLI flags |
| `dashboard.html` + `demo-data.json` | Animated local round (synthetic, labelled) |
| `DATA-PLAN.md`, `manifest.example.json` | Licensed-tile plan and manifest schema |
| `tests/` | Protocol, GeoJSON, neuron and CLI/chain tests |

## Licences

Code: MIT (`LICENSE`). Attribution and data-source licences:
`NOTICE.md`. SpaceNet demo tile CC BY-SA 4.0 (Maxar imagery); HOT
fAIr is AGPL-3.0 platform with per-model licence checks — no fAIr
code or weights are shipped here.

## Roadmap to 19 Jan 2027 (internal 18 Jan)

Real licensed held-out tiles + baseline on real imagery · testnet
NetUID with validator/miners live and weights on chain · adversarial
miners (copy/lazy/lookup) · deep data/demo · audit/submit 16–18 Jan.
