import json
import copy
from pathlib import Path

def load_state(path="data/senaryo-1-tedarik-verisi.json"):
    with open(Path(path), encoding="utf-8") as f:
        return json.load(f)

def clone(state):
    return copy.deepcopy(state)