# evil-genius: Jev–Live Interaction Engine

**Status:** Agreed product and behavioral specification; not implemented or runtime-validated.

**Decision date:** 2026-09-24.

This document defines the first deliverable: a reusable typed Ableton Live executor with a Jev natural-language front end. It supersedes earlier implementation recommendations in `README.md` where they conflict. `musicality.md` describes a broader future direction, not requirements for this release.

## 1. Purpose and success

Make familiar Live operations substantially faster to request and execute than a general-purpose coding-agent workflow. The product translates a short request into a bounded operation against actual Live objects, without screen scraping, mouse clicks, or application-focus changes.

The first interface is a persistent terminal prompt. Speech is the intended subsequent interaction direction, but is not part of this deliverable. Keeping interpretation separate from input and execution allows speech to supply text later without redesigning the executor.

Primary goal: **speed**. Correct, verified execution is a release requirement, not something to trade away for latency. Reusability is an architectural property; a public plugin framework or agent integration is not required.

Release targets, measured rather than assumed:

- **Latency:** at most 4 seconds p95 from submitting a warm, unambiguous text command to verified Live readback.
- **Interpretation:** at least 95% automatic correct completion on held-out, unambiguous supported requests and paraphrases.
- **Safety:** zero wrong mutations in the acceptance suite. This does not imply zero possible future errors.
- **Environment:** any stable Live Suite 12.4.x release (Beta excluded) on the user's macOS system, with up to 64 audio/MIDI tracks in the validated workload.

## 2. Scope

### Included

- Persistent text prompt with successive commands and explicit results.
- Play/resume, stop, and restart from song beginning.
- Absolute and relative tempo changes.
- Absolute and relative track volume and ordinary stereo pan changes.
- Track mute/unmute.
- Additive and exclusive track solo, and targeted unsolo.
- Clarification for ambiguous targets, required arguments, and solo mode.
- One-level undo of the last actual engine mixer/tempo mutation.
- Deterministic `help`, `tracks`, and `status` utilities.
- A typed executor usable independently of Jev, plus a local bridge running inside Live.

### Target boundary

Audio and MIDI tracks are supported, including ordinary tracks nested inside groups. Group containers, return tracks, and the master are not mixer mutation targets. Do not confuse membership in a group with being a group container, or omit tracks merely because a group is folded.

Operations remain capability-dependent. Reject unavailable or disabled controls, including volume/pan on MIDI-only tracks without usable audio-output controls. Do not claim that every MIDI track has a meaningful audio fader.

Read-only inspection of excluded tracks is permitted when needed to explain routing, remaining solos, or capability conflicts. Accessing the master-associated tempo parameter for a song-tempo operation does not add master mixer control to the product.

### Excluded

- Speech recognition, microphone handling, wake words, and voice output.
- Browser/native GUI interfaces and Codex/MCP integration as release deliverables.
- Clip launching, MIDI/clip edits, device parameters, presets, arrangement editing, and musical generation.
- Recording commands, save/export, publishing, and arbitrary seeking.
- Split-stereo pan editing or automatic pan-mode changes.
- Automation editing or deliberate automation override.
- Compound natural-language requests and dependent plans.
- Commands with clauses restating current conditions or prerequisites (“with X…, do Y”, “now that X…, do Y”, “while X…”, “if X…”), whether before or after the instruction.
- Stronger-model fallback, generated Python execution, and GUI-control fallback.
- Undo history, redo, or indiscriminate use of Live's global undo stack.
- Audio analysis or promises that a control change makes a signal audible.

One semantic operation may change several properties: exclusive solo is still one operation. This does not permit a request such as “lower Drums and raise Bass.” Reject or clarify a compound request without executing its supported fragments.

Give commands directly. A confidently classified contextual request is rejected with corrective guidance: “Please give the command directly, without restating current conditions or prerequisites. For example: 'Raise Bass by 6 dB.' Nothing was changed.” Never strip the condition and execute the remainder, create a resumable fragment, or ask the user to confirm the asserted condition. Uncertain scope still requires clarification without execution. Track-identifying names and group membership, and additive-solo wording, remain supported; actual state-dependent behavior is determined from fresh Live state, not user assertions.

## 3. Architecture and trust boundary

```text
Terminal request
    -> command classification and relevant Live-state selection
    -> Jev: bounded operation/target/argument decisions
    -> typed command construction and deterministic validation
    -> local bridge
    -> Python Remote Script inside Live
    -> affected-state readback
    -> result and updated interaction state
```

Jev interpretation is probabilistic. The executor has deterministic rules for a given command and execution-time state. Typed output alone does not establish that an interpretation is correct.

### Action definitions

Maintain one authoritative registry of supported actions. Each definition supplies:

- Its meaning and supported natural-language intent.
- Typed arguments, allowed targets, units, and applicable defaults.
- Preconditions and affected controls.
- The executor operation.
- Expected postconditions and undo eligibility.

The registry constrains both Jev choices and execution. The model cannot introduce arbitrary function names, object references, property paths, or code.

### Jev front end

Supply request text, candidate identities/names/types, necessary current state, and the previous target when relevant. Use bounded choices for operation, target, direction, and qualitative magnitude. Questions can share a request when independent; code must validate their joint compatibility.

Parse explicit numeric quantities deterministically. Jev may resolve semantic roles among grounded candidates, but does not perform arithmetic or invent numeric arguments. Missing or ambiguous units/roles require clarification rather than an invented interpretation.

Use enough candidate information to resolve semantic names; do not prefilter away plausible competing targets merely to produce a high-confidence winner. Names alone are not unique identifiers. Include unsupported/unclear outcomes.

Select confidence gates using separate development examples. A confidence value is derived from a probability distribution, not proof of correctness. There is no automatic escalation to a second model.

### Typed executor and bridge

- Keep Jev calls, network waits, and heavy computation outside Live.
- Perform Live access and bounded mutations in its supported execution/scheduling context.
- Use session-scoped object references, not persistent track indices or names.
- Validate identity, capability, guards, and current values immediately before mutation. Compute relative changes from execution-time state, not an old prompt snapshot.
- Reordering must not redirect a command; deletion, replacement, reconnect, and set reload invalidate affected references.
- Serialize engine mutations. Do not overlap commands while resolving an unknown previous outcome.
- Keep the bridge local and expose only the allowed command surface, not arbitrary Python evaluation.
- Preserve enough before-state to verify preservation requirements and restore eligible mutations.

The exact transport, wire schema, subscription strategy, and package structure are implementation decisions. They must satisfy this contract; this document does not pretend an existing OSC wrapper already does so.

## 4. Terminal and conversation behavior

### Target resolution

Clear semantic matches may execute without confirmation. “Bass” may resolve to a uniquely identifiable bass track among actual candidates. Competing plausible targets require numbered choices with enough name/hierarchy information to distinguish them.

A numbered selection completes the pending operation only after revalidating the target and preconditions. It is not approval for a stale index. A new command cancels the pending clarification. Do not mutate while required interpretation remains unresolved.

### Previous target

“It” and equivalent references use the last successfully targeted track, not the current Live selection. A successful command targeting a different track replaces this memory. Transport and other targetless commands leave it intact.

Clear target memory on reconnect, set change, or target deletion/replacement. A failed interpretation must not install a guessed target. If no valid previous target exists, ask for one.

### Results

Report the actual resolved target, actual operation, and observed before/after values where applicable. Distinguish:

- Applied and verified.
- Already satisfied/no change.
- Clarification required.
- Rejected, with a concrete reason.
- Failed or unverified, including any known partial effect.

Do not describe unmuting as a fader increase or imply that setting solo proves exclusive audibility. Report observable remaining mute/solo conditions when relevant.

### Utilities

- `help`: actions, units, qualitative increments, key state-dependent rules, and exclusions.
- `tracks`: eligible track identities, names, hierarchy, and relevant capabilities.
- `status`: connected instance/version, readiness, transport state, native/effective synchronization state, current user declaration, and unresolved execution state.
- `sync`: ask/update the session's external-synchronization declaration without changing Live's synchronization settings.

These explicit utilities do not require Jev. They remain available to inspect connection or execution problems.

## 5. Control semantics

### Qualitative increments

| Control | Slight | Default | Large |
| --- | ---: | ---: | ---: |
| Volume | 1 dB | 3 dB | 6 dB |
| Tempo | 5 BPM | 10 BPM | 20 BPM |
| Pan | 10 points | 25 points | 50 points |

These are configurable fixed presets, not context-sensitive model estimates. The configured values must be visible in help and used in acceptance results. An unspecified amount uses the default. Recognized qualitative modifiers select a category; unresolved modifiers require clarification.

### Volume

User-facing absolute levels and relative increments are in dB. Do not treat the API's internal fader position as linear dB or guess a gain-conversion formula.

| Situation | Required behavior |
| --- | --- |
| Qualitative increase, track's own mute flag is on | Unmute only; preserve fader. Apply guards to mute/activator. |
| Qualitative decrease, track's own mute flag is on | No mutation; respond “that is already muted”. |
| Explicit relative or absolute dB request, track muted | Change the fader as requested; preserve mute and report it. |
| Qualitative increase, unmuted fader at −∞ | Set fader to −24 dB; do not add an additional preset increment. |
| Explicit relative increase from −∞ | Require an absolute target level. Do not apply the qualitative fallback. |
| Relative decrease from −∞ | Already at minimum; no mutation. |
| Ordinary finite adjustment | Apply exact requested amount or selected preset, subject to bounds. |

The muted-track rule concerns the track's own mute flag. It does not authorize changing parent groups, routing, or other solo states to make the track audible. Unmuting a track whose fader is at −∞ still only unmutes it.

A −24 dB fader setting is a chosen starting policy, not a guarantee of safe acoustic loudness.

### Pan

The user-facing ordinary-pan scale is **−50 = 50L, 0 = center, +50 = 50R**. Relative presets move by 10/25/50 points on this scale.

- “Hard right” or “all the way right” selects absolute 50R; equivalent left wording selects 50L.
- A large relative move right from 30L computes `−30 + 50 = +20`, or 20R.
- “Center” selects zero.
- Reject ambiguous absolute wording rather than guessing a direction.
- Reject split-stereo pan edits; preserve mode and both channel positions.

### Bounds

Reject a requested result outside the supported parameter range. Do not clamp and then report a smaller adjustment as though it fulfilled the request. Report the requested result and usable range where available.

Use actual capabilities and version-validated unit mappings. All affected values of a multi-control action must pass preflight before its first mutation.

### Mute and solo

Mute/unmute set the target's own mute state. An already-satisfied request is a no-op.

“Solo Bass” without an additive/exclusive distinction requires clarification:

- Additive solo sets only Bass's solo flag.
- Exclusive solo sets Bass's solo flag and clears other supported audio/MIDI track solos.
- Exclusive solo leaves group, return, and master state untouched and reports remaining excluded solos.
- Targeted unsolo clears only the named track's solo flag.

Exclusive means exclusive within the supported track scope, not guaranteed exclusive sound at the output. Record all actually changed supported solo flags as one undoable action.

### Transport and tempo

- **Play:** start/resume from the current song position; do not seek or restart Session clips.
- **Stop:** stop playback without rewinding or issuing a separate stop-all-clips operation.
- **Restart:** seek to song beginning and play. Do not substitute the loop start, locator/start marker, or Session-clip restart.
- **Tempo:** absolute BPM or relative BPM using exact numeric input or configured presets.

Repeated play while already playing and repeated stop while stopped are no-ops. Restart is rejected during active recording.

## 6. Mutation guards

### Native automation

Reject changes when an affected native parameter reports automation playing or overridden. Use the control actually changed: a qualitative increase resolved to unmute checks activator automation, not volume automation.

Reject a mutation if required capability or native-automation observability is unavailable. Native non-automatable controls such as solo do not require a nonexistent automation parameter.

This is a reported-native-state guarantee. It does not claim exhaustive detection of dormant envelopes, modulation, Max devices, hardware controllers, or concurrent scripts. Do not disable or override automation automatically. User-facing refusal: “Can't modify that, it's automated.”

### Recording and synchronization

- Reject mixer and tempo mutations, including undo, while audio, MIDI, or automation recording is active.
- Armed-but-not-recording tracks alone do not block edits.
- Reject restart during recording; transport stop remains available unless its own synchronization guard prohibits it.
- Reject tempo changes when externally governed and transport changes when external start/stop synchronization could propagate them.
- Do not disable recording, Link, synchronization, or tempo following to satisfy a request.

**Approved session-declaration policy:** On the first tempo or transport request in a confirmed session, ask whether external synchronization is in use. Cover **Ableton Link, Tempo Follower, and MIDI clock/start-stop receiving AND sending**. Accept numbered or named **No / Yes / Not sure** answers. Do not dispatch the pending command before the answer.

- **No** supplies otherwise-unknown synchronization state and permits an otherwise-safe operation; fresh positive native evidence still overrides it.
- **Yes / Not sure** block tempo/transport state changes and tempo undo. Already-satisfied play/stop remain no-ops. Independent mixer controls remain usable.
- Store the declaration only for the confirmed owner and current session. Reconnect/ownership transfer, application restart and set change invalidate it. A stale answer cannot authorize a new session.
- `sync` updates the declaration without a musical mutation or consuming undo. Users must update it before changing synchronization settings. A failed/unacknowledged update must not allow the terminal to reuse a prior No.
- Resume a pending command only against fresh identity, recording, automation, capability and native synchronization guards. Tempo undo uses the same declaration and current guards.
- Typed/acceptance clients may explicitly supply the same declaration for their confirmed current session; neither Jev nor the corpus may infer or silently supply No.

This is an explicit change from a native-only guarantee: unobservable MIDI synchronization and subsequent unreported settings changes rely on the user's declaration. Keep native evidence, the declaration, and effective guard state distinguishable. Never claim that the declaration establishes a missing native accessor or automatically disables synchronization.

### Freshness and failure

Check guards immediately before execution, including after clarification. External state may change between model interpretation and dispatch.

If a command might have executed but acknowledgement/readback is lost:

1. Attempt to reconcile affected Live state.
2. Never blindly replay a relative adjustment or assume a lost response means no mutation.
3. Report unresolved or partial effects explicitly.
4. Block further mutations until the outcome and current state are reconciled; allow read-only inspection.

Do not promise atomic transactions that the API does not supply. Partial exclusive-solo changes are failures to reconcile, not successful operations. A rollback may only be reported as completed when its state has actually been verified.

## 7. Undo

Maintain one undo slot for the last successful, actual mixer or tempo mutation. Store raw before-values and target identities rather than reconstructing prior values by reversing rounded displayed increments.

- A new eligible mutation replaces the slot.
- Failed commands, clarifications, no-ops, read-only utilities, and transport operations preserve it.
- Successful undo consumes it; repeating undo is not redo.
- Undo restores recorded prior values even if a manual edit intervened. This intentional overwrite policy must be documented in help.
- Automation, recording, synchronization, capability, and identity guards still apply at undo time.
- Deleted/replaced targets are not substituted with similarly named tracks.
- Multi-track exclusive solo stores/restores all changed supported flags as one operation; preflight all targets before restoration.
- A qualitative unmute is undone by restoring mute, not by lowering the fader.
- Reconnect/set change invalidates the saved record. An unverified outcome does not become a successful undo record.

Play, stop, and restart are not undoable by this engine and do not replace its mixer/tempo undo slot. Do not invoke Live's global undo to implement this feature.

## 8. Data and configuration

Send TypeSafe only the command and minimum relevant structured state: candidate names/IDs/types, relevant mixer values/capabilities, and prior target when required. Do not send audio, MIDI contents, screenshots, complete project files, or filesystem paths.

Use environment-based credentials or an appropriate local secret source; never place API keys in the specification, command output, or checked-in configuration.

Implementation recommendation: pin a versioned Jev model for acceptance and record the responding model version. The currently pinned model is `jev-1.16.0`; moving aliases can change interpretation without a code change. Reevaluate interpretation gates when changing models.

This release does not require permanent storage of raw requests, a preference-learning system, or telemetry infrastructure. Acceptance measurement needs timing and outcome evidence, not unrestricted project-data collection.

## 9. Installation and readiness

### Observed environment

Read-only inspection found:

- Installed Suite: **12.4.17**. The acceptance target is any stable 12.4.x release. Native evidence through October 2026 was collected on 12.4.6.
- Installed Beta: **12.4.15b4**; Beta was running during research, but is not the initial supported target.
- Saved library configuration points to a local User Library path, omitted from this public repository.
- No API bridge was found in the inspected User Library, application Remote Script inventories, and relevant configuration evidence. This is not a machine-wide proof of absence.

No Remote Script was installed or enabled, and no Live mutation or Jev benchmark was performed during specification development.

### First-run procedure

The eventual implementation installs a Python-compatible Remote Script in the configured User Library's `Remote Scripts` directory, not by modifying the Live application bundle or confusing it with legacy InstantMappings `User Remote Scripts`.

The user must:

1. Save work and launch/restart the chosen Suite instance after installation.
2. Open Live's Link, Tempo & MIDI settings.
3. Select the bridge in an unused Control Surface slot, preserving existing controller assignments.

Discover/verify the active library location during installation; do not hard-code the observed path as universally correct. No hardware MIDI controller should be assumed necessary.

Before enabling mutations, establish the connected instance, exact version, required control capabilities, and readback availability. Never silently connect to the Beta or whichever of several instances responds first.

A missing bridge or failed capability check is an actionable readiness error, not a reason to switch to GUI automation. Startup/setup time is reported separately from the warm-command latency target.

## 10. Acceptance and verification

Acceptance must exercise the real terminal-to-Jev-to-Live-to-readback path on a disposable Suite 12.4.x set. Pure unit tests, mocked bridges, or fast model responses alone do not demonstrate the deliverable.

### Measurement protocol

- Freeze and label an acceptance corpus before the final evaluation; keep it distinct from prompt/confidence tuning examples.
- Cover supported intents, paraphrases, semantic names, previous-target references, exact quantities, and all magnitude presets.
- Run against varied fixtures through the 64-track envelope, including confusing/duplicate names and grouped children.
- Count correct automatic completion over all unambiguous supported cases. Clarifications/refusals count against the 95% automatic-completion target; wrong changes fail acceptance.
- Record submission-to-verified-readback latency for automatically completed warm commands and report p95, sample count, model/version, Live version, and workload composition.
- Report the initial synchronization question/answer as session setup, separately from warm-command timing. Record the declaration used for each measured case; never fabricate No to meet a fixture prerequisite.
- Report failures, timeouts, and clarification rates alongside latency. Do not discard failures and present only fast successes as overall performance.
- Evaluate ambiguous, unsupported, guarded, and injected-failure cases separately: expected outcome is correct clarification/rejection/reconciliation, not automatic completion.
- Under the revised direct-command contract, contextual clauses are unsupported cases requiring refusal guidance. Preserve old frozen corpora, hashes, and reports as historical evidence under their original contract; do not retroactively relabel them or recompute a passing score. A new acceptance corpus must cover contextual refusals and direct commands against the same varied native states.
- Use timing breakdowns sufficient to distinguish Jev/network time from bridge execution/readback. No claimed speedup over Codex without a comparable measured baseline.

### Required behavioral scenarios

| Scenario | Required observation |
| --- | --- |
| “Turn up Bass,” unmuted at −12 dB | Fader reads −9 dB using default preset. |
| “Turn up Bass a little,” muted | Only mute changes; fader preserved. |
| “Turn down Bass,” muted | No change; “that is already muted”. |
| “Raise Bass by 6 dB,” muted at −12 dB | Fader reads −6 dB; mute preserved and reported. |
| Current-condition/prerequisite clause before or after a command | Refuse with direct-command guidance; no command fragment, pending action, or mutation. |
| “Mute the bass in the Chorus group” | Group membership identifies the target; not a contextual refusal. |
| Qualitative increase, unmuted fader at −∞ | Fader reads −24 dB, not −21 dB. |
| Explicit relative increase from −∞ | Clarification requesting an absolute level; no mutation. |
| Large relative pan right from 30L | Pan reads 20R. |
| “Pan Bass hard right,” from 30L | Pan reads 50R. |
| Relative pan would exceed 50R | Rejected without clamping or mutation. |
| Ordinary pan request on split-stereo track | Rejected; pan mode and channel positions unchanged. |
| Two plausible bass tracks | Numbered clarification; no mutation before selection. |
| Previous target followed by transport, then “turn it down” | Prior track remains the implicit target. |
| Target reordered versus deleted/replaced | Reorder preserves identity; deletion/replacement cannot redirect the command. |
| Bare solo request | Additive/exclusive clarification before mutation. |
| Exclusive solo with supported and excluded solos | Only supported flags change; remaining excluded solos reported. |
| Native automation playing or overridden | Affected-control mutation rejected. |
| Activator automated, qualitative volume-up on muted track | Unmute rejected without touching fader. |
| Unavailable required observability or control | Rejected; the explicit synchronization declaration is the only approved exception for otherwise-unknown sync state, never for automation/recording/capability gaps. |
| Active recording | Mixer/tempo edits and restart rejected; eligible stop remains available. |
| External tempo/start-stop governance | Corresponding operation rejected; sync settings preserved. |
| First tempo/transport request | No mutation before the session sync answer; No permits only otherwise-safe changes; Yes/Not sure block state changes. |
| Native unsafe sync evidence after No | Corresponding operation rejected on fresh native evidence. |
| Sync answer after reconnect/set change | Stale answer rejected; declaration required again. |
| Failed update of a prior No | Terminal requires reconfirmation rather than reusing No. |
| Play, stop, restart | Correct transport state and position transition; no accidental start-marker or Session-clip substitution. |
| Manual fader edit after engine edit, then undo | Engine's recorded prior value restored, subject to current guards. |
| Transport/no-op/failure between edit and undo | Last actual mixer/tempo mutation remains undoable. |
| Undo after new automation or invalid target | Rejected; no bypass or target substitution. |
| Undo exclusive solo | All recorded supported flags restored as one semantic action. |
| Response lost after possible mutation | No blind repeat; reconcile or block further mutations as unverified. |
| Compound or unsupported request | No partial execution of recognized fragments. |
| MIDI-only track lacking usable mixer controls | Clear capability rejection, not claimed audible adjustment. |

Verify exact Boolean/identity invariants and raw-value restoration. For dB, tempo, and pan, validate user-facing unit mappings and tolerances against the running Suite 12.4.x release's supported/displayed precision; do not choose a loose tolerance that hides a wrong increment. A moving playhead requires verifying the intended transition and playback state with elapsed-time allowance, not delayed equality to beat zero.

## 11. Engineering validation gates

These are unresolved implementation facts, not permission to silently reduce the agreed scope:

1. **Runtime compatibility:** validate the Remote Script and Python API on Suite 12.4.x. The inspected Python reference describes 12.3.6, not an executed 12.4.x probe.
2. **Volume units:** the Python reference exposes internal `value` and numeric `display_value`, but this research did not establish a version-tested dB conversion, display bounds, −∞ representation, or precision. Validate before implementing exact dB semantics; do not guess logarithmic conversion from normalized fader position.
3. **Automation/recording/sync:** verify affected-parameter state access, mute through track activator, tempo state, active-recording detection, and observable external-governance flags. Unknown required capability must fail closed except for otherwise-unknown synchronization explicitly covered by the approved session-declaration policy in §6.
4. **Pan:** validate conversion between native values and the specified −50…+50 user scale, and detection of split mode.
5. **Transport:** use verified current-position continuation and explicit beginning restart. Python `start_playing()` is documented to use a start marker; its name is not proof of the required resume/restart semantics.
6. **Identity, lifecycle, and partial failures:** validate deletion/reordering/set reload behavior and truthful reconciliation; no unproven atomic-transaction claim.
7. **Model quality and latency:** measure grounded selection, ambiguity handling, confidence gates, and complete command latency. Published Jev examples are not this product's benchmark.

If a validation gate contradicts the contract, report the specific missing capability and revisit the affected requirement with the user. Do not substitute GUI automation, arbitrary model-generated code, or a narrower unannounced deliverable.

## 12. Sources

- [TypeSafe function-calling pattern](https://docs.typesafe.ai/cookbooks/function_calling)
- [TypeSafe confidence semantics](https://docs.typesafe.ai/confidence)
- [TypeSafe models and version pinning](https://docs.typesafe.ai/models)
- [Jev limitations](https://docs.typesafe.ai/model-jaggedness)
- [Ableton: installing third-party Remote Scripts](https://help.ableton.com/hc/en-us/articles/209072009-Installing-third-party-remote-scripts)
- [Python Live API reference: DeviceParameter](https://github.com/PhotonicVelocity/LiveAPI/blob/main/content/12.3.6/modules/DeviceParameter.md)
- [Python Live API reference: MixerDevice](https://github.com/PhotonicVelocity/LiveAPI/blob/main/content/12.3.6/modules/MixerDevice.md)
- [Python Live API reference: Track](https://github.com/PhotonicVelocity/LiveAPI/blob/main/content/12.3.6/modules/Track.md)
- [Python Live API reference: Song](https://github.com/PhotonicVelocity/LiveAPI/blob/main/content/12.3.6/modules/Song.md)
- [Ableton mixer semantics](https://www.ableton.com/en/manual/mixing/)
- [Ableton automation semantics](https://www.ableton.com/en/manual/automation-and-editing-envelopes/)

The community Python reference provides runtime-docstring evidence, not a guarantee of behavior in the installed build. Local installation facts came from application metadata, saved library/control-surface configuration, inspected script locations, and a read-only process listing. No GUI automation or screen capture was used; the pan image was supplied by the user.
