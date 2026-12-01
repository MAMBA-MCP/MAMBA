# Safety Test Matrix

Full production acceptance scenarios below remain planned. Narrow MAMBA-3 simulation coverage is recorded after the matrix and does not establish full feature acceptance. Rule IDs reference [safety requirements](../safety.md); feature IDs use appendix numbering. Concrete parameters and validated operating envelopes are TBD.

| Rule | Features / scenarios | Required observations |
| --- | --- | --- |
| S1 — Authoritative state | F7/F15/F16; A07/A15/A16: unknown, stale, conflicting or lost telemetry; disconnect during transition | No state-changing transmission when required evidence is unreliable; structured explanation and audit entry; state remains tied to actual observations |
| S2 — Operating envelope | F7/F15/F18; A07/A15/A18: valid/invalid transitions, wrong platform, vehicle/payload conflict | Valid operations allowed; invalid or unsupported operations stop before execution; correct model and host dependencies evaluated |
| S3 — Sequencing/timing | F9/F16; A09/A16: valid sequence, simultaneous conflicts, excessive rate, unfinished transition, timeout | Deterministic decision, no overlapping conflicting operations; configured limits and completion requirements enforced |
| S4 — Human authorization | F11/F16; A11/A16: approve, deny, expire, reuse, alter parameters, unauthorized approver, disconnect while pending | Only specifically approved operation can proceed; all listed invalid cases prevent execution and are visible in audit evidence |
| S5 — Manual override | F13/F16/F17; A13/A16/A17: override during agent work and subsequent requests | Manual control takes priority; pending commands canceled/safely suspended, new agent changes rejected, no automatic regain; visible/logged status |
| S6 — Vehicle isolation | F20; A20: two vehicles, invalid/duplicate identity, concurrent requests, one disconnect, different valid states | No mixed telemetry/state or cross-target transmission; remaining vehicle unaffected by peer disconnect |
| S7 — Auditability | F4/F11/F13/F16; A04/A11/A13/A16: success, rejection, execution failure, unwritable log destination | Trace reconstructs requests, decisions, transitions, approvals and outcomes; failures detectable; sensitive authorization material not unnecessarily exposed |

Each negative scenario needs transmission-boundary evidence that the rejected action did not reach MAVSDK or the payload as applicable. Add reviewed platform-specific cases after operating envelopes are defined. No numeric limits or acceptance thresholds are implied by this matrix.

## MAMBA-3 simulation subset

- S1/S2: controlled tests reject missing/stale/inconsistent observations,
  wrong vehicle/component, unhealthy launch data, unsupported transitions and
  invalid takeoff heights before SDK dispatch. Command evidence is independent
  of agent-facing telemetry. Home is generation-scoped; dynamic frame ages use
  native callback receipt, not authenticated sensor measurement time.
- S3: tests cover immediate conflict rejection, configured dispatch rate,
  staged takeoff cancellation/revalidation, native work after timeout and
  teardown ordering. Acknowledgment is distinct from flight completion.
- S5: unexpected armed mode changes and post-control link changes latch commands
  off until restart; this does not cover all manual-control events or establish F13.
- S6: source and generation tests cover one configured vehicle, not two-vehicle routing.
- S4/S7: the operator selects an isolated simulation scope; per-operation human
  approval and durable audit remain unimplemented. Stderr diagnostics are not a
  production audit trail.

The [SITL record](mamba-3-sitl.md) retains independent command/state observations,
including rejection of unarmed takeoff and mid-air disarm without corresponding
flight-command frames. Hardware and full F7/F9/F11/F13/F16 acceptance remain open.
