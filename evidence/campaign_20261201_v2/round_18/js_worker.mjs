
const payload = {"stack": [{"kind": "nibble_swap", "params": {}}, {"kind": "rotl", "params": {"k": 3}}, {"kind": "affine", "params": {"a": 137, "c": 51}}, {"kind": "permute", "params": {"perm": [3, 0, 5, 2, 7, 4, 1, 6]}}], "items": [[3, 78, 175, 76, 110, 107, 1, 14], [156, 151, 54, 173, 127, 95, 239, 163], [203, 115, 148, 116, 234, 99, 176, 131], [236, 149, 49, 95, 228, 70, 98, 125]]};
function applyRule(row, rule) {
  const p = rule.params || {};
  if (rule.kind === 'affine') return row.map(b => ((p.a * b) + p.c) & 0xff);
  if (rule.kind === 'rotl') { const k = p.k % 8;
    return row.map(b => (((b << k) | (b >> (8 - k))) & 0xff)); }
  if (rule.kind === 'nibble_swap') return row.map(b => (((b & 0x0f) << 4) | (b >> 4)) & 0xff);
  if (rule.kind === 'xor_const') return row.map(b => (b ^ p.c) & 0xff);
  if (rule.kind === 'sub_table') return row.map(b => p.table[b] & 0xff);
  if (rule.kind === 'permute') return p.perm.map(i => row[i]);
  if (rule.kind === 'xor_prev_row') return row.slice();
  throw new Error('unsupported kind ' + rule.kind);
}
function applyStack(rows, stack) {
  let current = rows.map(r => r.slice());
  for (const rule of stack) current = current.map(r => applyRule(r, rule));
  return current;
}
const tags = applyStack(payload.items, payload.stack)
  .map(r => r.map(b => b.toString(16).padStart(2, '0')).join(''));
console.log('__RESULT__' + JSON.stringify({tags: tags, count: tags.length}));
