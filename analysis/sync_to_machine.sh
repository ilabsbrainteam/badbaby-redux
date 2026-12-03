#!/bin/bash

SCRIPT_DIR=$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )
SUBDIR=bids-data/derivatives/mne-bids-pipeline

set -exo pipefail

# What source_space.py reads: clean MMN epochs, forward, cov, rank
rsync -avP \
    --include="sub-*/" --include="sub-*/ses-*/" --include="sub-*/ses-*/meg/" \
    --include="**/*_task-SylMMN_proc-clean_epo.fif" \
    --include="**/*_fwd.fif" \
    --include="**/*_cov.fif" \
    --include="**/*_rank.json" \
    --exclude="*" --prune-empty-dirs \
    bieber:/storage/badbaby-redux/$SUBDIR/ $SCRIPT_DIR/../$SUBDIR/
