# Making agent-driven Ableton Live musical

## Question

> Suno creates full, finished songs as audio artifacts based on its diffusion/transformer hybrid model. I want to create songs more abstractly, by controlling Ableton Live. Assume I have a controller for the program that can universally control all parameters in the same way a human could. How do I make it musical?

## Answer

The controller gives the system hands. The musical judgment has to come from somewhere else. Suno gets it from weights trained on millions of songs. Your system has none of that built in, so you have to supply four things yourself: a musical representation to plan in, idiomatic generators, craft rules, and a way to hear and judge the result. The main rule: never let the model plan in knob moves.

### 1. Plan in music, then compile to Live

"Every parameter a human could touch" is a huge action space, and most of it means nothing musically. Human producers don't think in mouse moves either. Plan in layers:

| Layer | Decides |
|---|---|
| Song | form, key, tempo, energy curve, hook |
| Section | chords, how often they change, which parts play, density |
| Part | role, register, motif, groove |
| Sound | what it should sound like, where it sits in the mix ("dark, plucky, mono below 150 Hz") |
| Live ops | clips, notes, parameters, automation (compiler output only) |

```yaml
tempo: 124
key: F minor
form: [intro 8, A 16, B 16, break 8, B2 16, outro 8]
energy: [0.2, 0.5, 0.8, 0.3, 1.0, 0.2]
hook: { degrees: [5, b7, 1, b3], rhythm: "x..x..x.x......." }
A:
  harmony: [Fm9, Dbmaj7, Ebsus4, Cm7]   # one chord per bar
  parts: { drums: groove_2, bass: root_syncopated, pad: on, lead: off }
```

Send each revision to the layer where the problem actually is. "The chorus doesn't lift" is a section problem (which parts play, register, harmony). It is not an EQ problem.

### 2. Have the compiler enforce craft rules

- **Phrase grid:** use 4/8/16-bar phrases. Changes land on phrase boundaries, and fills go in the last bar of a phrase.
- **Repeat, then vary:** establish, repeat, vary (A A A′ B). LLMs tend to be either too random or too static.
- **Register slots:** bass roughly E1–C3 and mono, pads in the middle, lead on top. One element per slot at a time.
- **Groove:** never leave notes on the raw grid with flat velocity. Use Live's groove pool or swing, accent patterns, and different timing looseness per role (loose hats, tight kick).
- **Voice leading:** move each chord voice to the nearest note and hold common tones.
- **Arrange by subtraction:** build a dense 8-bar loop in Session view, then carve sections out by muting. This is standard Ableton practice, and it's far easier to search than building up additively.
- **Section contrast:** each section should differ from its neighbors on at least two axes (density, register, brightness, rhythm).
- **Priority order:** song, then arrangement, then sound choice, then mix, then master. Don't polish a bad idea. Agents fixate on knob tweaks.

### 3. Use specialist tools for notes and sounds; the LLM acts as producer

LLMs know theory but write stiff lines stuck on the grid, and they miscount beats. Make note generation a tool call instead:

- **Live 12's own MIDI Tools:** generators (Rhythm, Seed, Stacks, Shape, Euclidean), transformations (Arpeggiate, Strum, Ornament, Velocity Shaper) and scale awareness. These idiomatic building blocks are already within the controller's reach.
- **Symbolic music models that can fill in parts:** for example the Anticipatory Music Transformer, asked for "a bassline that fits these chords and this kick."
- **Algorithms:** Euclidean rhythms, Markov chains trained on a style corpus, constraint solvers for voice leading.
- The LLM chooses the tool, sets its parameters, and picks among N candidates.

**For sounds, search instead of synthesizing:**

1. Render every preset playing a test phrase.
2. Embed each render with CLAP, so presets can be searched by text ("warm detuned pad").
3. Load the nearest match, then adjust 4–8 Instrument Rack macros mapped to perceptual axes (brightness, attack, width, drive).

That turns thousands of parameters into a small space you can actually search.

### 4. Give it ears

The loop is propose → render → critique → revise. Suno has no such loop; this is the structural advantage. Critics, cheapest first:

1. **Lint, read from Live's state (deterministic):**
   - notes outside the key or outside the clip loop
   - overlapping notes on mono parts
   - disabled devices, muted tracks
   - clip lengths that break the phrase grid
   - clipping
2. **Audio measurements on the render** (librosa / essentia / pyloudnorm):
   - loudness (LUFS)
   - spectral balance against a reference
   - low-mid clutter between tracks, kick/bass collisions
   - stereo width, crest factor, key or tempo drift
3. **Reference matching:** split a reference track into stems with Demucs, transcribe it to MIDI with Basic Pitch, and detect its section structure. Use its statistics as targets, not its melodies.
4. **Embedding or audio-LLM critique:** CLAP similarity to the brief text or reference, plus an audio-capable LLM for coarse notes like "the drop lacks contrast." These are weak on mix detail, so trust them only for style.
5. **You:** A/B between 2–3 variants at each decision point. Log your choices; that log becomes your taste model (prompt tuning or a reranker).

### 5. Fight the average

Left alone, an LLM defaults to I–V–vi–IV in C major at 120 BPM, a 4-bar loop, everything playing. Countermeasures:

- **A real brief:** a concept, an emotional arc, references, and a palette limit (e.g., four instruments).
- **Explicit option menus:** have it sample from lists of modes, borrowed chords, odd phrase lengths and tempo ranges, rather than asking for "something interesting."
- **A surprise budget:** one deviation per section, such as a borrowed chord, a dropped beat, or a 7-bar phrase.
- **Hook first:** generate 10 motifs, score them on contour, rhythmic distinctiveness, range and repetition, and build the track around the winner.

### Architecture

```mermaid
flowchart LR
  B[Brief + references] --> P[Planner LLM]
  P --> IR[Song plan: YAML]
  IR --> G[Generators: MIDI Tools, symbolic models, preset search]
  G --> C[Compiler]
  C --> L[Live controller]
  L --> R[Render]
  R --> K[Critics: lint, audio metrics, CLAP, you]
  K -->|fix at the layer where the fault is| P
```

### First milestone

- **Scope:** one 8-bar loop in one genre.
- **Pipeline:** plan → compiler → Live → render → lint + loudness check → you pick among 3 variants.
- **Baseline:** the LLM writing notes directly through the controller.
- **Metric:** how often you prefer the pipeline's version in blind A/B.
- **Next:** build the full arrangement by subtraction from the winning loop.

## Relation to earlier work

`README.md` in this directory holds the earlier harness research (Jev latency, Python Remote Scripts vs. Max for Live, Live API coverage). The session that wrote it (2026-09-22) summarized the Codex/Ableton run as *"interactive, supervised control, including corrections to misplaced bass notes and a disabled instrument"* [session 01a0ca0f-c328-7430-aadd-8bc9b90ab456, seq 1, turn c98d3bbf]. That is the assistant's reading of the transcript, not a verified finding. Both failures are the kind the lint critic in section 4 would catch before rendering. This file has not been reconciled with `README.md`.
