"""One-off: put the native (unshifted) data track back into Malkari_Reimage_Test.
The v0.3.0 offset re-split shifted the data track too, which broke its sector sync."""
import csv, os, shutil, sys
sys.path.insert(0, r"C:\Users\chris\cdarchive")
import cdarchive as c

d = os.path.join(c.ROOT, "Malkari_Reimage_Test", "Disc_01")
n = "Malkari_Reimage_Test_Disc_01"
fix = os.path.join(d, "_native_fix")
bad = os.path.join(d, "_broken_offset_split")
os.makedirs(bad, exist_ok=False)          # never overwrite: fail if it already exists
t1, cue = f"{n} (Track 01).bin", f"{n}.cue"
assert c.data_track_ok(os.path.join(fix, t1)), "native data track has no sync header"
for f in (t1, cue):
    shutil.move(os.path.join(d, f), os.path.join(bad, f))
    shutil.copy2(os.path.join(fix, f), os.path.join(d, f))
assert c.data_track_ok(os.path.join(d, t1))
files = [os.path.join(d, cue)] + sorted(os.path.join(d, f) for f in os.listdir(d) if f.endswith(".bin"))
hs = c.write_hash_manifest(d, n, files, "Malkari")
shutil.rmtree(fix)
rows = list(csv.DictReader(open(c.INV, encoding="utf-8")))
for r in rows:
    if r["software_package"] == "Malkari_Reimage_Test" and r["disc_number"] == "1":
        r["sha256"] = "; ".join(f"{k}={v['sha256'].upper()}" for k, v in hs.items() if k.endswith(".bin"))
        r["notes"] += "; v0.3.1 repair: data track restored from native split (MODE1, sync OK), shifted copy kept in _broken_offset_split"
with open(c.INV, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, rows[0].keys()); w.writeheader(); w.writerows(rows)
print("REPAIRED", hs[t1]["sha256"].upper())
