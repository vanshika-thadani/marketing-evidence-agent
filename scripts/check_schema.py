"""Show how a data directory maps onto the canonical fields:  python scripts/check_schema.py [FIXTURES_DIR]"""
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.data.schema import ALIASES, DATASET_FILES, _first  # noqa: E402
from app.data.store import DataStore, _read_json_rows  # noqa: E402

root = Path(sys.argv[1] if len(sys.argv) > 1 else os.getenv("FIXTURES_DIR", "./fixtures"))
st = DataStore(root)
print("clients:", st.list_clients())
for c in st.list_clients()[:1]:
    print("meta:", json.dumps(st.scoped(c).meta())[:300])
    for ds, f in DATASET_FILES.items():
        if ds == "meta" or not (root / c / f).exists():
            continue
        raw = _read_json_rows(root / c / f)
        row = raw[0] if raw else {}
        found = {k: _first(row, v)[2] for k, v in ALIASES[ds].items()}
        print(f"\n{ds}: {len(raw)} rows; raw fields {list(row)}")
        print("  mapped:", {k: v for k, v in found.items() if v})
        print("  missing canonical:", [k for k, v in found.items() if not v])
