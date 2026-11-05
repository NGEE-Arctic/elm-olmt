# Running a global case against reanalysis data with coupler bypass

This repo has no wiki mirror and no single existing guide for this workflow —
`README.md` points to an external wiki page, and
`metdata_tools/global_bypass/README` is a two-line compile/run note. This
document reconstructs the workflow from the code and config examples that
exist in this checkout, with file:line references for every claim. A
dedicated [Known gaps & caveats](#known-gaps--caveats) section at the end
lists everything that could **not** be confirmed from this repo (e.g.
anything that lives in ELM's own Fortran source, which isn't checked into
`elm-olmt`) — don't treat those as settled facts.

## Overview

"Coupler bypass" (`cpl_bypass`) lets ELM read atmospheric forcing directly
from pre-processed NetCDF files instead of going through DATM's normal
stream-file machinery. The workflow has two independent halves:

1. **Offline, one-time, manual preprocessing**: a standalone MPI Fortran tool
   in `metdata_tools/global_bypass/` converts raw reanalysis data (e.g.
   CRUJRA/TRENDY) into the zone-file format ELM's bypass reader expects,
   writing them into a directory conventionally named `cpl_bypass_full`.
2. **An OLMT run script or `.cfg` file** that sets `use_cpl_bypass = True`,
   a `mettype`, and a `metdir` pointing at that `cpl_bypass_full` directory,
   plus a CIME `res` for the domain/surface grid and lat/lon bounds for a
   global or regional extent.

Domain/surface files and met forcing are resolved by two **independent**
subsystems in this codebase — `res` drives domain/surface via CIME defaults,
while `mettype`/`metdir` drives the atmospheric forcing. Nothing checks that
the two are spatially or resolution-compatible (see gaps below).

## Step 1 — Preprocess reanalysis data into zone files

Tool: `metdata_tools/global_bypass/makezones_reanalysis.f90`, built and run
per the two-line `metdata_tools/global_bypass/README`:

```
mpif90 makezones_reanalysis.f90 -I$NETCDF_PATH/include -L$NETCDF_PATH/lib -lnetcdff -lnetcdf
```

and submitted via `metdata_tools/global_bypass/makezones.pbs`:

```bash
workdir=/projects/hpcl-cli185/world-shared/e3sm/inputdata/atm/datm7/atm_forcing.CRUJRA_trendy_2026/cpl_bypass_full
cd "${workdir}"
srun -n 7 ./makezones_reanalysis.exe
```

Everything the tool needs is hard-coded as Fortran source constants (there
are no command-line arguments) — `inputdir`, `outdir`, `myforcing`,
`startyear`/`endyear`, and `res` (timestep in hours) are set directly in the
source (`makezones_reanalysis.f90:43-51`) and must be edited/recompiled per
dataset:

```fortran
inputdir = '/projects/hpcl-cli185/proj-shared/xyk/TRENDY2026/processed_inputdata/metdata'
outdir   = '/projects/hpcl-cli185/world-shared/e3sm/inputdata/atm/datm7/atm_forcing.CRUJRA_trendy_2026/cpl_bypass_full'
myforcing = 'elmforc.TRENDY.c2026_0.5x0.5'
startyear = 1901
endyear   = 2025
res       = 6      !Timestep in hours
```

Key facts about what it reads and writes:

- **Input grid**: a regular 720×360 (0.5°×0.5°) global lon/lat grid
  (`real data_in(720,360,1460)`, `real longxy(720,360), latixy(720,360)` at
  `makezones_reanalysis.f90:21,24`). Input files are read per-year from
  `<inputdir>/<myforcing>.PREC.<year>.nc`, `.Solr.<year>.nc`, and
  `.TPQWL.<year>.nc` (`makezones_reanalysis.f90:108-110,125`), each
  containing `LONGXY`/`LATIXY` plus one of the met variables.
- **Variables processed**: `PRECTmms, FSDS, TBOT, QBOT, FLDS, PSRF, WIND`
  (`makezones_reanalysis.f90:85-91`) — a 7-variable loop (`v=1,7`); an 8th
  slot (`VWIND`) exists in the data-range tables but is commented out of the
  active list.
- **Output file naming**: one file per variable per zone,
  `<outdir>/<myforcing>_<VAR>_<startyear>-<endyear>_z<NN>.nc`
  (`makezones_reanalysis.f90:168-170`), e.g.
  `elmforc.TRENDY.c2026_0.5x0.5_PRECTmms_1901-2025_z01.nc`. Each file has
  dims `n` (valid gridcells in that zone) and `DTIME`, variables
  `DTIME`/`LONGXY`/`LATIXY` plus the met variable itself packed as
  `NF90_SHORT` with `add_offset`/`scale_factor` (lines 171-194).
- **Output directory naming is load-bearing**: the tool's own `outdir`
  literally ends in `cpl_bypass_full` (line 45), matching the convention
  OLMT's Python side expects (see Step 2).
- A diagnostic `zone_mappings.txt` is written by rank 0
  (`makezones_reanalysis.f90:80,152-154`) recording lon/lat/zone/count for
  each valid gridcell — this is for human inspection only; no other code in
  this repo reads it back.

A companion tool, `makezones_cpl.f90`, serves a different purpose: instead of
ingesting external reanalysis, it ingests **coupler history output from a
prior fully-coupled E3SM run** (native unstructured `ne30` grid, 48602
gridcells; `makezones_cpl.f90:24,29,156,163`) to rebuild a `cpl_bypass_full`
dataset consistent with that coupled run's climate. It genuinely exercises
all 24 longitude zones (`do z=1,24` at `makezones_cpl.f90:81`, 30°-wide bands
tested at line 166), unlike the active reanalysis-variant configuration (see
gaps below).

## Step 2 — Configure and run OLMT against the zone files

### Config example (`config_files/BGC_site.cfg`)

```ini
[simulation]
res = hcru_hcru
mettype = crujra
metdir = %(inputdata)s/atm/datm7/atm_forcing.CRUJRA_trendy_2025/cpl_bypass_full/
use_cpl_bypass = True
runtype = latlon_bbox
lon_bounds = -180,180
lat_bounds = -90,90
```

### Runscript example (`runscripts/run_trendy.py:22-56`)

```python
runtype = 'latlon_bbox'
mettype = 'crujra'
lat_bounds = [-90,90]
lon_bounds = [-180,180]
res = 'f09_f09'            #Resolution of global files to use/extract from
use_cpl_bypass = True       #Coupler bypass for meteorology

case_options={}
case_options['metdir'] = '/gpfs/wolf2/cades/cli185/world-shared/e3sm/inputdata/atm/datm7/atm_forcing.CRUJRA_trendy_2023/cpl_bypass_full'
```

Both examples set `metdir` **explicitly**, pointing straight at a
`cpl_bypass_full` directory — not relying on `mettype` alone. That's required
for `crujra`: `metinfo.txt` only has entries for `gswp3` and `era5`, with no
`crujra:` line, so the automatic `metinfo.txt` lookup path (next section)
can't resolve it.

### How `use_cpl_bypass` and `metdir`/`mettype` actually flow through the code

1. **`elm_olmt.py:240`**: `use_cpl_bypass = cfg['simulation'].get('use_cpl_bypass', True)`.
2. **`elm_olmt.py:429-433`**: this directly picks the CIME compset prefix —
   `'ICB'` if bypass, else `'I'` — and, only when bypass is *off*, decides
   whether a DATM+reanalysis run gets split into two dependent cases
   (`twophase`):
   ```python
   compset_type = "I"
   if (use_cpl_bypass):
       compset_type = 'ICB'
   elif ((mettype != 'site' or 'PR-LUQ' in sites) and nyears_trans != 0):
       twophase = True       # if using DATM and reanalysis, split into 2 cases
   ```
3. Case objects are built as `model_ELM.ELMcase(res=res, ...)`
   (`elm_olmt.py:529` passes `use_cpl_bypass` through). `create_case()` runs
   CIME's `create_newcase --res <res> --compset ICB...`, which resolves
   CIME's own default domain/surface files for that resolution — this is a
   separate mechanism from forcing resolution.
4. **`ELMcase.is_bypass()`** (`model_ELM/main.py:444-449`) is the actual
   switch most downstream logic checks — it detects bypass purely from the
   compset string (`'CBCN'`, `'ICB'`, or `'CLM45CB'` substrings), not from a
   stored boolean:
   ```python
   def is_bypass(self):
       if ('CBCN' in self.compset or 'ICB' in self.compset or 'CLM45CB' in self.compset):
           return True
       else:
           return False
   ```
5. **`ELMcase.get_forcing(mettype, metdir)`** (`model_ELM/main.py:400-442`)
   resolves `self.forcing`/`self.metdir`. Two paths:
   - If `metdir` is passed explicitly (as in both examples above), it's used
     as-is — **no** `/cpl_bypass_full` suffix is appended (lines 430-439).
   - If only `mettype` is given, OLMT looks it up in `metinfo.txt`
     (`main.py:416-422`), then — only in this auto-resolve path, and only if
     `is_bypass()` is true and the forcing isn't `'site'` — appends
     `/cpl_bypass_full` itself (`main.py:428-429`):
     ```python
     if (self.is_bypass() and not 'site' in self.forcing):
         self.metdir = self.metdir+'/cpl_bypass_full'
     ```
6. **`get_metdata_year_range()`** (`model_ELM/main.py:891-932`) sets the met
   start/end years. For non-site forcing this is a **hard-coded heuristic**
   keyed on substrings of `self.forcing`, not read from the zone files
   themselves:
   ```python
   self.met_startyear = 1901
   self.met_endyear   = 2014
   if ('daymet' in self.forcing): self.met_startyear = 1980
   if ('gfdl' in self.forcing): self.met_startyear = 1951
   if ('Qian' in self.forcing): self.met_startyear = 1948
   if ('era5' in self.forcing): self.met_endyear = 2023
   if ('crujra' in self.forcing): self.met_endyear = 2022
   if ('isimip' in self.forcing): self.met_startyear = 1951
   ```
7. **Domain/surface subsetting**: `setup_domain_surfdata()` →
   `makepointdata()` subsets CIME's default global domain/surface NetCDFs
   down to `lat_bounds`/`lon_bounds` — entirely independent of the met zone
   files.
8. **Namelist customization** (`model_ELM/main.py:1151-1159`) — the only
   bypass-specific namelist variables OLMT writes:
   ```python
   if (self.is_bypass()):
       self.customize_namelist(variable='metdata_type', value="'"+self.forcing+"'")
       self.customize_namelist(variable='metdata_bypass', value="'"+self.metdir+"'")
       if (not 'co2_file' in self.case_options):
           self.customize_namelist(variable='co2_file', value="'"+self.inputdata_path+
                   "/atm/datm7/CO2/fco2_datm_rcp4.5_1765-2500_c130312.nc'")
       self.customize_namelist(variable='aero_file', value="'"+self.inputdata_path+"/atm/cam/chem/"
               +"trop_mozart_aero/aero/aerosoldep_rcp4.5_monthly_1849-2104_1.9x2.5_c100402.nc'")
   ```
   `metdata_bypass` is the directory path ELM's compiled bypass reader uses
   to find the zone files at runtime; `metdata_type` is a string tag (e.g.
   `'crujra'`). Any other `case_options` entry not in the namelist exclude
   list (`main.py:1162-1174`) is passed straight through into `user_nl_elm`
   as a generic namelist variable.
9. **Build step** (`model_ELM/main.py:1227-1232`): for bypass cases, OLMT
   patches `Macros.make`/`Macros.cmake` to append `-DCPL_BYPASS` to
   `CPPDEFS` before building.
10. **DATM stream customization is skipped entirely for bypass cases**
    (`model_ELM/main.py:1369`):
    ```python
    if (not self.is_bypass() and not 'default' in self.forcing):
        self.modify_datm_streamfiles()
    ```
11. At model runtime, the compiled ELM Fortran bypass reader consumes
    `metdata_type` + `metdata_bypass` to locate and parse the
    `<prefix>_<VAR>_<start>-<end>_z<NN>.nc` files produced in Step 1. **That
    reader lives in ELM's own Fortran source, not in this repo** — this link
    in the chain can't be verified from `elm-olmt` alone.

## Known gaps & caveats

These are explicitly **not confirmed by this repo** — treat them as open
questions, not facts, until checked against ELM's own source or the actual
dataset in question.

- **The zone-file → ELM-runtime read contract isn't documented or
  implemented anywhere in this repo.** The naming convention
  (`<prefix>_<VAR>_<start>-<end>_z<NN>.nc`) is only inferable from the
  Fortran generator's own output-file construction; the actual consumer
  (ELM's Fortran bypass reader) is external to `elm-olmt`.
- **"24 zones" is not universally true.** It's the general design realized
  in `makezones_cpl.f90` (`do z=1,24`, 30°-wide longitude bands), but the
  *active* TRENDY/CRUJRA configuration in `makezones_reanalysis.f90` only
  loops `do z=1,1` (line 83) with a zone-membership test
  (`lon(i) .ge. -180*z .and. lon(i) .le. 360*z`) that, for `z=1`, covers the
  entire globe — i.e. it currently writes a single global "zone 1" file, not
  24. Don't assume any particular CRUJRA/TRENDY `cpl_bypass_full` dataset was
  actually built with 24 zones without checking its file count.
- **`ng=62482`** (`makezones_reanalysis.f90:35`, also present in
  `makezones_cpl.f90`) is declared and assigned but never used anywhere else
  in either file — unexplained dead code, not a documented grid fact. Don't
  cite it as "the number of global land gridcells."
- **No code anywhere cross-checks that `res` (domain/surface grid) and
  `metdir`/`mettype` (forcing grid) are spatially or resolution
  compatible.** Nothing stops mismatched choices (e.g. `res='f09_f09'` with
  a 0.5° CRUJRA `cpl_bypass_full` dataset); any reconciliation would have to
  happen inside ELM's Fortran bypass reader, which isn't in this repo.
- **The hard-coded met year-range heuristics in `get_metdata_year_range()`
  may be stale.** For example `main.py:926` hard-codes CRUJRA's end year as
  2022, while the active `makezones_reanalysis.f90` TRENDY-2026
  configuration targets `endyear = 2025`. If a given `cpl_bypass_full`
  dataset covers different years than this hard-coded table assumes, OLMT
  will silently use the wrong range.
- **`metinfo.txt` has no `crujra:` entry.** Any CRUJRA/TRENDY global
  cpl_bypass run must supply an explicit `metdir`/`case_options['metdir']` —
  it cannot rely on `mettype='crujra'` alone to resolve a path.
- **Ndep stream-file wiring for bypass cases is not implemented.** The only
  mention of `stream_fldfilename_ndep` anywhere in the repo is a
  commented-out placeholder in `runscripts/run_trendy.py:57`. If you need
  custom Ndep forcing, you'd have to pass it manually via a generic
  `case_options[...]` entry (written straight into `user_nl_elm`), and the
  correct namelist variable name is not validated by this codebase.
- **`examples/2023_hackathon/*.sh`** reference a `global_fullrun.py` driver
  script that no longer exists anywhere in this repo — those examples are
  stale relative to the current `elm_olmt.py`-centric workflow. They're only
  useful as historical evidence for the `cpl_bypass_full` naming convention,
  not as a working invocation path.
- **"zone_mozart" does not appear anywhere in this repo.** The only
  "mozart"-adjacent string is the unrelated `trop_mozart_aero` aerosol
  deposition climatology file path (`main.py:1159`), which has nothing to do
  with met zone files. If that term shows up elsewhere, don't conflate it
  with this workflow without separately verifying it.
