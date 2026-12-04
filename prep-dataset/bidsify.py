"""Create BIDS folder structure for "badbaby" data."""

import argparse
from collections import Counter
from pathlib import Path
from warnings import filterwarnings

import mne
import numpy as np
import pandas as pd
import yaml
from mne_bids import (
    BIDSPath,
    get_anat_landmarks,
    get_head_mri_trans,
    mark_channels,
    write_anat,
    write_meg_calibration,
    write_meg_crosstalk,
    write_raw_bids,
)
from score import (
    EVENT_OFFSETS,
    custom_extract_expyfun_events,
    find_matching_tabs,
    parse_mmn_events,
)

from utils import hardlink, tasks

verify_events_against_tab_files = True
dry_run = False

mne.set_log_level("WARNING")
# suppress message about bad filename `*raw2.fif`
filterwarnings(
    action="ignore",
    message=r"This filename \(.*\) does not conform to MNE naming conventions",
    category=RuntimeWarning,
    module="mne",
)
# suppress Pandas warning about concat of empty or all-NA DataFrames. The new behavior
# (keeping NAs) is what we want
filterwarnings(
    action="ignore",
    message="The behavior of DataFrame concatenation with empty or all-NA entries is",
    category=FutureWarning,
)
# escalate SciPy warning so we can catch and handle it
filterwarnings(
    action="error",
    message="invalid value encountered in scalar divide",
    category=RuntimeWarning,
    module="scipy",
)
# escalate MNE-BIDS warning (we don't want to miss these)
filterwarnings(
    action="error",
    message="No events found or provided",
    category=RuntimeWarning,
    module="mne_bids",
)

# path stuff
root = Path("/storage/badbaby-redux").resolve()
orig_data = root / "data"
bids_root = root / "bids-data"
cal_dir = root / "calibration"
mri_dir = root / "anat"
prep_dir = root / "prep-dataset"
outdir = prep_dir / "qc"
outdir.mkdir(exist_ok=True)

# allow passing a subject or multiple subjects via command line
all_subjects = [
    data_folder.parts[-2].lstrip("bad_").rstrip("abc")
    for data_folder in sorted(orig_data.rglob("bad_*/raw_fif/"))
]
parser = argparse.ArgumentParser(
    description="Create BIDS folder structure for badbaby data",
)
parser.add_argument("SUBJECTS", type=str, nargs="*", help="Subject IDs to process")
# TEMPORARY: relink anat/ and rewrite the T1w/trans only (leave raw data and logs alone)
parser.add_argument("--anat-only", action="store_true")
args = parser.parse_args()
anat_only = args.anat_only
verify_events_against_tab_files &= not anat_only
subjects_to_process = tuple(args.SUBJECTS)
if len(subjects_to_process) == 1 and subjects_to_process[0].endswith(":"):
    subjects_to_process = tuple(all_subjects[all_subjects.index(subjects_to_process[0][:-1]):])
for si, subj in enumerate(subjects_to_process):
    try:
        int(subj)
    except ValueError:
        raise ValueError(f"Subject IDs must be integers, but got {subjects_to_process[si]=}")
overwrite = bool(subjects_to_process)  # allow overwriting if specific subjects given
del all_subjects

with open(root / "metadata" / "daysback.yaml", "r") as fid:
    DAYSBACK = yaml.safe_load(fid)

bids_path = BIDSPath(root=bids_root, datatype="meg", suffix="meg", extension=".fif")

# init logging (erase old log files)
erm_log = outdir / "log-of-ERM-issues-BIDS.txt"
score_log = outdir / "log-of-scoring-issues.txt"
logs = (erm_log, score_log) if verify_events_against_tab_files else (erm_log,)
for log in () if anat_only else logs:
    with open(log, "w") as fid:
        pass

# bad/corrupt files
with open(prep_dir / "bad-files.yaml", "r") as fid:
    bad_files = yaml.load(fid, Loader=yaml.SafeLoader)

# event mappings
generic_events = dict(BAD_ACQ_SKIP=999)
event_mappings = dict(
    am=dict(amtone=102),
    ids=dict(trial_0=200, trial_1=201, trial_2=202, trial_3=203, trial_4=204),
    mmn={"standard": 302, "deviant/ba": 303, "deviant/wa": 304},
)

read_raw_kw = dict(allow_maxshield="yes", preload=False)

df = None

# load the list of bad channels ("prebads") that were noted during acquisition
with open(prep_dir / "prebads.yaml") as fid:
    prebads = yaml.safe_load(fid)

# load the list of bad dev_head_t files with refit options
with open(prep_dir / "refit-options.yml", "r") as fid:
    refit_options = yaml.load(fid, Loader=yaml.SafeLoader)

# we write MRI data once per subj, but we need a raw file loaded in order to properly
# write the `trans` information. Use a signal variable to avoid writing more than once.
last_anat_written = None

if verify_events_against_tab_files:
    tab_dir = root / "expyfun-logs"
    assert tab_dir.is_dir(), f"Could not find {tab_dir}"

# classify raw files by "task" from the filenames
unprocessed = sorted(subjects_to_process)
for data_folder in sorted(orig_data.rglob("bad_*/raw_fif/")):
    # extract the subject ID
    full_subj = data_folder.parts[-2]
    subj = full_subj.lstrip("bad_")
    if subj.endswith("a"):
        session = "a"
    elif subj.endswith("b"):
        session = "b"
    else:
        session = "c"
        continue  # skip session c for now
    # BIDS requires subj to be a string, but cast to int as a failsafe first
    subj = str(int(subj[:3]))
    if subjects_to_process and subj not in subjects_to_process:
        continue
    if subjects_to_process:
        if subj in unprocessed:
            unprocessed.remove(subj)
    bids_path.update(subject=subj, session=session)

    # look for ERM files
    erm_files = list(data_folder.glob("*_erm_raw.fif"))

    # classify the raw files by task, and write them to the BIDS folder
    for raw_file in sorted(data_folder.iterdir()):
        if raw_file.name in bad_files:
            continue
        if "_erm_" in raw_file.name:
            continue
        # in case someone was manually trying things out:
        if "_tsss" in raw_file.name or "_pos" in raw_file.name:
            continue
        # loop over experimental tasks
        for task_code, task_name in tasks.items():
            if task_code not in raw_file.name:
                continue
            if task_code not in ("am", "mmn"):  # not doing "ids" for now
                continue
            # load the data
            print(f"Processing {subj}{session} {task_name} from {data_folder} ...")
            raw = mne.io.read_raw_fif(raw_file, **read_raw_kw)
            # get the prebads
            subj_key = f"sub-{subj}"
            sess_key = f"ses-{session}"
            these_bads = prebads[subj_key][sess_key][task_name]
            erm_bads = prebads[subj_key][sess_key]["ERM"]
            # check for experiment-specific ERM file
            task_specific_erm = list(filter(lambda f: task_code in f.name, erm_files))
            assert len(task_specific_erm) in (0, 1)
            if task_specific_erm:
                erm_file = task_specific_erm[0]
            # only one ERM for all tasks (i.e. the typical case; all on one day)
            elif erm_files:
                erm_file = erm_files[0].with_name(f"{full_subj}_erm_raw.fif")
                assert erm_file in erm_files, erm_files
            # no ERM file found
            else:
                with open(erm_log, "a") as fid:
                    fid.write(f"No ERM file found for {full_subj} {task_code}\n")
                erm_file = None
                erm = None
            # check for ERM / data file meas_date match
            raw_meas_date = raw.info["meas_date"]
            if erm_file:
                # make sure we're not hit by a bad file
                if erm_file.name in bad_files:
                    with open(erm_log, "a") as fid:
                        fid.write(
                            f"ERM file found for {full_subj} {task_code}, "
                            f"but the file ({erm_file.name}) is corrupted\n"
                        )
                    break
                # load the (possibly experiment-specific) ERM
                erm = mne.io.read_raw_fif(erm_file, **read_raw_kw)
                erm_meas_date = erm.info["meas_date"]
                if erm_meas_date.date() != raw_meas_date.date():
                    with open(erm_log, "a") as fid:
                        msg = (
                            f"meas_date mismatch: {erm_file.name} "
                            f"({erm_meas_date.date()}) vs. {raw_file.name} "
                            f"({raw_meas_date.date()})\n"
                        )
                        fid.write(msg)
                # no data files have EEG, so expunge EEG channels from ERMs to avoid
                # error in `maxwell_filter_prepare_emptyroom` when copying montage
                if "eeg" in erm:
                    n_eeg = len(erm.get_channel_types(picks="eeg"))
                    with open(erm_log, "a") as fid:
                        msg = (
                            f"montage mismatch: dropping {n_eeg} EEG channels from "
                            f"{erm_file.name}\n"
                        )
                        fid.write(msg)
                    picks = list(set(erm.get_channel_types(unique=True)) - set(["eeg"]))
                    erm.pick(picks)
            # parse the events from the STIM channels
            score_func = (
                parse_mmn_events
                if task_code == "mmn"
                else custom_extract_expyfun_events
            )
            events, orig_events = score_func(raw_file, offset=EVENT_OFFSETS[task_code])
            if verify_events_against_tab_files:
                this_df = find_matching_tabs(
                    events, subj, session, task_code, raw_meas_date, logfile=score_log
                )
                if df is None:
                    df = this_df
                else:
                    df = pd.concat((df, this_df), axis="index", ignore_index=True)
            # fix dev_head_t if needed
            refit_option = refit_options.get(raw_file.name, {}).copy()
            if refit_option.pop("refit", False):
                kwargs = dict(locs=False, amplitudes=False, dist_limit=0.01, colinearity_limit=0.01, verbose=True)
                kwargs.update(refit_option)
                mne.chpi.refit_hpi(raw.info, **kwargs)
            # write the raw data in the BIDS folder tree
            bids_path.update(task=task_name)
            event_id = event_mappings[task_code] | generic_events
            event_id_rev = {v: k for k, v in event_id.items()}
            if not dry_run and not anat_only:
                write_raw_bids(
                    raw=raw,
                    events=events,
                    event_id=event_id,
                    bids_path=bids_path,
                    empty_room=erm,
                    anonymize=dict(daysback=DAYSBACK),
                    overwrite=True,
                )
            # write the (surrogate) MRI in the BIDS derivatives tree. Since we have
            # separate MRIs for different sessions (they're months apart, and these are
            # infants), we need to rename the subject folder (and some of the files) to
            # use a compound "subject" name like `sub-XXX_ses-Y`. If this task was done
            # on a different day (e.g., anat/bad_301b_mmn), use that day's anatomy (the
            # session's other task must then be in bad-files.yaml)
            anat_subj = f"{full_subj}_{task_code}"
            if not (mri_dir / anat_subj).is_dir():
                anat_subj = full_subj
            anat_to_write = (subj, session, anat_subj)
            compound_subj_name = f"sub-{subj}_ses-{session}"
            if last_anat_written != anat_to_write:
                # one anatomy per session
                assert (last_anat_written or ())[:2] != (subj, session), anat_to_write
                # update our signal variable
                last_anat_written = anat_to_write

                anat_path = (
                    bids_root
                    / "derivatives"
                    / "freesurfer"
                    / "subjects"
                    / compound_subj_name
                )
                for dirpath, dirnames, filenames in (mri_dir / anat_subj).walk():
                    for dirname in dirnames:
                        # adjust "subject" name when it's the foldername
                        dirname_out = dirname.replace(anat_subj, compound_subj_name)
                        (anat_path / dirname_out).mkdir(parents=True, exist_ok=True)
                    for fname in filenames:
                        # adjust "subject" name when it's incorporated into filenames
                        # (e.g. for the trans- and BEM files)
                        fname_out = fname.replace(anat_subj, compound_subj_name)
                        target = (
                            anat_path
                            / dirpath.relative_to(mri_dir / anat_subj)
                            / fname_out
                        )
                        hardlink(source=dirpath / fname, target=target, dry_run=dry_run)
                # now use MNE-BIDS to (re)write the T1, so we can get the side
                # effect of converting the trans file to a JSON sidecar
                t1_fname = mri_dir / anat_subj / "mri" / "T1.mgz"
                trans = mne.read_trans(anat_path / f"{compound_subj_name}_trans.fif")
                landmarks = get_anat_landmarks(
                    image=t1_fname,
                    info=raw.info,
                    trans=trans,
                    fs_subject=compound_subj_name,
                    fs_subjects_dir=anat_path.parent,
                )
                mri_path = BIDSPath(root=bids_root, subject=subj, session=session)
                if not dry_run:
                    nii_file = write_anat(
                        image=t1_fname,
                        bids_path=mri_path,
                        landmarks=landmarks,
                        overwrite=overwrite,
                    )
                    # make sure our written trans is identical to numerical precision
                    trans_bids = get_head_mri_trans(
                        bids_path,
                        t1_bids_path=nii_file,
                        fs_subject=compound_subj_name,
                        fs_subjects_dir=anat_path.parent,
                    )
                    assert trans["to"] == trans_bids["to"]
                    assert trans["from"] == trans_bids["from"]
                    np.testing.assert_allclose(
                        trans["trans"], trans_bids["trans"], atol=1e-6,
                    )
                    # make a copy of the source space using the filename that
                    # MNE-BIDS-Pipeline prefers and the subject_his_id set correctly
                    # (otherwise forward modeling reasonably complains)
                    src_in = anat_path / "bem" / f"{compound_subj_name}-oct-6-src.fif"
                    src_out = anat_path / "bem" / f"{compound_subj_name}-oct6-src.fif"
                    assert src_in.is_file()
                    # assert not src_out.is_file()  # we might be overwriting
                    src = mne.read_source_spaces(src_in)
                    for s in src:
                        s["subject_his_id"] = compound_subj_name
                    mne.write_source_spaces(src_out, src, overwrite=True)

            if anat_only:
                continue
            # write the bad channels
            if these_bads and not dry_run:
                mark_channels(
                    bids_path=bids_path,
                    ch_names=these_bads,
                    status="bad",
                    descriptions="prebad",
                )
            if erm_bads:
                assert erm is not None
                erm_path = bids_path.find_empty_room(use_sidecar_only=True)
                if not dry_run:
                    mark_channels(
                        bids_path=erm_path,
                        ch_names=erm_bads,
                        status="bad",
                        descriptions="prebad",
                    )
            # write the fine-cal and crosstalk files (once per subject/session)
            cal_path = BIDSPath(root=bids_root, subject=subj, session=session)
            if not dry_run:
                write_meg_calibration(cal_dir / "sss_cal.dat", bids_path=cal_path)
                write_meg_crosstalk(cal_dir / "ct_sparse.fif", bids_path=cal_path)
            # print progress message to terminal
            counted = Counter(event_id_rev[ev] for ev in events[:, 2])
            if task_code == "am":
                assert "amtone" in counted
                assert len(counted) == 1, counted
            else:
                assert "standard" in counted
                assert len(counted) == 3, counted
                atol = int(min(counted["deviant/wa"], counted["deviant/ba"]) * 0.5)
                np.testing.assert_allclose(counted["deviant/wa"], counted["deviant/ba"], atol=atol)
            counts = ", ".join(f"{k}={v}" for k, v in counted.items())
            print(f"↳ completed with {len(events): >3} events ({counts})")
if unprocessed:
    raise RuntimeError(f"Some subjects were not processed: {unprocessed}")

if verify_events_against_tab_files and not subjects_to_process and not dry_run:
    df.to_csv(outdir / "log-of-fif-to-tab-matches.csv")
