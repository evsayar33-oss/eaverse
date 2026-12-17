# Atomic equity retirement boundary

The validated partition is a separate working SQLite file, prepared only after
a byte-identical checkpoint and complete independent archive key proof. The
original and indirect/shared dependencies remain immutable. A scope marker
prevents explicit or default equity research in the partition; old mixed
archives remain readable and their retired keys are skipped only in the
partition, after complete archive identity checks. No production workflow
invokes this migration yet. Production still requires a final source snapshot
under the existing autonomous-research-state writer lock, durable Superlab
handoff receipt, scope-aware remaining workflows and independent consumer
parity. Never remove the only copy of a checkpoint or archive. Do not modify
frozen executor source hashes. FX/metals admission is separate from retirement.
