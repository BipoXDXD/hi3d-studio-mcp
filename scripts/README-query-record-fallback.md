# Historical task queries: built into Studio

The former CLI bundle patch has been removed. The installed CLI was restored
to its original queryTask implementation. No reapplication script is needed.

src/hi3d_studio_mcp/web_records.py owns the read-only completed-record client.
web_bridge.py invokes it only after a structured CLI 5xx failure, verifying
the selected web profile, requested task ID, account owner, and HTTPS GLB.
The alternate request is one GET to the official website, without credential
refresh, redirects, writes, paid operations, or local model caching.

query_task and task-based download_asset support the fallback; fallback downloads use Studio’s guarded HTTPS downloader. Direct URL
download tools retain their existing behavior. Normal batch queries and
non-server failures keep their previous behavior. Account guards in the MCP
handlers are unchanged. Successful fallback results identify their source as
studio_live_record and report cache_used=false.

Regression tests are in tests/test_web_records.py. The implementation is
included in the Studio Python package, so updating/reinstalling the separate
CLI does not remove it. Changes to the upstream record API or CLI profile
format could still require maintenance.

Install a changed Studio package normally and restart existing MCP processes
so they load the new Python code. This does not modify the hosted OAuth MCP.
