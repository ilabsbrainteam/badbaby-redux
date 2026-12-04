"""Mark the (now matching) ERM prebads on every shared empty-room file."""
import json, sys, yaml
from pathlib import Path
from mne_bids import BIDSPath, mark_channels
root = Path("/storage/badbaby-redux")
prebads = yaml.safe_load((root / "prep-dataset/prebads.yaml").read_text())
bads = dict()
for f in sorted((root / "bids-data").glob("sub-[0-9]*/ses-*/meg/*_meg.json")):
    erm = json.loads(f.read_text()).get("AssociatedEmptyRoom")
    if erm:
        ses = erm.split("ses-")[1].split("/")[0]
        bads.setdefault(ses, {})["_".join(f.parts[-4:-2])] = (prebads[f.parts[-4]][f.parts[-3]]["ERM"] or [])
for ses, lists in sorted(bads.items()):
    if len(lists) < 2:  # not shared between sessions
        continue
    lists = list(lists.values())
    assert all(sorted(b) == sorted(lists[0]) for b in lists), ses  # must match
    bp = BIDSPath(root=root / "bids-data", subject="emptyroom", session=ses,
                  task="noise", datatype="meg", suffix="meg", extension=".fif")
    print(ses, len(lists), lists[0])
    if "--write" in sys.argv and lists[0]:
        mark_channels(bp, ch_names=lists[0], status="bad", descriptions="prebad")
        bp.fpath.touch()  # so MNE-BIDS-Pipeline sees a changed input
