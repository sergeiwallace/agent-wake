# Parity inventory for releases 0.1.0 to 0.1.5

Release 0.1.0 moves the leaf engine modules out of the host project that used to hold them.
Each row below is one externally observable behaviour of a moved module, with the test that
proves it is kept. "Moved" means the test came over from the host project with its assertions
kept and only its imports rewritten. "New" means the behaviour had no direct test there and
gained one here.

The moved code is the host's code with three kinds of edit only: imports rewritten to this
package, docstrings and comments stripped of host names and tracking ids, and, in
`agent_wake.config`, the overlay file name and the override variable name taken as keyword
inputs (the host passes its own names, so its behaviour is unchanged).

| Module | From the host's |
|---|---|
| `agent_wake.events` | `wake/events.py` |
| `agent_wake.targets` | `wake/targets.py` |
| `agent_wake.route` | `wake/route.py` |
| `agent_wake.source` | `wake/source.py` |
| `agent_wake.deadlines` | `wake/deadlines.py` |
| `agent_wake.restore_pack` | `wake/restore_pack.py` |
| `agent_wake.liveness` | `wake/pid_liveness.py` |
| `agent_wake.config` | `wake/configuration.py` |
| `agent_wake.sources.watch` | `wake/sources/intake.py` |
| `agent_wake.waiting` | the wait primitives of `wake/dispatcher.py` |
| `agent_wake._fsflags` | `fsflags.py` |

Counts: the host's original tests for these modules are 85 test cases; all 85 are moved and
pass on Linux. The host ran them on Linux only. On macOS and Windows the Linux-only and
POSIX-only cases skip, as they declare, and three more cases skip on Windows for a reason
named in the test: the two int-descriptor ordering cases (an int handle is a process handle
there) and the socket handle reuse case when Windows does not reuse the number. On macOS the partial-record case asserts that the record is held, not
that its public name is kept, because kqueue reports the directory and catch-up claims the
record. The new tests add the rest of the suite.

## events

| # | Behaviour | Test | Kind |
|---|---|---|---|
| E1 | A record written by the pre-move `write_record` reads back with every field and the same identity, and rewrites to the same bytes | `test_events.py::test_given_a_record_written_before_the_move_when_read_then_every_field_and_the_identity_match` | New (fixture captured from the pre-move code) |
| E2 | Every field of the full fixture keeps its value | `test_events.py::test_given_the_full_fixture_when_read_then_each_field_has_its_recorded_value` | New |
| E3 | `Event` refuses each invalid field with its named reason (`invalid-event-sender`, `invalid-message-metadata`, `invalid-event-scope`, `invalid-turn-generation`, `invalid-lifecycle-sequence`, `invalid-event`, `invalid-deadline`) | `test_events.py::test_given_an_invalid_field_when_an_event_is_built_then_it_is_refused_by_name` | New |
| E4 | `as_record` leaves out unset `message_ref` and `body_bytes` and has exactly the record keys | `test_events.py::test_given_unset_message_metadata_when_recorded_then_those_keys_are_left_out` | New |
| E5 | `identity` is the digest of source, key, revision and target, unchanged by observation time or deadline | `test_events.py::test_given_two_observations_of_one_revision_when_compared_then_the_identity_is_the_same` | New |
| E6 | `pane_binding` is ignored by equality and never recorded | `test_events.py::test_given_a_pane_binding_when_events_are_compared_then_it_is_ignored` | New |
| E7 | `from_record` restores every target kind | `test_events.py::test_given_each_target_kind_when_round_tripped_then_the_target_is_kept` | New |
| E8 | `digest` is key-order independent SHA-256 of sorted JSON | `test_events.py::test_digest_is_sorted_json_sha256` | New |
| E9 | `LIFECYCLE_KINDS` and `LIFECYCLE_INPUT_KINDS` hold exactly their kinds | `test_events.py::test_the_lifecycle_kind_sets_are_unchanged` | New |
| E10 | `write_record` writes sorted compact JSON with one newline, creating parents, leaving no staged file | `test_events.py::test_given_a_record_when_written_then_it_is_sorted_compact_json_with_one_newline` | New |
| E11 | An unchanged record is not rewritten and `before_replace` does not run | `test_events.py::test_given_the_same_record_when_written_again_then_the_file_is_not_replaced` | New |
| E12 | A changed record runs `before_replace` before the rename | `test_events.py::test_given_a_changed_record_when_written_then_before_replace_runs_and_the_body_changes` | New |
| E13 | A failure before the rename removes the staged file | `test_events.py::test_given_a_failing_replace_when_written_then_no_staged_file_is_left` | New |
| E14 | A symlink at the path is refused with `symlink-state` | `test_events.py::test_given_a_symlink_at_the_path_when_written_then_it_is_refused` | New |
| E15 | `sync_existing` re-syncs the directory of an unchanged durable record only | `test_events.py::test_given_an_unchanged_record_with_sync_existing_when_written_then_the_directory_is_synced` | New |
| E16 | `Event` is a frozen dataclass | `test_contracts.py::test_events_are_frozen` | New (assertion moved from the host's contract test) |

## targets

| # | Behaviour | Test | Kind |
|---|---|---|---|
| T1 | `safe_identity` accepts `[A-Za-z0-9][A-Za-z0-9_-]*` | `test_targets.py::test_given_a_safe_identity_when_checked_then_it_is_returned` | New |
| T2 | `safe_identity` refuses anything else with `invalid-identity` | `test_targets.py::test_given_an_unsafe_identity_when_checked_then_it_is_refused` | New |
| T3 | `SessionRef` refuses an unsafe slug | `test_targets.py::test_given_an_unsafe_slug_when_a_session_ref_is_built_then_it_is_refused` | New |
| T4 | Each selector resolves only matching sessions; an unresolved one resolves to nothing | `test_targets.py::test_given_each_selector_when_resolved_then_only_matching_sessions_return` | New |
| T5 | Each selector records its kind and value, a session also its id | `test_targets.py::test_given_each_selector_when_recorded_then_the_record_names_its_kind` | New |
| T6 | A session record without an id reads with an empty id | `test_targets.py::test_given_a_session_record_without_an_id_when_read_then_the_id_is_empty` | New |
| T7 | `target_from_record` refuses unsafe values, a two-`@` assignee and an unknown kind | `test_targets.py::test_given_an_invalid_target_record_when_read_then_it_is_refused` | New |
| T8 | `TargetSelector` is abstract | `test_contracts.py::test_framework_contracts_are_abstract` | New (assertion moved) |

## route and source

| # | Behaviour | Test | Kind |
|---|---|---|---|
| R1 | `DoorbellHandler`, `Route` and `EventSource` are abstract | `test_contracts.py::test_framework_contracts_are_abstract` | New (assertion moved) |
| R2 | `Receipt` defaults its reason to `ok` | `test_contracts.py::test_a_receipt_defaults_to_ok` | New |
| R3 | `EventSource.commit` returns no cursor and `recovery_blocks` holds by default | `test_contracts.py::test_a_source_commits_nothing_and_holds_recovery_by_default` | New |

## deadlines

| # | Behaviour | Test | Kind |
|---|---|---|---|
| D1 | Deadlines persist, restore, cancel and emit once; expiry is retained until acknowledged | `test_deadlines.py::test_restore_cancel_and_emit_once` | Moved |
| D2 | Re-arming one key replaces it; a corrupt file degrades to a status, not a crash | `test_deadlines.py::test_rearm_replaces_and_bad_records_degrade` | Moved |
| D3 | The `eligible` gate holds a timer on disk without blocking a ready one | `test_deadlines.py::test_recovery_gate_keeps_held_timer_durable_without_blocking_ready_timer` | Moved |
| D4 | Each retained event is decoded once while its record is unchanged | `test_deadlines.py::test_given_retained_deadlines_when_each_step_asks_next_due_then_each_event_is_decoded_once` | Moved |
| D5 | `DeadlineSet.acknowledge` cancels and `eligible` admits every event by default | `test_contracts.py::test_a_deadline_set_acknowledges_by_cancelling_and_admits_every_event` | New |
| D6 | `DeadlineSet` is abstract | `test_contracts.py::test_framework_contracts_are_abstract` | New (assertion moved) |

## restore_pack

| # | Behaviour | Test | Kind |
|---|---|---|---|
| P1 | `write` then `load` round-trips rows and cancellations in a versioned file | `test_restore_pack.py::test_given_rows_and_cancellations_when_written_then_load_returns_them` | New |
| P2 | A missing, unreadable, older or malformed pack loads as empty | `test_restore_pack.py::test_given_a_missing_unreadable_or_older_pack_when_loaded_then_it_is_empty` | New |
| P3 | `file_key` is inode, mtime_ns and size; a row with the current key yields its record | `test_restore_pack.py::test_given_a_packed_row_when_its_key_matches_then_the_record_is_used` | New |
| P4 | A stale or malformed row yields None, forcing a file read | `test_restore_pack.py::test_given_a_stale_or_malformed_packed_row_when_read_then_none_forces_a_file_read` | New |

## liveness

| # | Behaviour | Test | Kind |
|---|---|---|---|
| L1 | On Windows each `OpenProcess` answer maps to alive, gone, denied or unknown, the handle is closed, and `os.kill` is never called | `test_liveness.py::test_given_windows_when_a_pid_is_probed_then_os_kill_is_never_called` | Moved (6 cases) |
| L2 | On Windows a pid outside the DWORD range raises `OverflowError` | `test_liveness.py::test_given_windows_when_the_pid_is_outside_the_dword_range_then_overflow_is_raised` | Moved |
| L3 | On POSIX this process is alive and a reaped child and a bogus pid are gone | `test_liveness.py::test_given_posix_when_this_process_and_a_reaped_child_are_probed_then_alive_and_gone` | Moved |
| L4 | EPERM is denied, read as alive by default and gone with `denied=False` | `test_liveness.py::test_given_posix_eperm_when_probed_then_denied_reads_alive_by_default_and_gone_on_request` | Moved |
| L5 | On a real Windows host this process is alive and a reaped child is gone | `test_liveness.py::test_given_windows_when_this_process_and_a_reaped_child_are_probed_then_alive_and_gone` | New |

## config

| # | Behaviour | Test | Kind |
|---|---|---|---|
| C1 | `resolve` layers profile, overlay and override; each selector reports the last layer that set it; the profile is never written | `test_config.py::test_given_layered_files_when_resolved_then_each_selector_comes_from_the_last_layer_setting_it` | New |
| C2 | A host's overlay name and variable replace the package's, and only they are read | `test_config.py::test_given_a_host_overlay_name_and_variable_when_resolved_then_only_those_are_read` | New |
| C3 | Without `XDG_CONFIG_HOME` the overlay is under `~/.config` on Linux and macOS | `test_config.py::test_given_no_xdg_config_home_when_the_overlay_is_found_then_home_dot_config_is_used` | New |
| C4 | On Windows the overlay is under `%APPDATA%`, else `%USERPROFILE%/AppData/Roaming` | `test_config.py::test_given_windows_when_the_overlay_is_found_then_appdata_is_used` | New |
| C5 | `OS=Windows_NT` (Git Bash) selects the Windows location | `test_config.py::test_given_git_bash_on_windows_when_the_overlay_is_found_then_appdata_is_used` | New |
| C6 | `overlay_path(name=...)` joins the given name | `test_config.py::test_given_a_host_name_when_the_overlay_is_found_then_that_name_is_joined` | New |
| C7 | A bad overlay (unknown section or key, wrong type, multi-line session list, drill outside sessions, bad TOML) raises `invalid-wake-overlay` without its diagnostics | `test_config.py::test_given_a_bad_overlay_when_resolved_then_it_refuses_without_echoing_it` | New |
| C8 | An unreadable overlay raises `unreadable-wake-overlay` | `test_config.py::test_given_an_unreadable_overlay_when_resolved_then_it_refuses` | New |
| C9 | An unreadable override raises `invalid-wake-environment-config` | `test_config.py::test_given_a_broken_override_when_resolved_then_it_refuses` | New |
| C10 | A non-boolean selector in a layer raises `invalid-wake-selector` | `test_config.py::test_given_a_non_boolean_selector_in_the_override_when_resolved_then_it_refuses` | New |
| C11 | An unreadable profile resolves to an empty document | `test_config.py::test_given_an_unreadable_profile_when_resolved_then_it_is_empty` | New |
| C12 | Allowlisted tuning, signing path and session lists merge per key | `test_config.py::test_given_allowlisted_tuning_and_signing_path_when_merged_then_they_merge_per_key` | New |
| C13 | The resolve cache returns an independent copy and re-reads a changed file | `test_config.py::test_given_an_unchanged_old_tree_when_resolved_twice_then_the_cached_copy_is_independent` | New |
| C14 | `bridge_start_method` returns a configured method, defaults to forkserver or spawn, and refuses an invalid one | `test_config.py::test_given_a_start_method_when_read_then_it_is_returned`, `test_given_no_start_method_when_read_then_forkserver_or_spawn_applies`, `test_given_an_invalid_start_method_when_read_then_it_refuses` | New |
| C15 | `bridge_settings`, `event_wake_settings` and `git_inbox_read_settings` replace a default only with a positive finite number | `test_config.py::test_given_threshold_tables_when_read_then_only_positive_finite_numbers_replace_defaults` | New |
| C16 | `event_wake_sessions`, `event_wake_drill_sessions` and `event_wake_machines` keep only valid entries | `test_config.py::test_given_event_wake_lists_when_read_then_only_valid_entries_are_kept` | New |
| C17 | The template profile holds every default | `test_config.py::test_given_the_template_profile_when_resolved_then_every_value_is_the_default` | New |
| C18 | `[bridge] start_wait_s` defaults to 5 seconds, and the config replaces it only with a positive finite number (release 0.1.3) | `test_config.py::test_given_the_bridge_table_when_read_then_start_wait_defaults_to_five_and_the_config_overrides_it` | New |
| C19 | `[event_wake]` defaults `watch_proof_max_age_s` to 180, `watch_proof_every_s` to 60 and `ack_timeout_s` to 30 seconds, and the config replaces `ack_timeout_s` only with a positive finite number (release 0.1.4) | `test_config.py::test_given_the_event_wake_table_when_read_then_watch_proof_and_ack_defaults_hold_and_the_config_overrides_ack_timeout` | New |

## sources.watch

| # | Behaviour | Test | Kind |
|---|---|---|---|
| W1 | A kernel event wakes the source; the record is claimed before reading and deleted only after `commit` | `test_watch.py::test_kernel_event_and_ack_only_after_handoff` | Moved |
| W2 | An invalid record is moved to `rejected/` and the status degrades | `test_watch.py::test_invalid_intake_is_quarantined` | Moved (8 cases) |
| W3 | A platform with no backend raises instead of substituting a clock | `test_watch.py::test_missing_native_capability_never_substitutes_clock` | Moved |
| W4 | Linux: a partial write is not consumed before close | `test_watch.py::test_partial_write_is_not_consumed_before_close` | Moved |
| W5 | Another file's close does not quarantine an open partial record | `test_watch.py::test_other_close_write_does_not_quarantine_an_open_partial_file` | Moved |
| W6 | An invalid identity does not block a valid sibling | `test_watch.py::test_invalid_identity_does_not_disable_valid_sibling_intake` | Moved |
| W7 | Acknowledging never deletes a producer's newer record at the public name | `test_watch.py::test_ack_never_unlinks_a_producers_successor` | Moved |
| W8 | A claimed record and its public successor both survive a restart | `test_watch.py::test_claimed_predecessor_and_public_successor_survive_restart` | Moved |
| W9 | A claim before read survives a crash and a partial write | `test_watch.py::test_claim_before_read_survives_crash_and_partial_write` | Moved |
| W10 | Linux: a closed incomplete record holds recovery until completed | `test_watch.py::test_closed_incomplete_record_retains_recovery_hold_on_linux` | Moved |
| W11 | `IntakeSource` keeps the reusable source lifecycle contract | `test_watch.py::test_intake_satisfies_reusable_source_contract` | Moved |
| W12 | Linux: watchers share one inotify instance and closing one keeps the other waking | `test_watch_shared_inotify.py::test_given_two_watchers_on_one_directory_when_one_closes_then_the_other_still_wakes` | Moved |
| W13 | Linux: after a fork both parent and child watches still wake | `test_watch_shared_inotify.py::test_given_a_live_shared_instance_when_the_process_forks_then_both_sides_still_wake` | Moved |
| W14 | `parse_record` maps every field and `turn`, `seq` and `trigger` metadata | `test_watch_records.py::test_given_a_record_with_metadata_when_parsed_then_every_field_maps_to_the_event` | New |
| W15 | Only `poke` requires action; missing metadata defaults to zero and empty | `test_watch_records.py::test_given_a_poke_without_metadata_when_parsed_then_it_requires_action_and_defaults_apply` | New |
| W16 | Unknown metadata is ignored and an oversized record refused | `test_watch_records.py::test_given_unknown_or_oversized_metadata_when_parsed_then_it_is_ignored_or_refused` | New |
| W17 | `incomplete_record` accepts only a potentially valid prefix | `test_watch_records.py::test_only_a_potentially_valid_prefix_is_incomplete` | New |
| W18 | A poke batch yields one poke per row | `test_watch_records.py::test_given_a_poke_batch_when_parsed_then_each_row_is_one_poke` | New |
| W19 | An invalid or oversized poke batch is refused by name | `test_watch_records.py::test_given_an_invalid_poke_batch_when_parsed_then_it_is_refused` | New |
| W20 | A batch file is deleted only after every row is committed | `test_watch_records.py::test_given_a_poke_batch_file_when_collected_then_it_is_acknowledged_after_every_row` | New |
| W21 | An invalid batch file is rejected | `test_watch_records.py::test_given_an_invalid_poke_batch_file_when_collected_then_it_is_rejected` | New |
| W22 | Dot files and `rejected/` are skipped | `test_watch_records.py::test_given_dot_files_and_the_rejected_directory_when_collected_then_they_are_skipped` | New |
| W23 | A symlink record is rejected and its target kept | `test_watch_records.py::test_given_a_symlink_record_when_collected_then_it_is_rejected_and_its_target_kept` | New |
| W24 | An incomplete record unchanged for 60 s is quarantined through an armed deadline | `test_watch_records.py::test_given_an_incomplete_record_left_unchanged_when_its_grace_ends_then_it_is_quarantined` | New |
| W25 | Binding a deadline set drops stale abandon checks | `test_watch_records.py::test_given_a_rebound_deadline_set_when_bound_then_stale_abandon_checks_are_dropped` | New |
| W26 | Recovery holds only lifecycle events | `test_watch_records.py::test_recovery_holds_only_lifecycle_events` | New |
| W27 | `WatchUnavailable` names `unsupported-platform` with its detail | `test_watch_unavailable.py::test_given_a_platform_with_no_backend_when_a_watch_is_asked_for_then_unsupported_is_raised` | New |
| W28 | macOS without kqueue is unsupported | `test_watch_unavailable.py::test_given_macos_without_kqueue_when_a_watch_is_asked_for_then_unsupported_is_raised` | New |
| W29 | A failed `inotify_init1` raises `inotify-unavailable` naming the errno and the call | `test_watch_unavailable.py::test_given_inotify_init_fails_when_a_watch_is_opened_then_the_errno_is_named` | New |
| W30 | `IntakeSource.open` passes the error to its caller and holds no watch | `test_watch_unavailable.py::test_given_no_backend_when_an_intake_source_opens_then_the_error_reaches_the_caller` | New |
| W31 | On each CI platform the native backend wakes on a write | `test_watch_unavailable.py::test_given_this_platform_when_a_watch_opens_then_a_write_wakes_it` | New |
| W32 | Linux: a kernel queue overflow makes the next drain read the whole directory | `test_watch_shared_inotify.py::test_given_a_kernel_queue_overflow_when_drained_then_the_whole_directory_is_read` | New |

## waiting

| # | Behaviour | Test | Kind |
|---|---|---|---|
| A1 | `wait_handles` returns ready handles in input order with duplicates | `test_wait_handles.py::test_ready_handles_come_back_in_input_order_with_duplicates_and_unready_ones_are_left_out` | Moved |
| A2 | `wait_handles` returns nothing after its timeout | `test_wait_handles.py::test_nothing_ready_returns_nothing_after_the_timeout` | Moved |
| A3 | `wait_readable` works above the `select` descriptor ceiling | `test_wait_readable.py::test_wait_readable_above_select_ceiling` | Moved |
| A4 | `wait_readable` returns original handles in input order with duplicates | `test_wait_readable.py::test_wait_returns_original_handles_in_input_order_with_duplicates` | Moved |
| A5 | `wait_readable` on no handles honours its timeout | `test_wait_readable.py::test_wait_on_no_handles_honors_timeout` | Moved; on Windows the elapsed time may fall up to 2 ms short of the timeout, since Windows timers can return early |
| A6 | `wait_readable` on a closed descriptor raises EBADF | `test_wait_readable.py::test_wait_on_a_closed_descriptor_raises_bad_fd` | Moved |
| A7 | Regular files and directories read as ready | `test_wait_readable.py::test_wait_accepts_regular_file_and_directory` | Moved |
| A8 | `ReadableWaiter` reuses one selector within 5x the cost of a raw select | `test_readable_waiter.py::test_persistent_waiter_reuses_selector_and_meets_5x_select_budget` | Moved |
| A9 | `ReadableWaiter` works above the select ceiling | `test_readable_waiter.py::test_persistent_waiter_above_select_ceiling` | Moved |
| A10 | Adding and removing handles diffs only the changes | `test_readable_waiter.py::test_persistent_waiter_dynamic_add_and_remove_diffs_only_changes` | Moved |
| A11 | A descriptor closed mid-wait is dropped | `test_readable_waiter.py::test_persistent_waiter_handles_mid_wait_closed_descriptor` | Moved |
| A12 | A closed object handle before a wait is dropped | `test_readable_waiter.py::test_persistent_waiter_handles_closed_object_handle_before_wait` | Moved |
| A13 | A select EBADF on a closed fd recovers | `test_readable_waiter.py::test_persistent_waiter_recovers_from_select_ebadf_on_closed_fd` | Moved |
| A14 | Socket fd reuse is detected | `test_readable_waiter.py::test_persistent_waiter_handles_socket_fd_reuse` | Moved |
| A15 | `WatchFd` and raw fd reuse are told apart | `test_readable_waiter.py::test_persistent_waiter_handles_watch_fd_and_raw_fd_reuse` | Moved |
| A16 | Order, duplicates, empty sets and regular files are preserved | `test_readable_waiter.py::test_persistent_waiter_preserves_order_duplicates_empty_and_regular_files` | Moved |
| A17 | `WakeSignal` makes its reader readable until consumed | `test_watch_records.py::test_given_a_wake_signal_when_notified_then_its_reader_is_readable_until_consumed` | New |
| A18 | No module waits by sampling; the guard rejects each sampling form and allows the bounded ones | `test_no_sampling.py` (all 36 cases) | Moved (the guard's scan now covers this package) |

## The command port and independence

| # | Behaviour | Test | Kind |
|---|---|---|---|
| K1 | `agent_wake.__version__` is the installed distribution's version | `test_cli.py::test_the_package_version_is_the_installed_distribution_version` | New |
| K2 | `agent-wake --version` prints `agent-wake X.Y.Z`, exits 0 and writes nothing | `test_cli.py::test_given_version_when_run_then_it_prints_the_version_and_touches_no_state` | New |
| K3 | `events write` writes one record that `Event.from_record` reads back with the kind and subject | `test_cli.py::test_given_events_write_when_run_then_one_record_is_written_and_reads_back` | New |
| K4 | Two writes are two records | `test_cli.py::test_given_two_writes_when_run_then_each_is_its_own_record` | New |
| K5 | An invalid kind or subject exits 2, names the field and writes nothing | `test_cli.py::test_given_an_invalid_field_when_events_write_runs_then_it_exits_non_zero_names_it_and_writes_nothing` | New |
| K6 | Usage errors exit 2 | `test_cli.py::test_given_a_missing_argument_when_events_write_runs_then_argparse_refuses`, `test_given_no_command_when_run_then_it_prints_help_and_exits_2` | New |
| K7 | `--help` lists the commands | `test_cli.py::test_given_help_when_run_then_it_lists_the_commands` | New |
| K8 | An unwritable root exits 1 | `test_cli.py::test_given_an_unwritable_root_when_events_write_runs_then_it_exits_1` | New |
| K9 | A fresh interpreter importing the package loads no host module | `test_independence.py::test_given_a_fresh_interpreter_when_the_package_is_imported_then_no_host_module_loads` | New |
| K10 | The test environment has no host package installed | `test_independence.py::test_given_the_test_environment_when_a_host_package_is_looked_up_then_it_is_absent` | New |

## _fsflags

| # | Behaviour | Test | Kind |
|---|---|---|---|
| F1 | `binary` adds `O_BINARY` where the platform defines it | `test_fsflags.py::test_given_a_platform_with_o_binary_when_flags_are_built_then_it_is_added` | New |
| F2 | `binary` leaves the flags unchanged where it does not | `test_fsflags.py::test_given_a_platform_without_o_binary_when_flags_are_built_then_they_are_unchanged` | New |
| F3 | A descriptor from `open_fd` writes and reads exact bytes, `\n`, `\r` and Ctrl-Z included | `test_fsflags.py::test_given_a_file_when_opened_and_written_then_its_bytes_are_exact` | New |

## service

Release 0.1.2 adds `agent_wake.service` and `agent-wake service show|ensure|watch`, ported from
the host's service script and the loader of its service table. The public API is
`ServiceConfig`, `ServiceUnits`, `load_service`, `show`, `ensure` and `main`. The golden files
under `contract/service_port/` were written by the host's pre-move script for the same config
and unit-manager state, with the package's unit names in place of the host's and the table
prefix `service` in place of the host's.

| # | Behaviour | Test | Kind |
|---|---|---|---|
| S1 | `ensure` starts an installed inactive unit (`unit-started`) and then reports `already-active` without starting it again | `test_service.py::test_given_an_installed_inactive_unit_when_ensure_runs_twice_then_it_starts_once` | New |
| S2 | With no systemd or launchd, `ensure` reports `unsupported-platform` with an empty unit and runs no unit-manager command | `test_service.py::test_given_no_unit_manager_when_ensure_runs_then_it_skips_and_calls_nothing` | New |
| S3 | A refused start is `failed`, `unit-manager-refused`, exit 1 | `test_service.py::test_given_a_refused_start_when_ensure_runs_then_it_fails_with_exit_1` | New |
| S4 | `ensure` prints JSON with or without `--json` | `test_service.py::test_given_ensure_without_json_when_run_then_it_still_prints_json` | New |
| S5 | Every golden case (each `ensure` reason, `unit-not-installed` and the disabled reasons included, each `show` state and each custom unit name) prints its file's bytes and exits with its code | `test_service_contract.py::test_given_each_golden_case_when_agent_wake_runs_it_then_stdout_and_exit_match` | New (goldens from the pre-move script) |
| S6 | The manifest covers every reason, show state and custom unit, and every id is portable | `test_service_contract.py::test_given_the_manifest_when_read_then_it_covers_every_reason_state_and_custom_unit` | New |
| S7 | A custom `systemd_unit` reaches the unit-manager argv | `test_service_contract.py::test_given_a_custom_unit_when_ensure_starts_it_then_the_unit_manager_gets_that_name` | New |
| S8 | A custom `launchd_label` reaches the launchctl argv | `test_service_contract.py::test_given_a_custom_label_when_ensure_starts_it_then_launchctl_gets_that_label` | New |
| S9 | A `provider` registered by a distribution replaces the file config, and `show` and `ensure` print what the pre-move script printed | `test_service.py::test_given_a_provider_distribution_when_show_and_ensure_run_then_they_match_the_script` | New |
| S10 | Two distributions registering one name refuse to start, naming both, exit 2 | `test_service.py::test_given_two_distributions_registering_one_name_when_the_service_runs_then_it_refuses_naming_both` | New |
| S11 | `load_service` refuses the whole table on an unknown-key or malformed value (unit keys included), and a disabled table returns the default units | `test_service.py::test_given_a_refused_table_when_loaded_then_it_is_disabled_with_default_units` | New |
| S12 | An absent table is enabled `machine` mode with `actions ("wake",)` | `test_service.py::test_given_no_table_when_loaded_then_machine_mode_wake_is_enabled` | New |
| S13 | `systemd_unit` and `launchd_label` replace the default units | `test_service.py::test_given_unit_keys_when_loaded_then_they_replace_the_defaults` | New |
| S14 | With `unit_keys=False` a unit key is an unknown-key | `test_service.py::test_given_unit_keys_off_when_a_table_sets_a_unit_then_it_is_an_unknown_key` | New |
| S15 | An unreadable config disables the service with `config-unreadable` naming the file | `test_service.py::test_given_an_unreadable_config_when_show_runs_then_it_reports_the_file_unreadable` | New |
| S16 | The config is `--config`, else `AGENT_WAKE_CONFIG`, else `agent-wake/agent-wake.toml` under the user config directory | `test_service.py::test_given_each_config_location_when_resolved_then_the_first_set_one_wins` | New |
| S17 | A missing config file is the absent table default | `test_service.py::test_given_a_missing_config_file_when_loaded_then_the_absent_table_default_applies` | New |
| S18 | `watch` exits 0 with no output when disabled or in `machine` mode | `test_service.py::test_given_machine_mode_or_disabled_when_watch_runs_then_it_exits_0_silently` | New |
| S19 | `watch` in `session` mode with no session watcher exits 2 naming the missing entry point | `test_service.py::test_given_session_mode_and_no_watcher_when_watch_runs_then_it_names_the_entry_point` | New |
| S20 | `watch` with a registered session watcher passes the host and slug and returns its code, 1 for a failed tick | `test_service.py::test_given_a_registered_watcher_when_watch_runs_then_it_gets_the_slug_and_its_code_is_returned` | New |
| S21 | `watch` with an invalid slug exits 2 | `test_service.py::test_given_an_invalid_slug_when_watch_runs_then_it_exits_2` | New |
| S22 | `watch` with an unreadable config exits 2 without the parser's detail | `test_service.py::test_given_an_unreadable_config_when_watch_runs_then_it_exits_2_without_the_detail` | New |
| S23 | `watch` with a refused table prints its reason and exits 2, as the pre-move script does | `test_service.py::test_given_a_refused_table_when_watch_runs_then_it_prints_the_reason_and_exits_2` | New |
| S24 | A usage error exits 2 and prints nothing on stdout | `test_service.py::test_given_a_usage_error_when_service_runs_then_it_exits_2` | New |
| S25 | `main` runs the arguments after `service` | `test_service.py::test_given_the_main_entry_when_called_with_service_arguments_then_it_runs_them` | New |
| S26 | Every frozen name and state has a row here whose test exists | `test_service.py::test_given_the_parity_table_when_read_then_every_frozen_name_and_state_has_a_passing_test` | New |

## Fallback and client adapters

All entries are new in 0.1.5. Test references in this table are in `test_fallback.py`
unless a filename is given.

| AC | Public API or CLI state | Test |
|---|---|---|
| 1 | `Item` | `test_unhealthy_delivery_uses_first_non_refusing_surface` |
| 1 | `Surface.deliver`, `Delivery` | `test_unhealthy_delivery_uses_first_non_refusing_surface` |
| 1 | `ClientAdapter.detect`, `ClientAdapter.surfaces`, `ClientInfo` | `test_unhealthy_delivery_uses_first_non_refusing_surface` |
| 1 | `ChannelProvider.pending`, `ChannelRead` | `test_unhealthy_delivery_uses_first_non_refusing_surface` |
| 1 | `EventPathReader.state` | `test_registered_health_reader_controls_provider_access` |
| 1 | `FileEventPathReader.state` | `test_native_health_change_wakes_continuous_run` |
| 1 | `fallback run` and `fallback run --once`, unhealthy path | `test_native_health_change_wakes_continuous_run`, `test_unhealthy_delivery_uses_first_non_refusing_surface` |
| 2 | `JournalLine`, `Journal.append`, `Journal.read`, external delivery receipt | `test_external_delivery_deduplicates_by_source_and_id` |
| 3 | `fallback run`, healthy idle with no deadline | `test_healthy_loop_blocks_without_delivery_or_channel_reads` |
| 4 | `fallback run`, activation and recovery | `test_fallback_transitions_on_fault_and_off_on_health` |
| 5 | `PaneSurface.deliver`, `PaneDriver.ready`, `PaneDriver.send`, `Readiness` | `test_unhealthy_delivery_uses_first_non_refusing_surface` |
| 6 | `CodexQueueSurface.deliver`, queued and expired CLI states | `test_codex_queue_expiry_survives_restarts`, `test_running_fallback_arms_queue_expiry`, `test_queue_intent_survives_interrupted_submission`, `test_queue_receipt_from_event_path_cancels_expiry` |
| 7 | `CodexAdapter.detect`, `CodexAdapter.surfaces`, unconfigured queue | `test_uncovered_status_explains_no_surface` |
| 8 | `NoSurfaceAdapter.detect`, `NoSurfaceAdapter.surfaces`, `fallback status`, uncovered | `test_uncovered_status_explains_no_surface` |
| 9 | `fallback run`, unreadable and skewed sources | `test_failed_provider_does_not_block_others` |
| 10 | `Pause`, `fallback run`, paused, resumed and invalid pause | `test_pause_expires_on_armed_deadline`, `test_incomplete_pause_is_refused` |
| 11 | `fallback run`, duplicate registration | `test_duplicate_registration_refuses_to_start` |
| 12 | `fallback run`, lock already held | `test_second_run_exits_before_reading_provider` |
| 13 | Imports and native readiness only | `test_fallback_and_clients_import_only_standard_library`, `test_no_sampling.py::test_package_has_no_sampling_waits`, `test_independence.py::test_given_a_fresh_interpreter_when_the_package_is_imported_then_no_host_module_loads` |
| 14 | Every acceptance criterion names an existing test | `test_parity_lists_each_fallback_acceptance_criterion` |

## Behaviours not carried over

None. Every behaviour of the moved modules is listed above and kept.
