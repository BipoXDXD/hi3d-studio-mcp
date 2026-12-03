# Individual handler coverage — 1.3.0

This matrix records new direct handler calls, not just catalog availability.
Each named test invokes the listed handler; returned means the handler returned
normally. Mocked cloud success does not prove a paid provider operation.

- 125 offline unit tests and 27 real-Blender integration tests passed.
- Every one of the 60 handlers was called and returned in at least one test.
- Live native free calls additionally passed for balance, OAuth status, capabilities
  and task history. No paid generation or authentication change was repeated.
- `depth_setup` tested verification of an existing environment only;
  `send_to_slicer` tested detection only, with no slicer installation or launch.
- Authentication lifecycle and paid cloud tools below use mocks for this round;
  previous real operations remain historical evidence in the dated validation docs.

| Tool | Fresh evidence | Direct calls | Test reference |
|---|---|---:|---|
| `who_am_i` | Offline mocks/guards; no new live paid/auth operation | 1 | [`test_oauth_account_routing.OAuthAccountRoutingTests.test_identity_works_without_web_profile`](../tests/test_oauth_account_routing.py) |
| `balance` | Offline contract + live free native query | 4 | [`test_oauth_account_routing.OAuthAccountRoutingTests.test_balance_uses_oauth_including_zero`](../tests/test_oauth_account_routing.py) |
| `auth_login_web` | Offline mocks/guards; no new live paid/auth operation | 2 | [`test_auth_offline.AuthOfflineTests.test_lifecycle_is_delegated_without_real_accounts`](../tests/test_auth_offline.py) |
| `oauth_status` | Offline contract + live free native query | 1 | [`test_readonly_cloud_handlers.ReadOnlyHandlers.test_oauth_status`](../tests/test_readonly_cloud_handlers.py) |
| `oauth_login` | Offline mocks/guards; no new live paid/auth operation | 2 | [`test_auth_offline.AuthOfflineTests.test_lifecycle_is_delegated_without_real_accounts`](../tests/test_auth_offline.py) |
| `oauth_logout` | Offline mocks/guards; no new live paid/auth operation | 2 | [`test_auth_offline.AuthOfflineTests.test_lifecycle_is_delegated_without_real_accounts`](../tests/test_auth_offline.py) |
| `get_capabilities` | Offline contract + live free native query | 1 | [`test_readonly_cloud_handlers.ReadOnlyHandlers.test_capabilities`](../tests/test_readonly_cloud_handlers.py) |
| `quote_generation` | Offline mocks/guards; no new live paid/auth operation | 1 | [`test_cloud_remaining.RemainingCloudTests.test_quote_and_create_3d_contract`](../tests/test_cloud_remaining.py) |
| `create_generation` | Offline mocks/guards; no new live paid/auth operation | 2 | [`test_cloud_remaining.RemainingCloudTests.test_quote_and_create_3d_contract`](../tests/test_cloud_remaining.py) |
| `quote_image_generation` | Offline mocks/guards; no new live paid/auth operation | 3 | [`test_catalog_current_models.CurrentCatalogTests.test_current_image_models_are_exposed_and_forwarded`](../tests/test_catalog_current_models.py) |
| `generate_image` | Offline mocks/guards; no new live paid/auth operation | 3 | [`test_catalog_current_models.CurrentCatalogTests.test_current_image_models_are_exposed_and_forwarded`](../tests/test_catalog_current_models.py) |
| `edit_image` | Offline mocks/guards; no new live paid/auth operation | 3 | [`test_catalog_current_models.CurrentCatalogTests.test_current_image_models_are_exposed_and_forwarded`](../tests/test_catalog_current_models.py) |
| `list_tasks` | Offline contract + live free native query | 1 | [`test_readonly_cloud_handlers.ReadOnlyHandlers.test_list_tasks`](../tests/test_readonly_cloud_handlers.py) |
| `oauth_get_task` | Offline mocks/guards; no new live paid/auth operation | 4 | [`test_task_recovery.RecoveryTests.test_history_state_is_explicitly_cached_without_inventing_outputs`](../tests/test_task_recovery.py) |
| `get_task_outputs` | Offline mocks/guards; no new live paid/auth operation | 17 | [`test_task_recovery.RecoveryTests.test_auto_load_without_download_uses_verified_file`](../tests/test_task_recovery.py) |
| `image_to_3d` | Offline mocks/guards; no new live paid/auth operation | 4 | [`test_cloud_remaining.RemainingCloudTests.test_legacy_calls_reject_old_web_account_without_submitting`](../tests/test_cloud_remaining.py) |
| `retexture_model` | Offline mocks/guards; no new live paid/auth operation | 3 | [`test_retexture_oauth.RetextureTests.test_follow_up_failure_preserves_task_id`](../tests/test_retexture_oauth.py) |
| `query_task` | Offline mocks/guards; no new live paid/auth operation | 2 | [`test_cloud_remaining.RemainingCloudTests.test_legacy_calls_reject_old_web_account_without_submitting`](../tests/test_cloud_remaining.py) |
| `download_asset` | Offline mocks/guards; no new live paid/auth operation | 3 | [`test_cloud_remaining.RemainingCloudTests.test_legacy_calls_reject_old_web_account_without_submitting`](../tests/test_cloud_remaining.py) |
| `text_to_3d` | Offline mocks/guards; no new live paid/auth operation | 13 | [`test_cloud_reliability.CloudReliabilityTests.test_2d_timeout_preserves_image_id`](../tests/test_cloud_reliability.py) |
| `depth_setup` | Real local environment verification only | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_09_neural_depth_anything_v2_relief_e2e`](../tests/integration_blender_e2e.py) |
| `image_to_relief` | Real local operation | 3 | [`integration_blender_e2e.BlenderStudioE2ETests.test_02_image_to_relief_watertight_circle_and_export`](../tests/integration_blender_e2e.py) |
| `split_model` | Real local operation | 6 | [`integration_blender_e2e.BlenderStudioE2ETests.test_04_split_model_with_real_boolean_pin_joint`](../tests/integration_blender_e2e.py) |
| `multicolor_model` | Real local operation | 3 | [`integration_blender_e2e.BlenderStudioE2ETests.test_05_multicolor_3mf_roundtrip_and_retopology_and_lods`](../tests/integration_blender_e2e.py) |
| `retopology` | Real local operation | 2 | [`integration_blender_e2e.BlenderStudioE2ETests.test_05_multicolor_3mf_roundtrip_and_retopology_and_lods`](../tests/integration_blender_e2e.py) |
| `image_to_embroidery` | Real local DST/preview creation in unit test | 1 | [`test_protocol_and_bridges.SecurityHardeningTests.test_local_makers_and_blender_handlers_sanitize_traversal_names`](../tests/test_protocol_and_bridges.py) |
| `convert_mesh` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_06_dovetail_split_quad_retopo_smooth_lay_flat_and_convert`](../tests/integration_blender_e2e.py) |
| `send_to_slicer` | Real local detection only | 2 | [`integration_blender_e2e.BlenderStudioE2ETests.test_08_p1_features_preview_split_by_material_3mf_turntable_presets_slicer`](../tests/integration_blender_e2e.py) |
| `blender_status` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_01_status_and_doctor`](../tests/integration_blender_e2e.py) |
| `blender_doctor` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_01_status_and_doctor`](../tests/integration_blender_e2e.py) |
| `blender_load` | Real local operation | 6 | [`integration_blender_e2e.BlenderStudioE2ETests.test_05_multicolor_3mf_roundtrip_and_retopology_and_lods`](../tests/integration_blender_e2e.py) |
| `blender_inspect` | Real local operation | 17 | [`integration_blender_e2e.BlenderStudioE2ETests.test_02_image_to_relief_watertight_circle_and_export`](../tests/integration_blender_e2e.py) |
| `blender_run_script` | Real local operation | 40 | [`integration_blender_e2e.BlenderStudioE2ETests.test_03_center_origin_bottom_checkpoint_and_base`](../tests/integration_blender_e2e.py) |
| `blender_render_preview` | Real local operation | 1 | [`integration_remaining_handlers.RemainingHandlers.test_render_preview`](../tests/integration_remaining_handlers.py) |
| `blender_render_contact_sheet` | Real local operation | 2 | [`integration_blender_e2e.BlenderStudioE2ETests.test_05_multicolor_3mf_roundtrip_and_retopology_and_lods`](../tests/integration_blender_e2e.py) |
| `blender_export` | Real local operation | 8 | [`integration_blender_e2e.BlenderStudioE2ETests.test_06_dovetail_split_quad_retopo_smooth_lay_flat_and_convert`](../tests/integration_blender_e2e.py) |
| `blender_export_3mf` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_08_p1_features_preview_split_by_material_3mf_turntable_presets_slicer`](../tests/integration_blender_e2e.py) |
| `blender_render_turntable` | Real local operation | 2 | [`integration_blender_e2e.BlenderStudioE2ETests.test_08_p1_features_preview_split_by_material_3mf_turntable_presets_slicer`](../tests/integration_blender_e2e.py) |
| `blender_maker_preset` | Real local operation | 2 | [`integration_blender_e2e.BlenderStudioE2ETests.test_08_p1_features_preview_split_by_material_3mf_turntable_presets_slicer`](../tests/integration_blender_e2e.py) |
| `blender_session` | Real local operation | 2 | [`integration_remaining_handlers.RemainingHandlers.test_session_save_and_open`](../tests/integration_remaining_handlers.py) |
| `blender_checkpoint` | Real local operation | 3 | [`integration_blender_e2e.BlenderStudioE2ETests.test_03_center_origin_bottom_checkpoint_and_base`](../tests/integration_blender_e2e.py) |
| `blender_scale_to_size` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_03_center_origin_bottom_checkpoint_and_base`](../tests/integration_blender_e2e.py) |
| `blender_center` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_03_center_origin_bottom_checkpoint_and_base`](../tests/integration_blender_e2e.py) |
| `blender_transform` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_10_auto_rig_pose_and_remaining_blender_ops`](../tests/integration_blender_e2e.py) |
| `blender_decimate` | Real local operation | 1 | [`integration_remaining_handlers.RemainingHandlers.test_decimate`](../tests/integration_remaining_handlers.py) |
| `blender_repair` | Real local operation | 2 | [`integration_blender_e2e.BlenderStudioE2ETests.test_10_auto_rig_pose_and_remaining_blender_ops`](../tests/integration_blender_e2e.py) |
| `blender_split_loose` | Real local operation | 1 | [`integration_remaining_handlers.RemainingHandlers.test_split_loose`](../tests/integration_remaining_handlers.py) |
| `blender_join` | Real local operation | 2 | [`integration_remaining_handlers.RemainingHandlers.test_join`](../tests/integration_remaining_handlers.py) |
| `blender_delete_objects` | Real local operation | 1 | [`integration_remaining_handlers.RemainingHandlers.test_delete_objects`](../tests/integration_remaining_handlers.py) |
| `blender_apply_modifiers` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_10_auto_rig_pose_and_remaining_blender_ops`](../tests/integration_blender_e2e.py) |
| `blender_hollow` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_05_multicolor_3mf_roundtrip_and_retopology_and_lods`](../tests/integration_blender_e2e.py) |
| `blender_print_audit` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_02_image_to_relief_watertight_circle_and_export`](../tests/integration_blender_e2e.py) |
| `blender_add_base` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_03_center_origin_bottom_checkpoint_and_base`](../tests/integration_blender_e2e.py) |
| `blender_boolean` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_10_auto_rig_pose_and_remaining_blender_ops`](../tests/integration_blender_e2e.py) |
| `blender_sculpt_smooth` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_06_dovetail_split_quad_retopo_smooth_lay_flat_and_convert`](../tests/integration_blender_e2e.py) |
| `blender_lay_flat` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_06_dovetail_split_quad_retopo_smooth_lay_flat_and_convert`](../tests/integration_blender_e2e.py) |
| `blender_uv_bake` | Real local operation | 1 | [`integration_remaining_handlers.RemainingHandlers.test_uv_bake`](../tests/integration_remaining_handlers.py) |
| `blender_lod_chain` | Real local operation | 2 | [`integration_blender_e2e.BlenderStudioE2ETests.test_05_multicolor_3mf_roundtrip_and_retopology_and_lods`](../tests/integration_blender_e2e.py) |
| `blender_auto_rig` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_10_auto_rig_pose_and_remaining_blender_ops`](../tests/integration_blender_e2e.py) |
| `blender_pose_rig` | Real local operation | 1 | [`integration_blender_e2e.BlenderStudioE2ETests.test_10_auto_rig_pose_and_remaining_blender_ops`](../tests/integration_blender_e2e.py) |
