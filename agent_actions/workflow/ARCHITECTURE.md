# Workflow Module Architecture

This document maps the moving parts of `agent_actions/workflow/` — the module that orchestrates action execution, manages state, handles batch lifecycles, and coordinates the processing pipeline.

---

## High-Level Overview

```
agac run -w my_workflow
    │
    ▼
┌──────────────────────────────────────────────────────────┐
│  CLI (cli/run.py)                                        │
│    → load YAML, render templates, build AgentWorkflow    │
└──────────┬───────────────────────────────────────────────┘
           │
           ▼
┌──────────────────────────────────────────────────────────┐
│  AgentWorkflow.__init__ (coordinator.py)                 │
│    1. load_workflow_configs → YAML → action configs       │
│    2. initialize_storage_backend → SQLite                 │
│    3. initialize_services → executor, runner, managers    │
│    4. _reset_retryable_actions or _clear_for_fresh_run    │
└──────────┬───────────────────────────────────────────────┘
           │
           ▼
┌──────────────────────────────────────────────────────────┐
│  _run_workflow_with_context (coordinator.py)              │
│    Compute levels (topological sort)                     │
│    For each level:                                       │
│      For each pending action:                            │
│        → ActionExecutor.execute_action_sync()            │
└──────────┬───────────────────────────────────────────────┘
           │
           ▼
┌──────────────────────────────────────────────────────────┐
│  ActionExecutor (executor.py)                            │
│    1. Limit/input change → invalidate; edit → warn only  │
│    2. Circuit breaker → skip if upstream failed           │
│    3. Skip evaluator → WHERE clause check                │
│    4. _execute_action_run → ActionRunner.run_action()    │
│    5. _resolve_completion_status → COMPLETED / FAILED    │
└──────────┬───────────────────────────────────────────────┘
           │
           ▼
┌──────────────────────────────────────────────────────────┐
│  ActionRunner (runner.py)                                │
│    Initial stage → staging pipeline (input preprocessing)│
│    Standard stage → ProcessingPipeline                   │
└──────────┬───────────────────────────────────────────────┘
           │
           ▼
┌──────────────────────────────────────────────────────────┐
│  ProcessingPipeline (pipeline.py)                        │
│    Batch mode → submit to provider API, return           │
│    Online mode → UnifiedProcessor.process()              │
│                  (see processing/ARCHITECTURE.md)        │
└──────────────────────────────────────────────────────────┘
```

---

## Action Status Lifecycle

Every action has a status that controls what happens on the current run and on re-runs.

```
                     ┌─────────────────────────────────────────────┐
                     │          On re-run (no --fresh)             │
                     │     _reset_retryable_actions()              │
                     │  RETRYABLE_STATUSES → PENDING               │
                     │  except a FAILED action halted by           │
                     │  on_exhausted: raise — see below            │
                     └──────────┬──────────────────────────────────┘
                                │
    ┌───────────────────────────┼───────────────────────────────────┐
    │                           │                                   │
    ▼                           ▼                                   ▼
┌─────────┐  start action  ┌──────────┐  batch detected   ┌───────────────────┐
│ PENDING │───────────────►│ RUNNING  │──────────────────►│ BATCH_SUBMITTED   │
└─────────┘                └──────────┘                    └───────────────────┘
    ▲                         │  │  │                          │
    │ reset_retryable()       │  │  │                     poll │
    │                         │  │  │                          ▼
    │          ┌──────────────┘  │  └───────────┐        ┌──────────────┐
    │          ▼                 ▼               ▼        │CHECKING_BATCH│
    │    ┌──────────┐  ┌─────────────────┐  ┌─────────┐  └──────┬───────┘
    ├────│  FAILED  │  │  COMPLETED_WITH │  │ SKIPPED │         │
    │    └──────────┘  │    _FAILURES    │  └─────────┘         │
    │                  └─────────────────┘       ▲              │
    │                        │                   │              │
    │                        │ (in COMPLETED_    │              │
    │                        │  STATUSES — NOT   ├──────────────┘
    │                        │  retryable)       │
    │                   ┌────┴─────┐             │
    └───────────────────│COMPLETED │─────────────┘
       (only via limit, └──────────┘
        staged input,     (survives re-run)
        --rerun or
        missing output)
```

One transition sits outside the diagram because it is driven by the process
dying rather than by the workflow: on Ctrl-C, SIGTERM or cancellation the
coordinator sweeps `RUNNING`/`CHECKING_BATCH` to `INTERRUPTED` on its way out.
It is terminal and retryable, so the next run resets it to `PENDING` like any
other retryable status — but it is deliberately not `FAILED`: in a status file written
before an action's start recorded its config, the status is all the reset can go by, and
it keeps the checkpointed dispositions of an interrupted action but not of a failed one.

### Status Sets

```
COMPLETED_STATUSES = {COMPLETED, COMPLETED_WITH_FAILURES}
  → "Has valid output, skip on re-run"
  → Used by: is_completed(), coordinator level skip, executor early-exit

TERMINAL_STATUSES = {COMPLETED, FAILED, SKIPPED, COMPLETED_WITH_FAILURES,
                     INTERRUPTED}
  → "Done for this run, regardless of outcome"
  → Used by: is_workflow_complete(), is_workflow_done(), get_pending_actions()

RETRYABLE_STATUSES = {FAILED, SKIPPED, RUNNING, CHECKING_BATCH, INTERRUPTED}
  → "Reset to PENDING on next run"
  → COMPLETED_WITH_FAILURES is NOT retryable (spec 534, 2026-05-31)

MID_PROCESSING_STATUSES = {RUNNING, INTERRUPTED, CHECKING_BATCH}
  → "Died mid-processing; may hold checkpointed SUCCESS dispositions"
  → Used by: _reset_retryable_actions, which with FAILED takes them as stopped
    partway, and keeps what one finished while its config is unchanged
```

### Completion Classification

`executor.py:_resolve_completion_status()` — called after every action run
that returned. An action whose run raised is FAILED without reaching this
classifier, so FAILED there does not imply zero successes:

```
node-level skipped row?  (online: an input file's every record was guard-filtered)
    │
    YES → action holds no record? → SKIPPED
          otherwise clear the row and go on below
    │
node-level passthrough row and no record held?  (batch's spelling) → SKIPPED
    │
get_failed_items() returns failures?  (failed or exhausted: the set `agac retry` selects)
    │
    NO → COMPLETED
    │
    YES → has_successful_items()?
           │
           YES → COMPLETED_WITH_FAILURES
           NO  → FAILED (zero successes = hard failure)
```

The collector writes the skipped row for each input file whose every record the
guard filtered, but the row names the action, so it holds only while the action
holds no record: an action that filters every record of one file and keeps rows
from another completes, and its readers run on those rows. The classifier clears
the row then. Left in place, it would show in `agac dispositions`, and the next run
would read it as a skip from before and run the action again. A reader's input for
the filtered file is then empty, and it stores that file empty in either run mode
(`processing/ARCHITECTURE.md`, the batch write for a file that took no input).

---

## The Execution Loop

### Sequential Mode

```
coordinator.py:_run_workflow_with_context()

for each level in topological order:
    │
    ├── verify_completion_status() for completed actions
    │   (guards against stale DB — resets if output missing)
    │
    ├── filter to pending actions only
    │
    └── for each pending action:
          _run_single_action(action_name)
              │
              ├── ActionExecutor.execute_action_sync()
              │
              └── returns True → STOP (batch submitted)
                  returns False → continue
```

`_run_single_action` returns True ONLY for `BATCH_SUBMITTED`. Even `FAILED` returns False — the circuit breaker in the next level handles cascade.

### Parallel Mode

```
parallel/action_executor.py:execute_level_async()

for each level:
    │
    ├── verify completed actions
    │
    ├── get pending actions
    │
    ├── 1 pending → execute_single_action (no semaphore)
    │   N pending → asyncio.gather(*tasks) with Semaphore
    │               (each task runs in asyncio.to_thread)
    │               a batch action that prepares also takes a slot of
    │               batch_preparation_concurrency first, when the
    │               workflow sets it
    │               an exception a task raised is re-raised once
    │               every task has finished (see below)
    │
    └── check for BATCH_SUBMITTED → pause if found
```

A failure of an action's own work comes back as a failed result: the action is
recorded failed, the circuit breaker skips its readers, and independent branches
carry on, in either mode. An exception that escapes `execute_action_async` never
reached that handler — a store error from `_start_work` or the pre-run
`_count_records_for_action` snapshot, which `_execute_action_run` keeps outside it on
purpose, the count taken before a submitted batch is checked
(`_count_before_the_check`), or from the post-run count (`_count_after_the_run`), taken
before the action is marked complete, online and when a batch is collected. Each marks
the action failed
with that error (`error_message`, and a failed entry in the run history) through
`_record_store_failure` before re-raising it, set running or not, since the store
cannot be asked to hold a failure row. Sequential mode ends the run on it. Parallel mode matches: `gather` collects
it with the other tasks' results, and `_end_level_on` re-raises it after the step's
other actions have finished (an interrupt before an error), setting `in_flight` to
the actions that raised. The coordinator's error handler then sweeps any action
still `running` to failed, recording the run's error on it, and the run exits
non-zero. `agac retry` writes the node-level failure such an action could not store
and re-runs it in full, as for any failure of the action's own.

Important: `asyncio.to_thread` wraps synchronous `run_action()`. Parallel execution is thread-based, not coroutine-based. Different actions overlap on their own threads. Each batch action of a step holds one input file's records while it prepares; the workflow key `batch_preparation_concurrency` limits how many of them prepare at once without holding back the online actions of the step. A store read runs with the cyclic garbage collector paused (`utils.gc_pause`), counted across these threads. Within one online LLM action, records run one at a time unless `record_concurrency` is above 1; then `OnlineLLMStrategy` keeps up to that many in flight on a thread pool of its own.

---

## ActionExecutor — Decision Tree

Every action goes through this decision tree before any code runs:

```
execute_action_sync(action_name)
    │
    ▼
Limits changed since last run? (record/file limit)
    YES → invalidate COMPLETED, reset to PENDING
          and reset every action that reads its output, in any state,
          directly or through other actions (see below)
Staged input changed? (first stage: a staged file added, removed or rewritten)
    YES → reopen it and every completed reader to PENDING, keeping their
          answers; after its walk, records no staged file holds lose their
          dispositions and checkpoints there and at every reader. A reader
          waiting on a batch (or a first stage waiting on its own) is marked
          INPUT_CHANGED_WHILE_IT_WAITED instead
Config edited (prompt, model, schema, guard, context scope,
dependencies)?
    YES → warn, naming the edit and `--rerun`; nothing is reset
    │
    ▼
Already COMPLETED?
    YES → verify output exists
          output missing → reset to PENDING, and what reads it likewise
          output present → skip, return success
          store cannot be read → skip, return success (warns)
    │
    ▼
BATCH_SUBMITTED?
    YES → _handle_batch_check() → poll provider
          collected and marked INPUT_CHANGED_WHILE_IT_WAITED → reopen it and
          its readers, keeping their answers, and run it now: the added and
          changed records go in a new batch
    │
    ▼
Upstream dependency FAILED or SKIPPED?
    YES → _handle_dependency_skip()
          set SKIPPED; if a dependency or version source holds no rows,
          forget its dispositions, checkpoints and batch state and delete
          its stored rows (not under a repair of named records); write
          node-level DISPOSITION_SKIPPED
          (cascade — all downstream will also skip)
    │
    ▼
WHERE clause says skip?
    YES → _handle_action_skip()
          set COMPLETED (not SKIPPED — additive model)
    │
    ▼
_execute_action_run()
    → set RUNNING
    → ActionRunner.run_action()
        walk found no input file (not under a repair)?
        YES → NoInputFilesError → _handle_no_input()
              set SKIPPED, forget and delete its stored rows,
              write node-level DISPOSITION_SKIPPED
              (its readers skip under it, holding nothing)
        walk reached every input file (no file limit stopped it,
        no entry lost, not under a repair)?
        YES → delete the stored files no input maps to
              (a batch action: as it submits)
    → _resolve_completion_status()
```

**A file whose input is gone goes with it.** A reset relies on the re-run writing each
file again, and a file whose input was removed is never written again. So once a walk has
reached every input there is, `process_files` deletes what the action stores under any
name no input it reached maps to: a file's path, or a first stage's or a batch input
file's with a `.json` suffix (`batch_output_name`), each as the store lists it
(`stored_path`: SQLite strips the whitespace around a name and turns a backslash into a
slash, so a name matched as staged would lose the file just written). A
reader's inputs are its upstreams' stored files, so it lets go of what its upstream no
longer holds; the run that walks is the run that submits, so a batch action does it before
anything is collected. A file that failed to process was reached and keeps its rows. A
walk deletes nothing when a file limit stopped it with files left (a file it never opened
keeps what the last run put there, on purpose), when it lost an entry (a directory it
could not list, a file it could not stat, an upstream listing or stored file it could not
read: it cannot say which inputs are gone), or under a repair. A deleted file's batch
state goes before its rows, each file on its own (`_forget_batch_state_of_files_gone`):
its context map by its key's `#` prefix, recorded inputs, no-input mark and recovery
state, then each registry entry once the provider's local record of its batch is
released. The rows always go: a walk does not come back to a file it deleted, and rows
left behind would feed the actions below while the action reads as complete. Batch state
that a failure (or a release that fails) keeps stays, with a warning that names it and
says that `agac clean --all` or `--fresh` removes it; a file whose batch is still owed
keeps its batch state for a collect pass and is marked as taking no input, so that pass
stores it empty. The prefix match (`list_metadata_prefix`,
`delete_metadata_prefix`) is exact and case-sensitive, so `item.json`'s cleanup takes
nothing of `Item.json`. A version merge's walk is
the merged input the correlator hands it (`FileProcessParams.correlated_input`), one entry
per file a version source lists, a file every version holds empty among them as an empty
one, so the merge writes that file empty as any reader would. The merge's other
dependencies, those that are not the versions it merges (`_resolve_dependencies_besides_versions`),
are read from the store in those same files and paired with the merged versions by
`merge_fan_in`, as any fan-in pairs its branches, so a namespace it observes from a
sibling branch reaches it. The versions themselves are correlated by
`version_correlation_id`, not through `merge_fan_in`, so the correlator applies the fan-in's
rule for a folded record itself: a record a version holds no row of because that version's
FILE tool folded it into another row (`folded_sources`, read by `merge.rows_folded_into` for the
version's own folds only, since the field also lists the folds made above every version) is
merged `cascade_skipped` through `merge.consumed_into_another`, and the merge leaves it
`unprocessed` with reason `consumed_into_another_record`. Its input is never stored:
its own target holds its answers, which a re-run carries records from. Nor is it held:
correlation pairs rows within one file, so the correlator reads and correlates each file
once before the walk, to fail the merge before any file is processed, and hands the walk
a `CorrelatedInput` that correlates a file again when the walk looks it up; each version
file is dropped from the store's cache after each read. The correlator
also deletes, before the walk, each stored file of the merge that no version source
lists, under a file limit and a repair too: it lists every file its version sources hold,
so it can tell an input that is gone from one it never opened. The records those files
held lose their dispositions and checkpoints with them, and, unless a repair runs or a
version read was lost, so does every record of the merge that its versions and the
dependencies it reads beside them no longer hold. Correlation runs inside
the executor's handler for the action's run, so a store fault while it reads the versions,
or a version record it cannot align, fails the merge as any failure of its run does: its
readers are skipped and the other branches run on. Only `AllVersionsFilteredError` is
answered differently, by skipping the merge.

**A reset reaches everything that reads it.** A completed action put back to pending
by `--rerun`, because a limit changed, or because its output is gone, is about to
answer everything again. Whatever an action that reads that output holds was computed
from what is being replaced: the answers of a completed one, the batch of one still out,
the records an interrupted or halted one had finished. Left as it is, it ends holding
answers for records that are gone and none for the new ones, while the workflow reports
success. Each reader is reset with it, whatever state it was left in: dispositions,
checkpoint records and batch state are cleared, and a batch still out is given up and
named in a warning, since it was sent the old output. A reader is an action that depends
on it, merges its versions, or only names it in its context scope or prompt, and the
reader of a reader.

An action names, in its context scope, prompt or guard, only what is upstream of it
through `dependencies`: preflight refuses any other name (`find_reads_not_upstream`),
because only those are sure to be on the records the action reads (#1228). So the level
loop, which orders by `dependencies`, the run order, which counts every name in the
context scope or prompt, and this reset agree on what reads what. A reader always sits
in a later level than every action it names, and a failed action skips every action
that names it, which the startup reset puts back to pending with it.

The stores are cleared first, readers and then the action (its own are left where only
its output is gone), and the statuses are written last, all in one write (`ActionStateManager.reopen`). A process that dies before that
write leaves every status as it was and the reason for the reset still readable, so the
next run does all of it again; one that dies after it leaves all of them pending. It is
done when the action is reset and not as each reader is reached, because a batch action
pauses the run and the next process no longer knows which action was reset.

An action stopped partway keeps what it finished whether or not its config differs from
the one its run recorded as it started (`_reset_retryable_actions`); see "A stopped action
keeps what it finished, edited or not". `agac run --rerun <action>` resets it and its
readers the same way as above.

A completed action that carries a node-level failure runs again and leaves its readers
alone. It still holds its rows and its records' dispositions, so it would answer what
failed and carry the rest, and a row it added on that run would not reach a reader that
has completed. Nothing leaves that state behind: every node-level failure is written with
a failed or skipped status, starting work clears node-level rows, and `agac retry` puts an
interrupted retry's snapshot back without the node-level failure of an action that has
completed (#1268). Anything that comes to write one beside a completed status has to
clear it, or reset the readers too.

A store that cannot be read while a completed action is verified leaves it completed, with
a warning. One failed read is no evidence its output changed. Run again, the action would
answer the records it had failed, which no plain run of a completed action does, and a
record that then succeeded would reach nothing reading it: each reader would hold it as
one its upstream never answered, which `agac retry` does not look for.

A run that is repairing records (`agac retry` with records to re-run) acts on no
comparison and resets no reader. It answers only the records it named, so a reset under it clears
every other record's disposition with nothing run to replace them. It warns when it
meets an edited action, one it is about to re-run included, and it keeps the completion stamp it found on each action it
completes, so the next plain run still names the edit; `--rerun` applies it. A retry with no
record to re-run (only a node-level failure, or one resuming a halt) is a plain run for
this purpose.

A repair narrows by record everywhere but at a FILE tool, whose rows may each stand on
every record of its file. A repair naming any record of a file hands that tool the whole
file (every record the guard passes and nothing upstream left failed), and the file's
stored rows are replaced whole, with the dispositions of the rows not written again. The
record limit admits what a run of the same config admits, the named records, and every
record a stored row of the file names by identity, parent or producer; a roll-up's row names
none, so under a limit a repair rolls up what a run would. The gate does the same in a plain
run once it leaves a record of the file to answer that is not quarantined, as in the run
that finishes an interrupted retry. A HITL review is not one: it shows only the records
the repair names, and the rest keep their decisions.

A row the tool writes again as it was stored, in all but what a run mints for a row, is put
back as the stored row, identifiers and all. A row minted an identity no stored row holds, an
expansion's or a roll-up's, is matched to the one stored row of an identity not written again
that holds what it holds, its producers included (its correlation is minted with its identity),
and what collection vouches for it with is moved to the identity put back before it is written.
What every action below the tool holds for the
rest of that file was computed from the rows replaced, and a roll-up's new row is one no
named record leads to. So before the file is written the actions below it in the stored
dependency graph forget every disposition they hold under an identity of the file, except
one built on rows put back unchanged alone (judged by the rows of the file a row names, and
by the file's inputs only for a row naming none of them; a FILE tool below, whose every row
may be computed from the whole file, keeps its rows only where the file is written again as
the rows it held, every one unchanged), and once it is written a repair reaching the
file below answers it as a plain run does: every record whose row changed, and what still
answers carried. A plain run finishing a stopped retry finds those dispositions gone and
answers the file again the same way. What a run mints for a row is never what changed: its
identifiers, `lineage`, `lineage_sources` (the node ids in the lineage of each row it was made
from, minted again for a row an action above keeps) and the history's stamps. A FILE tool below of the
config held writes its file again and puts back what it writes unchanged in the same way,
so what its rows name is forgotten at it alone, and nothing below it is forgotten for the
file above: it decides that when it writes its own file. An online record action puts back
a guard skip holding what its stored row holds (`guard_skips_as_stored`), since the guard
mints the skip row anew each run.

A repair narrows only what holds an answer for every record. It carries what an action
holds for the records it does not name, and an action never run since it was put back to
pending, stopped partway through its records, or completed with its output gone holds no
answer for the ones that run had not reached: narrowed, it completes without them and
nothing runs it again. The run behind a repair executes every action that is not
complete, wherever it sits in the order, so `agac retry` checks every action, not only
those from its starting point. It refuses, before it clears anything, when one is
pending, running, interrupted, stopped while collecting, completed without its output, or
failed by anything but reaching all of its input, and says to run the workflow first.

A failure that reached all of its input (`EVERY_INPUT_FAILED`, or a batch action whose
batches hold an answer or a failure for every record they were sent with a
`source_guid`) is what a repair is for, unless the action still holds a row for a record
that run did not reach — a row with no disposition there, or a filtered or scoped-out
one, which keeps no row. A reset deletes no row, and a run that fails everything writes
none for a file it failed before processing it, so such a row predates the reset and
would be carried for good. A file whose every record failed is written with those
failures after a reset, and keeps no such row.

Not refused either: what an interrupted retry put back to pending, which had finished
before that retry and is resumed by retrying again — the retry stamps each such status
(`REPAIRED_BY`, its manifest's `created_at`) and `reopen` removes the stamp, so one a run
has reset since is refused like any other; an action holding a batch nobody has
collected, and what reads it, which the batch's own refusal decides (`--abandon-in-flight`
gets past it); and a halt the repair does not clear, before its starting point, which
stays halted and refuses to run.

A halt the repair would clear is refused even with an interrupted retry's stamp or a batch
nobody has collected, since a halted action has answered nothing past the halt, and with
its own remedy, since a plain run will not resume it: a retry from the halted action. That
retry names no record unless given `--record` (`_records_this_repair_may_process`), so it
runs the action, and every one after it, in full: the disposition gate carries what each
holds a stored answer for and the rest is asked again, what the halted action answered in
the file it halted in among them. Which actions are halted is read from the failures the
retry plans over, which a dry run reads with an interrupted retry's snapshot put back
(`_halted_among`).

Costs and limits:

- `--rerun` at the top of a long workflow re-answers everything below it. A prompt
  change alone re-answers nothing.
- A limit counts as a change. `--record-limit` on a run resets the actions whose records
  it can reach and their readers, giving up a batch still out below and clearing a halt.
- A reset does not delete stored rows; the re-run replaces them as it writes each file. A
  file whose input is gone is deleted when the walk ends, and a re-run that finds no input
  file at all is skipped and its rows are deleted. Under a file limit that stops the walk,
  a removed input's file is kept with the files the walk did not open; a version merge
  deletes it all the same, before its walk. A file the store fails to write fails the
  action, so the next run writes it instead of the action completing over its old rows.
  A file in which the re-run answered nothing and something failed is still written, with
  its failures, where the action no longer calls what it stored answered, as after any
  reset; elsewhere such a file is left as stored (processing/ARCHITECTURE.md).
  A re-run that is interrupted and resumed can serve the old row for a record it had
  already answered again (#1226).
- A retry clears the checkpoint records of every action it re-runs, so one that resumes a
  halt asks again what the halted action answered in the file it halted in, which was never
  stored, and after a `--rerun` carries, for a record the halted run had answered, the row
  stored before it.
- A retry starting past a halted action is not refused, though its range may read it. Such
  a reader is skipped, since the halt refuses to run, and the retry exits 1. The failures
  it cleared there are put back unrepaired, and a retry that resumes the halt repairs them.


---

## Config Pipeline: YAML → Action Configs

```
agent_config/{workflow}.yml
    │
    ▼
ConfigRenderingService.render_and_load_config()
    → Jinja2 template rendering (env vars, includes)
    → yaml.safe_load()
    │
    ▼
ConfigManager.load_configs()
    │
    ├── get_user_agents()
    │     └── ActionExpander.expand_actions_to_agents()
    │           ├── Loop expansion: versions: {range: [1,2,3]}
    │           │   → creates action_1, action_2, action_3
    │           ├── Guard normalization
    │           ├── Schema compilation
    │           └── Tool/HITL kind detection
    │
    ├── merge_agent_configs()
    │     └── Each action merged onto DefaultAgentConfig
    │         Priority: action > vendors: > workflow defaults > project defaults
    │
    └── determine_execution_order()
          ├── Normalize context_scope field references
          ├── Infer dependencies from field references
          ├── Build dependency graph
          └── Topological sort → execution_order
```

### Defaults Merging Priority

```
1. Action-level config (from YAML actions: section)
2. Settings of the action's vendor: api_key, base_url, vendor_params
   (from agent_actions.yml vendors:)
3. Workflow-level defaults (from YAML defaults: section)
4. Project-level defaults (from agent_actions.yml default_agent_config)
5. Framework defaults (from DefaultAgentConfig / SIMPLE_CONFIG_FIELDS)
```

Simple fields: direct override. The `api_key` of `vendors:` applies only when the action's `base_url` is the one of `vendors:`, or when neither has one. `vendor_params`: key by key. `chunk_config`: deep merge. `context_scope`: deep merge with defaults.

---

## ProcessingPipeline — The Fork Point

`pipeline.py:_process_by_strategy()` is where online and batch paths diverge:

```
_process_by_strategy(data, file_path, ...)
    │
    ├── Load source_data from SQLite (if available)
    ├── Apply record_limit
    ├── Build shared pipeline context
    │
    ▼
run_mode == BATCH and not tool/HITL?
    │
    YES → _handle_batch_generation()
    │       ├── BatchTaskPreparator.prepare_tasks()
    │       ├── BatchSubmissionService.submit_batch_job()
    │       └── Write placeholder JSON + registry
    │
    NO → Build ProcessingContext
         ├── target_relative_path = the name save_main_output stores the file under
         ├── _select_strategy()
         │     ├── FILE + tool → FileToolStrategy
         │     ├── FILE + HITL → HITLStrategy
         │     └── else → OnlineLLMStrategy
         │
         ├── FILE mode:
         │     apply_context_scope_for_records() → filtered + skipped
         │     raw_records = data minus the positions skipped named
         │     UnifiedProcessor.process(filtered, raw_records=raw_records)
         │       (the two must stay paired position-for-position —
         │        prefilter_by_guard refuses a length mismatch)
         │
         └── RECORD mode:
               UnifiedProcessor.process(data)
         │
         ▼
    stats.terminal_failure()         ← nothing succeeded: raise without writing,
                                       unless a reset took back the answers
                                       stored for the file (stored_answers_stand);
                                       context.failure_not_stored is raised in its
                                       place when set
    output_handler.save_main_output()
    write_dispositions(context.kept_dispositions)   ← only after the file
    clear_checkpoint_records(action, target_relative_path)
    raise context.failure_not_stored, if any  ← the store refused a record's
                                                failure: fatal to the action
    raise the terminal failure held back for the write, if any
```

---

## Batch Lifecycle

```
Run 1: Submit
  _handle_batch_generation()
    → submit_batch_job() → provider API (OpenAI/Anthropic batch)
    → store the context map and recorded inputs (only once the provider
      has taken the batch)
    → write .batch_registry.json
    → DISPOSITION_DEFERRED for every record sent, DISPOSITION_FILTERED for
      every record the guard filtered (sent nothing, so known already)
    → action status → BATCH_SUBMITTED
    → workflow pauses
    A batch the provider refuses fails the action once every file has
    been walked, whatever the other files sent: completed on their
    batches, it would never send this one again. The reset after it
    keeps the records the action had answered while its config is
    unchanged, as after any failure.

Run 2: Poll
  _handle_batch_check()
    → CHECKING_BATCH
    → BatchLifecycleManager.handle_batch_agent()
        │
        ├── get_registry_status()
        │     reads .batch_registry.json
        │
        ├── "completed" → process_all_batch_results()
        │     → skip each entry already collected (collected_at): its
        │       results are written, and a later run may have written
        │       the file again since
        │     → leave unread a finished entry the provider cannot be
        │       asked about; the action then returns "in_progress",
        │       and the next run reads it. One the provider reports
        │       ended or does not know has its records marked failed
        │     → mark failed the records of an entry the poll found failed
        │       or cancelled before it finished, and stamp it collected:
        │       owed nothing, it rolls up with collected entries. One whose
        │       records cannot be reached is left unread, as is a finished
        │       one, and the next run marks them
        │     → retrieve results from provider
        │     → reconcile (expected - received = missing)
        │     → recovery state machine (retry → repair → finalize)
        │     → write output + dispositions
        │
        ├── "in_progress" / "partial_failed" → poll provider APIs
        │     all done? → process, as above
        │     not done? → return "in_progress" → BATCH_SUBMITTED again
        │     A failed entry reads "partial_failed" until a pass marks
        │     its records failed. An entry not ended reads "in_progress",
        │     one holding a status outside BatchStatus included: every
        │     client maps its provider's statuses into BatchStatus, and
        │     takes one it does not know as in_progress
        │
        └── "cancelled" (every entry, none collected) → return error

  An ordinary error raised in the poll or the pass is not caught here: the
  executor writes the node-level FAILED row every action failure leaves, keeps
  CHECKING_BATCH and re-raises, and the workflow handler fails the action. Its
  finished batch stays in the registry uncollected, so the next run pauses on it
  and collects it, and `agac retry` finds the failure and refuses to clear the
  batch until it has been collected.

Run N: Resume (if recovery submitted)
  Same poll path — recovery batches are registered in .batch_registry.json
  with recovery_type and parent_file_name. Processed like original batches.
```

---

## Service Initialization Order

`initialize_services()` creates objects in strict dependency order:

```
1. ActionRunner          ← DI container, tool discovery
2. BatchClientResolver   ← resolves provider SDK by vendor name
3. BatchContextManager   ← context map persistence
4. BatchJobManager       ← registry manager factory
5. BatchProcessingService← orchestrates result processing
6. VersionOutputCorrelator← version/loop input correlation
7. ActionStateManager    ← .agent_status.json persistence
8. SkipEvaluator         ← action skip strategies (none registered)
9. BatchLifecycleManager ← polling + processing lifecycle
10. ActionOutputManager   ← previous output loading
11. ActionExecutor        ← bundles all above + console
12. ActionLevelOrchestrator ← topological sort + parallel dispatch
13. ManifestManager       ← .manifest.json for external tools
```

---

## State Persistence

| What | Where | Format | Written when |
|------|-------|--------|-------------|
| Action status | `agent_io/.agent_status.json` | JSON dict | Every `update_status()` call |
| Record dispositions | `agent_io/store/{name}.db` | SQLite table | At checkpoint and collection; online, SUCCESS and PASSTHROUGH after the file |
| Checkpoint records | `agent_io/store/{name}.db` | SQLite table | Per-record during invocation |
| Target output | `agent_io/store/{name}.db` + `agent_io/target/` | SQLite + JSON file | After `save_main_output` |
| Batch registry | `agent_io/target/{action}/batch/.batch_registry.json` | JSON | After batch submit |
| Recovery state | `agent_io/target/{action}/batch/.recovery_state_{file}.json` | JSON | Between retry/repair rounds |
| Prompt traces | `agent_io/store/{name}.db` | SQLite table | During collection |

---

## Invariants and Caveats — What Breaks If You Change Things

### Initialization order is load-bearing

```
Storage backend MUST initialize before services.
    Why: 6 of the 14 services take storage_backend as a constructor arg.
    If you defer storage init, those services get None → silent no-ops
    or NoneType crashes at runtime.

_reset_retryable_actions MUST run after services init, before execution.
    Why: it queries ActionStateManager (needs status file loaded) and
    calls storage_backend.clear_disposition (needs DB connection).
    If you move it before services init → AttributeError on state_manager.

A read-only load MUST skip it entirely (AgentWorkflow(read_only=True)).
    Why: dispositions, schema and retry only inspect persisted state.
    Resetting first destroys the rows they read — retry queries the
    disposition table after construction, so it finds nothing to retry.
```

### A deliberate halt is not a retryable failure

An action that failed because an `on_exhausted: raise` policy fired is marked
with `HALTED_ON_EXHAUSTED` in its node-level disposition's `detail`, set from
the policy every exhaustion site attaches to the exception it raises (see
`errors.exhaustion_halt`). The failure
is deterministic, so re-running it costs the same and ends the same way.

Two mechanisms keep it halted, because either alone is insufficient:

- `_reset_retryable_actions` excludes marked actions, so the status and the
  dispositions survive as evidence.
- `execute_action` refuses to run one. The status alone gates nothing: there is
  no FAILED branch, and the sequential run loop selects on `not is_completed`.
  (The parallel loop selects on `get_pending_actions`, which already excludes
  every terminal status, so there the exclusion alone would do.)

`agac retry` from the halted action clears the node-level disposition and runs it in
full, and `--fresh` clears everything, so both remain working resume paths. The batch
collect pass collects every finished file before it raises the halt, so the halted action
holds no finished batch uncollected for `retry` to refuse over. A retry that
would clear the halt while narrowed to the records it names is refused: it would complete
the action without the records past the halt.

The same `detail` marks a failure that reached all of the action's input with
`EVERY_INPUT_FAILED`: every record it holds failed and its file walk lost no file
partway (`_finalize_total_failure`, reading `ActionRunner.input_left_unreached`), or
every input file failed on all of its records (`mark_every_record_failed`, on the error
`CollectionStats.terminal_failure` returns), none to an error fatal to the action
(`mark_every_file_failed`). A file stopped partway — an error the record loop re-raises,
such as a render failure one record's data provoked — or never read leaves records
unreached. A record tool's output that fails its schema is not one: the loop fails that
record and goes on. Nor is a FILE tool that raises, or whose output fails its schema:
`FileToolStrategy.invoke` fails the records it was handed, or only the record a refused
output names, and returns rather than raising.
Any other failure may have stopped the action partway, and a failure recorded before
the marker existed reads as one.

### COMPLETED_WITH_FAILURES is NOT retryable

```
COMPLETED_WITH_FAILURES was removed from RETRYABLE_STATUSES in spec 534.

If you add it back:
    On re-run, the workflow rewinds to earlier partially-failed actions
    instead of finishing the current run. A 10-action workflow interrupted
    at action 9 goes back to action 3 (which had 2 failures out of 10)
    and reprocesses all 10 records.

The retry command is the dedicated path for fixing partial failures.
It clears only the failed records' dispositions, preserving successes.
```

### A stopped action keeps what it finished, edited or not

```
When the executor starts an action's work it records, in the write that
sets RUNNING, what that work is answered under: `answered_under`, holding
the config hash, model_name and model_vendor. The status changes after it
(FAILED, INTERRUPTED, BATCH_SUBMITTED, CHECKING_BATCH, a sweep) leave it.

_reset_retryable_actions takes an action stopped partway and compares
that with the config in force, as the executor compares a completed one,
to name an edit in a warning. An edit changes nothing it keeps.
Stopped partway is one of:
    RUNNING        — the process died without unwinding (SIGKILL, OOM,
                     power loss), so nothing rewrote the status.
    INTERRUPTED    — the coordinator caught Ctrl-C/SIGTERM/cancellation
                     and recorded a terminal status on the way out.
    CHECKING_BATCH — the process died while collecting a batch. The
                     files it reached are written and their records done.
    FAILED         — an error stopped it, running or collecting; one that
                     raised may hold successes. One a refused batch
                     failed holds what it had answered before: the
                     refusal sent and stored nothing. Not one halted by
                     `on_exhausted: raise`, which is not reset at all.

    unchanged → clear only RUNNING_CLEAR_DISPOSITIONS
                (FAILED, EXHAUSTED, DEFERRED); SUCCESS, PASSTHROUGH,
                FILTERED, SKIPPED and the prompt traces stay, and the
                DispositionGate carries them. Online writes SUCCESS
                and PASSTHROUGH after the file holding the record's
                row is stored; one answered since holds a checkpoint
                row instead (processing/ARCHITECTURE.md, "Checkpoint
                and Resume")
    edited    → kept the same as unchanged, with a warning naming the
                edit and `--rerun <action>`; the records not yet answered
                are answered under the edit
    unknown   → state written before the stamp existed: reset by status,
                selective for MID_PROCESSING_STATUSES, bulk for FAILED

A repair (`agac retry`) records what the records it does not name were
answered under, not the config it runs under: the completion stamp it
keeps, or, for an action that never completed, the `answered_under` its
last run recorded (_held_to_earlier_answers). It stamps the same when it
completes the action. A retry of an edited action, stopped or finished,
answers the records it names under the edit and warns that the rest stand.

If you clear a stopped action in bulk while its config is unchanged:
    Checkpoint resume breaks — the DispositionGate finds no terminal IDs
    and reprocesses everything from scratch. For a batch that means
    submitting, and paying for, every collected file again.

After an edit the gate carries answers given under the old config, and
a batch still out is collected as it is. The action is then stamped
complete under the new config. Each prompt trace row records the config
its record was answered under (`answered_under`, from config_in_force),
so the mix stays readable record by record. A completion whose stamp is held
to another config than the one in force (a resume under an edit, a repair)
also records ANSWERS_UNDER_MORE_THAN_ONE_CONFIG, so a later run still warns
once the edit is reverted and the stamp matches again. A BATCH_SUBMITTED
action edited since its submission is named at startup; its batch is
collected as sent. `agac run --rerun <action>` (reopen_with_readers, which
drops both markers) answers every record under the edit.
```

### The reset decides before it writes a status

```
for each stopped action:  stamp known or mid-processing → keeps.add(name)
reset_actions = state_mgr.reset_retryable(exclude=halted)  ← mutates to PENDING
--rerun ACTION:           reopen_with_readers(ACTION), after the reset

keeps MUST be built before reset_retryable(). It moves every retryable
status to PENDING, after which nothing says which actions were stopped
partway.
```

### Config hash invalidation scope

```
_compute_action_config_hash() covers:
    prompt, schema, guard clause, guard behavior
    routing keys (ROUTING_KEYS) that the action sets
Stamped beside it, each compared on its own (_edits_since):
    model_name, model_vendor
    context_scope_hash   (_compute_context_scope_hash: observe/passthrough/
                          drop as sets, seed as written)
    dependencies_hash    (_compute_dependencies_hash: in declared order)
    generation_hash      (_compute_generation_hash: the GENERATION_PARAMS an
                          LLM action sends; "" for tool and hitl)
    udf_source_hash      (_compute_udf_source_hash: the source_digest each
                          tool and UDF guard registered with; "" with
                          neither, None, never compared, if not loaded)
    schema_options_hash  (_compute_schema_options_hash: "" with no options)
    output_settings_hash, endpoint_hash, knowledge_hash
    args_hash            (_compute_args_hash: a tool action's args, each
                          non-JSON leaf typed; "" with no args)

Add a new part to _READS_STAMPS, not to _compute_action_config_hash, so that
an edit names the part. Every stamp writer records each part, so a stamp
without one names that part as edited. Adding a part therefore also needs a
bump of StorageBackend._STORAGE_FORMAT_VERSION: no stamp written before
holds the new part, so without the bump every completed action of every
existing store reads as edited. The bump makes such a store refused until
`agac clean --all` removes it.

The exception is a part whose digest is "" for every action that could exist
before it (knowledge_hash: no knowledge bases; args_hash: no args). Its label
goes in _LATER_STAMPS instead of a bump: a stamp without it is no edit of an
action whose digest is "", and a stamp held to an earlier one (a retry, a
resume, a reopen after a staged-input change) reads the missing part as "" through _stored, not as None,
which would stop the part from being compared at all.

The model is not in the hash: _edits_since compares model_name and
model_vendor on their own, so a model change is named as a model edit.

If you change one of these fields and re-run WITHOUT --fresh:
    Nothing is reset. The executor finds the mismatch and logs a warning
    naming the edit and `--rerun <action>`; the action stays complete and
    keeps its answers, and so does every action reading it. The warning
    repeats on each run until `--rerun` or `--fresh` restamps the action.
    An action stopped partway is compared at the start of the next run,
    against the `answered_under` its run recorded (_edits_since serves
    both), and resumes under the edit.
    A limit change still resets the action and its readers: it changes
    which records exist, not how one is answered.

A first stage also stamps `staged_input` (path, size, mtime of each file
it read, taken as its work began). A different set on a later run puts it
and every completed reader back to pending with their answers kept
(_reopen_keeping_answers); an edit met there is named and held to
(kept_answers_under). The walk notes every record it finds staged
(note_staged_records, before a repair or record limit narrows them), and
once a complete walk ends (no file lost, no file limit, not a repair) a
record the action holds that some run staged and this one did not loses
its dispositions, checkpoints and sandbox scenario attempt counts there and
at every reader
(_forget_records_no_longer_staged). A stamp without the key never differs;
an API data source is not fingerprinted, since resolving it can fetch.

If you add a new config field that affects output but don't stamp it:
    Stale output from a prior config is silently reused. The user
    must manually --fresh to get updated results.
```

### _run_single_action stop semantics

```
_run_single_action returns True ONLY for BATCH_SUBMITTED.

FAILED returns False — the loop continues to the next action.
The circuit breaker (upstream health check) handles cascade.

If you add a new status that returns True:
    The sequential loop stops at that action. All remaining actions
    in the current level AND all subsequent levels are skipped.
    Use this only for conditions that genuinely require pausing
    the entire workflow (like batch polling).
```

### Parallel execution uses threads, not coroutines

```
_execute_action_run_async wraps synchronous run_action in
asyncio.to_thread(). This means:

  - Parallel execution = thread-based (GIL applies to CPU work)
  - Overlap between different actions, each on its own thread
  - Within one action, records run one at a time unless an online LLM
    action sets record_concurrency (a bounded window of worker threads)
  - The threading.Lock in ActionStateManager protects status writes

If you add async I/O inside run_action (e.g., aiohttp calls):
    It won't benefit from the event loop — it's running in a
    thread, not a coroutine. You'd need to restructure the entire
    execution path to use native async.
```

### Every path that resets actions must clear checkpoint records

```
Four places reset action state. ALL FOUR clear checkpoint_output:

1. pipeline.py          — after save_main_output (normal completion)
2. coordinator.py       — _clear_for_fresh_run (--fresh flag)
3. cli/retry.py         — RetryCommand.execute (retry command)
4. executor.py          — _forget_what_it_did (an action reset because it or
                          what it reads is running again)

If you add a new CLI command or reset path:
    You MUST call storage_backend.clear_checkpoint_records(action_name).
    If you forget, stale checkpoint data from a prior run silently
    contaminates the next run's output.
```

### WHERE skip produces COMPLETED, not SKIPPED

```
SkipEvaluator.should_skip_action() → True results in:
    _handle_action_skip() → status = COMPLETED

NOT SKIPPED. This is intentional — the additive content model means
a WHERE-skipped action simply adds nothing to the record. It's not
a failure or cascade trigger.

If you change this to SKIPPED:
    All downstream actions that depend on this action will cascade-skip
    via the circuit breaker, even though there's nothing wrong.
```

### The stored dependency graph names only what is upstream

Each run stores every action's ancestors through `dependencies` as `dependency_graph`
(`ActionLevelOrchestrator.upstream_actions`, a version base meaning every version), and
two readers take it as exactly that. The storage walk drops a record a guard filtered at
any of them, so a record filtered on one branch does not come back at a fan-in through
the other; and delta storage rejoins a stored row with their namespaces, so it reads
back as the record the action wrote. A guard filter removes a record from its action and
from what is below it, and from nothing else: an action at a later level is not below
every action of an earlier one, and one on another branch, or under another start node,
keeps the record (#1292). Store more than the ancestors and both readers go wrong
silently: the run exits 0 having dropped records, and rows read back with namespaces
they never carried. An action that an edit took out of the workflow keeps its entry, as it
keeps its rows: a change above it still reaches it, and it is up to date when it comes back.

---

## File Map

| File | Purpose |
|------|---------|
| `coordinator.py` | `AgentWorkflow` — init, run, async_run, reset logic |
| `executor.py` | `ActionExecutor` — full action lifecycle, circuit breaker, batch check |
| `pipeline.py` | `ProcessingPipeline` — online/batch fork, strategy selection |
| `runner.py` | `ActionRunner` — strategy dispatch, directory resolution |
| `runner_file_processing.py` | File walking, storage-first loading, merge-branch processing |
| `strategies.py` | `InitialStrategy`, `StandardStrategy` — runner-level strategies |
| `config_pipeline.py` | `load_workflow_configs` — YAML parsing, UDF discovery |
| `service_init.py` | `initialize_storage_backend`, `initialize_services` |
| `models.py` | All workflow dataclasses (`WorkflowRuntimeConfig`, etc.) |
| `execution_events.py` | `WorkflowEventLogger` — telemetry events |
| `schema_service.py` | Schema compilation and validation |
| `managers/state.py` | `ActionStateManager` — status persistence, status sets |
| `managers/batch.py` | `BatchLifecycleManager` — polling, result processing |
| `managers/output.py` | `ActionOutputManager` — previous output, version correlation |
| `managers/skip.py` | `SkipEvaluator` — action skip strategies (none registered) |
| `managers/manifest.py` | `ManifestManager` — .manifest.json for external tools |
| `parallel/action_executor.py` | `ActionLevelOrchestrator` — topological sort, parallel dispatch |
