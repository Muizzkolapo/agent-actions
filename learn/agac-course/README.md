# agac course

Jupyter notebooks that teach agac (Agent Actions) v5.1.0, from the first workflow to every
advanced feature. Start with `notebooks/00_start_here.ipynb`. Every notebook runs offline:
no API key and no network are needed after the setup.

## Set up

Run these commands from this folder (`learn/agac-course`). You need Python 3.11 or later.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/jupyter lab notebooks/
```

The environment holds the released `agent-actions==5.1.0` from PyPI, not the code of this
repository, so the course always teaches the same agac. Notebook 00 checks the version and runs
the starter project's 58 tests; if they pass, the course runs on your machine.

### With mise (one command)

If you use [mise](https://mise.jdx.dev), run these in this folder:

```bash
mise trust     # once: let mise read mise.toml
mise start     # installs Python 3.11, .venv and the course kernel the first time, then opens notebook 00
```

Later starts skip the set-up. `mise run check` checks the course; `mise run build` runs every
notebook again (about 30 minutes).

### With your own Jupyter (for example Anaconda)

The notebooks ask for the kernel named `python3`. In another Jupyter, that name means that
Jupyter's own Python, which has no agac, so the first cell fails. Point `python3` at the course
environment for this launch only:

```bash
/opt/anaconda3/bin/python --version          # must be 3.11 or later
/opt/anaconda3/bin/python -m venv .venv      # once
.venv/bin/pip install -r requirements.txt    # once
.venv/bin/python -m ipykernel install --prefix .venv --name python3 --display-name "Python 3 (agac course)"   # once
JUPYTER_PATH="$PWD/.venv/share/jupyter" /opt/anaconda3/bin/jupyter lab notebooks/00_start_here.ipynb          # each time
```

The kernel name at the top right then reads "Python 3 (agac course)", and the first cell prints
`Course ready. Agent Actions CLI v5.1.0`. Anaconda's own `python3` kernel stays the same for
your other work, because `JUPYTER_PATH` applies only to this launch.

## Folders

| Path | What it holds |
|---|---|
| `notebooks/` | The notebooks, with their outputs. Open these |
| `src/` | The source of each notebook, in Markdown (`tools/build.py` turns it into a notebook) |
| `course_helpers/` | The Python helpers the notebooks import: run `agac`, show files, draw diagrams, a local model server |
| `course_data/` | The 24 tickets of the running example, their correct labels and the team policy |
| `glossary/` | The terms each notebook defines |
| `work/` | The projects the notebooks write when they run (not kept in git) |
| `build/figures/` | Each figure as a PNG, written by the build (not kept in git) |
| `PLAN.md` | The plan: sources, asks, the feature catalog, decisions, notebook list, mistakes found |
| `HOW_THIS_WAS_MADE.md` | What was done to make the course, step by step, with the checks and the limits |
| `prompts/` | Your request and every prompt given to the research and author agents, word for word |
| `STYLE.md` | How a notebook is written |

## Build and check

```bash
.venv/bin/python tools/build.py            # run and save every notebook, each in a fresh kernel
.venv/bin/python tools/build.py 03 07      # only notebooks 03 and 07
.venv/bin/python tools/check_course.py     # errors, cell lengths, feature asks, terms, notes cells
```

Notebooks 02, 18, 22, 23 and 27 read the agent-actions repository (its docs, examples or plugin files) when they run. You can open and read every notebook from this folder alone. To rebuild those five, keep this folder at `learn/agac-course/` inside a checkout of the repository.

The build keeps the `✍️ My notes` cell of each notebook. If you changed a notebook by hand, the
build copies it to `notebooks/.backup/` and stops; add `--force` to rebuild it anyway.
