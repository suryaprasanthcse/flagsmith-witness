# S3 dashboard request classification

The pinned OSS dashboard completed five of the six v2 demo flows. The scheduled-update form sent a request, but the pinned server returned HTTP 405 from the dashboard index view. All 40 observed browser mutations were accounted for, including sign-in and background traffic. Successful dashboard scheduling and its authenticated handler remain `[unmeasured]` on this image. [Browser calls](dashboard-calls.json) · [Route resolution](route-resolution.json)

Chrome drove actual controls on Flagsmith `2.295.2` with Flag Engine `11.1.2`. The S3 image recorded the authenticator selected by DRF and resolved route names without changing authorization. PostgreSQL confirmed the affected environment IDs. Acme project `1` held v2 environments Demo `1` and Sibling `2`. The dashboard loaded its own flags from separate local environment `3`. [Fixture metadata](fixture.json)

## Demo writes

| Flow | Status | Measured call and HTTP status | Auth class | Affected environment mapping |
| --- | --- | --- | --- | --- |
| Segment edit | PASS | `PUT /api/v1/projects/1/segments/1/` → 200 | `TokenAuthentication` | Project and segment resolve to Acme. Fan out to Demo and Sibling. [Call and trace](dashboard-calls.json) |
| Override add | PASS | `POST /api/v1/environments/1/features/1/versions/` → 201 | `TokenAuthentication` | Explicit environment ID selects Demo. The new segment state is in `feature_states_to_create`. [Call and trace](dashboard-calls.json) |
| Override reorder | PASS | `POST /api/v1/environments/1/features/1/versions/` → 201 | `TokenAuthentication` | Explicit environment ID selects Demo. The v2 dashboard moved priorities through `feature_states_to_update`. [Call and trace](dashboard-calls.json) |
| Weight change | PASS | Two `PUT /api/v1/projects/1/features/2/mv-options/{option_id}/` → 200, then `POST /api/v1/environments/1/features/2/versions/` → 201 | `TokenAuthentication` | Both option writes resolve through the project-owned feature and fan out to Demo and Sibling. The version write selects Demo. Map each call independently. [Calls](dashboard-calls.json) · [Option ownership](route-resolution.json) |
| Immediate publish | PASS | `POST /api/v1/environments/1/features/4/versions/` → 201 with `publish_immediately: true` | `TokenAuthentication` | Explicit environment ID selects Demo. [Call and trace](dashboard-calls.json) |
| Scheduled publish from dashboard | FAIL | `POST /api/v1/environments/{demo_client_key}/create-change-request/` → 405 | Token header sent. The Django index handled the request before DRF authentication. | The key matches Demo. A successful authenticated dashboard write on this route is `[unmeasured]`. [Call](dashboard-calls.json) · [Resolved handler](route-resolution.json) |
| Scheduled publish via API control | PASS | `POST /api/v1/environments/1/features/5/versions/` with future `live_from` and `publish_immediately: true` → 201 | `TokenAuthentication` | Explicit environment ID selects Demo. The version was published with `is_live: false` and the live flags were unchanged. Activation at the scheduled time is `[unmeasured]`. [Control request and response](direct-api-scheduled-publish.json) |

The five successful flows produced **seven** admin mutations. The measured immediate publish used version creation. The dashboard's use of a standalone draft `/publish/` call is `[unmeasured]` in S3. [Browser calls](dashboard-calls.json)

## Other observed mutations

| Count | Call | Classification | Environment mapping |
| ---: | --- | --- | --- |
| 29 | `POST /api/v1/identities/` → 200 | `EnvironmentKeyAuthentication` bypass. These requests were the dashboard's own SDK activity. | SDK environment key selected local Dashboard environment `3`. [Browser calls](dashboard-calls.json) |
| 2 | `POST /api/v1/organisations/1/invite-links/` → 201 during startup | Authenticated admin writes using `TokenAuthentication`. | Organization `1` is resolved. Use the §6.1.2 catch-all for any invariant-bearing environment in that organization. Fixture candidates were Demo and Sibling. [Browser calls](dashboard-calls.json) · [Organization lookup](route-resolution.json) |
| 1 | `POST /api/v1/auth/login/` → 200 | Authentication bootstrap. DRF selected no incoming authenticator. | No environment scope. [Browser calls](dashboard-calls.json) |

Separate SDK controls confirmed `EnvironmentKeyAuthentication` for flags, environment document, transient identities, and a traits write. All four returned HTTP 200 and resolved to Demo. Cookie and organization API key traffic were `[unmeasured]` in this dashboard run. [SDK controls](sdk-auth.json)

## Catch-all and handoff

Use the successful authenticator before mapping an administrative mutation. If an authenticated mutation has an organization but no specific environment mapping, apply the catch-all to the invariant-bearing environments in that organization. The invite-link calls exercise the organization-only case. The stock scheduled-update request reached the index and returned 405. If an edition registers a working route, confirm its authenticator and scope with a new capture. The catch-all's evaluation cost is `[unmeasured]`. [Route resolution](route-resolution.json) · [Gate mapping policy](../../docs/MASTER_BLUEPRINT.md#612-request-classification)

One diagnostic printed the disposable local Demo client key. Its replacement worked and the previous key returned HTTP 403 after the API worker restarted. The browser capture redacts environment credentials, login bodies, and invite hashes. The S3 Compose project was shut down with its volume preserved and its Chrome session closed. [Key rotation](client-key-rotation.json) · [Shutdown](shutdown.json)

## Replay

Use a fresh S3 volume, Python 3.12, Chrome, and the pinned browser dependencies in `reports/s2/requirements.txt`. `examples/s3_bootstrap.py` starts the trace stack on a free loopback port. `examples/s3_dashboard.py` exposes the headless browser and captures same-origin API mutations under the active flow name. From the repository root, open the Python session as follows.

```powershell
uv pip sync --python .venv\Scripts\python.exe reports/s2/requirements.txt
.\.venv\Scripts\python.exe examples/s3_bootstrap.py --port 18003
.\.venv\Scripts\python.exe -i -c 'import sys; sys.path.insert(0, "examples"); from s3_dashboard import Dashboard; d = Dashboard(); d.login()'
```

Call `d.start()` with the flow name before each action. Rename `staff` in the segment editor. Add `staff-candidate` on the `admin_panel` Segment Overrides tab, then drag `staff-fallback` to the first position and save. Set `checkout_cta` to 40/60, toggle `s3_publish` and save, then toggle `s3_scheduled` and submit a future date through **Schedule Update**. `d.close()` flushes the capture and closes Chrome. Run `examples/s3_classify.py` for the route lookups and direct controls. The trace image is for local measurement.
