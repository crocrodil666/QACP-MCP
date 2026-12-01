import json
from app.campaign.interpreter import apply_stack
def main():
    payload = json.loads('{"stack": [{"kind": "nibble_swap", "params": {}}, {"kind": "rotl", "params": {"k": 3}}, {"kind": "affine", "params": {"a": 137, "c": 51}}, {"kind": "permute", "params": {"perm": [3, 0, 5, 2, 7, 4, 1, 6]}}], "items": [[3, 78, 175, 76, 110, 107, 1, 14], [156, 151, 54, 173, 127, 95, 239, 163], [203, 115, 148, 116, 234, 99, 176, 131], [236, 149, 49, 95, 228, 70, 98, 125]]}')
    tags = [apply_stack([bytes(i)], payload['stack'])[0].hex() for i in payload['items']]
    return {'tags': tags, 'count': len(tags)}
