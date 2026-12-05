"""Same-origin control plane. Models can draft, never confirm installs or runs."""

import json
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, FileResponse, Response
from starlette.routing import Route

from .data_assets import DataAssets
from .dataset_management import dataset_references, update_dataset
from .dataset_overview import dataset_overview, public_datasets_catalog
from .domain_flows.service import DomainFlows, InvalidPlan
from .domain_flows.reports import recommend, accept
from .environments import Environments, PROTOCOL
from .libraries import Libraries
from .personas import preference, onboarding
from .scientific_store import StaleRevision


def routes(service):
    settings = service.settings
    flows = DomainFlows(service)
    libraries = Libraries(settings)
    envs = Environments(settings)

    def handle(request, body):
        p = request.path_params
        key = p.get("id")
        action = p.get("action")
        path = request.url.path
        if path == "/api/preferences/persona":
            return preference(settings, body if request.method == "PUT" else None)
        if path == "/api/onboarding":
            return onboarding(settings, body if request.method == "PUT" else None)
        if path == "/api/environments":
            return {
                "current": envs.current(),
                "environments": [envs.current()],
                "protocol": PROTOCOL,
            }
        if path.startswith("/api/environments/"):
            envs.require(key)
            if action == "probe":
                return envs.probe()
            if action == "capabilities":
                install_jobs = libraries.latest_jobs()
                return {
                    "environment": envs.current(),
                    "algorithms": libraries.catalog(key),
                    "bindings": flows.records.list("binding"),
                    "install_jobs": install_jobs,
                    "runtimes": libraries.runtimes(),
                    "sources": flows.records.list("library_source"),
                }
            if action == "execution":
                mode = body["execution"]
                if mode not in {"local-trusted", "linux-bwrap"}:
                    raise ValueError("Unsupported execution profile")
                if not body.get("confirmed"):
                    raise ValueError("Confirm execution on the displayed host")
                from .config import write_json

                raw = json.loads(settings.config_path.read_text(encoding="utf-8"))
                raw["execution"] = mode
                write_json(settings.config_path, raw)
                settings.execution = mode
                return {"execution": mode}
            if action == "install-plan":
                return libraries.plan(environment_id=key, **body)
            if action == "library-updates":
                return libraries.check_updates(
                    key, request.query_params.get("library_id") or None
                )
        if path.startswith("/api/install-plans/"):
            if action == "confirm":
                return libraries.confirm(key)
            if action == "cancel":
                return libraries.cancel(key)
            if action == "retry":
                return libraries.retry(key)
        if path.startswith("/api/install-jobs/"):
            if request.query_params.get("view") == "log":
                return libraries.log(key)
            return libraries.status(key)
        if path == "/api/catalog/algorithms":
            query = request.query_params
            if query.get("algorithm_id"):
                describe = libraries.configuration if query.get("view") == "configuration" else libraries.describe
                value = describe(
                    query["library_id"], query["algorithm_id"], query.get("variant"),
                    environment_id=query.get("environment_id", "local"),
                )
                return value
            return {
                "algorithms": libraries.catalog(
                    query.get("environment_id", "local"), query.get("library_id")
                )
            }
        if path == "/api/catalog/public-datasets":
            return public_datasets_catalog()
        if path == "/api/catalog/datasets":
            return {
                "datasets": flows.records.list("dataset", filters={"project_id": request.query_params["project_id"]}
                                                if request.query_params.get("project_id") else None),
                "configured_cases": list(settings.cases),
            }
        if path == "/api/data-assets/register":
            return DataAssets(settings).register(**body)
        if path.startswith("/api/data-assets/"):
            if request.method == "PATCH":
                return update_dataset(settings, request.query_params["project_id"], key, body)
            if path.endswith("/references"):
                return dataset_references(settings, request.query_params["project_id"], key)
            if path.endswith("/overview"):
                return dataset_overview(
                    settings,
                    request.query_params["project_id"],
                    key,
                    case_id=request.query_params.get("case_id") or None,
                )
            data = DataAssets(settings)
            if path.endswith("/preview"):
                if request.method == "GET":
                    return FileResponse(data.preview_path(key), media_type="image/png", headers={"Cache-Control": "no-store"})
                return data.preview(key, body)
            return data.inspect(key, **body)
        if path == "/api/workflow-drafts":
            if request.method in {"GET", "HEAD"}:
                session_param = request.query_params.get("session_id")
                if session_param == "":
                    return []
                return [
                    r
                    for r in flows.records.list("draft")
                    if session_param is None or r["session_id"] == session_param
                ]
            return flows.draft(body)
        if path.startswith("/api/workflow-drafts/"):
            if action == "submission":
                return flows.submission(key, int(request.query_params["revision"]))
            if action == "validate":
                return flows.validate(key)
            if action == "confirm":
                result = flows.confirm(key, body["revision"])
                from .desktop import ensure_worker

                ensure_worker(settings)
                return result
            if request.method in {"GET", "HEAD"}:
                return flows.records.get("draft", key)
            revision = int(request.headers["if-match"].strip('"'))
            old = flows.records.get("draft", key)
            if old is None:
                raise KeyError(f"Unknown workflow draft: {key}")
            from .domain_flows.models import WorkflowDraft

            spec = {**WorkflowDraft.saved_fields(old), **body}
            if spec["library_id"] in {"mri", "deconvolution"} and "evaluation_overrides" not in body:
                from .domain_flows.evaluation import explicit_evaluation_fields
                spec["evaluation_overrides"] = explicit_evaluation_fields(old, body)
            return flows.draft(
                spec,
                key,
                expected=revision,
            )
        if path == "/api/workflows":
            trace = request.query_params.get("view") == "trace"
            rows = flows.records.recent_workflows(
                request.query_params.get("session_id"), history_limit=3 if trace else 10)
            if trace:
                return [
                    {
                        "id": r["id"],
                        "status": r["status"],
                        "paused": r["paused"],
                        "objective": r["plan"]["objective"],
                        "nodes": {k: v["state"] for k, v in r["nodes"].items()},
                        "started": r["started"],
                        "ended": r.get("ended"),
                        "error": str(r.get("error", ""))[:1000],
                    }
                    for r in rows
                ]
            return [
                {k: v for k, v in r.items() if k not in {"plan", "proposals", "nodes"}}
                | {
                    "reuse": r["plan"].get("reuse"),
                    "nodes": {
                        n: {
                            k: v
                            for k, v in value.items()
                            if k in {"node_id", "state", "updated", "job_id", "refs"}
                        }
                        for n, value in r["nodes"].items()
                    }
                }
                for r in rows
            ]
        if path.startswith("/api/workflows/"):
            if action == "numerical-progress":
                from .domain_flows.traces import workflow_progress
                return workflow_progress(flows, key)
            if action == "node":
                return flows.read(key)["nodes"][request.query_params["node_id"]]
            if action == "events":
                return flows.records.events(
                    key, int(request.query_params.get("after", 0))
                )
            if action == "recommendations":
                if request.method in {"GET", "HEAD"}:
                    return [
                        r
                        for r in flows.records.list("recommendation")
                        if r["parent_workflow_id"] == key
                    ]
                return recommend(flows, key, **body)
            if action in {"pause", "resume", "cancel"}:
                return flows.control(key, action)
            if action == "report":
                from .domain_flows.presentation import report_markdown
                row = flows.read(key)
                return Response(
                    report_markdown(row, (row.get("report") or {}).get("results", [])),
                    media_type="text/markdown",
                    headers={"Content-Disposition": 'attachment; filename="report.md"'},
                )
            row = flows.read(key)
            if row.get("report"):
                from .domain_flows.presentation import report_markdown
                row["report"]["markdown"] = report_markdown(row, row["report"]["results"])
            return row
        if path.startswith("/api/recommendations/"):
            if action == "accept":
                return accept(flows, key, body.get("patch"))
            if action not in {"dismiss", "archive"}:
                raise ValueError(f"Unsupported recommendation action: {action}")
            row = flows.records.get("recommendation", key)
            if row is None:
                raise KeyError(f"Unknown recommendation: {key}")
            return flows.records.put(
                "recommendation", key, {**row, "status": "archived"}
            )
        raise KeyError(path)

    async def api(request):
        try:
            # Mixed read/action routes must never turn GET/HEAD into writes.
            action = request.path_params.get("action")
            if request.method in {"GET", "HEAD"} and action and action not in {
                "capabilities", "node", "events", "recommendations", "report", "submission", "numerical-progress"
            }:
                return JSONResponse({"error": "Use POST for this action"}, status_code=405,
                                    headers={"Allow": "POST"})
            if request.method not in {"GET", "HEAD"}:
                origin = request.headers.get("origin")
                if (
                    request.headers.get("x-research-client") != "desktop"
                    or origin
                    and urlsplit(origin).netloc != request.headers.get("host")
                ):
                    return JSONResponse(
                        {"error": "Use the same-origin desktop"}, status_code=403
                    )
            if request.url.path == "/api/data-assets/upload":
                return JSONResponse(await DataAssets(settings).upload(request))
            if request.method not in {"GET", "HEAD"}:
                raw = await request.body()
                body = json.loads(raw) if raw.strip() else {}
            else:
                body = {}
            result = await run_in_threadpool(handle, request, body)
            return result if isinstance(result, Response) else JSONResponse(result)
        except InvalidPlan as error:
            return JSONResponse({"error": str(error), "code": "invalid_plan",
                                 "field_errors": error.field_errors}, status_code=400)
        except StaleRevision as error:
            return JSONResponse(
                {"error": str(error), "code": "stale_revision"}, status_code=409
            )
        except (
            ValueError,
            KeyError,
            PermissionError,
            FileNotFoundError,
            RuntimeError,
        ) as error:
            return JSONResponse({"error": str(error)}, status_code=400)

    paths = [
        ("/preferences/persona", ["GET", "PUT"]),
        ("/onboarding", ["GET", "PUT"]),
        ("/environments", ["GET"]),
        ("/environments/{id}/{action}", ["GET", "POST"]),
        ("/install-plans/{id}/{action}", ["POST"]),
        ("/install-jobs/{id}", ["GET"]),
        ("/catalog/algorithms", ["GET"]),
        ("/catalog/public-datasets", ["GET"]),
        ("/catalog/datasets", ["GET"]),
        ("/data-assets/register", ["POST"]),
        ("/data-assets/upload", ["POST"]),
        ("/data-assets/{id}", ["PATCH"]),
        ("/data-assets/{id}/references", ["GET"]),
        ("/data-assets/{id}/overview", ["GET"]),
        ("/data-assets/{id}/inspect", ["POST"]),
        ("/data-assets/{id}/preview", ["GET", "POST"]),
        ("/workflow-drafts", ["GET", "POST"]),
        ("/workflow-drafts/{id}", ["GET", "PATCH"]),
        ("/workflow-drafts/{id}/{action}", ["GET", "POST"]),
        ("/workflows", ["GET"]),
        ("/workflows/{id}", ["GET"]),
        ("/workflows/{id}/{action}", ["GET", "POST"]),
        ("/recommendations/{id}/{action}", ["POST"]),
    ]
    return [Route("/api" + path, api, methods=methods) for path, methods in paths]
