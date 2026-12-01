"""Verified research campaign for QACP.

Everything in this package exists to make a claim falsifiable:

* ``gateway``     - Ollama Cloud access for the two model pools (secrets stay in
                    the environment and are never serialised).
* ``workers``     - Hermes worker pools (5 + 5 initially, 50 + 50 ceiling, 100
                    lab-wide) with queueing, backpressure and termination
                    records for fabrication or plagiarism.
* ``sandbox``     - one isolated workspace per task, no host credentials, wall
                    clock and output caps, import policy scan.
* ``interpreter`` - the shared interpreter: agent state as bytes, versioned
                    typed instruction records, deterministic step boundaries,
                    fusion and cybernetic feedback.
* ``bench``       - the invented benchmark (SIGMA-8) with pinned seeds, scorer
                    and reference outputs.
* ``ledger``      - artifacts, SHA-256 hashes, manifest, per-round records.
* ``verifier``    - a *separate process* that replays a round and owns the
                    verdict. A worker message can never mark a round complete.
* ``rounds``/``rounds_ext``/``runner`` - the 20 ordered rounds and the CLI.

The campaign starts its verified count at zero and only increments it when a
verifier process reports a replay match.
"""
from __future__ import annotations

SCHEMA_VERSION = "1.0.0"

__all__ = ["SCHEMA_VERSION"]
