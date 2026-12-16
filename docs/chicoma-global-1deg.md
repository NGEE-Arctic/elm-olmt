# Running a global 1° ELM spinup + transient on Chicoma

This guide walks through a three-stage global ELM-BGC run (ad spinup → final
spinup → transient) at 1° (`f09_f09`) on LANL's Chicoma CPU partition, using
GSWP3 forcing with coupler bypass. It uses the config-file driver
(`elm_olmt.py`) and the ready-made config
`config_files/global_1deg_chicoma.cfg`.

> **Status (2026-12-04):** the OLMT pieces below were written and unit-tested
> locally but have **not yet been exercised end-to-end on Chicoma**. Do the
> [smoke test](#step-4--smoke-test) before launching the full run. Everything
> that is unverified is collected in [Known gaps & caveats](#known-gaps--caveats).

For background on how coupler bypass and `metdir`/`mettype` flow through OLMT,
see [`global-reanalysis-cpl-bypass.md`](global-reanalysis-cpl-bypass.md).

## Overview

`elm_olmt.py` builds one CIME case per stage and chains them with Slurm
dependencies. Each stage starts from the last restart file of the previous one
(`elm_olmt.py:634`). The executable is built once, for the first stage, and
reused by the later stages (`elm_olmt.py:716`).

| Stage | Compset | Years | Initial condition | History output |
|---|---|---|---|---|
| 1. ad spinup | `ICB1850CNRDCTCBC` | 200 (model yrs 1–200) | cold start, `-bgc_spinup on` | 20-yr means of a spinup variable list (`set_histvars.py:117-120`) |
| 2. final spinup | `ICB1850CNPRDCTCBC` | 400 (model yrs 1–400) | stage 1 restart, year 201 | same as stage 1 |
| 3. transient | `ICB20TRCNPRDCTCBC` | 164 (1850–2013) | stage 2 restart, year 401 | annual, default ELM variables (`set_histvars.py:157-160`) |

Note that the ad spinup compset is CN, not CNP. `elm_olmt.py` swaps CNP→CN for
that stage itself.

With bypass forcing, GSWP3 is read directly from pre-processed zone files.
During spinup the forcing cycles over 1901–1920, which is OLMT's 20-year
spinup cycle for reanalysis (`main.py:943-944`).

Chicoma's `standard` queue caps a job at **16 h**, so a whole stage generally
won't fit in one job. Set `resubmit_years` and OLMT splits each stage into
equal CIME resubmissions, all queued at once and chained with `afterok`. See
[How stage segmenting works](#how-stage-segmenting-works).

## What's already in place

**E3SM/CIME** (checked in the IM1 checkout; confirm in yours):

- Machine `chicoma-cpu` exists (`cime_config/machines/config_machines.xml`):
  2× AMD EPYC 7H12 per node, `MAX_MPITASKS_PER_NODE=128`, `PROJECT_REQUIRED=TRUE`,
  `DIN_LOC_ROOT=/lustre/scratch5/$USER/inputdata`.
- One batch queue, `standard`, with `walltimemax="16:00:00"`
  (`cime_config/machines/config_batch.xml`).
- The three ICB compsets above (`components/elm/cime_config/config_compsets.xml`)
  and the `f09_f09` grid alias.

**OLMT:**

- `OLMTutils.get_machine_info()` (`OLMTutils.py:48-54`) recognizes either a
  `ch-fe*` hostname or `machine_name = chicoma-cpu`. Defaults:

  | Setting | Value |
  |---|---|
  | rootdir | `/lustre/scratch5/$USER/E3SM` |
  | inputdata | `/lustre/scratch5/$USER/inputdata` |
  | queue | `standard` |
  | project | `t26_ngee_arctic` |

- OLMT overrides CIME's `EXEROOT`/`RUNDIR` (`main.py:993,1000`), so cases and
  output go to:
  - `/lustre/scratch5/$USER/E3SM/e3sm_cases/<case>` (case directory)
  - `/lustre/scratch5/$USER/E3SM/e3sm_run/<case>/{bld,run}` (build and run)

  CIME's own `.../E3SM/scratch/chicoma-cpu` location is not used.
- A global bounding box (`lat_bounds = -90,90`, `lon_bounds = -180,180`) uses
  the default global domain and surface files unmodified
  (`makepointdata.py:975`); nothing is subset.

## Prerequisites

- [ ] **Allocation.** Check that `t26_ngee_arctic` is a valid account for you:
      `sacctmgr show assoc user=$USER format=account%30`. If it isn't, set
      `project = <account>` under `[machine]` in the config.
- [ ] **E3SM checkout at `~/E3SM`** that has the Chicoma machine entry and the
      ICB compsets:
      ```bash
      grep -c 'MACH="chicoma-cpu"' ~/E3SM/cime_config/machines/config_machines.xml   # expect 1
      grep -cE '<alias>(ICB1850CNRDCTCBC|ICB1850CNPRDCTCBC|ICB20TRCNPRDCTCBC)</alias>' \
          ~/E3SM/components/elm/cime_config/config_compsets.xml                        # expect 3
      ```
- [ ] **OLMT checkout on Chicoma** containing the Chicoma changes (branch
      `rich/add-chicoma` or later). You'll run `elm_olmt.py` **from the top of
      this checkout**, because it uses the current directory as its working
      directory (`temp/`, `pklfiles/`, logs).
- [ ] **Python environment** ([Step 1](#step-1--python-environment)).
- [ ] **Input data staged** ([Step 2](#step-2--stage-input-data)).

## Step 1 — Python environment

Use `conda_envs/OLMT_chicoma.yml`. It has the same packages as the Perlmutter
file (`OLMT_pm.yml`), but pulls everything from conda-forge:

```bash
mamba env create -f conda_envs/OLMT_chicoma.yml
conda activate OLMT_chicoma
```

If the default environment directory isn't writable for you, create the
environment at an explicit path with `-p` (`--prefix`) instead. The path
below is an example; use any directory you can write to:

```bash
ENVDIR=/lustre/scratch5/$USER/conda_envs/OLMT_chicoma
mamba env create -f conda_envs/OLMT_chicoma.yml -p $ENVDIR
conda activate $ENVDIR
```

The `name:` in the file is ignored when `-p` is given, so activate by path.
The later steps say `conda activate OLMT_chicoma`; use `conda activate $ENVDIR`
(or the full path) there if you took this route.

The package cache can also be unwritable. If the install fails with a
permissions error on `pkgs`, point it somewhere writable first:

```bash
export CONDA_PKGS_DIRS=/lustre/scratch5/$USER/conda_pkgs
```

To make bare names work without a path, add the parent directory to your
environment search path once (`conda config --add envs_dirs
/lustre/scratch5/$USER/conda_envs`); `conda activate OLMT_chicoma` then
resolves there.

The environment pins `python=3.11`. Older E3SM checkouts call
`configparser.SafeConfigParser`, which Python 3.12 removed, so
`create_newcase` (and therefore `elm_olmt.py`, which runs it) fails under 3.12
with `AttributeError: module 'configparser' has no attribute
'SafeConfigParser'`. You can move to 3.12 or later only if your `~/E3SM` no
longer contains that call (`grep -rn SafeConfigParser ~/E3SM/cime/CIME`).

Don't use `OLMT_pm.yml` here. It lists `defaults` ahead of `conda-forge`, which
fails with `Could not solve for environment specs ... nco ... is not
installable`. The cause is that `nco` exists only on conda-forge, and its
`hdf5`/`gsl` requirements can't be met by the `defaults` builds the solver
picks first. The conda-forge-only file solves for linux-64 under both strict
and flexible channel priority (checked 2026-12-04 by dry-run, not yet
installed on Chicoma).

If it still fails, check whether your `~/.condarc` adds `defaults` globally
(`conda config --show channels`); configured channels are added after the ones
in the file.

NCO is only used by the tidal-marsh code (`model_ELM/tide_utils.py`), so
the global run itself doesn't need it.

## Step 2 — Stage input data

OLMT reads the global domain, surface, and land-use file paths from the case
namelist (`main.py:1101-1112`) and opens them in `makepointdata` while it
**sets up** the case. That is before CIME's input-data
download would normally run, so these files must already be in place. Stage
everything below under `/lustre/scratch5/$USER/inputdata`.

### 2a. GSWP3 bypass forcing (not fetched by CIME)

```
atm/datm7/atm_forcing.datm7.GSWP3.0.5d.v2.c180716/cpl_bypass_full/
```

OLMT gets this path from `metinfo.txt` and appends `/cpl_bypass_full` itself
(`main.py:442`). The directory should hold per-variable zone files
(`*_z<NN>.nc`). Copy it from a machine that already has it, e.g. the
`inputdata` tree on CADES Baseline or Perlmutter. Those source locations are
unverified; check them first. CIME's `check_input_data` doesn't know about
these files, because they are only named in the `metdata_bypass` namelist
entry.

### 2b. Model input files (CIME can fetch these)

Easiest route: create a throwaway transient case, which references the
superset of files (1850 surface data, land-use timeseries, domain, parameter
files), and let CIME download what's missing:

```bash
cd ~/E3SM/cime/scripts
./create_newcase --case /lustre/scratch5/$USER/E3SM/e3sm_cases/stage_f09 \
    --mach chicoma-cpu --compset ICB20TRCNPRDCTCBC --res f09_f09 \
    --project t26_ngee_arctic
cd /lustre/scratch5/$USER/E3SM/e3sm_cases/stage_f09
./case.setup
./check_input_data --download
```

This only works if the front-end can reach the E3SM inputdata server. If it
can't, copy the files over from another machine.

In the IM1 checkout, the files OLMT will open are:

```
share/domains/domain.lnd.fv0.9x1.25_gx1v6.090309.nc
lnd/clm2/surfdata_map/surfdata_0.9x1.25_simyr1850_c180306.nc
lnd/clm2/surfdata_map/landuse.timeseries_0.9x1.25_hist_simyr1850-2015_c180306.nc
```

Your `~/E3SM` may default to different files. To confirm, check
`CaseDocs/lnd_in` in the throwaway case for `fatmlndfrc`, `fsurdat`, and
`flanduse_timeseries`.

### 2c. Files OLMT adds to the namelist

For bypass cases OLMT sets these itself (`main.py:1166-1172`). Make sure they
exist:

```
atm/datm7/CO2/fco2_datm_rcp4.5_1765-2500_c130312.nc
atm/cam/chem/trop_mozart_aero/aero/aerosoldep_rcp4.5_monthly_1849-2104_1.9x2.5_c100402.nc
```

Once staged, delete the throwaway case directory.

## Step 3 — Configure

`config_files/global_1deg_chicoma.cfg`:

```ini
[machine]
machine_name = chicoma-cpu
modelroot = ${HOME}/E3SM
#project = t26_ngee_arctic
walltime = 16

[simulation]
runtype = latlon_bbox
name = global
lat_bounds = -90,90
lon_bounds = -180,180
res = f09_f09
numproc = 1280
mettype = gswp3
use_cpl_bypass = True

[biogeochemistry]
nutrients = CNP
nutrient_comp = RD
soil_decomp = CTC

[run_lengths]
nyears_ad = 200
nyears_final = 400
nyears_trans = 164
trans_startyear = 1850
resubmit_years = 100
```

(The comments in the real file are omitted here.)

Notes on the choices:

- **`numproc = 1280`** is 10 full nodes at 128 MPI tasks each. A global f09 run
  has far more land gridcells than that, so it is well under the
  gridcells-per-task limit. Use multiples of 128.
- **`walltime = 16`** is in hours. OLMT's default (24 h) is more than the
  `standard` queue allows.
- **`resubmit_years = 100`** is a placeholder. Replace it using the smoke test
  ([Step 5](#step-5--choose-resubmit_years)).
- **`modelroot`** is required: OLMT has no Chicoma default. Use `${HOME}`, not
  `~`. `load_config` expands environment variables but not `~`.
- **No inline comments.** The config parser doesn't strip them, so
  `walltime = 16  # hours` becomes the string `16  # hours`. Put comments on
  their own lines.
- **Case names** default to `<YYYYMMDD>_global_<compset>[_suffix]`, using the
  date the script runs (`main.py:137`). To get reproducible names, set
  `case_prefix = <something>` under `[simulation]`.
- `config_files/*` is gitignored. To version a modified copy, use `git add -f`.

## Step 4 — Smoke test

The smoke test checks four things in one short run:

- the build works on Chicoma;
- the input data is complete;
- CIME's chained resubmission restarts correctly;
- how many simulated years you get per hour of walltime.

1. Copy the config and edit the copy:
   ```bash
   cp config_files/global_1deg_chicoma.cfg config_files/global_1deg_chicoma_smoketest.cfg
   ```
   ```ini
   [machine]
   walltime = 2

   [simulation]
   case_suffix = smoketest

   [run_lengths]
   nyears_ad = 20
   nyears_final = 0
   nyears_trans = 0
   resubmit_years = 10
   ```
   This creates only the ad spinup case, as two chained 10-year jobs.

2. Run it from a `ch-fe` front-end, in the OLMT checkout. Use `tmux`/`screen`
   if you have one: the E3SM build runs in the foreground and can take a while.
   ```bash
   cd <olmt checkout>
   conda activate OLMT_chicoma
   python elm_olmt.py -c config_files/global_1deg_chicoma_smoketest.cfg
   ```
   Near the end, look for:
   ```
   Splitting 20 years into 2 jobs of 10 years
   Submitted <jobid> from ./case.submit
   ```
   If a case directory with the same name already exists, OLMT stops and asks
   `proceed (p), remove old (r), or exit (x)?` (`main.py:801`).

3. Check the chain:
   ```bash
   squeue -u $USER          # second job shows (Dependency) until the first finishes
   RUN=/lustre/scratch5/$USER/E3SM/e3sm_run/<case>/run
   ls $RUN/*.elm.r.*.nc     # expect ...elm.r.0011-01-01-00000.nc, then ...0021-...
   ```
   - Segment 2 must **continue** from year 11, not start over from year 1. If
     it continued, you'll see a year-21 restart. A cold restart would just
     rewrite year 11.
   - `./xmlquery CONTINUE_RUN` in the case directory should be `TRUE` once
     segment 1 has finished.

4. Measure throughput:
   ```bash
   sacct -j <jobid1>,<jobid2> --format=JobID,Elapsed,State
   ```
   Use segment 2's elapsed time as `T` (hours per 10 years). Startup cost is
   included, which makes the number conservative.

5. Optional: reuse the build. The smoke-test executable can serve the full run,
   because it's the same source, compiler, and bypass flags. Keep its `bld/`
   directory and add this under `[machine]` in the main config:
   ```ini
   exeroot = /lustre/scratch5/${USER}/E3SM/e3sm_run/<smoketest ad case>/bld
   ```
   With `exeroot` set, OLMT marks the build complete instead of rebuilding
   (`main.py:1329`). Otherwise, delete the smoke-test case and run directories
   once you're done.

## Step 5 — Choose `resubmit_years`

Allow about 20% margin under the 16 h limit:

```
resubmit_years ≈ 0.8 × 16 h × (10 years / T)
```

Each stage is cut into equal segments, using the largest length ≤
`resubmit_years` that divides the stage length:

- **Spinup stages (200 and 400 years):** 20, 40, 50, 100, or 200 all divide
  evenly.
- **Transient (164 years):** the only divisors are 1, 2, 4, 41, 82, and 164.
  Keep `resubmit_years` ≥ 41, or the transient falls back to 4-year jobs.

Segments per stage (jobs × years):

| `resubmit_years` | ad (200) | final (400) | transient (164) | total jobs |
|---|---|---|---|---|
| 40  | 5 × 40  | 10 × 40 | **41 × 4** | 56 |
| 50  | 4 × 50  | 8 × 50  | 4 × 41  | 16 |
| 100 | 2 × 100 | 4 × 100 | 2 × 82  | 8 |
| 200 | 1 × 200 | 2 × 200 | 1 × 164 | 4 |

When the requested length doesn't divide a stage, OLMT prints a `Warning: ...
not divisible` line next to that stage's `Splitting ...` line. **Check those
lines** before walking away.

The transient stage may run slower per simulated year than the spinups
(land-use change, transient CO2, full annual history). Leave extra margin
there, or check its first segment's elapsed time before assuming the rate.

## Step 6 — Launch the full run

```bash
cd <olmt checkout>
conda activate OLMT_chicoma
python elm_olmt.py -c config_files/global_1deg_chicoma.cfg
```

OLMT creates, sets up, and submits the three cases in order. It builds once,
then:

- submits stage 1 with `case.submit --resubmit-immediate`;
- submits stage 2 with `--prereq <last stage-1 job>`;
- submits stage 3 the same way, depending on stage 2.

With `resubmit_years = 100`, the queue holds 8 jobs at once: 2 + 4 + 2.

The case directories (for the default prefix) are:

```
/lustre/scratch5/$USER/E3SM/e3sm_cases/<YYYYMMDD>_global_ICB1850CNRDCTCBC_ad_spinup
/lustre/scratch5/$USER/E3SM/e3sm_cases/<YYYYMMDD>_global_ICB1850CNPRDCTCBC
/lustre/scratch5/$USER/E3SM/e3sm_cases/<YYYYMMDD>_global_ICB20TRCNPRDCTCBC
```

## Monitoring

```bash
squeue -u $USER                                   # running and dependency-held jobs
sacct -u $USER -S <date> --format=JobID,JobName,Elapsed,State
cat <casedir>/CaseStatus                          # CIME's per-case event log
./xmlquery STOP_N,REST_N,RESUBMIT,CONTINUE_RUN    # run from <casedir>
ls -t /lustre/scratch5/$USER/E3SM/e3sm_run/<case>/run/*.elm.r.*.nc | head -3
```

`RESUBMIT` counts down as segments complete. In the spinup run directories,
`*.elm.h0.*`/`*.elm.h1.*` files show up every 20 model years.

## How stage segmenting works

This applies to single regional or global cases submitted through
`./case.submit` on Slurm machines. It is implemented in `submit_case()` in
`main.py:1569-1585`; multi-site and ensemble runs keep their own OLMT-managed
segment scripts.

1. `cime_resubmit_stop_n(run_n, resubmit_years)` (`main.py:43`) returns the
   largest `STOP_N` ≤ `resubmit_years` that divides `run_n`. CIME repeats a
   fixed `STOP_N`, so OLMT can't give the last segment a different length. If
   that forces a shorter segment than requested, OLMT prints a warning. If
   `resubmit_years` is 0 or ≥ `run_n`, nothing changes.
2. OLMT sets `STOP_N`, sets `RESUBMIT = run_n/STOP_N − 1`, and changes `REST_N`
   to `STOP_N` unless the existing `REST_N` already divides it. Regional and
   global cases start with `REST_N = 20` (`main.py:1052-1053`), so 100-year
   segments keep 20-year restarts, while 82-year segments write one restart at
   the end.
3. `./case.submit --resubmit-immediate [--prereq <id>]` queues every segment at
   once. Each depends on the previous one, and each sets `CONTINUE_RUN=TRUE`
   when it finishes (CIME `env_batch.py`/`case_run.py`). OLMT records the
   **last** job id, which is what the next stage's `--prereq` waits on.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `Machine not detected. Assuming docker` and paths under `/output` | Running a version of OLMT without the Chicoma name fix, or a typo in `machine_name`. Use `chicoma-cpu`, or `auto` on a `ch-fe` node. |
| Job rejected or stuck pending with a walltime/QOS reason | `walltime` > 16. Set `walltime = 16` or less. |
| A segment fails; later jobs sit in `(DependencyNeverSatisfied)` | Expected Slurm behavior. `scancel` the held jobs, including later stages, and fix the cause. In the failed case directory, set `CONTINUE_RUN=TRUE` (unless it was the first segment) and `RESUBMIT` = remaining segments − 1, then run `./case.submit --resubmit-immediate`. Resubmit later stages with `./case.submit --prereq <last job id> --resubmit-immediate`; their `RESUBMIT` hasn't been consumed yet. |
| Segment ran out of walltime | `resubmit_years` too large. The run continues from the last restart, which falls on a `REST_N` boundary (see `rpointer.*` in the run directory). Set `CONTINUE_RUN=TRUE` and choose `STOP_N`/`RESUBMIT` so the remaining years end **exactly** at the stage's last year. The next stage's `finidat` points at that year's restart. Then resubmit as above. |
| Failure in setup opening `domain`/`surfdata`/`landuse` files | Inputs not staged ([Step 2b](#2b-model-input-files-cime-can-fetch-these)). |
| Model aborts reading forcing at startup | `cpl_bypass_full` missing or incomplete ([Step 2a](#2a-gswp3-bypass-forcing-not-fetched-by-cime)). |
| `create_newcase` fails on compset | Your `~/E3SM` lacks the ICB compsets ([Prerequisites](#prerequisites)). |
| `walltime = 16  # hours` style errors | Inline comments in the config; move them to their own line. |

## Known gaps & caveats

- **Not yet run end-to-end on Chicoma.** The chained-resubmit path relies on
  CIME behavior that was read from the IM1 CIME source, not exercised on this
  machine: `--resubmit-immediate` + `--prereq`, and `CONTINUE_RUN` being set
  on completion. The smoke test exists to confirm it.
- **Throughput is unknown.** No Chicoma timing data exists for this
  configuration. Size `resubmit_years` from the smoke test, not from this
  guide.
- **Job-id parsing.** OLMT takes the last number in `case.submit`'s output as
  the job id (`main.py:27-41`). CIME's last line is
  `Submitted job case.run with id <last segment>`. Short-term archiving is off
  (`DOUT_S=FALSE`, `main.py:1014`), so no archive job should be printed after
  it. Confirm in the smoke-test output that the stage-2 prereq is the *last*
  stage-1 job.
- **GSWP3 bypass data source.** Where to copy `cpl_bypass_full` from hasn't
  been confirmed, and nothing in OLMT checks that the zone files cover
  1901–2014. OLMT assumes that range for any reanalysis without a specific
  override (`main.py:929-930`).
- **Default input file names** listed in Step 2 come from the IM1 checkout;
  `~/E3SM` may differ.
- **PIO type.** OLMT forces `PIO_TYPENAME=netcdf` only on mac/CADES/linux
  (`main.py:1064-1065`). On Chicoma the CIME default (likely pnetcdf) is used.
  It's untested here; if output writing fails, try
  `./xmlchange PIO_TYPENAME=netcdf`.
- **Python environment.** `conda_envs/OLMT_chicoma.yml` has been dry-run
  solved for linux-64 (Python 3.11) but not yet installed or used on Chicoma.
  Python 3.11 was chosen to avoid the `SafeConfigParser` failure; other CIME
  scripts in an older checkout could still hit unrelated problems. Other
  packages are unpinned, so it resolves to NumPy 2.x. The code on this guide's path
  has no NumPy-2-removed aliases, but `metdata_tools/site/data_to_elmbypass.py`
  still uses `np.NaN`.
- **GUI.** Selecting a machine in `GUI_experimental.py` currently fails for all
  machines (`GUI_experimental.py:967` unpacks 6 values from a 7-value return),
  so use the config file route described here.
