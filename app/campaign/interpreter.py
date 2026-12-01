"""The shared interpreter: agent state in, agent state out.

Agent state is a matrix of bytes (one row of ``CELLS`` bytes per agent). Rules
are typed instruction records with an explicit version, validated before they
can be committed, and applied only at a deterministic step boundary. The same
interpreter accepts both state edits and rule edits, which is what round 11
asks for.

Bijectivity matters: rules are only accepted when they are invertible on
``0..255`` so that a reversible round can always undo them. An even multiplier
in ``affine`` is rejected for exactly that reason (``gcd(a, 256) != 1``).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

CELLS = 8
KINDS = ("affine", "rotl", "nibble_swap", "permute", "xor_const", "xor_prev_row", "sub_table")


class RuleRejected(ValueError):
    """A rule failed validation; it is never committed."""


def _is_perm(values: Iterable[int], size: int) -> bool:
    items = list(values)
    return len(items) == size and sorted(items) == list(range(size))


def validate_rule(record: dict[str, Any]) -> tuple[bool, str]:
    kind = str(record.get("kind", ""))
    if kind not in KINDS:
        return False, f"unknown rule kind '{kind}'; expected one of {list(KINDS)}"
    params = record.get("params") or {}
    if not isinstance(params, dict):
        return False, "params must be an object"
    if kind == "affine":
        a, c = params.get("a"), params.get("c")
        if not isinstance(a, int) or not isinstance(c, int):
            return False, "affine needs integer a and c"
        if a % 2 == 0:
            return False, f"affine multiplier a={a} is even, so the map is not invertible mod 256"
        if not (1 <= a <= 255 and 0 <= c <= 255):
            return False, "affine requires 1<=a<=255 (odd) and 0<=c<=255"
        return True, "invertible affine byte map"
    if kind == "rotl":
        k = params.get("k")
        if not isinstance(k, int) or not 1 <= k <= 7:
            return False, "rotl requires integer k in 1..7"
        return True, "bit rotation"
    if kind == "nibble_swap":
        return True, "nibble swap"
    if kind == "permute":
        perm = params.get("perm")
        if not _is_perm(perm or [], CELLS):
            return False, f"permute requires a permutation of 0..{CELLS - 1}"
        return True, "byte permutation"
    if kind == "xor_const":
        c = params.get("c")
        if not isinstance(c, int) or not 0 <= c <= 255:
            return False, "xor_const requires integer c in 0..255"
        return True, "invertible xor"
    if kind == "xor_prev_row":
        off = params.get("offset")
        if not isinstance(off, int) or not 1 <= off <= 64:
            return False, "xor_prev_row requires integer offset in 1..64"
        return True, "row coupling, invertible in reverse row order"
    if kind == "sub_table":
        table = params.get("table")
        if not _is_perm(table or [], 256):
            return False, "sub_table requires a permutation of 0..255"
        return True, "bijective substitution table"
    return False, "unreachable"


def inverse_rule(record: dict[str, Any]) -> dict[str, Any]:
    """Return the record that undoes ``record`` (used by the reversible round)."""
    kind = record.get("kind")
    params = dict(record.get("params") or {})
    if kind == "affine":
        a, c = int(params["a"]), int(params["c"])
        inv = pow(a, -1, 256)
        return {"kind": "affine", "params": {"a": inv, "c": (-inv * c) % 256}}
    if kind == "rotl":
        return {"kind": "rotl", "params": {"k": (8 - int(params["k"])) % 8 or 8}}
    if kind == "nibble_swap":
        return {"kind": "nibble_swap", "params": {}}
    if kind == "permute":
        perm = list(params["perm"])
        inv = [0] * CELLS
        for i, p in enumerate(perm):
            inv[p] = i
        return {"kind": "permute", "params": {"perm": inv}}
    if kind == "xor_const":
        return {"kind": "xor_const", "params": {"c": int(params["c"])}}
    if kind == "sub_table":
        table = list(params["table"])
        inv = [0] * 256
        for i, v in enumerate(table):
            inv[v] = i
        return {"kind": "sub_table", "params": {"table": inv}}
    if kind == "xor_prev_row":
        return {"kind": "xor_prev_row", "params": {"offset": int(params["offset"])}}
    raise RuleRejected(f"no inverse for kind '{kind}'")


def apply_rule(row: bytes, record: dict[str, Any], previous: bytes | None = None) -> bytes:
    kind = record.get("kind")
    params = record.get("params") or {}
    if kind == "affine":
        a, c = int(params["a"]), int(params["c"])
        return bytes(((a * b) + c) & 0xFF for b in row)
    if kind == "rotl":
        k = int(params["k"]) % 8
        return bytes((((b << k) | (b >> (8 - k))) & 0xFF) for b in row)
    if kind == "nibble_swap":
        return bytes((((b & 0x0F) << 4) | (b >> 4)) & 0xFF for b in row)
    if kind == "permute":
        perm = list(params["perm"])
        return bytes(row[p] for p in perm)
    if kind == "xor_const":
        c = int(params["c"])
        return bytes(b ^ c for b in row)
    if kind == "sub_table":
        table = list(params["table"])
        return bytes(table[b] for b in row)
    if kind == "xor_prev_row":
        if previous is None:
            return bytes(row)
        return bytes(a ^ b for a, b in zip(row, previous))
    raise RuleRejected(f"cannot apply kind '{kind}'")


def digest_rows(rows: Iterable[bytes]) -> str:
    h = hashlib.sha256()
    for row in rows:
        h.update(bytes(row))
    return h.hexdigest()


@dataclass
class Rule:
    rule_id: str
    kind: str
    params: dict[str, Any]
    version: int
    author: str
    validation: str
    ordinal: int = 0

    def as_record(self) -> dict[str, Any]:
        return {"kind": self.kind, "params": dict(self.params)}

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["key"] = self.key()
        return data

    def key(self) -> str:
        raw = json.dumps(self.as_record(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class State:
    agent_id: str
    rows: list[bytes]

    def clone(self) -> "State":
        return State(self.agent_id, list(self.rows))

    def digest(self) -> str:
        return digest_rows(self.rows)

    def tags(self) -> list[str]:
        return [row.hex() for row in self.rows]

    def flat(self) -> list[int]:
        return [b for row in self.rows for b in row]

    @staticmethod
    def from_flat(agent_id: str, flat: Iterable[int], cells: int = CELLS) -> "State":
        values = [int(v) & 0xFF for v in flat]
        if len(values) % cells:
            raise ValueError(f"state length {len(values)} is not a multiple of {cells}")
        return State(agent_id, [bytes(values[i:i + cells]) for i in range(0, len(values), cells)])


class RuleBook:
    """Versioned rule register. Every accept and reject is audited."""

    def __init__(self) -> None:
        self._rules: list[Rule] = []
        self._audit: list[dict[str, Any]] = []
        self.version = 0

    def commit(self, record: dict[str, Any], author: str = "model", note: str = "") -> Rule:
        ok, reason = validate_rule(record)
        if not ok:
            self._audit.append({"action": "reject", "record": record, "author": author,
                                "reason": reason, "version": self.version})
            raise RuleRejected(f"{reason} (author={author})")
        self.version += 1
        rule = Rule(rule_id=f"rule_{self.version:04d}", kind=str(record["kind"]),
                    params=dict(record.get("params") or {}), version=self.version,
                    author=author, validation=reason, ordinal=len(self._rules))
        self._rules.append(rule)
        self._audit.append({"action": "commit", "rule_id": rule.rule_id, "kind": rule.kind,
                            "author": author, "reason": reason, "version": self.version,
                            "note": note})
        return rule

    def try_commit(self, record: dict[str, Any], author: str = "model",
                   note: str = "") -> Rule | None:
        try:
            return self.commit(record, author=author, note=note)
        except RuleRejected:
            return None

    def active(self) -> list[Rule]:
        return list(self._rules)

    def audit(self) -> list[dict[str, Any]]:
        return list(self._audit)

    def rejections(self) -> int:
        return sum(1 for entry in self._audit if entry["action"] == "reject")

    def snapshot(self) -> dict[str, Any]:
        return {"version": self.version, "rules": [r.to_json() for r in self._rules],
                "audit": self.audit(), "rejections": self.rejections()}


class Interpreter:
    """One typed instruction stream for state *and* rule edits.

    Ops are queued and only take effect at ``step()``, i.e. at a deterministic
    step boundary, so a replay that starts from the same state and the same op
    list always produces the same digest.
    """

    OPS = ("rule.commit", "state.apply", "state.apply_stack", "state.set_byte",
           "state.permute_rows", "state.reverse", "noop")

    def __init__(self, state: State, book: RuleBook | None = None) -> None:
        self.state = state
        self.book = book or RuleBook()
        self._pending: list[dict[str, Any]] = []
        self.applied_ops = 0
        self.boundaries = 0
        self.rejected_ops: list[dict[str, Any]] = []

    def queue(self, ops: Iterable[dict[str, Any]]) -> int:
        batch = [dict(op) for op in ops]
        self._pending.extend(batch)
        return len(batch)

    def queue_patch(self, ops: Iterable[dict[str, Any]], *, author: str = "worker") -> dict[str, Any]:
        """Self-coding patch: validated on arrival, applied at the next boundary."""
        batch = [dict(op) for op in ops]
        problems = [op for op in batch if str(op.get("op")) not in self.OPS]
        if problems:
            self.rejected_ops.extend({**op, "reason": "unknown op"} for op in problems)
            return {"accepted": 0, "rejected": len(problems), "author": author}
        self._pending.extend({**op, "author": author} for op in batch)
        return {"accepted": len(batch), "rejected": 0, "author": author}

    def step(self) -> dict[str, Any]:
        batch, self._pending = self._pending, []
        applied = 0
        for op in batch:
            try:
                self._dispatch(op)
                applied += 1
            except Exception as exc:
                self.rejected_ops.append({**op, "reason": f"{type(exc).__name__}: {exc}"})
        self.applied_ops += applied
        self.boundaries += 1
        return {"applied": applied, "rejected": len(batch) - applied,
                "boundary": self.boundaries, "rule_version": self.book.version,
                "digest": self.state.digest(), "pending_after": len(self._pending)}

    def _by_id(self, rule_id: str) -> dict[str, Any]:
        for rule in self.book.active():
            if rule.rule_id == rule_id:
                return rule.as_record()
        raise KeyError(f"unknown rule id '{rule_id}'")

    def _dispatch(self, op: dict[str, Any]) -> None:
        name = str(op.get("op"))
        if name == "noop":
            return
        if name == "rule.commit":
            self.book.commit(dict(op.get("rule") or {}),
                             author=str(op.get("author", "model")),
                             note=str(op.get("note", "")))
            return
        if name == "state.apply":
            self.state.rows = apply_stack(self.state.rows, [self._by_id(str(op["rule_id"]))])
            return
        if name == "state.apply_stack":
            records = [self._by_id(str(rid)) for rid in (op.get("rule_ids") or [])]
            self.state.rows = apply_stack(self.state.rows, records)
            return
        if name == "state.set_byte":
            index, cell = int(op["row"]), int(op["cell"])
            value = int(op["value"]) & 0xFF
            rows = list(self.state.rows)
            row = bytearray(rows[index])
            row[cell] = value
            rows[index] = bytes(row)
            self.state.rows = rows
            return
        if name == "state.permute_rows":
            order = [int(i) for i in (op.get("order") or [])]
            if sorted(order) != list(range(len(self.state.rows))):
                raise ValueError("order must be a permutation of the row indices")
            self.state.rows = [self.state.rows[i] for i in order]
            return
        if name == "state.reverse":
            self.state.rows = list(reversed(self.state.rows))
            return
        raise ValueError(f"unknown op '{name}'")


def apply_stack(rows: list[bytes], records: list[dict[str, Any]]) -> list[bytes]:
    """Apply a rule stack row by row; ``xor_prev_row`` couples to the previous output row."""
    current = [bytes(r) for r in rows]
    for record in records:
        if record.get("kind") == "xor_prev_row":
            out: list[bytes] = []
            for index, row in enumerate(current):
                out.append(apply_rule(row, record, current[index - 1] if index else None))
            current = out
        else:
            current = [apply_rule(row, record) for row in current]
    return current


def invert_stack(rows: list[bytes], records: list[dict[str, Any]]) -> list[bytes]:
    """Undo ``apply_stack`` exactly, including row coupling.

    ``xor_prev_row`` couples row *i* to the *output* of row *i-1*, so the inverse
    must be rebuilt sequentially from the rows it has already recovered.
    """
    current = [bytes(r) for r in rows]
    for record in reversed(records):
        if record.get("kind") == "xor_prev_row":
            recovered: list[bytes] = []
            for index, row in enumerate(current):
                recovered.append(row if index == 0
                                 else bytes(a ^ b for a, b in zip(row, recovered[index - 1])))
            current = recovered
        else:
            inverse = inverse_rule(record)
            current = [apply_rule(row, inverse) for row in current]
    return current


def fuse_states(states: list[State], mode: str = "majority") -> State:
    """Combine agent states. Deterministic even for the majority tie case."""
    if not states:
        raise ValueError("fuse_states needs at least one state")
    rows = min(len(s.rows) for s in states)
    fused: list[bytes] = []
    for index in range(rows):
        columns = [list(s.rows[index]) for s in states]
        out = bytearray(CELLS)
        for cell in range(CELLS):
            values = [col[cell] for col in columns]
            if mode == "xor":
                acc = 0
                for v in values:
                    acc ^= v
                out[cell] = acc
            elif mode == "mean_floor":
                out[cell] = sum(values) // len(values)
            else:  # majority, ties resolved toward the smaller byte
                counts: dict[int, int] = {}
                for v in values:
                    counts[v] = counts.get(v, 0) + 1
                best = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
                out[cell] = best
        fused.append(bytes(out))
    agent_id = "fused[" + "+".join(s.agent_id for s in states) + f"]:{mode}"
    return State(agent_id, fused)


def fuse_rules(books: list[RuleBook], mode: str = "vote") -> list[dict[str, Any]]:
    """Combine rule proposals from several pools.

    ``vote`` keeps only records proposed by at least two books; ``union`` keeps
    every distinct record in first-seen order. Both are order-stable so replay
    produces the same stack.
    """
    tally: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for book in books:
        seen: set[str] = set()
        for rule in book.active():
            key = rule.key()
            if key in seen:
                continue
            seen.add(key)
            if key not in tally:
                tally[key] = {"record": rule.as_record(), "votes": 0, "authors": []}
                order.append(key)
            tally[key]["votes"] += 1
            tally[key]["authors"].append(rule.author)
    threshold = 2 if mode == "vote" else 1
    return [tally[k]["record"] for k in order if tally[k]["votes"] >= threshold]


def reversible_check(rows: list[bytes], records: list[dict[str, Any]]) -> dict[str, Any]:
    """Round 10: forward then inverse must restore the original digest."""
    before = digest_rows(rows)
    forward = apply_stack(rows, records)
    back = invert_stack(forward, records)
    after = digest_rows(back)
    return {"digest_before": before, "digest_forward": digest_rows(forward),
            "digest_restored": after, "round_trip_ok": before == after,
            "rules": [r.get("kind") for r in records]}


