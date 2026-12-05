# Bad Baby reanalysis

This repo is for reanalysis of the "Bad Baby" data, using the MNE-BIDS-Pipeline.

All paths are relative to `/storage/badbaby-redux` (a symlink to this checkout). Data folders (`data`, `anat`, `bids-data`, `calibration`, `expyfun-logs`, `metadata`, `reports`, `prep-dataset/qc`) are gitignored; `metadata` contains PHI.


## Notes on data sources and data munging

- local folder `/media/<REDACTED>/Untitled` contains badbaby data with `prebad` files defined and many missing emptyroom files tracked down. This is our starting point, rsync'd to `./local-data`.

- server folder `/mnt/brainstudio/bad_baby/` has lots of anomalies / redundancies. It gets rsync'd to `./server-data`.

- file and folder naming anomalies and known-bad-file exclusions are handled by `prep-dataset/select-files-from-*.py`


## Data prep

There is a `Makefile` in the `prep-dataset` folder. `make all` will:

1. rsync data from local and remote sources.
2. sort through the copied file trees, generate a mapping from filenames we want to keep to new file locations in `./data` (correcting folder- or file-names along the way), and make a hardlink to each "kept" file at the new location.
3. write summaries of how much data we have for each subject/session.
4. find and hardlink surrogate empty-room recordings (within 2 days) for sessions missing one.
5. generate logs / lists of missing or unexpected files.

Hand-curated inputs in `prep-dataset`: `bad-files.yaml` (unusable files), `prebads.yaml` (bad channels, from `mark-prebads.py`), `misplaced-nasion.yaml` (nasion digitized too high), and `refit-options.yml` (files whose `dev_head_t` gets refit from cHPI, found with `check-dev-head-t.py`).


## BIDSification and processing

Once all the original data files are in place, we can proceed with a 3-step conversion process. To restart from scratch, you can do:
```console
$ rm -Rf ./anat ./bids-data
```

Session `a` is the 2-month visit and `b` the 6-month visit.

### 1. Anatomical mapping

The script `prep-dataset/rescale-coreg.py` will load the participant digitization, coregister (3-axis scaling of the 3-month template for session `a` and the 6-month template for `b`), and create `./anat` and subdirectories with scaled MRIs, trans files, and BEMs for each subject and session.

### 2. Converting to BIDS

The script `prep-dataset/bidsify.py` will convert the dataset in `./data` to BIDS format in `./bids-data`. It also checks/validates the events found in the FIF files against the TAB files from the stimulus presentation script (enabled in the `bidsify.py` script via a boolean flag `verify_events_against_tab_files`). Any failures to match up events from the FIF and TAB files will be flagged in `prep-dataset/qc/log-of-scoring-issues.txt`.

### 3. Running the Pipeline

Files related to the preprocessing pipeline are in `./pipeline`.
It can be invoked using standard `MNE-BIDS-Pipeline` mechanics:

- `mne_bids_pipeline --config=pipeline/config.py` will process all data
- View the pipeline reports at `./bids-data/derivatives/mne-bids-pipeline/sub-XXX/ses-Y/meg/sub-XXX_ses-Y_report.html`
- `pipeline/ecg-mags.yaml` lists the magnetometer used as the ECG surrogate for SSP in each recording (chosen with `pipeline/fixups/choose-ecg-mag.py`)


## Post-hoc source analysis

`python analysis/source_space.py` uses every subject with clean `SylMMN` epochs at both ages (the AM task is not used) (`analysis/sync_to_machine.sh` rsyncs the needed derivatives to another machine). It equalizes trial counts across standard, /ba/, and /wa/, computes dSPM, morphs to `fsaverage`, and extracts ROI time courses from `HCPMMP1_combined` labels (cached in `analysis/label_data`; delete to recompute). Outputs in `analysis`, with `<...>` like `dSPM_mmn-eq_combined`:

- `source_space_<...>.png`: group ROI time courses per age and condition
- `source_space_<...>.csv`: window means per subject, session, condition, and label
- `scatter_<...>.png`: STG vs. PMC and IFG ratio plots
- `stats_<...>_350-500ms.txt` and `shift_<...>_350-500ms.csv`: replication of the manuscript statistics (the vocabulary models need `metadata/BAD_WS_FinalReport_08_29_2018.xlsx`) and the per-subject developmental shift scores (with each infant's sigmoid vocabulary-curve parameters as leading columns)
- `fig_*.png`: manuscript figures (replications of the draft's model figures, ROI time courses with per-infant window means, ROIs, whole-brain endpoint minus midpoint maps, sensor-space grand averages from `gave_ses-*-ave.fif`, which are recomputed if deleted; `fig_cdi_*` also need the CDI file), each as PNG and PDF
