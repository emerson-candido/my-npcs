# 🎪 my-npcs — The Digital Circus AI NPC Playground

A playful AI NPC playground inspired by *The Amazing Digital Circus*, featuring the **full 7-character main cast** — **Pomni** (`🤡`), **Jax** (`🐰`), **Ragatha** (`🧵`), **Caine** (`🎩`), **Kinger** (`♟️`), **Gangle** (`🎭`), and **Zooble** (`🧩`) — speaking lively **Brazilian Portuguese (`pt-BR`)** aloud!

Each NPC runs as its **own independent FastAPI process** on its own port (`8001`–`8007`), backed by its own profile folder (`profiles/<npc_id>/`) containing its personality & voice profile (`profile.yaml`), persistent sliding-window chat history (`history.json`), and long-term learned memories (`learned.yaml`). A central **Stage Hub** server on port `8000` serves the live web UI, streams real-time typing indicators, dialogue, synthesized speech audio (`audio_ready`), voice updates (`voice_updated`), memory learning, and spontaneous status over Server-Sent Events (SSE), and lets you **chat directly**, **direct bounded group scenes with any subset of the 7 characters**, **audition & switch voices live in Voice Studio**, or enable **Spontaneous Banter Mode** so NPCs strike up credit-safe conversations on their own!

---

## Full 7-Character Cast (`:8001`–`:8007`)

| Port | Avatar | Character | Title (`pt-BR`) | Default Gemini TTS Voice | Default macOS `say` Voice |
| :--- | :---: | :--- | :--- | :--- | :--- |
| `8001` | 🤡 | **Pomni** | A Boba da Corte Estressada e Pavio Curto | `Leda` | `Luciana` |
| `8002` | 🐰 | **Jax** | O Coelho Sarcástico e Sem Filtro | `Puck` | `Reed (Portuguese (Brazil))` |
| `8003` | 🧵 | **Ragatha** | A Boneca de Pano Protetora | `Vindemiatrix` | `Flo (Portuguese (Brazil))` |
| `8004` | 🎩 | **Caine** | O Mestre de Cerimônias Maluco | `Fenrir` | `Rocko (Portuguese (Brazil))` |
| `8005` | ♟️ | **Kinger** | O Rei de Xadrez Excêntrico | `Rasalgethi` | `Grandpa (Portuguese (Brazil))` |
| `8006` | 🎭 | **Gangle** | A Garota das Máscaras e Fitas | `Despina` | `Sandy (Portuguese (Brazil))` |
| `8007` | 🧩 | **Zooble** | A Rebelde Desmontável e Irônica | `Algenib` | `Eddy (Portuguese (Brazil))` |

---

## Architecture

```text
                   ┌──────────────────────────────────────────────────┐
                   │             Stage Hub (port 8000)                │
                   │  Web UI + SSE + Scenes + Voice Studio + TTS      │
                   └────────────────────────┬─────────────────────────┘
                                            │ HTTP (concurrent)
          ┌──────────┬──────────┬───────────┼──────────┬──────────┬──────────┐
          ▼          ▼          ▼           ▼          ▼          ▼          ▼
      🤡 Pomni   🐰 Jax    🧵 Ragatha   🎩 Caine  ♟️ Kinger  🎭 Gangle  🧩 Zooble
       (8001)     (8002)     (8003)      (8004)     (8005)     (8006)     (8007)
      profiles/pomni ... profiles/zooble (profile.yaml + history.json + learned.yaml)
          └──────────┴──────────┴───────────┼──────────┴──────────┴──────────┘
                                            ▼
                  ┌─────────────────────────────────────────────────┐
                  │ LLM Backend:                                    │
                  │ • mock (instant offline demo for all 7 NPCs)    │
                  │ • openai_compat (Gemini / mlx_lm / Ollama)      │
                  └─────────────────────────────────────────────────┘
```

### Per-NPC Persistent Memory & Learning

Each NPC stores its files inside its own folder under `profiles/<npc_id>/`:

- **`profile.yaml`**: Static personality, speaking style, cross-cast relationships, `voice` configuration, and optional `avatar_image` (e.g. `/static/assets/pomni.jpg`).
- **`history.json`**: Sliding-window recent conversation history, atomically saved after every reply and automatically reloaded when the NPC restarts.
- **`learned.yaml`**: Long-term learned memories extracted via reflection (`POST /reflect` or automatically after scenes with 2+ turns), capped at `NPC_MAX_LEARNED_MEMORIES` (default `30`) and dynamically injected into the NPC's system prompt.

> Resetting with `POST /api/reset` clears `history.json` while **preserving `learned.yaml`** by default so NPCs keep what they learned across episodes. Pass `forget_learned=true` (query parameter or JSON body) to wipe learned memories too.

---

## Quickstart (Instant Offline Mock Mode)

Try the whole circus immediately with zero external LLM setup:

```bash
# 1. Create and activate the virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install the package and dev tools
pip install -e ".[dev]"

# 3. Copy the example config (defaults to LLM_PROVIDER=mock)
cp .env.example .env

# 4. Launch all 7 NPCs (8001–8007) and the Stage Hub (8000)
python -m my_npcs launch
```

Open **http://127.0.0.1:8000** in your browser to watch all 7 characters banter, pick a custom subset of participants for a directed scene, audition and save voices live in Voice Studio, toggle Spontaneous Banter Mode, inspect memories, or jump into the conversation!

---

## Connecting to Your Local / LAN LLM Server (`mlx_lm.server` / `mx_llm`)

When you are ready to use a real local model running on another machine on your LAN:

1. **Start your OpenAI-compatible server on the model machine** (making sure it binds to `0.0.0.0` so other LAN machines can reach it):
   ```bash
   # Example with mlx_lm.server on Apple Silicon:
   mlx_lm.server --model mlx-community/Qwen2.5-7B-Instruct-4bit --host 0.0.0.0 --port 8080
   ```

2. **Edit `.env`** in this repo:
   ```env
   LLM_PROVIDER=openai_compat
   LLM_BASE_URL=http://<MODEL_MACHINE_LAN_IP>:8080/v1
   LLM_MODEL=mlx-community/Qwen2.5-7B-Instruct-4bit
   LLM_API_KEY=not-needed
   ```

3. **Test connectivity before launching the circus**:
   ```bash
   python -m my_npcs check-llm
   ```
   This probes `GET {LLM_BASE_URL}/models` (printing every model ID the server exposes) and sends a tiny test chat completion so you can confirm latency and model naming immediately.

4. **Launch the full circus**:
   ```bash
   python -m my_npcs launch
   ```

---

## Text-to-Speech (TTS), Voice Studio & Brazilian Portuguese Voices

All 7 characters respond and write learned memories in expressive **Brazilian Portuguese (`pt-BR`)**, and the Stage Hub synthesizes their lines into playable WAV audio automatically (with Caine's cartoon swear bleeping):

- **`TTS_PROVIDER=auto`** (default):
  - When `LLM_PROVIDER=openai_compat` points to Google AI Studio (`generativelanguage.googleapis.com`) with a real `LLM_API_KEY`, uses **Gemini TTS** (`TTS_MODEL`, default `gemini-3.8-flash-tts`, with automatic multi-model failover across `TTS_FALLBACK_MODELS` before falling back to local macOS `say`).
  - Otherwise (in offline `mock` mode or local `mlx_lm` / Ollama mode), automatically uses macOS `/usr/bin/say` with distinct local Brazilian Portuguese voices for each character.
- **`TTS_PROVIDER=gemini_tts`**: Uses Gemini TTS (with macOS `say` fallback when available).
- **`TTS_PROVIDER=macos_say`**: Uses local macOS `say` only (free and completely offline).
- **`TTS_PROVIDER=off`**: Disables audio synthesis.

### Live Voice Studio (Audition & Persistence)

You can browse curated Gemini & macOS pt-BR voices, audition any voice on any character without saving, and apply voice changes live (immediately updating Stage Hub synthesis, broadcasting a `voice_updated` SSE event, and atomically persisting the `voice` section back to `profiles/<npc_id>/profile.yaml`):

- `GET /api/voices` — Returns active TTS provider status plus curated `gemini_voices` (16 official Gemini voices) and `macos_voices` (9 pt-BR macOS voices).
- `POST /api/tts/preview` — Auditions a candidate `gemini_voice` / `macos_voice` on an NPC (defaults to the NPC's `sample_line` when `text` is omitted) without mutating its profile.
- `PATCH /api/npcs/{npc_id}/voice` — Validates and saves the new voice live in memory and atomically persists it to `profiles/{npc_id}/profile.yaml`.

Tune optional TTS settings in `.env`:

```env
TTS_PROVIDER=auto
TTS_MODEL=gemini-3.8-flash-tts
TTS_FALLBACK_MODELS=gemini-2.5-flash-preview-tts,gemini-3.1-flash-tts-preview,gemini-3.8-flash-lite-tts
TTS_TIMEOUT_SECONDS=25.0
TTS_MAX_CACHED_CLIPS=60
```

Each NPC profile configures its preferred voices in `profile.yaml`:

```yaml
voice:
  gemini_voice: Leda
  macos_voice: Luciana
  style: "Voz de desenho animado em português do Brasil, jovem, expressiva e divertida."
```

---

## Running Services Individually

Because every NPC is its own FastAPI microservice, you can also run any subset of them in separate terminals (passing either a profile folder or a YAML file):

```bash
# Individual NPC services (ports 8001–8007)
python -m my_npcs npc profiles/pomni    # :8001
python -m my_npcs npc profiles/jax      # :8002
python -m my_npcs npc profiles/ragatha  # :8003
python -m my_npcs npc profiles/caine    # :8004
python -m my_npcs npc profiles/kinger   # :8005
python -m my_npcs npc profiles/gangle   # :8006
python -m my_npcs npc profiles/zooble   # :8007

# Stage Hub (port 8000)
python -m my_npcs stage
```

---

## API Examples (`curl`)

### Talk directly to an NPC

```bash
# Check Pomni's health (includes learned_count and avatar_image)
curl -s http://127.0.0.1:8001/health | python3 -m json.tool

# Send a message directly to Caine
curl -s -X POST http://127.0.0.1:8004/chat \
  -H "Content-Type: application/json" \
  -d '{"sender": "You", "message": "Caine, qual é a aventura maluca de hoje?"}' \
  | python3 -m json.tool

# Inspect Pomni's recent history + learned memories
curl -s http://127.0.0.1:8001/memory | python3 -m json.tool

# Trigger reflection to update profiles/pomni/learned.yaml
curl -s -X POST http://127.0.0.1:8001/reflect | python3 -m json.tool
```

### Drive the Stage Hub

```bash
# List all 7 NPCs (online status, voice config, sample_line, learned_count, spontaneous, tts)
curl -s http://127.0.0.1:8000/api/npcs | python3 -m json.tool

# Inspect one NPC's memory through the Stage Hub proxy
curl -s http://127.0.0.1:8000/api/npcs/pomni/memory | python3 -m json.tool

# Direct a 6-turn scene with a chosen subset of characters (participant_ids)
curl -s -X POST http://127.0.0.1:8000/api/scenes/start \
  -H "Content-Type: application/json" \
  -d '{
    "topic": "O Jax quebrou a máscara de comédia da Gangle e a Zooble partiu pra cima",
    "starter_npc_id": "gangle",
    "participant_ids": ["gangle", "zooble", "jax", "caine"],
    "max_turns": 6
  }' | python3 -m json.tool

# Enable credit-safe Spontaneous Banter Mode (automatically picks 2–4 online NPCs per burst!)
curl -s -X POST http://127.0.0.1:8000/api/spontaneous/start \
  -H "Content-Type: application/json" \
  -d '{"min_interval_seconds": 15, "max_interval_seconds": 35, "turns_per_burst": 4, "max_bursts": 5}' \
  | python3 -m json.tool

# Stop Spontaneous Banter Mode
curl -s -X POST http://127.0.0.1:8000/api/spontaneous/stop | python3 -m json.tool

# Browse the Voice Studio catalog (Gemini + macOS pt-BR voices)
curl -s http://127.0.0.1:8000/api/voices | python3 -m json.tool

# Audition a voice on Zooble without saving it
curl -s -X POST http://127.0.0.1:8000/api/tts/preview \
  -H "Content-Type: application/json" \
  -d '{"npc_id": "zooble", "gemini_voice": "Kore", "macos_voice": "Eddy (Portuguese (Brazil))"}' \
  | python3 -m json.tool

# Save a new voice live and persist to profiles/zooble/profile.yaml
curl -s -X PATCH http://127.0.0.1:8000/api/npcs/zooble/voice \
  -H "Content-Type: application/json" \
  -d '{"gemini_voice": "Algenib", "macos_voice": "Eddy (Portuguese (Brazil))"}' \
  | python3 -m json.tool

# Ask all online NPCs to reflect on recent conversations now
curl -s -X POST http://127.0.0.1:8000/api/reflect | python3 -m json.tool

# Send a user message to everyone
curl -s -X POST http://127.0.0.1:8000/api/message \
  -H "Content-Type: application/json" \
  -d '{"sender": "Emma", "target_npc_id": "all", "message": "Qual é o truque favorito de vocês?"}' \
  | python3 -m json.tool

# Reset conversation history (keeps learned.yaml) or wipe learned memories too
curl -s -X POST http://127.0.0.1:8000/api/reset
curl -s -X POST "http://127.0.0.1:8000/api/reset?forget_learned=true"

# Synthesize a custom line on demand and fetch the cached WAV audio
curl -s -X POST http://127.0.0.1:8000/api/tts/speak \
  -H "Content-Type: application/json" \
  -d '{"npc_id": "caine", "text": "SENHORAS E SENHORES, bem-vindos ao espetáculo!"}' \
  | python3 -m json.tool
```

---

## Adding a Custom NPC (e.g., Bubble)

Create a new folder inside `profiles/` containing `profile.yaml` with a unique `id` and `port` (for example, `profiles/bubble/profile.yaml` on port `8008`; legacy flat `profiles/bubble.yaml` files are also supported):

```yaml
id: bubble
name: Bubble
title: A Bolha Ajudante Sem Noção
port: 8008
host: 127.0.0.1
avatar_emoji: "🫧"
accent_color: "#4cc9f0"
personality: >-
  Bolha flutuante e ajudante hiperativo do Caine que adora comer bolos inteiros de uma
  mordida só e soltar comentários completamente inesperados no meio do espetáculo.
speaking_style: >-
  Fofo, agitado, absurdo e imprevisível em português do Brasil.
relationships:
  caine: Seu chefe brilhante favorito no Circo Digital!
  pomni: A novata mais divertida de assustar por acidente.
voice:
  gemini_voice: Laomedeia
  macos_voice: "Shelley (Portuguese (Brazil))"
  style: "Voz de desenho animado em português do Brasil, aguda, fofa e maluca."
temperature: 0.9
max_tokens: 200
```

Restart `python -m my_npcs launch`—the launcher and Stage Hub automatically discover and include the new NPC, storing its `history.json` and `learned.yaml` inside `profiles/bubble/`!

---

## Development & Tests

```bash
# Run the test suite
pytest -v

# Run the linter
ruff check src tests
```
