Implement the interaction engine specified in:

~/code/mac/evil-genius/SPEC.md

Use one integration owner and three implementation subagents. Treat this as one coordinated implementation effort with explicit integration and verification gates—not three independent implementations.

## Authority and scope

Read SPEC.md completely before designing or editing anything. It is the authoritative product and behavioral contract.

Read README.md for context, but do not promote its broader research ideas—or musicality.md’s future directions—into implementation requirements. Where earlier research conflicts with SPEC.md, follow SPEC.md.

Implement the complete agreed scope. Do not substitute a scaffold, mocked demonstration, narrower command vocabulary, or unannounced fallback.

Make ordinary engineering decisions yourself using the repository, documentation, and observed environment. Ask me only about material product tradeoffs or unavoidable manual prerequisites. Do not reopen decisions already settled in SPEC.md.

The primary goal is speed, subject to correct, verified execution. A typed response is not proof of correct interpretation; a successful API call is not proof of the requested Live state.

## 1. Establish shared contracts before delegation

The integration owner must first inspect the repository and establish:

- Package/module boundaries and exclusive file ownership.
- Compatible Python environments for the external application and Live’s embedded runtime.
- Installation, development, and execution commands.
- Shared command, state, result, identity, and failure contracts.
- A requirement-to-verification checklist derived from SPEC.md.

Keep contracts small and explicit. They should cover at least:

### LiveSnapshot

Connected instance and session identity, track identities, relevant values, capabilities, and automation/recording/synchronization state. Represent unavailable or unobserved information explicitly; never invent safe defaults.

### Command

Supported semantic operation, session-scoped target reference, typed arguments, and explicit units. Commands must not contain arbitrary Python or unchecked property paths.

### ExecutionResult

Applied, no-change, rejected, or unverified outcome; actual affected values; a concrete reason; and known partial effects where applicable.

### UndoRecord

Session-scoped target identities and raw prior values for the last eligible actual mutation, including every affected target for exclusive solo.

Do not let agents independently invent track identity, pan scales, command variants, error formats, or unit conversions.

Assign each shared file one owner. Communicate contract changes before changing consumers. Avoid compatibility shims for competing internal designs; converge on one contract.

Completion gate: every agent has the same interfaces, ownership boundaries, relevant requirements, and acceptance obligations.

## 2. Delegate by responsibility

Spawn the three implementation slices together after the shared prerequisite is established. Do not split by individual commands such as volume, pan, and solo: those share too much machinery.

Each agent must receive its full slice requirements and relevant SPEC.md sections. Agents may write behavioral tests, but must skip builds, lint, formatters, and test execution during the shared implementation wave. The integration owner coordinates verification once the relevant changes are integrated and stable.

### Agent A: Live bridge and adapter

Own the code running inside Live and the external bridge client.

Responsibilities:

- Remote Script installation package and connection handshake.
- Connected instance/version identification and readiness checks.
- Discovery of tracks, capabilities, relevant state, and excluded solos where needed.
- Session-scoped object identity, lifecycle handling, and invalidation.
- Validated native conversions for volume and pan.
- Supported scheduling of bounded Live operations.
- Execution-time revalidation of identities, capabilities, recording/sync state, and affected-control automation.
- Affected-state readback and truthful failure reporting.
- Sufficient raw before-state for preservation checks and undo.

Keep model calls, network waits, and heavy work outside Live.

Do not assume a normalized fader value is linear dB or linear gain. Investigate and validate exact dB behavior on the supported Live version. Do not equate Max API signatures with Python signatures without evidence.

Expose uncertainties early, particularly:

- Numeric dB behavior and −∞.
- Automation observability.
- Active-recording and synchronization detection.
- Current-position play versus start-marker behavior.
- Stable identity and partial execution.

Handoff: working bridge/adapter code, setup instructions, concrete API evidence, and any unresolved capability gaps.

Required integration evidence: actual supported-version inventory, one reversible fader change on a disposable set, verified readback, and restoration. The integration owner coordinates and observes this checkpoint.

### Agent B: Deterministic command semantics

Own action definitions, transformation rules, validation, and undo policy.

Responsibilities:

- One authoritative action registry compatible with the shared command types.
- Exact numeric arguments and qualitative presets.
- Muted-track substitutions and −∞ behavior.
- Bounds and ordinary-pan semantics.
- Additive/exclusive solo and affected-target calculation.
- Capability/precondition rules and preservation requirements.
- Before-state requirements and undo bookkeeping.
- Deterministic interpretation of execution outcomes.

Keep applicable rules pure and reusable so the Live-side execution path can enforce them against fresh state. A client-side check against an old snapshot is not enough.

Do not own the transport implementation or duplicate Jev interpretation.

Handoff: implemented semantic rules and focused behavioral tests covering consumer-visible boundaries, state transitions, and preservation guarantees from SPEC.md. Avoid tests of source wording, forwarding, or mocked echoes.

### Agent C: Jev interpretation

Own request construction, grounded model decisions, numeric parsing, and interpretation results.

Responsibilities:

- Natural-language request to typed command, clarification, or rejection.
- Semantic target selection from actual candidates.
- Operation, direction, qualitative magnitude, and solo-mode interpretation.
- Deterministic handling of explicit numeric quantities.
- Confidence gating and compound-request rejection.
- Minimum relevant state sent to TypeSafe.
- Clear distinction between unsupported requests and missing/ambiguous information.

Jev must not invent targets, functions, arguments, or arithmetic results. Independent model answers must be checked for joint compatibility.

This agent never executes Live mutations directly.

Use labeled development examples for iteration. Keep them separate from held-out acceptance examples. Real Jev evaluation must include ambiguous and unsupported requests, not only happy paths.

Handoff: working interpreter, development examples, and an executable evaluation path that the integration owner runs with real Jev credentials.

### Integration owner: orchestration and end-to-end delivery

Retain ownership of:

- Shared contracts and cross-slice integration.
- Persistent terminal interface.
- Previous-target memory.
- Numbered clarifications and pending-command lifecycle.
- Help, tracks, and status utilities.
- Actual-result presentation.
- Serial execution and unresolved-outcome blocking.
- Setup coordination, documentation, and final acceptance.

Keep working on these responsibilities while subagents implement their slices. Do not act only as a dispatcher waiting for results.

## 3. Validate the Live path early

The highest-risk assumption is real Live API behavior, not terminal rendering or prompt construction.

Establish this integrated path before spending substantial effort polishing the interface or tuning interpretation:

Typed command
→ bridge
→ actual Live mutation
→ affected-state readback
→ restoration

Then establish:

“Turn up Bass”
→ real Jev interpretation
→ the same typed executor
→ actual Live mutation
→ verified result

Use the actual implementation, not a throwaway adapter that later gets replaced.

If the API contradicts SPEC.md, report the exact missing capability and evidence immediately. Continue independent work, but do not hide the problem behind guessed conversions, mocks, screenshots, or reduced scope.

## 4. Coordinate manual setup safely

My desktop is a shared workspace. Do not synthesize mouse/keyboard input, steal focus, or capture the screen without explicit permission.

Before installation/integration work, clearly identify and coordinate the manual prerequisites:

- I save my work.
- After bridge installation, I launch/restart the supported Suite instance.
- I select the bridge in an unused Control Surface slot, preserving existing controllers.
- I open a disposable set suitable for mutation verification.

Ask me to confirm these steps at the appropriate checkpoint. Do not mutate a live working project because it happens to be open.

You may inspect files, prepare code, and perform other safe, unblocked work. Normal operation must not require desktop automation.

Discover the actual configured User Library and connected Live version. Do not silently attach to the Beta or whichever instance answers first.

Do not expose API credentials in source, output, or reports.

## 5. Integrate and verify

Integrate the slices against the shared contracts. Fix interface disagreements at their source.

Once the relevant implementation wave is stable, the integration owner runs the appropriate formatter, static checks, and shared regression suite. If something fails, fix it and rerun the affected checks; do not suppress failures or redefine expected behavior to match an error.

Then exercise the real terminal-to-Jev-to-Live-to-readback path.

Verification must include the acceptance scenarios in SPEC.md, especially:

- Muted-track qualitative versus explicit numeric behavior.
- −∞ handling.
- Pan endpoints, relative moves, and bounds.
- Ambiguous names and previous-target memory.
- Stale, reordered, deleted, and replaced targets.
- Automation, recording, and synchronization guards.
- Exclusive solo with excluded tracks left untouched.
- Undo after manual changes and intervening transport/no-op commands.
- Lost acknowledgements and uncertain execution.
- Unsupported and compound requests.

Readback proves control state, not audible sound or permanent protection from external writers. Report only what was observed.

Never blindly replay an uncertain relative mutation. Reconcile its outcome, and block further mutations if uncertainty remains.

## 6. Measure the release criteria

Freeze and label the held-out acceptance corpus before final evaluation. It must not be the same examples used repeatedly to tune prompts or confidence gates. If acceptance examples are used for tuning, disclose that and establish a fresh holdout.

Evaluate against the supported Live version and through the 64-track validation envelope.

Measure:

- At most 4 seconds p95 from submitting a warm, unambiguous command to verified readback.
- At least 95% automatic correct completion on held-out unambiguous supported requests.
- Zero wrong mutations in the acceptance suite.
- Correct clarification/rejection/reconciliation for ambiguous, unsupported, guarded, and failure cases.

Report sample counts, workload composition, model version, Live version, failures, timeouts, and clarification rates alongside latency.

Do not present only fast successes as overall performance. Do not claim a Codex speedup without a comparable measured baseline.

Compilation, unit tests, mocked integrations, and model-only latency are useful checks but are not end-to-end acceptance evidence.

## 7. Finish the deliverable

Update documentation with:

- Installation and manual enablement.
- Credential configuration without secret values.
- How to run the persistent terminal.
- Supported commands, units, presets, and important special cases.
- Undo behavior and its deliberate overwrite of intervening manual edits.
- Capability, automation, recording, and synchronization limits.
- How to reproduce verification and acceptance measurements.

Keep SPEC.md authoritative. Change agreed behavior only with my approval; otherwise document implementation facts without rewriting requirements to excuse gaps.

Remove your temporary scaffolding and throwaway artifacts. Preserve unrelated existing work.

Do not commit, push, or deploy unless I request it.

Final delivery must distinguish:

1. What is implemented.
2. What was exercised against real Live and real Jev.
3. Measured acceptance results.
4. Any unmet requirement or external blocker, with exact evidence.

Continue until the deliverable is complete or a genuine external prerequisite blocks progress. A subagent finishing, a phase boundary, or passing unit tests is not completion. If blocked, finish reachable work and identify the precise user action or missing capability needed—without presenting the partial result as done.
