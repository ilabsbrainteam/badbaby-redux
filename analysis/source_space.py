"""Run source-space analysis of data.

|        |         2 mo        |         6 mo        |
+--------+---------------------+---------------------+
|        | speech | non-speech | speech | non-speech |
| PMC-lh |        |            |        |            |
|    -rh |        |            |        |            |
| IFG-lh |        |            |        |            |
|    -rh |        |            |        |            |
| AAC-lh |        |            |        |            |
|    -rh |        |            |        |            |
| TPJ-lh |        |            |        |            |
|    -rh |        |            |        |            |
| IPC-lh |        |            |        |            |
|    -rh |        |            |        |            |
| ACC-lh |        |            |        |            |
|    -rh |        |            |        |            |

Done:
- Make sure all files are present
- Generate labelized data
- Tried eLORETA
- Create plots:
  - 2 ages: 2mo, 6mo
  - 3 ROIs (Glasser 2016): Precentral gyrus (PCG), Inferior frontal gyrus (IFG), auditory (STG)
  - 3 more ROIs: TPJ, inferior parietal (IPC), anterior cingulate (ACC, incl. mPFC)
  - 4 traces: standard, deviant/ba, deviant (ba+wa), am
  - Time windows: 2mo=(200-375), 6mo=(150-250)
- Did trial count EQ within session
- Did trial count EQ across just standard+amtone
- Compute and plot measure:
  - (S-M)/sqrt(S*M) (S=STG/AAC, M=Motor/PMC)
- output CSV of windowed means
- 233 event counts fixed
- Look into trial count differences: some subjects by chance

TODO:
- Trial count equalize across sessions, too
- Use epochs baseline cov
- Instead of vector, try using mean_flip (and make sure they're oriented the same way)
- Morph annotation to subject and compute label op instead of using a morph to fsaverage
- Different loose value?
- Look into incomplete subjects (bad_subjects below)
"""
import json
import sys
from pathlib import Path

import h5io
import numpy as np
import mne
import matplotlib.pyplot as plt
from tqdm import tqdm

sys.path.append(str(Path(__file__).parents[1] / "pipeline"))

import config

# Params
conditions = config.conditions
tasks = tuple(config.task)
assert tasks == tuple(conditions)
all_conditions = tuple(sum(conditions.values(), []))
sessions = tuple(f"ses-{s}" for s in config.sessions)
assert len(sessions) == 2, sessions
tmax = min(config.epochs_tmax.values())  # could use (-0.1, 0.7) for equiv with orig
tmin = config.epochs_tmin
assert tmin == -0.2, tmin
label_short_names = {  # short name: HCPMMP1_combined name
    "PMC": "Premotor Cortex",  # Precentral gyrus
    "IFG": "Inferior Frontal Cortex",  # Inferior frontal gyrus
    "STG": "Auditory Association Cortex",  # Superior temporal gyrus
    "TPJ": "Temporo-Parieto-Occipital Junction",  # TPOJ1-3, STV, PSL
    "IPC": "Inferior Parietal Cortex",  # PF*, PG*, IP0-2
    "ACC": "Anterior Cingulate and Medial Prefrontal Cortex",  # includes mPFC
}
hemis = ("lh", "rh")
label_names = tuple(
    f"{name}-{hemi}"
    for name in label_short_names.values()
    for hemi in hemis
)
sfreq = config.raw_resample_sfreq / config.epochs_decim
assert sfreq == 200.
times = np.arange(int(round((tmax - tmin) * sfreq)) + 1) / sfreq + tmin
method =  "dSPM"
# method = "eLORETA"
# trial_count_eq = "eq-std-am-only"
trial_count_eq = True
plot_tasks = "combined"
# plot_tasks = "separate"
del config

# Paths
this_dir = Path(__file__).parent
root_dir = this_dir.parent
deriv_path = root_dir / "bids-data" / "derivatives"
subjects_dir = deriv_path / "freesurfer" / "subjects"
data_path = deriv_path / "mne-bids-pipeline"
label_dir = this_dir / "label_data"
label_dir.mkdir(exist_ok=True)
mne.datasets.fetch_fsaverage(subjects_dir=subjects_dir)
mne.datasets.fetch_aparc_sub_parcellation(subjects_dir=subjects_dir)

parc = "HCPMMP1_combined"
labels = mne.read_labels_from_annot(
    "fsaverage", parc=parc, subjects_dir=subjects_dir
)
found_names = [label.name for label in labels]
labels = tuple(labels[found_names.index(label_name)] for label_name in label_names)
fsaverage_src = mne.read_source_spaces(
    subjects_dir / "fsaverage" / "bem" / "fsaverage-ico-5-src.fif"
)
del found_names, parc

bad_subjects = (
    # missing ses-b
    "sub-123",
    "sub-125",
    "sub-126",
    "sub-132",
    "sub-218",
    "sub-222",
    "sub-228",
    "sub-302",
    "sub-307",
    "sub-317",
    # no counts for deviant wa at 6mo, but also not rsync'ed
    # "sub-232",  # no AM
)
expected_subjects = [
    f"sub-{s}" for s in "116 117 119 122 124 127 128 130 131 133 134 209 211 220 223 224 225 226 231 233 301 304 309 310 311 314 316 318 319 320".split()
]
subjects = sorted(path.name for path in data_path.glob("sub-*"))
for bad_subject in bad_subjects:
    subjects.pop(subjects.index(bad_subject))
subjects = tuple(subjects)
assert set(subjects) == set(expected_subjects), set(subjects).symmetric_difference(set(expected_subjects))
assert len(subjects) == 30, len(subjects)
print(f"Using {len(subjects)=} after excluding {len(bad_subjects)=}")
subjects_sessions = tuple(
    (subject, session)
    for subject in subjects
    for session in sessions
)
extra = f"{method}"
if trial_count_eq:
    if trial_count_eq is True:
        extra += "_eq"
    else:
        extra += f"_{trial_count_eq}"
for ssi, (subject, session) in enumerate(tqdm(
    subjects_sessions, desc="subject/session", miniters=1, mininterval=0.0
)):
    # Figure out if we need to regenerate label data
    subj_sess = f"{subject}_{session}"
    label_path = label_dir / f"{subj_sess}_label_data_{extra}.h5"
    if label_path.is_file():
        if h5io.read_hdf5(label_path)["label_names"] == label_names:
            continue
        tqdm.write(f"Regenerating {label_path.name} (ROIs changed)")
    deriv_root = data_path / f"{subject}" / f"{session}" / "meg"
    del subject, session
    cov_path = deriv_root / f"{subj_sess}_task-noise_proc-clean_cov.fif"
    cov = mne.read_cov(cov_path)
    fwd_path = deriv_root / f"{subj_sess}_fwd.fif"
    fwd = mne.read_forward_solution(fwd_path)
    rank_path = deriv_root / f"{subj_sess}_task-noise_proc-clean_rank.json"
    rank = json.loads(rank_path.read_text("utf-8"))
    # Though maybe we want concat epochs baseline cov?
    all_epochs = list()
    for task in tasks:
        epochs_path = deriv_root / f"{subj_sess}_task-{task}_proc-clean_epo.fif"
        these_epochs = mne.read_epochs(epochs_path, preload=True)
        these_epochs.crop(tmin=None, tmax=tmax)
        assert "amtone" == tasks[0].lower()
        if task == tasks[0]:
            # Need to re-number it so there are not colissions
            assert np.allclose(these_epochs.events[:, 2], 1)
            key = list(these_epochs.event_id)[0]
            assert len(these_epochs.event_id) == 1, these_epochs.event_id
            these_epochs.events[:, 2] = 1001
            these_epochs.event_id[key] = 1001
        all_epochs.append(these_epochs)
    epochs = mne.concatenate_epochs(  # ignore dropped annots
        all_epochs, verbose="error",
    )
    if trial_count_eq:
        if trial_count_eq is True:
            eq_conditions = [cond for cond in all_conditions if cond != "deviant"]
        else:
            assert trial_count_eq == "eq-std-am-only"
            eq_conditions = ["standard", "amtone"]
        epochs.equalize_event_counts(eq_conditions)
    assert np.allclose(times, epochs.times)
    del all_epochs
    inv = mne.minimum_norm.make_inverse_operator(
        epochs.info, fwd, cov, rank=rank, loose=0.2,
    )
    # Apply, morph, extract
    info = epochs.average().info
    label_op_evoked = mne.EvokedArray(np.eye(info["nchan"]), info)
    stc = mne.minimum_norm.apply_inverse(
        label_op_evoked, inv, lambda2=1.0 / 9.0, method=method, pick_ori="vector",
    )
    fs_subject = fwd["src"][0]["subject_his_id"]
    morph = mne.compute_source_morph(  # we know we miss a few verts
        fwd["src"], subjects_dir=subjects_dir, smooth=10, verbose="error",
    )
    stc_fsaverage = morph.apply(stc)
    label_op = mne.extract_label_time_course(
        stc_fsaverage, list(labels), src=fsaverage_src, mode="mean"
    )
    assert label_op.shape == (len(label_names), 3, info["nchan"]), label_op.shape
    # Apply to each condition
    label_data_out = dict(
        label_names=tuple(label.name for label in labels),
        all_conditions=all_conditions,
        tmin=epochs.tmin,
        sfreq=epochs.info["sfreq"],
        nave=np.zeros(len(all_conditions), dtype=int),
        data=np.zeros((len(all_conditions), len(label_names), 3, len(times))),
    )
    for ci, condition in enumerate(all_conditions):
        if condition == "deviant" and trial_count_eq is True:
            # Need to create it differently
            these_epochs = epochs[["deviant", "standard"]]
            want_num = len(these_epochs["standard"])
            to_drop = np.where(these_epochs.events[:, 2] == these_epochs.event_id["standard"])[0][::2]
            these_epochs.drop(to_drop)
            these_epochs.equalize_event_counts(["deviant/wa", "deviant/ba", "standard"])
            these_epochs = these_epochs["deviant"]
            # TODO: Should fix this -1 probably!
            assert len(these_epochs) in (want_num, want_num - 1), len(these_epochs)
        else:
            these_epochs = epochs[condition]
        assert len(these_epochs) > 10, len(these_epochs)
        ave = these_epochs.average()
        if condition == "deviant" and trial_count_eq is True:
            pass
        else:
            assert ave.comment == condition, ave.comment
        label_data_out["nave"][ci] = ave.nave
        label_data_out["data"][ci] = label_op @ ave.data
    h5io.write_hdf5(label_path, label_data_out, overwrite=True)

# Load all data
all_data = np.zeros(
    (len(subjects), len(sessions), len(all_conditions), len(labels), 3, len(times))
)
all_nave = np.zeros((len(subjects), len(sessions), len(all_conditions)), dtype=int)
for ssi, (subject, session) in enumerate(subjects_sessions):
    label_path = label_dir / f"{subject}_{session}_label_data_{extra}.h5"
    this_label_data = h5io.read_hdf5(label_path)
    data = this_label_data["data"]
    assert this_label_data["label_names"] == label_names
    assert this_label_data["all_conditions"] == all_conditions
    assert np.isclose(this_label_data["tmin"], tmin)
    assert np.isclose(this_label_data["sfreq"], sfreq)
    ri, ci = divmod(ssi, len(sessions))
    all_data[ri, ci] = data
    all_nave[ri, ci] = this_label_data["nave"]
if trial_count_eq is True:
    assert np.isclose(all_nave[:, :, :1], all_nave, atol=1).all()
elif trial_count_eq == "eq-std-am-only":
    assert np.isclose(all_nave[:, :, all_conditions.index("standard")], all_nave[:, :, all_conditions.index("amtone")]).all()

# Do the plotting
n_row = len(label_names)
if plot_tasks == "separate":
    n_col = len(sessions) * len(tasks)
else:
    assert plot_tasks == "combined"
    n_col = len(sessions)
fig, axes = plt.subplots(
    n_row, n_col, figsize=(n_col * 2 + 0.5, n_row * 1.5 + 0.5), sharex=True,
    layout="constrained",
)
task_colors = {
    "amtone": "tab:blue",
    "standard": "k",
    "deviant": "tab:red",
    "deviant/ba": "tab:orange",
    "deviant/wa": "tab:purple",
}
session_titles = {
    "ses-a": "2 mo",
    "ses-b": "6 mo",
}
task_titles = {
    "AMTone": "Non-speech",
    "SylMMN": "Speech",
}
# subj, ses, cond, label, 3, time
sessions_tasks = tuple(  # col level 1 (2mo, 6mo) and 2 (SylMM, AM)
    (session, task)
    for session in sessions
    for task in tasks[::-1]  # plot in other order
)
regions = {
    "ses-a": (0.2, 0.375),
    "ses-b": (0.15, 0.25),
}
shareys = {}
method_unit = {
    "dSPM": "F",
    "eLORETA": "pAm",
}
plot_extra = extra
if plot_tasks != "separate":
    plot_extra += f"_{plot_tasks}"
for sti, (session, task) in enumerate(sessions_tasks):
    for li, label_name in enumerate(label_names):  # row level (ROI)
        if plot_tasks == "separate":
            ci = sti
        else:
            assert plot_tasks == "combined"
            ci = sessions.index(session)
        ax = axes[li, ci]
        share_key = (session,)
        if share_key not in shareys:
            shareys[share_key] = ax
        else:
            ax.sharey(shareys[share_key])
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)
        for cond in conditions[task]:  # trace level (task)
            if trial_count_eq == "eq-std-am-only" and cond not in ("standard", "amtone"):
                continue
            cond_idx = all_conditions.index(cond)
            data = np.linalg.norm(
                all_data[:, sessions.index(session), cond_idx, li, :, :],
                axis=-2,  # vector norm across directions
            )
            if method == "eLORETA":
                data *= 1e12  # in pAm
            else:
                assert method == "dSPM"
                # rescale using nave
                data *= np.sqrt(
                    all_nave[:, sessions.index(session), cond_idx][:, np.newaxis]
                )
            mean = np.mean(data, axis=0)
            sem = np.std(data, axis=0) / np.sqrt(data.shape[0])
            color = task_colors[cond]
            this_nave_mean = all_nave[:, sessions.index(session), cond_idx].mean()
            label = f"{cond} (N$_{{ave}}$={this_nave_mean:0.1f})"
            ax.plot(times, mean.T, linewidth=1, zorder=4, color=color, label=label)
            ax.fill_between(times, (mean - sem).T, (mean + sem).T, alpha=0.3, zorder=3, facecolor=color, edgecolor="none")
        sps = ax.get_subplotspec()
        if sps.is_first_row():
            ax.set_title(f"{session_titles[session]}\n{task_titles[task]}")
            ax.legend(loc="upper right", fontsize="xx-small")
        if sps.is_first_col():
            short_name = list(label_short_names)[li // len(hemis)]
            hemi = hemis[li % len(hemis)]
            assert label_name == f"{label_short_names[short_name]}-{hemi}"
            # Only put the ROI name on the first hemi row
            ax.set_ylabel(f"{short_name if hemi == hemis[0] else ''}\n{hemi.upper()}")
        if sps.is_last_row():
            ax.set_xlabel("Time (s)")
        ax.set_xlim(times[0], times[-1])
        ax.axvspan(*regions[session], facecolor="tab:green", alpha=0.1, zorder=1, edgecolor="none")
title = f"{method} ({method_unit[method]})"
if trial_count_eq is True:
    title += "\n(trial count eq.)"
elif trial_count_eq == "eq-std-am-only":
    title += "\n(eq. std+am only)"
else:
    assert trial_count_eq is False, trial_count_eq
    title += "\nAll good trials"
fig.suptitle(title)
fig.savefig(this_dir / f"source_space_{plot_extra}.png", dpi=300)

# aggregate windowed means
# "early" is the session-dependent window shaded in the figure, the rest are
# fixed windows (same for both sessions)
csv_windows = {"early": regions}
for start, stop in (
    (0.325, 0.525), (0.3, 0.45), (0.45, 0.6), (0.55, 0.7), (0.35, 0.5),
):
    name = f"{start * 1000:0.0f}-{stop * 1000:0.0f}ms"
    csv_windows[name] = {session: (start, stop) for session in sessions}
window_data = dict()
for window, window_regions in csv_windows.items():
    window_data[window] = np.zeros(
        (len(subjects), len(sessions), len(all_conditions), len(labels))
    )
    for session_idx, session in enumerate(sessions):
        start, stop = window_regions[session]
        assert times[0] <= start < stop <= times[-1], (start, stop)
        time_mask = (times >= start) & (times <= stop)
        this_data = all_data[:, session_idx, :, :, :, :][..., time_mask]
        window_data[window][:, session_idx] = np.linalg.norm(
            this_data, axis=-2
        ).mean(axis=-1)
scatter_data = window_data["early"]  # used for the ratio plots below
# Output CSV: subjects in rows with everything else in columns
csv_lines = ["subject,session,condition,label,window,tmin,tmax,value"]
for si, subject in enumerate(subjects):
    for ei, session in enumerate(sessions):
        for ci, condition in enumerate(all_conditions):
            for li, label_name in enumerate(label_names):
                for window, window_regions in csv_windows.items():
                    start, stop = window_regions[session]
                    value = window_data[window][si, ei, ci, li]
                    csv_lines.append(
                        f"{subject},{session},{condition},{label_name},"
                        f"{window},{start:0.3f},{stop:0.3f},{value:.6e}"
                    )
csv_path = this_dir / f"source_space_{plot_extra}.csv"
csv_path.write_text("\n".join(csv_lines), encoding="utf-8")

fig_scatter, axes_scatter = plt.subplots(
    2, 4, figsize=(8, 5), layout="constrained", sharex=True, sharey=True,
)
# Hemis in rows
# Paired-line plots of PMC/STG ratio and IFG/STG ratio (x-axis is 2/6 mo and condition)
# PMC/STG ratio and IFG/STG ratio
for hi, hemi in enumerate(hemis):
    scatter_conditions = ("standard", "amtone")
    for pi, (a_short, b_short) in enumerate((("PMC", "STG"), ("IFG", "STG"))):
        a_idx = label_names.index(f"{label_short_names[a_short]}-{hemi}")
        b_idx = label_names.index(f"{label_short_names[b_short]}-{hemi}")
        for ci, condition in enumerate(scatter_conditions):
            ax = axes_scatter[hi, pi * 2 + ci]
            for key in ("top", "right"):
                ax.spines[key].set_visible(False)
            ylabel = f"$\\frac{{{b_short}-{a_short}}}{{\\sqrt{{{b_short}*{a_short}}}}}$"
            sps = ax.get_subplotspec()
            if sps.is_first_col():
                ylabel = f"{hemi.upper()}\n" + ylabel
            if ci == 0:
                ax.set_ylabel(ylabel)
            ax.set_title(condition)
            x = [0, 1]
            ax.set_xticks([0, 1])
            ax.set_xticklabels(list(session_titles.values()))
            cond_idx = all_conditions.index(condition)
            a = scatter_data[:, :, cond_idx, a_idx].T
            b = scatter_data[:, :, cond_idx, b_idx].T
            assert a.shape == b.shape == (len(sessions), len(subjects))
            meas = (b - a)/np.sqrt(a * b)
            ax.bar(x, meas.mean(axis=1), yerr=meas.std(axis=1) / np.sqrt(meas.shape[1]), color=task_colors[condition], alpha=0.75, label=condition, zorder=4)
            ax.plot(x, meas, marker="o", label=condition, color=task_colors[condition], linewidth=1, zorder=3, alpha=0.5)
fig_scatter.savefig(this_dir / f"scatter_{plot_extra}.png", dpi=300)

# %%
# Statistics: replicate the manuscript models from the CSV written above.
# Model 1: value ~ age * cond * hemi * roi + (1 | subject), Type III F tests.
# The design is balanced, so OLS with subject as a fixed factor gives the same F
# tests and variance components as the mixed model with Satterthwaite df.
# Model 2 (shift vs. CDI words produced) needs analysis/cdi.csv (subject,age,words).
import itertools  # noqa: E402

import pandas as pd  # noqa: E402
import statsmodels.formula.api as smf  # noqa: E402
from scipy import stats  # noqa: E402
from statsmodels.stats.anova import anova_lm  # noqa: E402
from statsmodels.stats.multitest import multipletests  # noqa: E402

stats_window = "350-500ms"  # reproduces the marginal means in the manuscript
stats_exclude = ("sub-131",)  # CDI below 10th percentile
stats_rois = {"STG": "AAC", "IFG": "IFC", "PMC": "PMC"}  # manuscript names
df = pd.read_csv(csv_path)
df["roi"] = df["label"].str[:-3].map(
    {label_short_names[k]: v for k, v in stats_rois.items()}
)
df["hemi"] = df["label"].str[-2:]
df["age"] = df["session"].map(dict(zip(sessions, ("2mo", "6mo"))))
df["cond"] = df["condition"].map({"deviant": "endpoint", "standard": "midpoint"})
df = df[(df["window"] == stats_window) & ~df["subject"].isin(stats_exclude)]
df = df.dropna(subset=["roi", "cond"])
factors = ("age", "cond", "hemi", "roi")
n_subj = df["subject"].nunique()
assert (df.groupby("subject").size() == 24).all()  # balanced
out = [f"Model 1: {stats_window}, N={n_subj} (excluded {stats_exclude})"]


def _anova(data, factors):
    """Type III F tests; returns residual and subject-intercept variances."""
    terms = " * ".join(f"C({f}, Sum)" for f in factors)
    ols = smf.ols(f"value ~ C(subject) + {terms}", data).fit()
    table = anova_lm(ols, typ=3)
    for name, row in table.iloc[:-1].drop(index=["Intercept", "C(subject)"]).iterrows():
        name = name.replace("C(", "").replace(", Sum)", "").replace(":", " x ")
        out.append(
            f"  {name:<24} F({row['df']:0.0f}, {ols.df_resid:0.0f}) = "
            f"{row['F']:0.4f}, p = {row['PR(>F)']:0.4f}"
        )
    ms_subj = table.loc["C(subject)", "sum_sq"] / table.loc["C(subject)", "df"]
    n_per = len(data) // data["subject"].nunique()
    return ols.mse_resid, (ms_subj - ols.mse_resid) / n_per


def _contrasts(title, ests, var):
    """Holm-corrected z-tests; ests is {name: estimate}, var their variance."""
    est, se = np.array(list(ests.values())), np.sqrt(var)
    p = 2 * stats.norm.sf(np.abs(est / se))
    ci = stats.norm.ppf(0.975) * se
    out.append(f"  {title} (SE = {se:0.4f}):")
    for name, e, p_, ph in zip(ests, est, p, multipletests(p, method="holm")[1]):
        out.append(
            f"    {name:<10} est = {e:7.4f}, 95% CI [{e - ci:0.4f}, {e + ci:0.4f}], "
            f"z = {e / se:6.3f}, p = {p_:0.4f}, pHolm = {ph:0.4f}"
        )


sigma2, tau2 = _anova(df, factors)
for factor in factors:
    means = df.groupby(factor)["value"].mean()
    se = np.sqrt(tau2 / n_subj + sigma2 * len(means) / len(df))
    means = ", ".join(f"{k} = {v:0.4f}" for k, v in means.items())
    out.append(f"  Marginal means: {means} (SE = {se:0.4f})")
roi_pairs = list(itertools.combinations(stats_rois.values(), 2))
means = df.groupby("roi")["value"].mean()
_contrasts(
    "ROI", {f"{a} - {b}": means[a] - means[b] for a, b in roi_pairs}, 6 * sigma2 / len(df)
)
means = df.groupby(["roi", "age"])["value"].mean().unstack()
means = means["6mo"] - means["2mo"]
_contrasts("6mo - 2mo within ROI", means.to_dict(), 12 * sigma2 / len(df))
_contrasts(
    "6mo - 2mo between ROIs",
    {f"{a} - {b}": means[a] - means[b] for a, b in roi_pairs},
    24 * sigma2 / len(df),
)
for age, this_df in df.groupby("age"):
    means = this_df.groupby("cond")["value"].mean().round(4).to_dict()
    out.append(f"Model 1 at {age} only (random intercept): {means}")
    _anova(this_df, factors[1:])

# Model 2: (6m midpoint - 6m endpoint) - (2m midpoint - 2m endpoint) vs. vocabulary
wide = df.pivot_table(index=["subject", "hemi", "roi"], columns=["cond", "age"], values="value")
shift = pd.DataFrame(
    {
        "endpoint_decrease": wide["endpoint", "2mo"] - wide["endpoint", "6mo"],
        "midpoint_increase": wide["midpoint", "6mo"] - wide["midpoint", "2mo"],
    }
).reset_index()
shift["shift"] = shift["endpoint_decrease"] + shift["midpoint_increase"]
shift["roi"] = shift.pop("hemi").str[0] + "-" + shift["roi"]
shift.to_csv(this_dir / f"shift_{plot_extra}_{stats_window}.csv", index=False)
z975 = stats.norm.ppf(0.975)


def _forest(ax, names, est, se, colors, markers="o", p=None):
    for yi, (e, s, c, m) in enumerate(zip(est, se, colors, itertools.cycle(markers))):
        ax.errorbar(e, yi, xerr=z975 * s, color=c, marker=m, mec="k", ms=7, capsize=3)
        if p is not None:
            ax.text(1.02, yi, f"= {p[yi]:0.3f}", transform=ax.get_yaxis_transform(), va="center")
    if p is not None:
        ax.text(1.02, 1.02, "Holm p", transform=ax.transAxes)
    ax.axvline(0, color="0.4", ls="--", lw=1, zorder=0)
    ax.set(yticks=range(len(names)), yticklabels=names, ylim=(-0.7, len(names) - 0.3))
    ax.grid(axis="x", color="0.9")
    ax.tick_params(axis="y", length=0)
    for key in ("top", "right", "left"):
        ax.spines[key].set_visible(False)


# Figure 1: endpoint - midpoint by ROI, hemi and age (within-subject SE from Model 1)
means = df.groupby(["roi", "hemi", "age", "cond"])["value"].mean().unstack()
diff, se = means["endpoint"] - means["midpoint"], np.sqrt(2 * sigma2 / n_subj)
fig, axes = plt.subplots(3, 2, figsize=(10, 6), sharex=True, layout="constrained")
for ax, (roi, hemi) in zip(axes.flat, itertools.product(stats_rois.values(), hemis)):
    _forest(ax, ["2m", "6m"], diff[roi, hemi], [se] * 2, ["#0072B2", "#D55E00"], "os")
    ax.set_title(f"{roi}: {dict(lh='Left', rh='Right')[hemi]} hemisphere")
fig.supxlabel("Endpoint - midpoint estimated response difference (95% Wald CI)")
fig.suptitle("Neural differentiation by age, hemisphere, and region")
fig.savefig(this_dir / f"fig_model1_{plot_extra}_{stats_window}.png", dpi=300)
cdi_path = this_dir / "cdi.csv"
if cdi_path.is_file():
    cdi = pd.read_csv(cdi_path).dropna(subset=["words"])
    cdi["age_c"] = (cdi["age"] - 24) / 3.0  # 3-month units, centered at 24 mo

    def _cdi_model(roi, predictors):
        """Random-intercept model of words on age_c * each predictor (Holm z-tests)."""
        data = cdi.merge(shift[shift["roi"] == roi], on="subject")
        centered = data.drop_duplicates("subject")[predictors].mean()
        data[predictors] -= centered
        formula = "words ~ " + " + ".join(f"age_c * {pred}" for pred in predictors)
        fit = smf.mixedlm(formula, data, groups="subject").fit(reml=True)
        terms = [f"{pre}{pred}" for pre in ("", "age_c:") for pred in predictors]
        return data["subject"].nunique(), terms, fit, centered

    def _report(roi, term, fit, p_holm):
        holm[roi, term] = p_holm
        out.append(
            f"  {roi} {term:<24} b = {fit.params[term]:7.2f}, SE = {fit.bse[term]:0.2f}, "
            f"z = {fit.tvalues[term]:0.3f}, p = {fit.pvalues[term]:0.4f}, pHolm = {p_holm:0.4f}"
        )

    cdi_rois, holm = ("l-IFC", "r-IFC", "l-AAC", "r-AAC"), dict()
    fits = {roi: _cdi_model(roi, ["shift"]) for roi in cdi_rois}
    out.append(f"Model 2: N={fits['r-AAC'][0]} (z-tests; the manuscript reports t)")
    for term in fits["r-AAC"][1]:  # level at 24 mo, then growth per 3 mo
        p = [fits[roi][2].pvalues[term] for roi in cdi_rois]
        for roi, ph in zip(cdi_rois, multipletests(p, method="holm")[1]):
            _report(roi, term, fits[roi][2], ph)
    # r-AAC decomposition, mutually adjusted
    _, terms, fit, _ = _cdi_model("r-AAC", ["endpoint_decrease", "midpoint_increase"])
    for term, ph in zip(terms, multipletests(fit.pvalues[terms], method="holm")[1]):
        _report("r-AAC", term, fit, ph)
    fig_name = f"{plot_extra}_{stats_window}.png"
    # Figure 2: r-AAC model predictions vs. (uncentered) shift score
    centered = fits["r-AAC"][3]["shift"]
    x = shift.query("roi == 'r-AAC' and subject in @cdi.subject")["shift"]
    X = np.c_[np.ones(100), np.linspace(x.min(), x.max(), 100) - centered]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), layout="constrained")
    for ax, names, ylabel, title in zip(
        axes, (["Intercept", "shift"], ["age_c", "age_c:shift"]),
        ("Predicted words produced at 24 months", "Predicted vocabulary gain\n(words per 3-month interval)"),
        ("A. Vocabulary level", "B. Vocabulary growth"),
    ):
        y = X @ fits["r-AAC"][2].params[names]
        ci = z975 * np.sqrt(np.einsum("ij,jk,ik->i", X, fits["r-AAC"][2].cov_params().loc[names, names], X))
        ax.fill_between(X[:, 1] + centered, y - ci, y + ci, color="C0", alpha=0.2, ec="none")
        ax.plot(X[:, 1] + centered, y, color="C0", lw=3)
        ax.plot(x, np.full(len(x), 0.03), "|", color="0.4", ms=10, transform=ax.get_xaxis_transform())
        ax.set(xlabel="r-AAC developmental-shift score\n(endpoint-oriented to midpoint-oriented)", ylabel=ylabel, title=title)
        ax.spines[["top", "right"]].set_visible(False)
    fig.suptitle("r-AAC developmental shift and expressive vocabulary")
    fig.savefig(this_dir / f"fig_cdi_raac_{fig_name}", dpi=300)
    # Figure 3: forest plots of shift (A, B) and r-AAC component (C, D) coefficients
    comps = ("midpoint_increase", "endpoint_decrease")
    rows = (
        ("Composite shift", cdi_rois, [fits[r][2] for r in cdi_rois], ["shift"] * 4, cdi_rois, ["0.45"] * 3 + ["tab:red"]),
        ("r-AAC components", ["r-AAC"] * 2, [fit] * 2, comps, [c.replace("_", " ").capitalize() for c in comps], ["tab:red", "tab:blue"]),
    )
    fig, axes = plt.subplots(2, 2, figsize=(12, 7), layout="constrained")
    for ai, (ax, ((title, rois, fs, preds, names, colors), pre)) in enumerate(zip(axes.flat, itertools.product(rows, ("", "age_c:")))):
        terms = [pre + pred for pred in preds]
        est, se = ([getattr(f, a)[t] for f, t in zip(fs, terms)] for a in ("params", "bse"))
        _forest(ax, names, est, se, colors, p=[holm[r, t] for r, t in zip(rois, terms)])
        ax.set_title(f"{'ABCD'[ai]}. {title}: vocabulary {('level', 'growth')[ai % 2]}", loc="left", fontweight="bold")
        ax.set_xlabel(("Association with words produced at 24 months", "Association with vocabulary growth\n(words per 3-month interval)")[ai % 2])
    fig.suptitle("Neural developmental shifts and expressive vocabulary")
    fig.savefig(this_dir / f"fig_cdi_forest_{fig_name}", dpi=300)
else:
    out.append(f"Model 2: {cdi_path.name} not found, skipping")
print("\n".join(out))
(this_dir / f"stats_{plot_extra}_{stats_window}.txt").write_text("\n".join(out) + "\n")
