# evil-genius

Typed Jev-to-Ableton Live interaction engine, with earlier research notes retained below.

**Agreed initial product:** [SPEC.md](SPEC.md) defines the Jev-driven text interaction engine: typed transport/mixer operations, state-dependent behavior, mutation guards, undo, and measurable acceptance criteria. It supersedes conflicting recommendations below; the broader research remains future context.

## Goal and current status

The user successfully used Codex to control Ableton Live, including MIDI editing, third-party plugin preset selection and parameter changes, arranging, saving, exporting, and publishing a song. The problem was latency, not basic feasibility.

The goal is to investigate an order-of-magnitude improvement by combining a purpose-built Live harness with TypeSafe's Jev decision model. The user is willing to invest in a harness that translates decisions into function calls and code that modify the Live set.

**Live target update, 2026-12-23:** Suite updated itself from 12.4.6 through 12.4.7 and 12.4.16 to 12.4.17, so the exact-version check was replaced: the bridge now accepts any **stable Suite 12.4.x** release. Versions other than 12.4.6 and 12.4.17 have no native evidence. A [12-command native smoke](verification/live-12.4.17-jev-1.16-smoke-2026-12-23.json) on 12.4.17 with Jev 1.16 passed 12/12 with zero wrong mutations; the slowest command took 2.73 seconds and all raw mixer/tempo values were restored. The unspecified-solo request that caused the blocker below now asks for a mode in Live. This is a development check, not release acceptance. Native evidence below was collected on 12.4.6. Beta remains unsupported and is refused by version suffix.

**Model update, 2026-12-23:** the interpreter now pins `jev-1.16.0`. Three development runs ([1](verification/jev-1.16-development-1-2026-12-23.json), [2](verification/jev-1.16-development-2-2026-12-23.json), [3](verification/jev-1.16-development-3-2026-12-23.json)) each scored **61/61** with zero wrong automatic commands, including the unspecified-solo wording behind the blocker below, which now clarifies. Prompts and gates are unchanged. This is model-only development evidence; the release stays blocked until a new frozen corpus passes in Live.

**Current status: release blocked by a wrong mutation.** The [new frozen direct-command native run](verification/direct-frozen-native-2026-10-01.json) stopped at case 31/53 when “Engage solo for the Bass track” incorrectly executed exclusive solo instead of asking for a mode. Undo restored exact raw state; final Live state was stopped, non-recording, tempo 120, with no unresolved request. Before the stop, **27/28 exercised supported commands** completed correctly; retaining all 33 supported cases gives **27/33 (81.8%)**, not a completed acceptance rate. Warm verified p95 was **3.109 seconds** over 27 completions. One pan-center request clarified; 22 cases, including the native previous-target and transport cases, remain unrun. The bridge runs in Suite **12.4.6**, Python **3.11.6**, with 64 eligible tracks. Earlier 29/33 and zero-wrong-mutation results remain historical, not the current safety status. Native-positive synchronization remains prohibited by the user.

The disposable [64-track Live project](fixtures/64-track/64.als) is included: 36 audio tracks, 28 MIDI tracks, and two returns. Open the set in Suite 12.4.x after saving other work; it contains no bundled audio assets or credentials. Its Live factory-preset references may require the corresponding Live library. The Desktop project's backup history and empty generated folders are not required to open this fixture and are not included.

This project is [MIT licensed](LICENSE). Ableton Live and its factory content are not included or relicensed.

## Running the interaction engine

Use Python 3.12 and `uv`; nothing is installed into system Python.

```bash
uv sync --dev
uv run evil-genius-install --inspect
```

Before installing, save Live work. The installer discovers the configured User Library and places `EvilGenius` under its `Remote Scripts` directory; it does not modify the application bundle or existing controller assignments.

```bash
uv run evil-genius-install
```

After installation, **launch/restart Suite 12.4.x**, open **Settings → Link, Tempo & MIDI**, and select **EvilGenius in an unused Control Surface slot**. Preserve existing controllers. Open a disposable set before verification. Beta is not the supported acceptance instance. No desktop automation or MIDI hardware is required.

**Protocol updates require a full Suite restart**, not merely reopening the set. Protocol 3 retains bounded zlib-compressed JSON and adds the owner/session-checked synchronization declaration. Older protocol discovery is rejected rather than silently supported. Update the installed canonical `contracts.py`, `semantics.py`, `bridge.py` and `live_adapter.py` together. Keep the existing EvilGenius Control Surface slot—do not add a second slot to repair a version mismatch.

Updates confined to the external `terminal.py` take effect on the next CLI run without restarting Live or reselecting its already-enabled Control Surface.

Set `TYPESAFE_API_KEY` through the environment or your local secret source, without putting the value in source, checked-in files, shell transcripts, or reports. The interpreter uses pinned model `jev-1.16.0`; changing it requires reevaluation. Utilities remain usable without Jev credentials.

```bash
uv run evil-genius --once status
uv run evil-genius --disposable-session SESSION_ID
```

Replace `SESSION_ID` with the observed session only after saving work and confirming that the current set is disposable. This explicit confirmation claims mutation ownership and returns fresh session/track identities. Starting without the flag is read-only until confirmation; neither a status probe nor an old session ID authorizes mutations in a different set.

The prompt persists across commands. `help`, `tracks`, and `status` are deterministic. Numbered answers resolve pending clarifications against fresh identities and guards. A new command cancels the pending choice. “It” refers to the last successfully targeted track, not Live's selection; transport leaves that memory intact. Reconnection, set changes, and target deletion invalidate memory.

### Implemented requests and current limits

- Play/resume from the current position, stop without rewinding, restart from song beginning. State changes require the session sync declaration and fresh native guards.
- Absolute or relative tempo in BPM, volume in dB, and ordinary stereo pan in points. Tempo shares the sync policy; independent mixer controls do not require that declaration.
- Pan: **50L = −50**, center = 0, **50R = +50**. “Hard right” is absolute +50; a large relative move right adds 50 points.
- Mute/unmute, additive/exclusive solo, targeted unsolo. Unspecified solo mode must ask additive versus exclusive; the latest native run exposed a violation of this requirement (see current status).
- One-level `undo` of the last actual verified mixer/tempo mutation.

| Control | Slight | Default | Large |
|---|---:|---:|---:|
| Volume | 1 dB | 3 dB | 6 dB |
| Tempo | 5 BPM | 10 BPM | 20 BPM |
| Pan | 10 points | 25 points | 50 points |

Presets are deterministic values in `semantics.PRESETS`, shown by `help`, not model-estimated increments. Native/shared source changes take effect only after updating the installed private `_engine` copy and restarting Live. The installer deliberately refuses to overwrite an existing destination.

On the first tempo/transport request, the terminal asks **“Are you using external synchronization?”** Include **Link, Tempo Follower, and MIDI sync receiving AND sending**. Answer `1`/`No`, `2`/`Yes`, or `3`/`Not sure`. Only No permits otherwise-safe changes; fresh native unsafe evidence still wins. Yes/Not sure block state-changing tempo/transport and tempo undo, while already-satisfied play/stop remain no-ops. The pending operation is rechecked after the answer, not executed from stale observations.

The declaration is session-scoped and clears on reconnect/ownership transfer, restart or set change. Run `sync` **before changing synchronization settings** to update it; `status` shows the declaration and effective guard states. A failed update cannot reuse a prior No. This is an explicitly user-approved declaration policy, **not proof of native MIDI-sync observability**: unreported changes to otherwise-unobservable settings cannot be detected reliably. The engine never disables sync automatically.

Qualitative volume-up on a muted track **only unmutes**, preserving the fader—even at −∞. Qualitative volume-down on a muted track does nothing. Explicit numeric dB edits change the fader while preserving mute. An unmuted −∞ fader rises to −24 dB for qualitative up; explicit relative up requires an absolute level. Out-of-range requests are rejected, not clamped.

Suite 12.4.6 reports a finite `display_value` sentinel of −70 at raw zero while formatting it as −∞. The adapter distinguishes that endpoint: finite destinations must exceed −70 dB; −∞ remains a separate explicit value. Pan verification allows only the observed float32 quantization error (about 0.000003 pan points), not rounded-display-sized errors.

Audio/MIDI tracks, including children of folded groups, are eligible only when their controls are available. Group containers, returns, and master mixer controls are excluded. Exclusive solo clears other supported track solos, leaves excluded solos untouched, and reports remaining solos. No claim of audibility follows from mute/solo/fader readback.

Give commands directly: “Raise Bass by 6 dB”, not “With Bass muted, add 6 dB to its fader”. Clauses restating conditions or prerequisites (“now that…”, “while…”, “if…”) are unsupported, before or after the instruction. A confidently recognized contextual request receives: “Please give the command directly, without restating current conditions or prerequisites. For example: 'Raise Bass by 6 dB.' Nothing was changed.” No condition is stripped to execute a fragment. Uncertain scope still asks for clarification. Track/group identification and additive-solo wording remain valid; fresh Live state still determines muted-track behavior.

### Safety and undo

Affected-control native automation playing or overridden blocks changes. Missing required observability also blocks changes, except for otherwise-unknown synchronization covered by the explicit session declaration above. Qualitative unmute checks activator automation, not fader automation. Active audio/MIDI/automation recording blocks mixer/tempo edits, undo, and restart; arming alone does not. Native positive external-governance evidence overrides a No declaration. Nothing disables automation, recording, or synchronization to satisfy a request.

Undo restores **raw recorded prior values**, including every changed supported solo flag. It deliberately overwrites intervening manual edits, but rechecks current identity, capabilities, automation, recording, and synchronization. A new eligible mutation replaces the slot; transport, no-ops, failures, and utilities preserve it. Successful undo consumes it. No use of Live's global undo stack.

Lost acknowledgements are reconciled by request identity, never by replaying a relative mutation. Unresolved outcomes block further mutations; `status`, `tracks`, and `reconcile` remain available. Results distinguish applied, already satisfied, rejected, clarification, and unverified/partial effects.

No compound plans, clips/devices, recording commands, saving/export, split-stereo pan editing, generated Python, stronger-model fallback, or GUI fallback. Native readback proves observed control state, not permanent protection from external writers.

### Verification and acceptance

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run evil-genius-evaluate examples/development.json
```

The last command calls real Jev but does **not** mutate Live or establish end-to-end acceptance. The expanded [development evaluation](verification/jev-development-pause-repeat-2026-09-27.json) passed 49/49 on its second run, after a 47/49 first run with unchanged code; development success is not a reliability guarantee. Prefixed `BPM to <number>` now supplies a literal unit without inferring missing units; pause routes to stop. Default gates (confidence 0.65, winner probability 0.75, margin 0.20) were not relaxed. Mixer interpretation uses bounded scope/action, track-reference, and grounded argument decisions.

The [contextual-refusal development run](verification/contextual-refusal-development-2026-09-30.json) recorded **51/53** correct with zero wrong automatic commands; `pan-literal` and `same-track-slight` still clarified. All four contextual corpus cases refused with the new guidance, while direct muted-track commands, group-qualified targets, and additive solo passed. Six additional real-Jev terminal submissions against read-only synthetic 64-track state displayed that guidance, with no execution dispatch or pending action. This is not native Live acceptance. Historical frozen corpora/hashes/reports remain unchanged under their original contract; the narrower command language requires a new frozen acceptance corpus rather than rescoring old failures.

The [fixed-repetition diagnosis](verification/pan-reference-before-2026-10-01.json) found numeric L/R pan competing with unsupported scope, and backward references competing with missing targets despite valid saved identity. Scope choices now explicitly distinguish ordinary L/R destinations from split-channel edits; reference choices classify wording independently of whether history is included in the model question. Code still validates identity and gives an explicitly named target precedence. Gates and numeric execution are unchanged. [All 45 post-change development checks](verification/pan-reference-after-2026-10-01.json) passed, including missing/deleted/stale previous targets, explicit-target precedence, unsigned pan, contextual/compound refusals, group targets, and additive solo. Two full development runs ([first](verification/pan-reference-development-1-2026-10-01.json), [second](verification/pan-reference-development-2-2026-10-01.json)) each scored **56/57**, including **36/36 supported automatic commands**, with zero wrong automatic commands; both retained a safe clarification rather than the expected rejection for “Pause playback and begin recording”. These are development measurements, not native release acceptance.

After fresh user confirmation of saved work, the disposable set, and No external sync, [53 new primary utterances](examples/acceptance-direct-2026-10-01.json) were frozen before evaluation (SHA256 `e4a13f92642dc484653cb22e6235a96154beefcf1304b322fda453d119664013`). Existing native fixture predicates were retained, including muted-track behavior under direct commands; four contextual-refusal cases were added. No interpreter changes or retries occurred during measurement. The [native report](verification/direct-frozen-native-2026-10-01.json) retains the first 31 cases and all 22 unrun cases in the denominator. Numeric L/R pan passed; “Return the Bass pan to center” unnecessarily clarified. The run then stopped on a wrong exclusive-solo mutation for an unspecified mode. Its undo and every partition's original raw mixer/tempo restoration passed; final position remained 104.219985 beats, stopped, recording=false, with no unresolved request. This is a failed, stopped acceptance run, not proof that the previous-target fix passed natively.

`examples/acceptance.json` was frozen before evaluation. Its [pre-optimization 64-track report](verification/acceptance-2026-09-24.json) retains all 49 rows, including 13 missing required fixture states and four incorrect clarifications. **That corpus is retired as an independent holdout:** its failures motivated native performance and interpreter tuning. The disjoint frozen `examples/acceptance-heldout.json` now has a [complete 49-row native evaluation](verification/acceptance-heldout-v2-2026-09-25.json): all 36 runnable cases correct, 13 fixture mismatches retained, and no prompt/gate/engine changes during evaluation. Freeze only a newly prepared corpus; existing manifests are deliberately non-overwritable:

```bash
uv run evil-genius-acceptance PATH_TO_NEW_CORPUS.json --freeze
```

The four interpretation failures subsequently passed a [real Jev/Live repair smoke](verification/routing-native-smoke-2026-09-25.json): numeric pan, additive solo, previous-target wording after a stop no-op, and unsupported scene launch. Every original raw control was restored. That smoke still used the pre-optimization native module and is development evidence, not independent acceptance.

After loading protocol 2, a separate [development smoke](verification/compressed-native-smoke-2026-09-25.json) completed four verified mutations in 3.13–3.30 seconds and rejected scene launch. The subsequent independent holdout measured **3.328-second warm verified p95 over 25 supported completions**; one request took 4.251 seconds. All 25 runnable supported requests completed automatically, but the eight unavailable supported fixtures remain in the 33-request denominator. The 95% completion gate therefore still fails; passing latency is not release acceptance.

The subsequent [protocol-3 native declaration check](verification/sync-declaration-native-2026-09-25.json) used the user's explicit No and passed five formerly unavailable tempo cases plus playback start. Play took **4.20 seconds**; a separate cleanup stop took **6.12 seconds**. Recording status became unknown during playback, so the stop/restart corpus fixtures requiring known recording=false were retained as mismatches rather than silently weakened. The actual stop remained available. The set was left stopped with all original mixer/tempo raw values restored; transport is not undoable, and the playhead advanced from 0 to 22.67 beats.

The [transport trace](verification/transport-profile-2026-09-25.json) isolated an extra **1.40-second reconciliation RPC** caused by asynchronous native playback-state publication. One next-callback readback now handles this without replay, sleep, longer timeout, or relaxed verification. [Post-reload native verification](verification/transport-settlement-native-2026-09-25.json) observed applied acknowledgements without external reconciliation, warm resume in **2.898 seconds**, and stops in **3.097–3.198 seconds**. Initial sync-question setup is separate from warm latency.

A [restart check](verification/transport-restart-native-2026-09-25.json) exposed a different failure: seeking to zero then continuing left playback at the old nonzero position. It remained unverified rather than replayed or claimed successful. The planner now continues only if stopped, then seeks zero; already-playing restart only seeks and verifies playback preservation. This ordering change was subsequently loaded inside Live; its intermittent native readback is recorded below. The old report's `wrong_mutation=false` counted mixer/tempo changes only and must not be read as successful transport safety.

[Native undo-persistence verification](verification/transport-undo-native-2026-09-25.json) confirmed playback/no-op/refusal/stop preserve an earlier tempo undo, and explicit undo restored exactly 120 BPM. A [restart with the previous native adapter](verification/restart-timing-native-2026-09-27.json) reached the beginning but was unverified because its setter had **no immediate zero readback**. [Already-playing restart](verification/playing-restart-native-2026-09-27.json) exposed the same deferred publication. The subsequent adapter checks a later backwards transition against elapsed time since authenticated request receipt; ambiguous/no-transition cases remain unverified. This passed **269 tests** and a [real-Jev/IPC smoke with a deferred seek](verification/deferred-seek-cli-smoke-2026-09-27.json). With Automation Arm off, playback recording was natively false. A supplemental [held-out play request](verification/clean-recording-transport-native-2026-09-27.json) nevertheless produced a Jev clarification, not an automatic completion; it was not replayed.

With the final staged adapter loaded, the [new native restart check](verification/deferred-restart-native-2026-09-27.json) moved from 104.219985 beats to **0.380 beat** at the execute readback, then **2.780 beats** on reconciliation and **5.000 beats** on independent observation. Despite moving toward zero, both acknowledgements remained unverified under the bounded request-receipt clock; no mutation was replayed. Cleanup stopped at **9.888193 beats**, recording=false, original mixer/tempo raw values intact and no unresolved request. Further expansion of the elapsed allowance without a native observation that establishes its precision would risk accepting a wrong seek; the specified restart/automatic-completion gate remains unresolved.

On a separate [announced user-observed native restart](verification/user-observed-restart-native-2026-09-27.json), the user reported **“yes it went back to 1.1.1.”** The typed request started from 9.888 beats; native readback showed playing=true at 2.061 beats, then 4.721 beats on reconciliation, but retained an unverified outcome under the strict clock guard. The engine stopped after observation at **16.336810 beats**, recording=false, original mixer/tempo raw values preserved, no unresolved request. No GUI automation or screen capture was used. This corroborates the visible restart behavior, **not** the SPEC's automatic verified-completion gate.

No Live relaunch was needed to [measure the client request clock](verification/restart-external-clock-native-2026-09-27.json): a restart from 16.337 beats returned unverified at 0.532 beat after a 1.320-second client round trip at 120 BPM; reconciliation observed 3.132 beats, and cleanup preserved every raw mixer/tempo value. The terminal now independently checks a native timing refusal **only after read-only reconciliation**: same request/session, no outstanding mutation, known non-recording and playback, a backward seek in the native effect report, unchanged tempo, and position no greater than elapsed time from terminal dispatch times BPM. It never replays a mutation or converts native setter failures into success. Native journal entries remain unverified even when the terminal has independently confirmed the state; the terminal reports that distinction.

Two [real Jev-to-Live](verification/restart-client-confirmation-native-2026-09-27.json) [restart smokes](verification/restart-client-confirmation-repeat-native-2026-09-27.json) on the already-running instance returned applied: the first directly from native readback in **2.695 seconds**; the second from terminal-clock confirmation after native timing refusal in **4.227 seconds**, above the 4-second target for that sample. Both stopped afterward, with recording=false, no unresolved request and unchanged raw mixer/tempo values. These supplemental observations do not replace the frozen independent corpus or establish the >=95% and warm-p95 acceptance gates.

A [prepared-fixture supplemental repeat](verification/heldout-prepared-summary-2026-09-27.json) ran **44/49** frozen cases through the real Jev terminal on 64 tracks: **33/33 supported requests completed automatically**, **3.100-second warm verified p95** over those 33, zero observed wrong mutations, and all original raw controls restored after each partition. The five unrun cases require live automation, active recording, or native positive external-sync fixture states; the last two cannot be exercised under the user's standing No-sync constraint. Because these requests were previously evaluated, this repeat is **not a new independent holdout or full release pass**. A separate [real split-stereo pan check](verification/split-pan-native-2026-09-27.json) rejected an ordinary-pan edit without raw changes; stereo mode was restored. Further GUI fixture work paused when macOS locked the desktop; no input was sent to the locked screen.

Two fresh disjoint utterance corpora reused the deterministic SPEC fixture predicates and were frozen before each first real Jev/Live evaluation. The [first](verification/final-frozen-summary-2026-09-27.json) obtained **30/33 supported correct** with **3.932-second p95**; those failures informed development-only routing changes, retiring that corpus from independent validation. The [second](verification/release-frozen-summary-2026-09-27.json) obtained **29/33**, **3.362-second p95**, and 44/49 runnable cases. Its original stop clarification was incorrectly counted as a wrong mutation because the playhead advanced normally while playing; the original [partition](verification/release-transport-native-2026-09-27.json) remains unchanged, and the aggregate records the evidence-backed accounting correction. The [third, newly frozen corpus](verification/independent-frozen-summary-2026-09-27.json) independently obtained **29/33**, **3.250-second p95**, 44/49 exercised, zero observed wrong mutations, and exact raw restoration across all partitions. The missing five cases require automation, active recording, or native positive synchronization; native positive sync is not being enabled under the user's explicit No. None is a release pass. All **279 tests**, Ruff checks, and format checks pass.

Real acceptance requires the manual disposable-set gate, verified native mappings/capabilities, the correct fixture state, and the exact session ID shown by `status`. Use `--disposable-session SESSION_ID` and `--case CASE_ID` to run prepared fixtures. The runner independently checks raw controls and transport position/state, including elapsed-time-bounded playback progression; a wrong transport transition counts even when mixer/tempo values are unchanged. Automatic undo restores only the current case's own mutation, never an older preserved undo record. All failures/mismatches/unrun cases remain recorded, and uncertain or wrong mutations stop the run. Do not treat a partial fixture run as release acceptance.

After the desktop was unlocked with user-approved target-window-only control, [three previously unprepared guarded fixtures](verification/supplemental-guard-summary-2026-09-27.json) ran through real Jev: Bass fader automation playing, Bass activator automation overridden while muted, and active Arrangement recording. All three rejected without wrong mutations. Recording also rejected tempo and restart while allowing stop. Live automation/recording and the temporary recording clip were removed; original raw controls were restored. The original independent report remains immutable at **29/33** and **44/49**; 47 distinct cases have now been exercised across separate reports. Native-positive tempo/transport governance was not tested because enabling sync is prohibited.

The [manual-edit undo check](verification/manual-fader-undo-native-2026-09-27.json) restored Bass's exact pre-engine raw fader value after a real Live fader change. The [excluded-solo check](verification/excluded-return-solo-native-2026-09-27.json) preserved a soloed A-Reverb return through exclusive solo and raw undo. An actual [GUI track reorder](verification/track-reorder-native-2026-09-27.json) preserved the target ID: a command using the pre-reorder reference edited the moved `4-Audio` (renamed `3-Audio` by Live), not Drums; engine undo and reverse GUI drag restored all original raw controls and order. Deletion/same-name replacement, set reload, and injected native setter exceptions remain unverified.

With a real empty Session MIDI clip present but stopped, typed [play and stop](verification/session-clip-preservation-native-2026-09-27.json) applied without launching or replacing it. Restart visibly moved the native playhead from 88.39 to 5.95 beats while playing, and clip start/end/loop markers and raw controls stayed unchanged, but native execute and reconciliation both returned **unverified** under the strict timing bound. No replay or verified-completion claim follows. The temporary clip was removed with Live's exact Undo Insert Clip, and Arrangement/automation display was restored.

For noninteractive acceptance only, `--sync-declaration no|yes|unsure` supplies the same explicit user declaration after current-session disposable confirmation. Use `no` only after checking **all incoming and outgoing synchronization settings**; do not let a fixture or model choose it. Each row records the declaration. Initial questioning is setup, not warm command latency. The protocol-2 report remains historical evidence; the revised policy has not yet passed native release acceptance.

For the checked-in evaluated corpus, use `examples/acceptance-heldout.json` without `--freeze`. Its SHA256 is `18c2472e72b9b7796ecb827ac06f4e712baec528f1e1fcb70621efe9c9f7d983`. Preserve the recorded first evaluation; do not pool retries or development experiments into independent final acceptance statistics.

The report includes model and Live versions, track counts, automatic correctness over the full supported corpus, warm verified p95, clarification counts, wrong mutations, errors, and restoration evidence. Startup/model warmup is separate. Validation must reach 64 eligible tracks and additionally exercise lifecycle, native guards, split pan, manual-intervention undo, and injected acknowledgement failures from SPEC.md. Unit tests and model-only evaluation are not substitutes. No Codex speedup is claimed.

## Earlier research

The remaining notes are context, not additional release requirements. In conflicts, follow SPEC.md.

## Main conclusion

**Build API-first, not screenshot-first.** Live exposes substantial structured musical state and mutation APIs. Screenshots should be a fallback for specific gaps, especially private plugin interfaces—not the default observation mechanism.

There is no universal API that exposes literally every part of Live and every plugin. The practical target is a capability-aware model of the accessible set, with explicit handling of unsupported operations.

## Evidence from the existing workflow

The [Data Cloud Jazz transcript](https://gist.github.com/audiodude/683e4c9fc0ed6f86be6d08c45ad7b98c) documents a supervised workflow involving:

- An eight-bar jazz progression, separation of bass from chords, and precise rhythm and velocity edits.
- Massive preset loading and changes to cutoff, effects, drive, and envelope release.
- House drums, tempo changes, sidechain compression, and a 32-bar arrangement.
- Saving the Live project, exporting WAV, and publishing through a website repository.

Relevant failure cases were notes landing before the clip's loop start, difficulty accessing Massive's floating window, and a disabled instrument causing silence. These are useful acceptance scenarios for the harness.

The transcript omits tool activity and internal instructions. It does not establish the original control mechanism, per-step timings, or the proportion of time spent in model calls versus execution.

## What Jev contributes—and what it does not

[Jev](https://docs.typesafe.ai/introduction) evaluates text or JSON state and returns typed judgments:

- **Choice:** select among supplied options.
- **Score:** evaluate against an ordered rubric.
- **Noul:** probability of a true/false statement.

Questions in one request are evaluated independently against the same state. Their outputs should not be treated as a jointly constrained plan without checks in code.

Jev currently accepts **text, not images, audio, or video**. It does not generate arbitrary code, MIDI sequences, or conversational plans, and is not a drop-in replacement for the model behind Codex. See [state inputs](https://docs.typesafe.ai/concepts/state) and [coding-agent boundaries](https://docs.typesafe.ai/introduction/coding-agents).

Recommended role: make narrow decisions over grounded candidates. Keep musical interpretation and unfamiliar situations with a capable planner; use deterministic code for exact operations once their intent is known. A known tempo, semitone transposition, or note rhythm should not require repeated model calls.

Confidence is derived from the model's output distribution. It is not proof that an operation succeeded; verify actual Live state. Thresholds require domain-specific evaluation. See [confidence documentation](https://docs.typesafe.ai/confidence).

## Latency findings

The inspiration project, [awlevin/typesafe-computer-use](https://github.com/awlevin/typesafe-computer-use), converts macOS screenshots into OCR/accessibility items and asks Jev to choose an action.

Its author reports the following comparison, using one decision on the same screenshot and goal:

| Measurement | Frontier-model approach | Jev approach | Reported speedup |
| --- | ---: | ---: | ---: |
| Model decision | 5.2 s | 0.13–0.38 s | 14–40× |
| End-to-end step including capture and OCR | About 5.5 s | About 1.5 s | About 3.7× |

These are repository-reported results, not independent measurements, an Ableton benchmark, or a comparison against the user's Codex run.

### Timing caveat in the implementation

The inspected [config.py](https://github.com/awlevin/typesafe-computer-use/blob/main/typesafe_computer_use/config.py) sets `DEFAULT_DELAY = 2.0`. The [runner](https://github.com/awlevin/typesafe-computer-use/blob/main/typesafe_computer_use/runner.py) records the step's `total` before the subsequent settling wait. The CLI uses that default unless overridden.

Consequently, a step logged as 1.5 seconds could require roughly 3.5 seconds before the next iteration begins under default settings. This is a code-derived illustration, not a measurement of a run.

### Speedup bounds

If only model latency improves, overall speedup is:

`speedup = 1 / ((1 - f) + f / r)`

Here, `f` is the fraction of original elapsed time spent in the model and `r` is the model speedup. With a 20× faster model:

| Original model-time share | Overall speedup |
| ---: | ---: |
| 80% | 4.17× |
| 90% | 6.90× |
| 95% | 10.26× |

Approximately 94.74% of original time must be model time to achieve 10× overall by that substitution alone. These are calculated bounds under unchanged execution time and work, not forecasts.

**Assessment [INFERENCE]:** 10× faster musical operations is a plausible engineering target if the harness also removes screenshot/OCR work, per-click reasoning, unnecessary waits, and excessive round trips. It remains unmeasured.

## Accessing Live programmatically

### Python MIDI Remote Script

A Remote Script runs inside Live and can read and modify Live objects. It can expose a local transport to an external harness. Despite the name, it is not limited to MIDI messages and does not require a physical controller or Max for Live.

This is not a standalone Python package that attaches to Live simply by importing it in an external process. A component must run inside Live.

Ableton documents [installation of third-party Remote Scripts](https://help.ableton.com/hc/en-us/articles/209072009-Installing-third-party-remote-scripts) and Python 3 support from Live 11 onward. Ableton does not provide technical support for third-party scripts. Detailed Python API documentation is largely community-maintained and version-sensitive.

Useful references:

- [Python Live Object Model map](https://midiremotescripts.structure-void.com/guides/lom-map/)
- [Remote Script use cases and Max comparison](https://midiremotescripts.structure-void.com/guides/what-its-for/)
- [AbletonOSC](https://github.com/ideoforms/AbletonOSC), an existing Remote Script that exposes Live operations through OSC

AbletonOSC is a useful bridge implementation, not a complete wrapper for the underlying Python API. Inspect its operation coverage before treating a missing OSC endpoint as a Live limitation. Its note serialization also does not expose every field available through the extended note API.

### Max for Live

A Max for Live device can query, modify, and observe the documented Live Object Model using `live.object`, `live.path`, `live.observer`, or JavaScript's `LiveAPI`. This route requires Max for Live, which is included in Suite, and a loaded device.

- [Creating devices that use the Live API](https://docs.cycling74.com/userguide/m4l/live_api/)
- [Live API overview](https://docs.cycling74.com/userguide/m4l/live_api_overview/)
- [Live edition comparison](https://www.ableton.com/en/live/compare-editions/)

The Max and Python interfaces overlap substantially, but methods and argument formats are not identical. Do not copy a Max dictionary-based example directly into Python without checking its Python signature.

## State and operation coverage

The inspected official [Live Object Model reference](https://docs.cycling74.com/apiref/lom/) identifies its coverage as Live **12.3.5**. Check the installed version rather than assuming every documented method exists.

| Area | Relevant accessible state and operations |
| --- | --- |
| Song | Tempo, time signature, transport, loop region, tracks, scenes, cue points. |
| Tracks and mixer | Names, mute/solo/arm, grouping, routing choices and current routing, volume, pan, sends, meters. |
| Session | Clip slots, clip existence, launch settings, playback state, loop boundaries. |
| Arrangement | Enumerate clips, inspect timeline boundaries, create MIDI/audio clips, duplicate clips into the arrangement, delete clips. |
| MIDI notes | Read note IDs, pitches, start times, durations, velocities, mute, probability, velocity variation, release velocity; add and modify notes in batches. |
| Devices and racks | Device identity, order, active state, nested chains, available automatable parameters. |
| Parameters | Names, values, ranges, enumerated choices, enabled state, and automation active/overridden status. |
| Audio clips | Referenced file path, gain, pitch, warp settings and markers where supported. |

Primary references: [Track](https://docs.cycling74.com/apiref/lom/track/), [Clip](https://docs.cycling74.com/apiref/lom/clip/), [Device](https://docs.cycling74.com/apiref/lom/device/), [DeviceParameter](https://docs.cycling74.com/apiref/lom/deviceparameter/).

Important distinctions:

- **Get, set, and observe are separate capabilities.** Reading a property does not imply direct write access or notifications.
- `get_all_notes_extended()` returns notes even outside the clip's start/end and loop boundaries. This directly supports diagnosing the misplaced bass notes from the transcript.
- `apply_note_modifications()` supports modifying existing notes rather than deleting and recreating them. Preserve note identity and fields that the operation does not intend to change.
- Clip-local time, arrangement time, and loop boundaries are different concepts. MIDI/warped clip loop boundaries use absolute clip beats; unwarped audio loop-boundary properties use seconds. Make units explicit.
- Parameter automation status is not a complete dump of every automation curve. Full envelope coverage, detailed arrangement editing, save/export, and other advanced operations require separate capability checks.

## Plugin coverage and fallback boundaries

### Exposed parameters

The generic device API exposes automatable parameters, not every internal plugin setting. Ableton's Configure mode can add published plugin controls to Live's parameter panel. Some plugins do not publish all controls; Configure cannot expose those missing controls.

Configurations can be saved with the set, a Rack, or a default preset. See [plugin Configure mode](https://www.ableton.com/en/manual/working-with-instruments-and-effects/#plug-in-configure-mode).

For Massive, enumerate the actual parameters first. If cutoff, release, drive, and effects controls are accessible, operate on them through the API without opening the editor. Do not assume parameter indices, units, or a linear mapping to displayed values.

### Loading devices and selecting presets

The community-generated Live 12 Python reference documents:

- `Application.browser`
- Browser categories including `plugins`, `sounds`, and `user_library`
- `BrowserItem.children`, `name`, `uri`, and `is_loadable`
- `Browser.load_item(...)`
- `PluginDevice.presets` and `selected_preset_index`

References: [Browser](https://midiremotescripts.structure-void.com/reference/live12/Live.Browser.runtime/) and [PluginDevice](https://midiremotescripts.structure-void.com/reference/live12/Live.PluginDevice.runtime/).

Test these before assuming preset selection requires a GUI. A plugin's host-visible preset list is not necessarily its entire internal preset database. Browser loading also requires resolving the intended destination/context.

The official `Track.insert_device()` method added in Live 12.3 supports **native Live devices only**, not plugins or Max devices. That restriction is distinct from the Python browser-loading mechanism.

### Private plugin state

Do not assume Live exposes a plugin's entire modulation graph, internal preset database, proprietary metadata, or every editor control. Use a plugin-specific integration where available, otherwise a GUI adapter.

Screenshots are a fallback observation channel, not a complete-state representation. The inspiration project's existing click/type/scroll actions also do not provide all of the drag and modifier-key operations a DAW/plugin editor may need.

## Recommended harness architecture

```text
User request
    |
Musical interpretation / planner when needed
    |
External harness
  - cached, structured Live state
  - task-relevant state selection
  - Jev decisions over valid candidate operations
  - deterministic musical transformations
    |
Local command/state bridge
    |
Python Remote Script inside Live
  - object access and subscriptions
  - bounded, scheduled mutations
  - result readback
    |
Live set

Unsupported operation -> plugin-specific or GUI adapter -> readback where possible
```

Implementation principles:

1. Read an initial inventory, including return tracks and nested rack chains—not just visible top-level tracks.
2. Fetch detailed notes, parameters, and browser subtrees on demand. Do not send the entire set to Jev for each decision.
3. Maintain subscriptions where supported. A change notification may mean “refresh this object,” not contain the complete updated value.
4. Treat references as session-scoped. Handle object deletion/replacement, reordered lists, and set reloads; track indices and names are not permanent unique identities.
5. Expose semantic operations with validated arguments. Proposed harness operations include `transpose_notes`, `set_parameter`, and `load_browser_item`; these names are not claims about built-in Live methods.
6. Batch musical work rather than asking the model to approve each note or click. Keep dependent Live mutations ordered.
7. Check affected state after changes, including loop bounds, device activity, and parameter automation. Represent unsupported or unobserved state as unknown, not an invented default.
8. Keep Jev calls, network waits, and heavy computation outside Live. Use Live's supported scheduling context for bounded object access and mutations. The bridge is not an audio-rate control loop.
9. Use operation-specific readiness checks rather than blanket sleeps or waiting for every screen pixel to stop changing during playback.
10. Preserve a stronger planner/vision fallback for unfamiliar situations without invoking it for every routine operation.

## First implementation milestone

Build a **read-only inventory probe against the user's actual set**, especially the Massive instances. Report:

- Live version and relevant runtime capabilities.
- Tracks, groups, returns, devices, and nested chains.
- Session and Arrangement clips, timing/loop boundaries, and note data.
- Exposed plugin parameters: names, ranges, values, enumerated options, enabled and automation states.
- Host-visible plugin presets and selected preset index.
- Relevant loadable Live browser entries.
- Explicit gaps requiring plugin-specific or GUI access.

Then exercise a reversible parameter change and a batch note edit on a disposable set, with readback. Only after that should the implementation commit to a particular GUI fallback strategy.

## Benchmark plan

Compare identical tasks from equivalent starting states:

1. The existing Codex workflow.
2. A local executor with frontier-model decisions.
3. The same executor with Jev decisions.

This separates orchestration improvements from model substitution. Begin with Massive preset loading plus a parameter adjustment, then a note-editing operation. Include floating-window focus changes in GUI-dependent cases.

Measure time to the correct result, success rate, recovery time, and the model/perception/dispatch/action/wait breakdown. Report failed and prematurely stopped runs rather than counting them as fast successes. Keep rendering and website deployment separate from interactive editing latency.

**Open research questions:** Live runtime compatibility and actual API coverage; Massive version and host-visible preset completeness; advanced automation and save/export capabilities; bridge dispatch latency; Jev decision accuracy on the chosen operation vocabulary; and resulting end-to-end speedup. `SPEC.md` separates initial-release validation gates from broader future work.
